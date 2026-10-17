#!/usr/bin/env python3
"""cokb: a pop-up on-screen keyboard for KDE Plasma (Wayland).

    cokb                start the daemon if needed, then toggle the keyboard at the pointer
    cokb --daemon       start hidden (what autostart runs)
    cokb --toggle       toggle at the pointer (same path as the hotkey)
    cokb --hide | --quit
    cokb --daemon --debug   also export SimulateTap(key) for scripted end-to-end tests
    cokb --bench-cold   measure exec → first presented frame of a fresh process, then exit
    cokb --bench-warm [N]  measure hotkey → presented frame over N summons (daemon running)

The daemon stays resident with its surface hidden, the way limbal does. A summon only
maps an already-built surface, so it never pays interpreter, GTK or uinput start-up costs.
"""

import json
import os
import sys
import time

T_MAIN = time.monotonic_ns()  # earliest point this file controls (after interpreter start-up)

SERVICE = "io.github.will_davis.cokb"
OBJECT = "/Cokb"
ACTION = "cokb-toggle"
HERE = os.path.dirname(os.path.realpath(__file__))

IFACE_XML = f"""
<node>
  <interface name="{SERVICE}">
    <method name="Trigger"><arg type="s" name="json" direction="in"/></method>
    <method name="FocusChanged"><arg type="s" name="json" direction="in"/></method>
    <method name="Hide"/>
    <method name="SimulateTap"><arg type="s" name="key" direction="in"/></method>
    <method name="Quit"/>
    <method name="Stats"><arg type="s" name="json" direction="out"/></method>
    <method name="State"><arg type="s" name="json" direction="out"/></method>
  </interface>
</node>
"""


# -- client side: no GTK, no Wayland, just a D-Bus call ---------------------------------
def _bus():
    from gi.repository import Gio
    return Gio.bus_get_sync(Gio.BusType.SESSION)


def _call(bus, dest, path, iface, method, args=None, reply=None, timeout=2000):
    from gi.repository import Gio, GLib
    return bus.call_sync(dest, path, iface, method, args,
                         GLib.VariantType(reply) if reply else None,
                         Gio.DBusCallFlags.NO_AUTO_START, timeout, None)


def _running(bus):
    from gi.repository import GLib
    owner = _call(bus, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                  "NameHasOwner", GLib.Variant("(s)", (SERVICE,)), "(b)")
    return owner.unpack()[0]


def invoke_shortcut(bus):
    """Fire the KWin shortcut, so the script reports the pointer position as a keypress would."""
    from gi.repository import GLib
    _call(bus, "org.kde.kglobalaccel", "/component/kwin", "org.kde.kglobalaccel.Component",
          "invokeShortcut", GLib.Variant("(s)", (ACTION,)))


def client(cmd, argv):
    bus = _bus()
    if not _running(bus):
        if cmd in ("--toggle", None):
            # Become the daemon. exec gives a clean process, so the layer-shell preload in
            # daemon() still runs before GTK is ever loaded.
            os.execv(sys.executable, [sys.executable, os.path.realpath(__file__), "--daemon", "--show"])
        print("cokb is not running", file=sys.stderr)
        return 1
    if cmd in ("--toggle", None):
        invoke_shortcut(bus)
    elif cmd == "--hide":
        _call(bus, SERVICE, OBJECT, SERVICE, "Hide")
    elif cmd == "--quit":
        _call(bus, SERVICE, OBJECT, SERVICE, "Quit")
    elif cmd == "--bench-warm":
        return bench_warm(bus, int(argv[0]) if argv else 20)
    return 0


