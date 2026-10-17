"""Keystroke injection through /dev/uinput, plus OSK modifier semantics.

Why uinput: Wayland gives a client no way to type into another client. The protocols that
do exist are either not offered by KWin to ordinary clients (zwp_virtual_keyboard_v1,
which wtype needs) or reserved for the one input method KWin itself launches
(zwp_input_method_v1). A uinput device sits below all of that. To the kernel, libinput
and KWin it is simply another keyboard, so its keys go through the same xkb keymap,
shortcuts and focus routing as the physical one, and that includes XWayland apps and
games. Access comes from the udev rule (99-cokb-uinput.rules), which tags /dev/uinput
`uaccess` so the logged-in seat user can open it.

The device is driven with raw ioctls rather than a library. uinput is a small interface
(declare event types and codes, describe the device, create it, then write input_event
structs), and python-evdev's UInput adds a 2 s stall on creation: it waits for
/dev/input/eventN to become readable, which for a user outside the `input` group
(correctly) never happens.

Modifier model (one tap at a time, because you have only one pointer):

    off --tap--> LATCHED --tap--> LOCKED --tap--> off

LATCHED is deferred: nothing is sent until the next ordinary key, which goes out as
"mods down / key down ... key up / mods up", after which the latch clears. LOCKED is
physically held on the virtual device until released, so it also modifies real mouse
clicks (Ctrl+click, Shift+click, Alt+drag). A modifier that is locked and then released
with nothing in between behaves like tapping the physical key, so Super, Super, Super
opens the Application Launcher.
"""

import fcntl
import os
import re
import struct
import time


def _kernel_codes(path="/usr/include/linux/input-event-codes.h"):
    """KEY_*/EV_*/LED_* numbers straight from the kernel UAPI header (linux-api-headers)."""
    raw = {}
    with open(path) as f:
        for m in re.finditer(r"^#define[ \t]+(\w+)[ \t]+(\w+)", f.read(), re.M):
            raw[m[1]] = m[2]

    def resolve(name, depth=0):
        v = raw.get(name)
        if v is None or depth > 8:
            return None
        try:
            return int(v, 0)
        except ValueError:
            return resolve(v, depth + 1)  # aliases like KEY_HANGUEL -> KEY_HANGEUL

    return {n: c for n in raw if (c := resolve(n)) is not None}


CODES = _kernel_codes()


def code(name):
    return CODES[name]


EV_SYN, EV_KEY, EV_LED = code("EV_SYN"), code("EV_KEY"), code("EV_LED")
SYN_REPORT, LED_CAPSL = code("SYN_REPORT"), code("LED_CAPSL")
LEDS = [code("LED_NUML"), LED_CAPSL, code("LED_SCROLLL")]

OFF, LATCHED, LOCKED = 0, 1, 2
MODIFIERS = frozenset(code(n) for n in (
    "KEY_LEFTSHIFT", "KEY_RIGHTSHIFT", "KEY_LEFTCTRL", "KEY_RIGHTCTRL",
    "KEY_LEFTALT", "KEY_RIGHTALT", "KEY_LEFTMETA", "KEY_RIGHTMETA"))
SHIFTS = frozenset((code("KEY_LEFTSHIFT"), code("KEY_RIGHTSHIFT")))

# <linux/uinput.h>: ioctl numbers are _IOC(dir, 'U', nr, size), dir 1 = write.
def _ioc(direction, nr, size):
    return (direction << 30) | (size << 16) | (ord("U") << 8) | nr


SETUP = struct.Struct("HHHH80sI")  # struct uinput_setup: input_id, name[80], ff_effects_max
UI_DEV_CREATE, UI_DEV_DESTROY = _ioc(0, 1, 0), _ioc(0, 2, 0)
UI_DEV_SETUP = _ioc(1, 3, SETUP.size)
UI_SET_EVBIT, UI_SET_KEYBIT, UI_SET_LEDBIT = _ioc(1, 100, 4), _ioc(1, 101, 4), _ioc(1, 105, 4)
BUS_VIRTUAL = 0x06

