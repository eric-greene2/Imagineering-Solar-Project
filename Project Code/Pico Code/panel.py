# The panel controller: reads the sensors, runs the tracker, drives the servos, and answers the
# desktop app's HTTP API (App Code/docs/pico-api.md). Hardware is passed in, so this file also runs
# on a PC with fake parts for testing.
import json

import compat
import sunpos
from tracker import (HOLD_DEADBAND, MANUAL, STOWED, Reason, Tracker)

API_VERSION = 1
FIRMWARE = "pico-1.0"
MAX_BODY = 2048
CAL_KEYS = ("base_heading_deg", "base_direction", "tilt_flat_angle", "tilt_sign", "pan_min", "pan_max",
            "tilt_min", "tilt_max", "stow_tilt_offset_deg")


class ApiError(Exception):
    def __init__(self, status, message):
        Exception.__init__(self, message)
        self.status = status
        self.message = message


def _num(data, key, lo=None, hi=None):
    if key not in data:
        raise ApiError(400, "missing '%s'" % key)
    v = data[key]
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ApiError(400, "'%s' must be a number" % key)
    v = float(v)
    if v != v:                                    # NaN
        raise ApiError(400, "'%s' must be a number" % key)
    if (lo is not None and v < lo) or (hi is not None and v > hi):
        raise ApiError(400, "'%s' out of range" % key)
    return v


