"""The keyboard surface: a wlr-layer-shell popup that never takes keyboard focus.

Import this only after main.py has preloaded libgtk4-layer-shell (see the note there).

Why layer-shell: an xdg-shell toplevel is a normal window, so clicking it activates it,
keyboard focus moves to the OSK, and every injected key types into the OSK itself. A
layer-shell surface with keyboard interactivity NONE is never given keyboard focus at all,
so the app you were typing in stays focused while you click keys. It sits on the OVERLAY
layer so it shows above fullscreen windows too, and it is only as big as the keyboard, so
clicks around it still reach the apps underneath (to move the caret, say).

Rendering is a single DrawingArea with cairo. The keys aren't widgets: one gesture and
one motion controller hit-test against the rectangles derived from layout.py, the same
approach limbal takes with its single polar hit-tester. That keeps the geometry exactly
proportional at every zoom level, and it gives a future touchpad frontend the same two
entry points the pointer uses: `key_at(x, y)` and press/release by index.
"""

import math

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gtk4LayerShell", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GLib, Gtk, Pango, PangoCairo  # noqa: E402
from gi.repository import Gtk4LayerShell as LayerShell  # noqa: E402

import layout  # noqa: E402
from injector import LATCHED, LOCKED, MODIFIERS, code  # noqa: E402

UNITS = (24, 28, 32, 36, 40, 44, 48, 56, 64)  # zoom steps: logical px per keycap pitch
GRIP = -1


def _rgb(h):
    return tuple(int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))


# cokb 1.x's palette, plus a second highlight so a latch and a lock look different.
THEME = {k: _rgb(v) for k, v in {
    "frame": "#1a1a1b", "grip": "#2a2a2b", "grip_hover": "#3e3e40",
    "key": "#2d2d2e", "mod": "#3e3e40", "ctrl": "#1f2638", "hide": "#4c2e2e",
    "text": "#e2e2e2", "latched": "#3584e4", "locked": "#c64600", "on": "#ffffff",
}.items()}


def _mix(c, toward, t):
    return tuple(a + (b - a) * t for a, b in zip(c, toward))


def _rrect(cr, x, y, w, h, r):
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