def bench_warm(bus, n):
    from statistics import median
    _call(bus, SERVICE, OBJECT, SERVICE, "Hide")
    time.sleep(0.3)
    _call(bus, SERVICE, OBJECT, SERVICE, "Stats")  # discard earlier samples
    for _ in range(n):
        invoke_shortcut(bus)   # show
        time.sleep(0.35)
        invoke_shortcut(bus)   # hide
        time.sleep(0.25)
    samples = json.loads(_call(bus, SERVICE, OBJECT, SERVICE, "Stats", reply="(s)").unpack()[0])
    if not samples:
        print("no samples (is the KWin script loaded?)", file=sys.stderr)
        return 1
    print(f"{len(samples)} summons, hotkey → pixels on screen (ms):")
    for k in ("kwin_to_dbus", "dbus_to_paint", "dbus_to_presented", "total"):
        v = sorted(s[k] for s in samples if k in s)
        if v:
            p95 = v[min(len(v) - 1, round(0.95 * (len(v) - 1)))]
            print(f"  {k:18} median {median(v):6.1f}   p95 {p95:6.1f}   max {v[-1]:6.1f}")
    return 0


# -- daemon side ------------------------------------------------------------------------
def daemon(show, bench, debug=False):
    # CRITICAL ORDERING: libgtk4-layer-shell must be loaded into the process before GTK
    # opens its Wayland connection. It works by wrapping libwayland-client calls, so if GObject
    # Introspection dlopen()s GTK first, libwayland-client is already bound, the wrapper never
    # takes effect, and the window silently falls back to an xdg-shell toplevel that steals
    # focus. Keep this before any `gi.repository` GTK import (board.py imports GTK).
    import ctypes
    try:
        ctypes.CDLL("libgtk4-layer-shell.so", mode=ctypes.RTLD_GLOBAL)
    except OSError:
        print("CRITICAL: libgtk4-layer-shell.so not found in system path.", file=sys.stderr)
        return 1

    if not os.access("/dev/uinput", os.W_OK):
        print("cokb: can't open /dev/uinput. Is the uinput module loaded and the udev rule "
              "(99-cokb-uinput.rules) installed? A re-login applies the uaccess ACL.", file=sys.stderr)
        return 1

    import signal

    # GTK 4.24 defaults to its Vulkan renderer. Every pixel here is drawn by cairo anyway,
    # and bringing up a GPU device costs ~120 ms of start-up and ~110 MB of resident memory
    # (the NVIDIA driver) for nothing. The cairo renderer hands KWin a wl_shm buffer instead.
    os.environ.setdefault("GSK_RENDERER", "cairo")

    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gio, GLib, Gtk

    import layout
    from board import Board
    from config import Config
    from injector import Injector
    marks = {"imports": time.monotonic_ns()}

    class App(Gtk.Application):
        def __init__(self):
            flags = Gio.ApplicationFlags.NON_UNIQUE if bench else Gio.ApplicationFlags.DEFAULT_FLAGS
            super().__init__(application_id=SERVICE, flags=flags)
            self.board = self.injector = None
            self.samples = []
            self.script_loaded = False
            self.started = False

        def do_startup(self):
            Gtk.Application.do_startup(self)
            marks["gtk"] = time.monotonic_ns()
            self.hold()  # the window is hidden most of the time; don't quit when it is
            self.injector = Injector(layout.CODES)
            marks["uinput"] = time.monotonic_ns()
            self.config = Config(persist=not bench)
            self.board = Board(self, self.injector, self.config, self.on_presented)
            marks["built"] = time.monotonic_ns()
            if bench:
                return
            conn = self.get_dbus_connection()
            node = Gio.DBusNodeInfo.new_for_xml(IFACE_XML)
            conn.register_object(OBJECT, node.interfaces[0], self.on_method, None, None)
            self.script_loaded = load_kwin_script(conn, self.config["shortcut"])
            marks["kwin"] = time.monotonic_ns()
            log_startup(marks)

        def do_shutdown(self):
            # Clean up here rather than after run() returns: by then GApplication has dropped
            # its bus registration, and the KWin script can no longer be unloaded.
            if self.script_loaded:
                unload_kwin_script(self.get_dbus_connection())
                self.script_loaded = False
            if self.injector:
                self.injector.close()  # releases anything held, then destroys the device
                self.injector = None
            Gtk.Application.do_shutdown(self)

        def do_activate(self):
            # The first activation is our own start-up. Later ones come from a second
            # `cokb` that lost the race for the bus name.
            first, self.started = not self.started, True
            if bench:
                self.board.show_default({"bench": True})
            elif not first or show:
                self.summon()

        def summon(self):
            if self.script_loaded:
                invoke_shortcut(self.get_dbus_connection())
            else:  # not on Plasma, or KWin refused the script: no pointer position
                self.board.show_default()

        def on_method(self, conn, sender, path, iface, method, params, invocation):
            recv_wall, recv_mono = time.time() * 1000, GLib.get_monotonic_time()
            if method == "Trigger":
                d = json.loads(params.unpack()[0])
                if self.board.visible:
                    self.board.hide()
                else:
                    timing = {"recv_us": recv_mono}
                    if "t" in d:
                        timing["kwin_to_dbus"] = recv_wall - d["t"]
                    self.board.show_at(d["x"], d["y"], d.get("screen", ""), timing)
            elif method == "FocusChanged":
                if os.environ.get("COKB_TRACE"):
                    print(f"focus -> {params.unpack()[0]}", file=sys.stderr)
                # Auto-hide when you move to another window, unless pinned. A focus change
                # within a second of a key we sent was probably caused by it (Alt+Tab, Super,
                # Ctrl+W, KRunner), and that's exactly when you want to keep typing.
                if (self.board.visible and not self.config["pinned"]
                        and time.monotonic() - self.injector.last_emit > 1.0):
                    self.board.hide()
            elif method == "Hide":
                self.board.hide()
            elif method == "SimulateTap" and debug:
                self.board.simulate_tap(params.unpack()[0])
            elif method == "Quit":
                self.quit()
            elif method == "State":
                b = self.board
                state = {"visible": b.visible, "pinned": self.config["pinned"], "unit": b.unit,
                         "caps": self.injector.caps, "margins": b._margins(),
                         "monitor": b.monitor.get_connector() if b.monitor else None}
                invocation.return_value(GLib.Variant("(s)", (json.dumps(state),)))
                return
            elif method == "Stats":
                out, self.samples = self.samples, []
                invocation.return_value(GLib.Variant("(s)", (json.dumps(out),)))
                return
            invocation.return_value(None)

        def on_presented(self, p):
            s = {}
            if "kwin_to_dbus" in p:
                s["kwin_to_dbus"] = p["kwin_to_dbus"]
            if "recv_us" in p:
                s["dbus_to_paint"] = (p["t_paint"] - p["recv_us"]) / 1000
                if "t_presented" in p:
                    s["dbus_to_presented"] = (p["t_presented"] - p["recv_us"]) / 1000
                s["total"] = s.get("kwin_to_dbus", 0) + s.get("dbus_to_presented", s["dbus_to_paint"])
                self.samples = (self.samples + [s])[-200:]
                if os.environ.get("COKB_TRACE"):
                    print("summon " + "  ".join(f"{k} {v:.1f}ms" for k, v in s.items()), file=sys.stderr)
            if p.get("bench"):
                report_cold(marks, p)
                self.quit()

    app = App()
    try:
        gi.require_version("GLibUnix", "2.0")
        from gi.repository import GLibUnix
        signal_add = GLibUnix.signal_add
    except (ImportError, ValueError):
        signal_add = GLib.unix_signal_add
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        # Through the main loop, so the KWin script is unloaded and no key is left held.
        signal_add(GLib.PRIORITY_DEFAULT, sig, lambda: (app.quit(), GLib.SOURCE_REMOVE)[1])
    try:
        app.run(None)
    finally:
        if app.injector:  # normally closed in do_shutdown; this covers an exception in run()
            app.injector.close()
    return 0