class Panel:
    def __init__(self, cfg, servo_base, servo_top, sensors, power=None, store=None, clock=None):
        """``cfg`` is the config module (or any object with the same names)."""
        self.cfg = cfg
        self.servo_base = servo_base
        self.servo_top = servo_top
        self.sensors = sensors
        self.power = power                      # INA219 or None
        self.store = store
        self.clock = clock or compat.Monotonic()
        self.network = {"mode": "offline", "ip": None, "ssid": None}
        self.errors = {}

        s = store.data if store is not None else {}
        self.latitude = float(s.get("latitude", cfg.LATITUDE))
        self.longitude = float(s.get("longitude", cfg.LONGITUDE))
        self.cal = dict(cfg.CALIBRATION)
        saved_cal = s.get("calibration")
        if isinstance(saved_cal, dict):
            for k in CAL_KEYS:
                if k in saved_cal:
                    self.cal[k] = saved_cal[k]
        overrides = dict(getattr(cfg, "TRACKER", {}) or {})
        overrides.setdefault("right_is_positive_pan", getattr(cfg, "RIGHT_IS_POSITIVE_PAN", True))
        self.tracker = Tracker(overrides)
        self.tracker.bias_deg = float(s.get("bias_deg", 0.0))

        self.light = (0.0, 0.0)
        self.reading = (0.0, 0.0, 0.0)          # volts, amps, watts
        self._power_retry_at = 0
        self._last_pose_save = 0
        self.reason = Reason(HOLD_DEADBAND, "starting")

        # Restore the last position. A stow survives reboots: the panel stays safe until the app says so.
        pose = s.get("pose")
        start = tuple(pose) if isinstance(pose, list) and len(pose) == 2 else self.park_pose()
        start = sunpos.clamp_pose(start[0], start[1], self.cal)
        self.mode = "auto"
        if s.get("mode") == "stow" and isinstance(s.get("stow_pose"), list):
            self.mode = "stow"
            start = sunpos.clamp_pose(s["stow_pose"][0], s["stow_pose"][1], self.cal)
            self.reason = Reason(STOWED, "stowed")
        # Only one servo moves at a time (smaller current spikes on the servo battery, and the panel
        # lies flat before it turns when going to a stow). The top (tilt) servo goes first, then the base.
        order = getattr(cfg, "SERVO_ORDER", "top_first")
        self._servo_order = ((self.servo_base, self.servo_top) if order == "base_first"
                             else (self.servo_top, self.servo_base))
        self._settle_ms = int(getattr(cfg, "SERVO_SETTLE_S", 0.5) * 1000)
        self._boot_settle_ms = int(getattr(cfg, "SERVO_BOOT_SETTLE_S", 2.0) * 1000)
        self._active_servo = None
        self._servo_wait_until = 0
        # At power-up neither servo gets a pulse yet; drive_servos starts them one after the other.
        self.servo_base.move_to(start[0])
        self.servo_top.move_to(start[1])

    # ------------------------------------------------------------- helpers
    def pose(self):
        """Current servo angles. Before a servo's first pulse this is where it is about to go."""
        b, t = self.servo_base, self.servo_top
        return (b.target if b.angle is None else b.angle, t.target if t.angle is None else t.angle)

    def target(self):
        return (self.servo_base.target, self.servo_top.target)

    def park_pose(self):
        return sunpos.direction_to_pose(self.cfg.PARK_AZIMUTH, self.cfg.PARK_ELEVATION, self.cal)

    def _move(self, pan, tilt):
        pan, tilt = sunpos.clamp_pose(pan, tilt, self.cal)
        self.servo_base.move_to(pan)
        self.servo_top.move_to(tilt)

    def _save(self, **extra):
        if self.store is None:
            return
        p = self.target()
        self.store.update(pose=[round(p[0], 2), round(p[1], 2)], mode="stow" if self.mode == "stow" else "auto",
                          bias_deg=round(self.tracker.bias_deg, 3), **extra)
        self._last_pose_save = self.clock.seconds

    def sun_target(self):
        """Calculated sun pose, None when the sun is too low, or 'no_clock' if the time is unknown."""
        if not compat.clock_is_set():
            return "no_clock"
        az, el = sunpos.sun_position(compat.unix_time(), self.latitude, self.longitude)
        if el < self.tracker.cfg["sun_min_elevation_deg"]:
            return None
        return sunpos.direction_to_pose(az, el, self.cal)

    # ---------------------------------------------------------------- loop
    def drive_servos(self, dt, now_ms):
        """Move the servos toward their targets, ONE AT A TIME.

        The first servo in ``SERVO_ORDER`` that still needs to move gets all the motion; the other one
        holds. When a servo arrives, the next one waits ``SERVO_SETTLE_S`` so the first has physically
        stopped. If a new command makes an earlier servo need to move while a later one is mid-way,
        the later one stops where it is and the earlier one goes first. Call this often (main.py uses
        every 40 ms) so the speed limit gives smooth motion. Returns the servo that moved, or None.
        """
        if now_ms < self._servo_wait_until:
            return None
        for s in self._servo_order:
            if not s.needs_move():
                continue
            if self._active_servo is not None and self._active_servo is not s:
                # switching servos: let the other one stop first
                self._active_servo = None
                self._servo_wait_until = now_ms + self._settle_ms
                return None
            first_pulse = s.angle is None
            self._active_servo = s
            s.step(min(dt, 0.1))             # cap the step so a late call can't make a big jump
            if first_pulse:
                # a servo's first position at power-up: it jumps there at full speed, so allow more time
                self._active_servo = None
                self._servo_wait_until = now_ms + self._boot_settle_ms
            elif not s.needs_move():
                self._active_servo = None
                self._servo_wait_until = now_ms + self._settle_ms
            return s
        self._active_servo = None
        return None

    def servos_moving(self):
        return self.servo_base.needs_move() or self.servo_top.needs_move()

    def step(self, drive=True):
        """Run once per sample interval: read sensors and power, decide, and set servo targets.

        With ``drive=True`` (used by the PC tests) this also moves the servos for the elapsed time.
        On the Pico, main.py passes ``drive=False`` and calls ``drive_servos`` in a faster loop.
        """
        dt = self.clock.update()
        try:
            self.light = self.sensors.read()
            self.errors.pop("light_sensors", None)
        except Exception as exc:                 # keep running on a bad reading
            self.errors["light_sensors"] = str(exc)
        self._read_power()

        if self.mode == "auto":
            target = self.sun_target()
            no_clock = target == "no_clock"
            if no_clock:
                # No clock: steer by the light sensors alone around the middle of the base's range,
                # with the top tilted 45 degrees, and don't learn an offset.
                mid = (self.cal["pan_min"] + self.cal["pan_max"]) / 2.0
                target = (mid, sunpos.direction_to_pose(self.cal["base_heading_deg"], 45.0, self.cal)[1])
            pose, reason, moved = self.tracker.update(
                self.clock.seconds, self.light[0], self.light[1], self.target(), target, self.park_pose(),
                max_correction=90.0 if no_clock else None, learn_bias=not no_clock)
            if no_clock:
                reason.values["no_clock"] = 1
            self.reason = reason
            if moved:
                self._move(pose[0], pose[1])
        elif self.mode == "manual":
            self.reason = Reason(MANUAL, "manual")
        else:
            self.reason = Reason(STOWED, "stowed")

        if drive:
            # simulate the fast servo loop in 50 ms slices (after a long pause, at most 1 s of motion)
            remaining = min(dt, 1.0)
            t = self.clock.ms - int(round(dt * 1000))
            while remaining > 1e-6:
                d = min(0.05, remaining)
                remaining -= d
                t += int(round(d * 1000))
                self.drive_servos(d, t)
        if self.store is not None and self.clock.seconds - self._last_pose_save >= self.cfg.SAVE_POSE_EVERY_S:
            self._save()
        return dt

    def _read_power(self):
        if self.power is None:
            self.errors["power_monitor"] = "INA219 not found"
            return
        if self.clock.seconds < self._power_retry_at:
            return
        try:
            v, i, w, overflow = self.power.read()
            self.reading = (v, i, w)
            if overflow:
                self.errors["power_monitor"] = "INA219 overflow: current above the configured range"
            else:
                self.errors.pop("power_monitor", None)
        except OSError as exc:
            self.reading = (0.0, 0.0, 0.0)
            self.errors["power_monitor"] = "INA219 not responding (%s)" % exc
            self._power_retry_at = self.clock.seconds + 10

    # ------------------------------------------------------------- commands
    def set_position(self, pan, tilt):
        self.mode = "manual"
        self._move(pan, tilt)
        self.reason = Reason(MANUAL, "manual")
        self._save()

    def set_auto(self):
        self.mode = "auto"
        self.tracker.resume()
        self._save()

    def stow(self, pan, tilt):
        self.mode = "stow"
        self._move(pan, tilt)
        self.reason = Reason(STOWED, "stowed")
        t = self.target()
        self._save(stow_pose=[round(t[0], 2), round(t[1], 2)])

    def reset_bias(self):
        self.tracker.bias_deg = 0.0
        self.tracker.correction_deg = 0.0
        self._save()

    def apply_config(self, data):
        changed = {}
        if "latitude" in data or "longitude" in data:
            self.latitude = _num(data, "latitude", -90, 90)
            self.longitude = _num(data, "longitude", -180, 180)
            changed["latitude"] = self.latitude
            changed["longitude"] = self.longitude
        cal = data.get("calibration")
        if isinstance(cal, dict):
            new = dict(self.cal)
            for k in CAL_KEYS:
                if k in cal:
                    new[k] = _num(cal, k)
            if new["pan_min"] >= new["pan_max"] or new["tilt_min"] >= new["tilt_max"]:
                raise ApiError(400, "calibration limits are reversed")
            for k in ("base_direction", "tilt_sign"):
                new[k] = 1 if new[k] >= 0 else -1
            self.cal = new
            changed["calibration"] = new
        if "unix_time" in data:
            compat.set_clock(int(_num(data, "unix_time", 1500000000)), "app")
        if changed and self.store is not None:
            self.store.update(**changed)

    # ------------------------------------------------------------------ API
    def status(self):
        pan, tilt = self.pose()
        v, i, w = self.reading
        r = self.reason
        d = {
            "api_version": API_VERSION,
            "firmware": FIRMWARE,
            "capabilities": ["tracking", "power"],
            "pan": round(pan, 2), "tilt": round(tilt, 2),
            "mode": self.mode,
            "tracker_state": r.state, "tracker_code": r.code, "tracker_values": r.values,
            "next_check_s": None if r.next_check_s is None else round(r.next_check_s, 1),
            "ldr_left": round(self.light[0], 4), "ldr_right": round(self.light[1], 4),
            "voltage_v": round(v, 3), "current_a": round(i, 4), "power_w": round(w, 4),
            "comparison_power_w": None,
            "clock": compat.clock_source(),
            "uptime_s": self.clock.seconds,
            "network": self.network,
            "errors": self.errors,
        }
        if compat.clock_is_set():
            d["timestamp"] = compat.iso_utc(compat.unix_time())
        return d

    def handle(self, method, path, body):
        """Handle one HTTP request. Returns (status_code, dict)."""
        try:
            if method == "GET" and path == "/api/status":
                return 200, self.status()
            if method != "POST":
                raise ApiError(404 if method == "GET" else 405, "not found")
            if len(body) > MAX_BODY:
                raise ApiError(413, "request too large")
            try:
                text = body.decode() if isinstance(body, bytes) else (body or "")
                data = json.loads(text or "{}")
            except (ValueError, UnicodeError):
                raise ApiError(400, "invalid json")
            if not isinstance(data, dict):
                raise ApiError(400, "invalid json")
            if path == "/api/position":
                self.set_position(_num(data, "pan"), _num(data, "tilt"))
            elif path == "/api/stow":
                self.stow(_num(data, "pan"), _num(data, "tilt"))
            elif path == "/api/mode":
                if data.get("mode") != "auto":
                    raise ApiError(400, "use /api/position or /api/stow")
                self.set_auto()
            elif path == "/api/reset_bias":
                self.reset_bias()
            elif path == "/api/config":
                self.apply_config(data)
            else:
                raise ApiError(404, "not found")
            return 200, {"ok": True}
        except ApiError as exc:
            return exc.status, {"error": exc.message}
