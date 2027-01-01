# Saves settings and state in a small JSON file on the Pico's flash, so they survive a reboot.
import json

try:
    import os
except ImportError:
    os = None


class Store:
    def __init__(self, path="state.json"):
        self.path = path
        self.data = {}
        self.load()

    def load(self):
        try:
            with open(self.path) as f:
                d = json.load(f)
            self.data = d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            self.data = {}
        return self.data

    def get(self, key, default=None):
        return self.data.get(key, default)

    def update(self, **values):
        changed = False
        for k in values:
            if self.data.get(k) != values[k]:
                self.data[k] = values[k]
                changed = True
        if changed:
            self.save()
        return changed

    def save(self):
        # Write a temporary file first so a power cut can't leave a half-written settings file.
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w") as f:
                json.dump(self.data, f)
            try:
                os.remove(self.path)
            except OSError:
                pass
            os.rename(tmp, self.path)
        except OSError as exc:
            print("store: could not save", exc)
