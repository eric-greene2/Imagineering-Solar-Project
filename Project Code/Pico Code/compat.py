# Small helpers that behave the same on the Pico (MicroPython) and on a PC (for tests).
#
# Times are kept as whole seconds (Python ints are exact). MicroPython's 32-bit floats can't hold a
# Unix time precisely, so never add a float to one.
import time

try:
    from time import ticks_ms, ticks_diff, sleep_ms
except ImportError:          # desktop Python
    def ticks_ms():
        return int(time.monotonic() * 1000)

    def ticks_diff(a, b):
        return a - b

    def sleep_ms(ms):
        time.sleep(ms / 1000.0)

# MicroPython ports use either 1970 or 2000 as their epoch. Convert everything to Unix time.
EPOCH_OFFSET = 946684800 if time.gmtime(0)[0] == 2000 else 0
_offset = 0                  # whole-second correction applied when the app sends the time
_set_by = None


def unix_time():
    """Current Unix time in whole seconds (int)."""
    return int(time.time()) + EPOCH_OFFSET + _offset


def clock_is_set():
    """True once the clock has been set by NTP or by the app (any date after Nov 2023)."""
    return unix_time() > 1700000000


def set_clock(unix_seconds, source="app"):
    """Adjust the clock to ``unix_seconds``. Differences under 2 s are ignored."""
    global _offset, _set_by
    unix_seconds = int(unix_seconds)
    now = unix_time()
    if abs(unix_seconds - now) >= 2 or not clock_is_set():
        _offset += unix_seconds - now
    _set_by = source


def clock_source():
    if not clock_is_set():
        return None
    return _set_by or "rtc"


def mark_ntp():
    """Call after ntptime.settime() has set the hardware clock."""
    global _offset, _set_by
    _offset = 0
    _set_by = "ntp"


def iso_utc(unix_seconds):
    tm = time.gmtime(int(unix_seconds) - EPOCH_OFFSET)
    return "%04d-%02d-%02dT%02d:%02d:%02d+00:00" % (tm[0], tm[1], tm[2], tm[3], tm[4], tm[5])


class Monotonic:
    """Time since boot. ticks_ms() wraps after about 12 days on MicroPython; this keeps counting.

    ``ms`` is an exact integer. ``seconds`` is whole seconds (int), safe for 32-bit float maths
    because the tracker only ever subtracts two of them.
    """

    def __init__(self):
        self._last = ticks_ms()
        self.ms = 0

    def update(self):
        """Advance the counter. Returns the elapsed time in seconds (float)."""
        now = ticks_ms()
        d = ticks_diff(now, self._last)
        self._last = now
        if d < 0:
            d = 0
        self.ms += d
        return d / 1000.0

    @property
    def seconds(self):
        return self.ms // 1000
