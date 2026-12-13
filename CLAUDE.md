# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Is

CoKB (CachyOS On-Screen Keyboard), 2.x: a **pop-up** on-screen keyboard for KDE Plasma 6 on
Wayland. A resident daemon keeps a hidden `wlr-layer-shell` surface ready. A KWin script
owns the global shortcut (default Meta+K) and sends the pointer position over D-Bus, and
the keyboard maps under the pointer. Keys are injected through `/dev/uinput`, below the
display server. The surface never takes keyboard focus, so the target app keeps it. The
README carries the full rationale, the rejected alternatives and the latency measurements.

## Running

```fish
uv run main.py --daemon          # dev daemon; Meta+K toggles
uv run main.py --quit
COKB_TRACE=1 uv run main.py --daemon   # per-summon latency + focus events on stderr
uv run main.py --bench-cold      # no daemon may be running
uv run main.py --bench-warm 20   # daemon must be running
```

The venv **must** be built on the system interpreter so `--system-site-packages` sees
pacman's `python-gobject`/`python-cairo`: `uv venv --python /usr/bin/python3 --system-site-packages`.
No PyPI dependencies.

Packaging: `makepkg -f` → `cokb-<ver>-1-any.pkg.tar.zst`. Local sources must sit next to
the PKGBUILD (makepkg can't take `dir/file`), which is why the repo is flat.

## Critical Constraints

- **Layer-shell preload order.** `ctypes.CDLL("libgtk4-layer-shell.so", RTLD_GLOBAL)` must
  run before GTK is imported (it wraps libwayland-client). It lives at the top of
  `daemon()` in `main.py`; `board.py` imports GTK, so it is imported only after the preload.
  The client path (`--toggle/--hide/--quit`) imports only Gio and must never load GTK. When
  it has to start the daemon, it `exec`s a fresh process so the preload still comes first.
- **Keyboard mode NONE + OVERLAY layer + exclusive zone −1** (`board.py`). Changing the
  keyboard mode brings back the focus-stealing loop 1.x was built to avoid.
- **Never leave a key held.** `Injector.reset()` runs on hide and in `do_shutdown`. Locked
  modifiers are physically down on the device.
- **Clean-up belongs in `do_shutdown`**, not after `app.run()`: by then GApplication has
  dropped its bus connection and the KWin script can't be unloaded.
- `GSK_RENDERER=cairo` is set by default (cuts ~120 ms start-up and ~110 MB RSS versus
  Vulkan). Everything is drawn with cairo anyway.

## Architecture

| File | Role |
|---|---|
| `main.py` | argv dispatch; client calls over D-Bus; `App(Gtk.Application)` daemon; D-Bus object `/Cokb` (Trigger, FocusChanged, Hide, Quit, Stats, State, SimulateTap with `--debug`); KWin script load/unload; benches |
| `layout.py` | `ROWS`: the ANSI TKL as pure data in U (1U = key pitch). `PLACED`, `WIDTH`, `HEIGHT`, `CODES`, `half()`. No GTK/evdev imports, so other frontends can reuse it |
| `injector.py` | uinput device via raw ioctls (key codes parsed from `/usr/include/linux/input-event-codes.h`); modifier state machine off → LATCHED (deferred) → LOCKED (held) → off; `read_leds()` for the Caps Lock state KWin writes back |
| `board.py` | `Board`: layer-shell window + one `Gtk.DrawingArea`; `key_at()` hit-test over rects derived from layout; `GestureDrag` for keys and the grip; placement under the pointer; zoom steps `UNITS`; frame-timing instrumentation |
| `config.py` | `~/.config/cokb/config.json` (shortcut, placement, unit, pinned) |
| `kwin-trigger.js` | KWin script template: `registerShortcut` → `Trigger` JSON with cursor pos; `windowActivated` → `FocusChanged` |

**Changing the layout:** edit `ROWS` in `layout.py`. Rows must sum to 15U in the main
cluster. Action keys use `action=` ("hide", "pin", "zoom-", "zoom+") and no keycode. Any
`KEY_*` name from the kernel header works.

**Testing without touching the user's focus:** run `--daemon --debug` and call
`SimulateTap(<KEY_NAME or action>)` over D-Bus. It goes through the real `key_at` →
`_on_begin/_on_end` → injector path. Point it only at a window you launched and confirmed
active, and restore Caps Lock afterwards (`Injector.read_leds()` shows the true state).

## Project Files

- `PKGBUILD` / `cokb.install`: Arch packaging (modules → `/usr/lib/cokb`, symlink `/usr/bin/cokb`)
- `99-cokb-uinput.rules`: udev `uaccess` for `/dev/uinput`; `uinput-cokb.conf`: modules-load.d
- `cokb.desktop` (menu, toggles); `cokb-autostart.desktop` (→ `/etc/xdg/autostart`, runs `--daemon`)
- `docs/design-history/`: superseded docs: 1.x README, the 1.x agent briefs (`2026-03-instructions/`)
  and the unused 1.x SVG assets (`2026-03-old-assets/`); `docs/board.png` is rendered by `board.py`
- `releases/`: archived release snapshots (gitignored)