class Board:
    def __init__(self, app, injector, config, on_presented=None):
        self.inj = injector
        self.cfg = config
        self.on_presented = on_presented
        self.placed = layout.PLACED
        self.keycodes = [code(p.key.code) if p.key.code else None for p in self.placed]
        self.hover = None      # index into placed, GRIP, or None
        self.pressed = None
        self.drag = None       # what the current press grabbed: ("key"|"mod"|"action", i) or ("grip",)
        self.start = (0, 0)
        self.monitor = None
        self._layouts = {}
        self._clock = None
        self._pending = None   # timing record for the summon whose first frame is pending
        u = config["unit"]
        self.unit = min(UNITS, key=lambda s: abs(s - u))

        win = Gtk.Window(application=app)
        win.add_css_class("cokb")
        win.set_decorated(False)
        LayerShell.init_for_window(win)
        LayerShell.set_namespace(win, "cokb")
        LayerShell.set_layer(win, LayerShell.Layer.OVERLAY)
        LayerShell.set_keyboard_mode(win, LayerShell.KeyboardMode.NONE)
        # -1: margins are measured from the output edge, ignoring panels' reserved space, so
        # KWin's global cursor position maps straight onto margins.
        LayerShell.set_exclusive_zone(win, -1)
        LayerShell.set_anchor(win, LayerShell.Edge.TOP, True)
        LayerShell.set_anchor(win, LayerShell.Edge.LEFT, True)

        area = Gtk.DrawingArea()
        area.set_draw_func(self._draw)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._on_begin)
        drag.connect("drag-update", self._on_update)
        drag.connect("drag-end", self._on_end)
        drag.connect("cancel", self._on_cancel)
        area.add_controller(drag)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        motion.connect("leave", self._on_leave)
        area.add_controller(motion)
        win.set_child(area)

        css = Gtk.CssProvider()
        css.load_from_string("window.cokb { background: none; }")
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        font = Gtk.Settings.get_default().get_property("gtk-font-name") or "Sans 10"
        self.font = Pango.FontDescription.from_string(font)
        self.font.set_weight(Pango.Weight.SEMIBOLD)

        self.win, self.area = win, area
        self._relayout()
        # Create the GdkSurface and its renderer now rather than on the first summon, and
        # render once offscreen so fontconfig and the glyph cache are warm too. Without
        # this, the first summon after start-up paints in ~19 ms instead of ~2.
        win.realize()
        self._prewarm()
        GLib.io_add_watch(injector.fd, GLib.PRIORITY_DEFAULT, GLib.IOCondition.IN, self._on_leds)

    def _prewarm(self):
        import cairo
        mons = Gdk.Display.get_default().get_monitors()
        scale = max([mons.get_item(i).get_scale() for i in range(mons.get_n_items())] or [1])
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, math.ceil(self.width * scale),
                                  math.ceil(self.height * scale))
        cr = cairo.Context(surf)
        cr.scale(scale, scale)
        self._draw(self.area, cr, self.width, self.height)

    # -- geometry ---------------------------------------------------------------------
    def _relayout(self):
        U = self.unit
        g = self.gap = max(2, round(U * 0.08))
        pad = self.pad = max(4, round(U * 0.18))
        gh = max(8, round(U * 0.3))
        top = pad + gh + g
        self.rects = []
        for p in self.placed:
            x0, y0 = pad + round(p.x * U), top + round(p.y * U)
            x1 = pad + round((p.x + p.w) * U) - g
            y1 = top + round((p.y + p.h) * U) - g
            self.rects.append((x0, y0, x1 - x0, y1 - y0))
        self.width = 2 * pad + round(layout.WIDTH * U) - g
        self.height = top + round(layout.HEIGHT * U) - g + pad
        self.grip = (pad, pad, self.width - 2 * pad, gh)
        self.area.set_content_width(self.width)
        self.area.set_content_height(self.height)
        self._layouts.clear()
        self.area.queue_draw()

    def key_at(self, x, y):
        """Index of the key under widget-local (x, y), GRIP, or None.

        Each key owns half the gap around it, so a fast tap that lands between two caps
        still hits the nearer one instead of nothing.
        """
        gx, gy, gw, gh = self.grip
        if gx <= x < gx + gw and gy <= y < gy + gh:
            return GRIP
        h = self.gap / 2
        for i, (rx, ry, rw, rh) in enumerate(self.rects):
            if rx - h <= x < rx + rw + h and ry - h <= y < ry + rh + h:
                return i
        return None

    # -- show / hide ------------------------------------------------------------------
    @property
    def visible(self):
        return self.win.get_visible()

    def show_at(self, x, y, screen="", timing=None):
        mon = self._monitor_for(x, y, screen)
        if mon is None:
            return
        g = mon.get_geometry()
        self._place(mon, x - g.x, y - g.y)
        self._present(timing)

    def show_default(self, timing=None):
        mon = self._monitor_for(None, None, "")
        if mon is None:
            return
        self._place(mon, None, None)
        self._present(timing)

    def hide(self):
        self.inj.reset()
        self.pressed = self.hover = self.drag = None
        self.win.set_visible(False)

    def _monitor_for(self, x, y, name):
        mons = Gdk.Display.get_default().get_monitors()
        items = [mons.get_item(i) for i in range(mons.get_n_items())]
        if x is not None:
            for m in items:
                g = m.get_geometry()
                if g.x <= x < g.x + g.width and g.y <= y < g.y + g.height:
                    return m
        for m in items:
            if name and m.get_connector() == name:
                return m
        return items[0] if items else None

    def _place(self, mon, lx, ly):
        g = mon.get_geometry()
        w, h = self.width, self.height
        if lx is None or self.cfg["placement"] == "bottom":
            left, top = (g.width - w) // 2, g.height - h - 2 * self.pad
        else:
            # Centred under the pointer, so the field you just clicked stays visible; flipped
            # above the pointer when there isn't room below.
            off = max(16, round(self.unit * 0.6))
            left, top = lx - w // 2, ly + off
            if top + h > g.height:
                top = ly - off - h
        self.monitor = mon
        LayerShell.set_monitor(self.win, mon)  # only takes effect while unmapped
        self._set_margins(left, top)

    def _set_margins(self, left, top):
        g = self.monitor.get_geometry()
        left = max(0, min(int(left), g.width - self.width))
        top = max(0, min(int(top), g.height - self.height))
        LayerShell.set_margin(self.win, LayerShell.Edge.LEFT, left)
        LayerShell.set_margin(self.win, LayerShell.Edge.TOP, top)

    def _margins(self):
        return (LayerShell.get_margin(self.win, LayerShell.Edge.LEFT),
                LayerShell.get_margin(self.win, LayerShell.Edge.TOP))

    # -- latency instrumentation ----------------------------------------------------------
    def _present(self, timing):
        self._pending = dict(timing or {}, t_show=GLib.get_monotonic_time())
        self.win.present()
        clock = self.win.get_surface().get_frame_clock()
        if clock is not self._clock:
            self._clock = clock
            clock.connect("after-paint", self._on_after_paint)

    def _on_after_paint(self, clock):
        p = self._pending
        if p is None or "frame" in p:
            return
        p["frame"] = clock.get_frame_counter()
        p["t_paint"] = GLib.get_monotonic_time()
        # Presentation feedback (wp_presentation) arrives a frame or so later.
        GLib.timeout_add(150, self._collect, clock, p)

    def _collect(self, clock, p):
        t = clock.get_timings(p["frame"])
        if t is not None and t.get_complete() and t.get_presentation_time():
            p["t_presented"] = t.get_presentation_time()
        if self._pending is p:
            self._pending = None
        if self.on_presented:
            self.on_presented(p)
        return GLib.SOURCE_REMOVE

    # -- input ------------------------------------------------------------------------
    def _on_begin(self, gesture, x, y):
        self.start = (x, y)
        i = self.key_at(x, y)
        if i == GRIP:
            self.drag = ("grip",)
            return
        if i is None:
            self.drag = None
            return
        k = self.placed[i].key
        kc = self.keycodes[i]
        if k.action:
            self.drag = ("action", i)
        elif kc in MODIFIERS:
            self.inj.tap_modifier(kc)
            self.drag = ("mod", i)
        else:
            self.inj.press(kc)
            self.drag = ("key", i)
        self.pressed = i
        self.area.queue_draw()

    def _on_update(self, gesture, dx, dy):
        # The surface moves under the pointer, so offsets stay relative to where the grab
        # started: new margin = current margin + offset (as in cokb 1.x).
        if self.drag and self.drag[0] == "grip":
            left, top = self._margins()
            self._set_margins(left + dx, top + dy)

    def _on_end(self, gesture, dx, dy):
        d, self.drag = self.drag, None
        if d and d[0] == "key":
            self.inj.release()
        elif d and d[0] == "action":
            # Actions fire on release, and only if you're still on the key: slide off to cancel.
            if self.key_at(self.start[0] + dx, self.start[1] + dy) == d[1]:
                self._action(self.placed[d[1]].key.action)
        self.pressed = None
        self.area.queue_draw()

    def _on_cancel(self, gesture, sequence):
        if self.drag and self.drag[0] == "key":
            self.inj.release()
        self.drag = self.pressed = None
        self.area.queue_draw()

    def simulate_tap(self, name):
        """--debug only: tap a key by evdev name or action through the real hit-test path."""
        for i, p in enumerate(self.placed):
            if name in (p.key.code, p.key.action):
                x, y, w, h = self.rects[i]
                cx, cy = x + w / 2, y + h / 2
                assert self.key_at(cx, cy) == i
                self._on_begin(None, cx, cy)
                self._on_end(None, 0, 0)
                return

    def _on_motion(self, controller, x, y):
        i = self.key_at(x, y)
        if i != self.hover:
            self.hover = i
            self.area.set_cursor_from_name("move" if i == GRIP else None)
            self.area.queue_draw()

    def _on_leave(self, controller):
        if self.hover is not None:
            self.hover = None
            self.area.queue_draw()

    def _on_leds(self, fd, condition):
        if self.inj.read_leds():
            self.area.queue_draw()
        return True

    def _action(self, action):
        if action == "hide":
            self.hide()
        elif action == "pin":
            self.cfg.set("pinned", not self.cfg["pinned"])
            self.area.queue_draw()
        elif action in ("zoom-", "zoom+"):
            i = UNITS.index(self.unit) + (1 if action == "zoom+" else -1)
            if 0 <= i < len(UNITS):
                left, top = self._margins()
                self.unit = UNITS[i]
                self.cfg.set("unit", self.unit)
                self._relayout()
                self._set_margins(left, top)  # keep it on screen at the new size

    # -- drawing ----------------------------------------------------------------------
    def _label(self, k, shift, caps):
        if k.shift and len(k.label) == 1 and k.label.isalpha():
            return k.shift if shift != caps else k.label
        return k.shift if (shift and k.shift) else k.label

    def _layout(self, text, max_w):
        lay = self._layouts.get((text, max_w))
        if lay is None:
            U = self.unit
            px = U * (0.36 if len(text) == 1 else 0.25)
            lay = self.area.create_pango_layout(text)
            desc = self.font.copy()
            desc.set_absolute_size(px * Pango.SCALE)
            lay.set_font_description(desc)
            tw, _ = lay.get_pixel_size()
            limit = max_w * 0.86
            if tw > limit:  # shrink long labels to fit their cap
                desc.set_absolute_size(px * limit / tw * Pango.SCALE)
                lay.set_font_description(desc)
            self._layouts[(text, max_w)] = lay
        return lay

    def _draw(self, area, cr, width, height):
        T, U = THEME, self.unit
        _rrect(cr, 0, 0, width, height, max(6, U * 0.22))
        cr.set_source_rgba(*T["frame"], 0.97)
        cr.fill()

        gx, gy, gw, gh = self.grip
        _rrect(cr, gx, gy, gw, gh, gh / 2)
        cr.set_source_rgb(*T["grip_hover" if self.hover == GRIP or self.drag == ("grip",) else "grip"])
        cr.fill()

        shift, caps, mods = self.inj.shift_active(), self.inj.caps, self.inj.mods
        radius = max(3, U * 0.12)
        for i, p in enumerate(self.placed):
            k, kc = p.key, self.keycodes[i]
            x, y, w, h = self.rects[i]
            state = mods.get(kc)
            fill, ink = T[k.kind or "key"], T["text"]
            if state == LOCKED:
                fill, ink = T["locked"], T["on"]
            elif state == LATCHED or (k.action == "pin" and self.cfg["pinned"]) \
                    or (k.code == "KEY_CAPSLOCK" and caps):
                fill, ink = T["latched"], T["on"]
            if i == self.pressed:
                fill = _mix(fill, (1, 1, 1), 0.25)
            elif i == self.hover:
                fill = _mix(fill, (1, 1, 1), 0.10)
            _rrect(cr, x, y, w, h, radius)
            cr.set_source_rgb(*fill)
            cr.fill()
            if state == LOCKED:  # a bar as well as a colour, so lock vs latch isn't colour-only
                cr.rectangle(x + w * 0.3, y + h - max(2, U * 0.08), w * 0.4, max(2, U * 0.05))
                cr.set_source_rgb(*ink)
                cr.fill()

            lay = self._layout(self._label(k, shift, caps), w)
            tw, th = lay.get_pixel_size()
            cr.move_to(x + (w - tw) / 2, y + (h - th) / 2)
            cr.set_source_rgb(*ink)
            PangoCairo.show_layout(cr, lay)
