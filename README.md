# CachyOS On-Screen Keyboard (CoKB)

<div align="center">
  <img src="docs/board.png" width="900" alt="CoKB 2.0 with Shift latched" />
</div>

This repository was created after spending days trying to find a functional on screen keyboard for Arch and then CachyOS then eventually building my own with the features I wanted to have in an OSK. You can see more about the development in my linked blog post at the bottom.

**2.0 is a pop-up.** Press **Meta+K** and an ANSI TKL keyboard appears centred under the
pointer. It types into whatever had focus, and it goes away when you press Meta+K again,
tap ✕, or move to another window. 1.x was a docked window you launched and closed by
hand; its README is in `docs/design-history/`.

## Install & run
```fish
makepkg -f
sudo pacman -U cokb-2.0.0-1-any.pkg.tar.zst
cokb --daemon &        # or log out and in: it autostarts from /etc/xdg/autostart
```
Then press **Meta+K**. Rebind it under *System Settings › Shortcuts › KWin › "CoKB:
toggle keyboard"*. To use a mouse or trackball button, map the button to a spare key
(F13–F24) and bind that key here.

```fish
cokb                   # toggle at the pointer (starts the daemon first if needed)
cokb --toggle          # same; what a script or launcher should call
cokb --hide | --quit
journalctl --user -b --grep cokb   # an autostarted daemon logs to the journal
```

From the repo, without installing:
```fish
uv venv --python /usr/bin/python3 --system-site-packages   # once; see "Dev venv" below
uv run main.py --daemon
```

### On another machine: install and update through paru
This repo doubles as a paru **PKGBUILD repository**: paru clones it, finds the PKGBUILD at
the root with its sources beside it, and builds it the way it builds AUR packages. Nothing
is published to the AUR. Add this to `~/.config/paru/paru.conf` (or `/etc/paru.conf`):
```ini
[cokb]
Url = https://github.com/will-davis/cokb
GenerateSrcinfo
```
`GenerateSrcinfo` is required. paru reads versions from `.SRCINFO`, not the PKGBUILD, and
this repo doesn't commit one. paru writes its own on the first sync, and without the flag
it keeps that file forever: it pulls later commits but never sees a version bump (tested).

Then, once:
```fish
paru -Sy --pkgbuilds   # first download of the repo (a plain `paru` run also does this)
paru -S cokb           # review the PKGBUILD, build, install
```
After that, every normal `paru` run pulls the repo and upgrades cokb when its version is
newer (`paru -Qu` lists it). Plain `pacman -Syu` never sees it: pacman knows only binary
repos, and paru is what reads PKGBUILD repos. See `man paru.conf`, *PKGBUILD REPOSITORY SECTION*.

**Shipping an update:** bump `pkgver` (new release) or `pkgrel` (packaging-only change)
in `PKGBUILD`, commit, push. paru compares versions, not commits, so pushes without a
bump don't reach anyone.

**Requirements:** KDE Plasma 6 on Wayland; `python-gobject`, `python-cairo`, `gtk4`,
`gtk4-layer-shell`, `linux-api-headers`. The package ships the udev rule and
`modules-load.d` entry that give your seat `/dev/uinput`. If cokb 1.x was already
installed, that access is already in place.

## Using it
| | |
|---|---|
| **Summon / dismiss** | Meta+K toggles. ✕ (top left, where 1.x had EXIT) hides it. |
| **Auto-hide** | Hides when the active window changes, as when you click another app or the desktop. Clicking inside the app you're typing in (to move the caret) never hides it. Focus changes within 1 s of a key cokb sent are ignored, so Alt+Tab, Super or KRunner don't dismiss it. |
| **Pin** | Replaces Scroll Lock. While lit, auto-hide is off and the keyboard stays up across windows until you dismiss it. Persisted. |
| **Modifiers** | Tap once to latch (blue): it applies to the next key, then clears. Tap again to lock (orange with a bar): held until you tap a third time. A lock is really held on the virtual device, so it also modifies real mouse clicks (Ctrl+click, Shift+click, Alt+drag). |
| **Bare modifier** | Lock and then release with nothing in between, and it acts like tapping the physical key: Super ×3 opens the launcher. |
| **Hold to repeat** | Keys go down on press and up on release, so holding Backspace or an arrow uses Plasma's own key repeat. |
| **Caps Lock** | Shows the real lock state, even when a physical keyboard toggled it (see LED echo below). |
| **Move / zoom** | Drag the bar along the top. Z− / Z+ beside ↑ step through 24–64 px keys, and the size is saved. |

The physical Esc key can't dismiss it. A surface that never takes keyboard focus never
receives keyboard events, so Esc goes to your app. The OSK's own Esc key has to type Esc
for the same reason (vim).

