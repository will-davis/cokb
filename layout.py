"""ANSI 87-key (TKL) layout as pure data.

Nothing here imports GTK or evdev, so any frontend can place, hit-test and label keys from
the same table: the pointer frontend in board.py today, a dual-touchpad (Steam Controller)
frontend later (see `half()` and the README).

Geometry is in keycap units: 1U = one standard key pitch, so the main cluster is 15U wide,
Tab is 1.5U, the spacebar 6.25U. Each row lists its keys left to right from a starting x;
`gap(w)` reserves space without a key. To change the layout, edit ROWS. The renderer and
the hit-tester both derive everything from it, and there are no pixel coordinates anywhere.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Key:
    label: str | None           # None marks a gap
    code: str | None = None     # evdev key name, e.g. "KEY_A"
    w: float = 1.0              # width in U
    kind: str = ""              # colour class: "" | "mod" | "ctrl" | "hide"
    shift: str | None = None    # label while Shift is active (letters: uppercase)
    action: str | None = None   # non-key buttons: "hide" | "pin" | "zoom-" | "zoom+"


@dataclass(frozen=True)
class Placed:
    key: Key
    x: float
    y: float
    w: float
    h: float = 1.0


def gap(w):
    return Key(None, w=w)


def mod(label, code, w=1.0):
    return Key(label, code, w, "mod")


def ctrl(label, code, w=1.0):
    return Key(label, code, w, "ctrl")


def sym(label, code, shifted):
    return Key(label, code, shift=shifted)


def letters(chars):
    return [Key(c, f"KEY_{c.upper()}", shift=c.upper()) for c in chars]


def fkeys(a, b):
    return [Key(f"F{n}", f"KEY_F{n}") for n in range(a, b + 1)]


# Main cluster at x = 0..15; the nav cluster starts a quarter unit to its right, as on a
# real TKL. The F-row sits a quarter unit above the number row for the same reason.
EDIT_X = 15.25
ROW_Y = (0.0, 1.25, 2.25, 3.25, 4.25, 5.25)

ROWS = [
    # Function row. ✕ hides the keyboard, in the 1U gap where cokb 1.x had EXIT.
    (0.0, ROW_Y[0], [
        mod("Esc", "KEY_ESC"), Key("✕", w=1.0, kind="hide", action="hide"),
        *fkeys(1, 4), gap(0.5), *fkeys(5, 8), gap(0.5), *fkeys(9, 12),
    ]),
    (0.0, ROW_Y[1], [
        sym("`", "KEY_GRAVE", "~"), sym("1", "KEY_1", "!"), sym("2", "KEY_2", "@"),
        sym("3", "KEY_3", "#"), sym("4", "KEY_4", "$"), sym("5", "KEY_5", "%"),
        sym("6", "KEY_6", "^"), sym("7", "KEY_7", "&"), sym("8", "KEY_8", "*"),
        sym("9", "KEY_9", "("), sym("0", "KEY_0", ")"), sym("-", "KEY_MINUS", "_"),
        sym("=", "KEY_EQUAL", "+"), mod("Backspace", "KEY_BACKSPACE", 2.0),
    ]),
    (0.0, ROW_Y[2], [
        mod("Tab", "KEY_TAB", 1.5), *letters("qwertyuiop"),
        sym("[", "KEY_LEFTBRACE", "{"), sym("]", "KEY_RIGHTBRACE", "}"),
        Key("\\", "KEY_BACKSLASH", 1.5, shift="|"),
    ]),
    (0.0, ROW_Y[3], [
        mod("Caps", "KEY_CAPSLOCK", 1.75), *letters("asdfghjkl"),
        sym(";", "KEY_SEMICOLON", ":"), sym("'", "KEY_APOSTROPHE", '"'),
        mod("Enter", "KEY_ENTER", 2.25),
    ]),
    (0.0, ROW_Y[4], [
        mod("Shift", "KEY_LEFTSHIFT", 2.25), *letters("zxcvbnm"),
        sym(",", "KEY_COMMA", "<"), sym(".", "KEY_DOT", ">"), sym("/", "KEY_SLASH", "?"),
        mod("Shift", "KEY_RIGHTSHIFT", 2.75),
    ]),
    (0.0, ROW_Y[5], [
        mod("Ctrl", "KEY_LEFTCTRL", 1.25), mod("Super", "KEY_LEFTMETA", 1.25),
        mod("Alt", "KEY_LEFTALT", 1.25), Key("Space", "KEY_SPACE", 6.25),
        mod("Alt", "KEY_RIGHTALT", 1.25), mod("Super", "KEY_RIGHTMETA", 1.25),
        ctrl("⏯", "KEY_PLAYPAUSE", 1.25), mod("Ctrl", "KEY_RIGHTCTRL", 1.25),
    ]),
    # Nav cluster. Pin replaces Scroll Lock, which does nothing on Plasma. Volume fills the
    # usually empty row, and zoom flanks the up arrow, both as in cokb 1.x.
    (EDIT_X, ROW_Y[0], [
        mod("PrtSc", "KEY_SYSRQ"), Key("Pin", w=1.0, kind="ctrl", action="pin"),
        mod("Pause", "KEY_PAUSE"),
    ]),
    (EDIT_X, ROW_Y[1], [mod("Ins", "KEY_INSERT"), mod("Home", "KEY_HOME"), mod("PgUp", "KEY_PAGEUP")]),
    (EDIT_X, ROW_Y[2], [mod("Del", "KEY_DELETE"), mod("End", "KEY_END"), mod("PgDn", "KEY_PAGEDOWN")]),
    (EDIT_X, ROW_Y[3], [
        ctrl("VOL-", "KEY_VOLUMEDOWN"), ctrl("MUTE", "KEY_MUTE"), ctrl("VOL+", "KEY_VOLUMEUP"),
    ]),
    (EDIT_X, ROW_Y[4], [
        Key("Z-", kind="ctrl", action="zoom-"), mod("↑", "KEY_UP"),
        Key("Z+", kind="ctrl", action="zoom+"),
    ]),
    (EDIT_X, ROW_Y[5], [mod("←", "KEY_LEFT"), mod("↓", "KEY_DOWN"), mod("→", "KEY_RIGHT")]),
]


def place(rows=ROWS):
    """Flatten ROWS into absolutely positioned keys (in U)."""
    out = []
    for x, y, keys in rows:
        for k in keys:
            if k.label is not None:
                out.append(Placed(k, x, y, k.w))
            x += k.w
    return out


PLACED = place()
WIDTH = max(p.x + p.w for p in PLACED)
HEIGHT = max(p.y + p.h for p in PLACED)
CODES = sorted({p.key.code for p in PLACED if p.key.code})


def half(p, split=7.0):
    """Which hand / touchpad a key belongs to in a split frontend: "L", "R", or "LR".

    Splitting at x = 7U puts T|Y, G|H and B|N on either side of the line, the usual split
    keyboard boundary. Wide keys that straddle it (the spacebar) belong to both halves.
    """
    if p.x < split < p.x + p.w and p.w >= 4:
        return "LR"
    return "L" if p.x + p.w / 2 < split else "R"
