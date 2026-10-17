"""~/.config/cokb/config.json: written with defaults on first run.

shortcut   default hotkey for the KWin script. Once you rebind it in System Settings ›
           Shortcuts › KWin › "CoKB: toggle keyboard", kglobalaccel's binding wins.
placement  "pointer": centred under the pointer, flipped above if there is no room.
           "bottom":  bottom centre of the pointer's screen.
unit       keycap pitch in logical px (Z-/Z+ change it and save it here).
pinned     false: hide when the active window changes. true: stay until dismissed.
"""

import json
import os

DEFAULTS = {"shortcut": "Meta+K", "placement": "pointer", "unit": 32, "pinned": False}


def _path():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "cokb", "config.json")


class Config(dict):
    def __init__(self, persist=True):
        super().__init__(DEFAULTS)
        self.persist = persist
        self.path = _path()
        try:
            with open(self.path) as f:
                self.update(json.load(f))
        except FileNotFoundError:
            self.save()
        except (OSError, ValueError) as ex:
            print(f"cokb: ignoring unreadable {self.path}: {ex}")

    def set(self, key, value):
        if self.get(key) != value:
            self[key] = value
            self.save()

    def save(self):
        if not self.persist:
            return
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self, f, indent=2)
            f.write("\n")
        os.replace(tmp, self.path)  # atomic: a crash mid-write never leaves half a file