Config lives in `~/.config/cokb/config.json` (written on first run):
`{"shortcut": "Meta+K", "placement": "pointer" | "bottom", "unit": 32, "pinned": false}`.

## The original hurdle, and whether it still applies
cokb exists because Wayland deliberately isolates clients. Building it hit three walls.
All three are still there on Plasma 6.8, and 1.x's fixes for them still hold:

1. **Focus.** An ordinary window (an `xdg-shell` toplevel) gets keyboard focus when you
   click it, so every key the OSK injects types into the OSK. *Fix:* a `wlr-layer-shell`
   surface with keyboard interactivity **NONE**. KWin never gives it keyboard focus, and
   clicking it leaves the app you were typing in active. Verified in the end-to-end test:
   the target window stayed active through the summon and 16 injected keys.
2. **Injection.** One client can't type into another. *Fix:* `/dev/uinput`. The kernel
   presents a new keyboard, libinput and KWin treat it like any other, and its keycodes go
   through your xkb layout, global shortcuts and focus routing, XWayland apps and games
   included.
3. **Linker order.** gtk4-layer-shell has to be loaded before GTK opens its Wayland
   connection, or the window silently falls back to `xdg-shell`. *Fix:* the `ctypes`
   preload, which is still the first thing the daemon does (`main.py`, `daemon()`).

What made 1.x feel clunky was its **lifecycle**, not GTK. You launched it, it sat on screen,
and it had no hotkey or position memory. limbal feels ephemeral, but it isn't cold-started
on every keypress. It's a resident daemon whose surface is mapped and unmapped, summoned
by a KWin-script hotkey. 2.0 copies that lifecycle and keeps the mechanics above:

| Need | Wayland says | cokb uses |
|---|---|---|
| Global hotkey | clients can't grab keys | a **KWin script** (`kwin-trigger.js`), loaded over D-Bus at start-up, calls `registerShortcut()` inside the compositor |
| Pointer position | clients only see the pointer over their own surfaces | the same callback reads `workspace.cursorPos` and sends it to cokb over D-Bus in the instant of the keypress |
| Draw above everything without taking focus | a toplevel gets stacked and focused like any window | `wlr-layer-shell` on the OVERLAY layer (above fullscreen), keyboard NONE, exclusive zone −1, sized to the keyboard so clicks around it still reach apps |
| Type into the focused app | clients can't inject | a raw `/dev/uinput` keyboard (`injector.py`) |
| Know about window switches (auto-hide) | clients can't see other windows | the KWin script forwards `workspace.windowActivated` |
| Caps Lock state | clients can't query lock state | the uinput device declares LEDs, and KWin writes the real lock state back into it, which cokb reads from the same fd |

### Why not the other injection routes
- **`zwp_virtual_keyboard_v1` (wtype):** KWin doesn't offer it to ordinary clients.
  `wayland-info` here doesn't list it.
- **`zwp_input_method_v1` (what Plasma Keyboard/maliit use):** KWin hands it only to the
  one input method it launches itself. Text arrives as committed strings through
  text-input, which suits phone-style typing but not Ctrl/Alt/Super chords, F-keys or games,
  and KWin, not you, decides when it appears.
- **`org_kde_kwin_fake_input`:** KWin-specific. On this KWin 6.8, `wayland-info`, which has
  no `.desktop` grant, is offered it. It would need a Python Wayland client with generated
  protocol bindings, and it would give nothing uinput doesn't already provide.
- **RemoteDesktop portal / libei:** the sanctioned future path, but it means a permission
  dialog and a portal session per start-up for something that's already authorised.
- **ydotool:** uinput again, plus a root daemon.