# struct input_event on 64-bit Linux: struct timeval (2 longs), u16 type, u16 code, s32 value.
# The kernel stamps the time on write, so we send zeros.
EVENT = struct.Struct("llHHi")


class Injector:
    def __init__(self, names):
        self.fd = os.open("/dev/uinput", os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
        fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_KEY)
        for n in names:
            fcntl.ioctl(self.fd, UI_SET_KEYBIT, code(n))
        # EV_LED makes the compositor treat us as a keyboard with lock lights. KWin then
        # writes the real Caps Lock state to us (on creation and on every change, whichever
        # keyboard toggled it), which we read back from this same fd. The OSK's labels then
        # follow the true lock state instead of a local guess.
        fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_LED)
        for led in LEDS:
            fcntl.ioctl(self.fd, UI_SET_LEDBIT, led)
        fcntl.ioctl(self.fd, UI_DEV_SETUP,
                    SETUP.pack(BUS_VIRTUAL, 0, 0, 1, b"cokb virtual keyboard", 0))
        fcntl.ioctl(self.fd, UI_DEV_CREATE)
        self.mods: dict[int, int] = {}   # keycode -> LATCHED | LOCKED, in tap order
        self.held: int | None = None     # the ordinary key currently down
        self.caps = False
        self.last_emit = 0.0             # monotonic seconds; see FocusChanged in main.py

    def shift_active(self):
        return any(m in SHIFTS for m in self.mods)

    # -- low level -------------------------------------------------------------------
    def _frame(self, *keys):
        """Write one hardware "report": key events followed by SYN_REPORT, in one write().

        Modifiers go in their own frame ahead of the key, the way a real keyboard reports a
        chord a few ms apart, so no consumer has to infer ordering within a single frame.
        """
        buf = b"".join(EVENT.pack(0, 0, EV_KEY, c, v) for c, v in keys)
        os.write(self.fd, buf + EVENT.pack(0, 0, EV_SYN, SYN_REPORT, 0))
        self.last_emit = time.monotonic()

    # -- OSK semantics ----------------------------------------------------------------
    def tap_modifier(self, keycode):
        state = self.mods.get(keycode, OFF)
        if state == OFF:
            self.mods[keycode] = LATCHED
        elif state == LATCHED:
            self.mods[keycode] = LOCKED
            self._frame((keycode, 1))
        else:
            del self.mods[keycode]
            self._frame((keycode, 0))

    def press(self, keycode):
        """Key down. Held until release(), so the compositor's own autorepeat applies."""
        if self.held is not None:
            self.release()
        latched = [m for m, s in self.mods.items() if s == LATCHED]
        if latched:
            self._frame(*((m, 1) for m in latched))
        self._frame((keycode, 1))
        self.held = keycode

    def release(self):
        if self.held is None:
            return
        self._frame((self.held, 0))
        self.held = None
        latched = [m for m, s in self.mods.items() if s == LATCHED]
        if latched:
            self._frame(*((m, 0) for m in latched))
            for m in latched:
                del self.mods[m]

    def reset(self):
        """Release everything: on hide and on exit, so nothing is ever left held."""
        self.release()
        locked = [m for m, s in self.mods.items() if s == LOCKED]
        if locked:
            self._frame(*((m, 0) for m in locked))
        self.mods.clear()

    def read_leds(self):
        """Drain LED feedback from the compositor. Returns True if Caps Lock changed."""
        changed = False
        while True:
            try:
                data = os.read(self.fd, EVENT.size * 32)
            except BlockingIOError:
                break
            for off in range(0, len(data) - EVENT.size + 1, EVENT.size):
                _, _, typ, c, value = EVENT.unpack_from(data, off)
                if typ == EV_LED and c == LED_CAPSL and bool(value) != self.caps:
                    self.caps = bool(value)
                    changed = True
            if len(data) < EVENT.size * 32:
                break
        return changed

    def close(self):
        try:
            self.reset()
        finally:
            # Destroying the device makes libinput release any key it still thinks is down.
            fcntl.ioctl(self.fd, UI_DEV_DESTROY)
            os.close(self.fd)