def _kwin(conn, path, iface, method, args=None, reply=None):
    from gi.repository import Gio, GLib
    return conn.call_sync("org.kde.KWin", path, iface, method, args,
                          GLib.VariantType(reply) if reply else None,
                          Gio.DBusCallFlags.NONE, 2000, None)


def load_kwin_script(conn, keys):
    from gi.repository import GLib
    with open(os.path.join(HERE, "kwin-trigger.js")) as f:
        js = f.read().replace("@ACTION@", ACTION).replace("@KEYS@", keys).replace("@SERVICE@", SERVICE)
    # KWin's loadScript() takes a path. Stage it in the per-user runtime dir (tmpfs, 0700)
    # rather than world-readable /tmp.
    d = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "cokb")
    os.makedirs(d, mode=0o700, exist_ok=True)
    path = os.path.join(d, "trigger.js")
    with open(path, "w") as f:
        f.write(js)
    try:
        s = "org.kde.kwin.Scripting"
        if _kwin(conn, "/Scripting", s, "isScriptLoaded", GLib.Variant("(s)", ("cokb",)), "(b)").unpack()[0]:
            # A previous cokb that crashed leaves its script loaded; replace it.
            _kwin(conn, "/Scripting", s, "unloadScript", GLib.Variant("(s)", ("cokb",)), "(b)")
        sid = _kwin(conn, "/Scripting", s, "loadScript", GLib.Variant("(ss)", (path, "cokb")), "(i)").unpack()[0]
        if sid < 0:
            print("cokb: KWin refused the trigger script", file=sys.stderr)
            return False
        _kwin(conn, f"/Scripting/Script{sid}", "org.kde.kwin.Script", "run")
        return True
    except GLib.Error as ex:
        print(f"cokb: no KWin scripting ({ex.message}); hotkey unavailable", file=sys.stderr)
        return False