## Speed (measured on will-desktop: 2× 4K @ 2× scale, 120 Hz)
| | median | p95 |
|---|---|---|
| **Hotkey → keyboard on screen** (warm, the normal case) | **10.3 ms** | 14–18 ms |
|  ↳ KWin script → cokb D-Bus handler | 0.5 ms | 1.0 ms |
|  ↳ handler → frame painted | 1.8 ms | 2–4 ms |
|  ↳ painted → presented (waits for KWin's next composite at 120 Hz) | ~8 ms | |
| First summon after start-up (daemon idle ≥ 1 s) | 7–14 ms | |
| Cold start: exec → first frame on screen | ~190 ms | |
| `cokb --toggle` with no daemon running (exec → start → summon) | ~275 ms | |
| `cokb --toggle` CLI round-trip (Python + Gio import) | 66 ms | |
| Resident memory | 68 MB RSS | |

"Presented" is the actual scanout time from `wp_presentation` feedback (GDK frame timings),
not just "we drew it". Reproduce with:
```fish
cokb --bench-cold           # exec → first presented frame, phase by phase (no daemon may be running)
cokb --bench-warm 20        # daemon running: 20 summons through the real KWin shortcut
COKB_TRACE=1 cokb --daemon  # per-summon timings on stderr
```

What it took to get there:
- **2.4 s → 0.33 s cold start:** python-evdev's `UInput` waits up to 2 s for
  `/dev/input/eventN` to become readable after creating the device. It never becomes
  readable for a user outside `input`, and it shouldn't, because that group can read
  every keyboard. `injector.py` now drives uinput with raw ioctls.
- **0.33 s → 0.19 s, 178 MB → 68 MB, 15.5 ms → 10.3 ms:** GTK 4.24 defaults to its Vulkan
  renderer, and bringing up the GPU device costs ~120 ms and ~110 MB (the NVIDIA driver).
  Every pixel here is drawn with cairo anyway, so the daemon sets `GSK_RENDERER=cairo` and
  hands KWin a shared-memory buffer. A full redraw (one hover change) is 0.6–1.3 ms.
- **First summon 33 ms → 7–14 ms:** one offscreen draw at start-up warms fontconfig and the
  glyph cache.

## Code map
| File | What |
|---|---|
| `main.py` | entry: client path (D-Bus only, no GTK) vs daemon path (layer-shell preload first); D-Bus `/Cokb`; KWin script load/unload; benches |
| `layout.py` | the TKL as pure data in key units (no GTK/evdev imports); `half()` for split frontends |
| `injector.py` | uinput device via ioctls, latch/lock modifier state machine, LED readback |
| `board.py` | the layer-shell popup: one cairo `DrawingArea`, its own hit-test, placement, zoom, latency instrumentation |
| `config.py` | `~/.config/cokb/config.json` |
| `kwin-trigger.js` | the KWin script: hotkey + pointer position + focus changes |

The keys aren't widgets. One gesture and one motion controller hit-test against rectangles
computed from `layout.py`, which is the same idea as limbal's single polar hit-tester.
Proportions stay exact at every zoom step, and a full redraw costs about a millisecond.

**Dev venv:** `--system-site-packages` inherits from the venv's *base* interpreter. The
venv therefore has to be built on `/usr/bin/python3`, the Python that pacman's
`python-gobject` and `python-cairo` are compiled for. A uv-managed Python sees none of them.

## Steam Controller mode (designed for, not built)
Valve's dual-pad keyboard gives each thumb one half of the keyboard, with a cursor per
pad. The pieces are already split so this can be added as a second frontend next to the
pointer one:
- **Layout:** `layout.half(p)` assigns every key to `L`, `R` or `LR` (split at 7U, so T|Y,
  G|H, B|N; the spacebar is shared). Each pad maps its normalised absolute position onto
  the bounding box of its half.
- **Hit-test and injection:** `Board.key_at()` and `Injector.press()/release()/tap_modifier()`
  don't care where coordinates come from. The one refactor needed is to pull "press key i"
  out of `_on_begin` so a pad click and a mouse click call the same thing, and to let
  `_draw` paint two highlight cursors (one per pad) instead of one hover.
- **Reading the pads:** with Steam closed, read the controller directly. Steam's
  `steam-devices` udev rules already give your seat its `hidraw` node, so no root is
  needed. Alternatively use the kernel's `hid-steam` evdev device if it exposes the pads as
  absolute axes for your model. With Steam running, Steam Input owns the device. Then the
  realistic path is a Steam desktop layout that maps a pad to mouse-joystick and leaves the
  rest to this pointer frontend.
- **Feel:** a haptic tick on every key change, pad click or trigger to press, and bumpers as
  Backspace/Shift, as Steam's keyboard does.

## Status
- 2026-10-17: v2.0.0 on the `popup` branch. Verified on will-desktop (Plasma 6.8, two 4K
  outputs at 2×): Meta+K summon at the pointer on either output, edge clamping and
  flip-above, auto-hide/pin/✕/hotkey dismissal, clean KWin script unload on quit and on
  SIGTERM, and an end-to-end typing test into a throwaway GTK window. That test drove the
  real hit-test → injector path (`--daemon --debug`, `SimulateTap`), typed `okA!@3`
  through latched Shift, latched Ctrl+A, Caps Lock and locked Shift, and the target kept
  focus. Physical mouse clicks on the popup haven't been exercised by the test harness;
  they go through the same handlers.

[blog post - will-davis.com/blog](https://will-davis.com/blog/) - Yes this was made with the help of AI. I am comfortable with Python. I am not comfortable with the tedium of coding out an entire dictionary of keys and their associated geometries on my day off.