def unload_kwin_script(conn):
    from gi.repository import GLib
    try:
        _kwin(conn, "/Scripting", "org.kde.kwin.Scripting", "unloadScript", GLib.Variant("(s)", ("cokb",)), "(b)")
    except GLib.Error:
        pass


def _process_start_ns():
    """Process start as CLOCK_MONOTONIC ns, from COKB_T0_NS if a wrapper set it, else /proc.

    /proc/self/stat's starttime is in clock ticks (10 ms resolution) on the boot-time clock,
    which matches CLOCK_MONOTONIC unless the machine has been suspended since boot. Hence the
    preference for a wrapper-supplied stamp.
    """
    if os.environ.get("COKB_T0_NS"):
        return int(os.environ["COKB_T0_NS"]), "wrapper"
    with open("/proc/self/stat") as f:
        start_ticks = int(f.read().rsplit(")", 1)[1].split()[19])
    boot_ns = time.clock_gettime_ns(time.CLOCK_BOOTTIME) - time.monotonic_ns()
    return start_ticks * 10**9 // os.sysconf("SC_CLK_TCK") - boot_ns, "/proc (±10 ms)"


def log_startup(marks):
    t0, _ = _process_start_ns()
    print("cokb: ready in " + "  ".join(
        f"{k} {(v - t0) / 1e6:.0f}ms" for k, v in marks.items()) +
        " (since exec)", file=sys.stderr)


def report_cold(marks, p):
    t0, src = _process_start_ns()
    rows = [("interpreter start-up", T_MAIN), ("imports (gi, GTK)", marks["imports"]),
            ("GTK init (Wayland connect)", marks["gtk"]), ("uinput device", marks["uinput"]), ("board built + realized", marks["built"]),
            ("first frame painted", p["t_paint"] * 1000)]
    if "t_presented" in p:
        rows.append(("first frame on screen", p["t_presented"] * 1000))
    print(f"cold start, ms since exec (t0 from {src}):")
    prev = t0
    for name, t in rows:
        print(f"  {name:26} {(t - t0) / 1e6:7.1f}   (+{(t - prev) / 1e6:.1f})")
        prev = t


def main():
    args = sys.argv[1:]
    cmd = args[0] if args else None
    if cmd == "--daemon":
        return daemon(show="--show" in args, bench=False, debug="--debug" in args)
    if cmd == "--bench-cold":
        return daemon(show=True, bench=True)
    if cmd in (None, "--toggle", "--hide", "--quit", "--bench-warm"):
        return client(cmd, args[1:])
    print(__doc__.strip())
    return 0 if cmd in ("-h", "--help") else 2


if __name__ == "__main__":
    sys.exit(main())
