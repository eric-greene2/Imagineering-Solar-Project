# Tracking policy that avoids chasing short bright gaps in the clouds.
# A MicroPython port of the desktop app's reference policy (solar_app/services/tracker.py). The
# state names and reason codes match, so the app's (i) button can explain what the Pico is doing.
# See App Code/docs/tracking-strategy.md for the reasoning.
#
# Poses are (pan, tilt) tuples in servo degrees. Times are seconds (ints on the Pico).
import math

TRACKING = "tracking"
HOLD_CLOUDY = "hold_cloudy"
HOLD_DEADBAND = "hold_deadband"
HOLD_RATE_LIMIT = "hold_rate_limit"
PARKED_NIGHT = "parked_night"
STOWED = "stowed"
MANUAL = "manual"

DEFAULTS = {
    "eval_interval_s": 45.0,       # how often the filtered sensors are evaluated
    "start_threshold": 0.08,       # |(R-L)/(R+L)| needed to start correcting
    "stop_threshold": 0.04,        # keep correcting until below this (hysteresis)
    "persistence_n": 3,            # evaluations in a row that must agree
    "correction_step_deg": 1.5,
    "max_correction_deg": 10.0,    # sensor fine-tune window around the calculated sun path
    "min_light": 0.25,             # average light below this = too dim to tell direction
    "max_variability": 0.25,       # std/mean of total light above this = broken clouds
    "min_move_interval_s": 120.0,
    "max_moves_per_hour": 20,
    "sun_min_elevation_deg": 3.0,
    "right_is_positive_pan": True,
    "bias_window_s": 1200.0,       # saturated correction must last this long to be learned
    "bias_cap_deg": 20.0,
    "panel_rated_w": 3.6,
    "servo_power_w": 1.5,
    "servo_speed_dps": 60.0,
    "servo_settle_s": 0.5,
    "benefit_horizon_s": 300.0,
}


class Reason:
    def __init__(self, state, code, values=None, next_check_s=None):
        self.state = state
        self.code = code
        self.values = values or {}
        self.next_check_s = next_check_s


def move_cost_wh(delta_deg, c):
    return c["servo_power_w"] * (abs(delta_deg) / c["servo_speed_dps"] + c["servo_settle_s"]) / 3600.0


def move_gain_wh(error_deg, c):
    loss = 1.0 - math.cos(math.radians(min(abs(error_deg), 89.0)))
    return c["panel_rated_w"] * loss * c["benefit_horizon_s"] / 3600.0


def _median(values):
    s = sorted(values)
    n = len(s)
    if n == 0:
        return 0.0
    mid = n // 2
    return s[mid] if n % 2 else 0.5 * (s[mid - 1] + s[mid])


class Tracker:
    def __init__(self, overrides=None):
        self.cfg = dict(DEFAULTS)
        if overrides:
            for k in overrides:
                if k in self.cfg:
                    self.cfg[k] = overrides[k]
        self.bias_deg = 0.0
        self.reset()

    def reset(self, keep_bias=True):
        self.samples = []              # (t, left, right)
        self.last_eval_t = None
        self.last_move_t = None
        self.move_times = []
        self.correction_deg = 0.0
        if not keep_bias:
            self.bias_deg = 0.0
        self.persist_count = 0
        self.persist_sign = 0
        self.correcting = False
        self.saturated_since = None
        self.last_reason = Reason(HOLD_DEADBAND, "starting")

    def resume(self):
        """Call when automatic mode restarts: evaluate right away, keep the learned offset."""
        self.persist_count = 0
        self.last_eval_t = None
        self.last_move_t = None

    # ------------------------------------------------------------------ main
    def update(self, t, left, right, current, sun_target, park_pose,
               max_correction=None, learn_bias=True):
        """Feed one sample. Returns (pose, reason, moved).

        ``sun_target`` is the calculated sun pose, or None when the sun is too low (park).
        ``max_correction`` widens the sensor window (used when the clock isn't set).
        """
        c = self.cfg
        if self.samples and t < self.samples[-1][0]:
            self.samples = []
            self.last_eval_t = None
            self.last_move_t = None
            self.move_times = []
            self.persist_count = 0
            self.saturated_since = None
        self.samples.append((t, left, right))
        while self.samples and t - self.samples[0][0] > c["eval_interval_s"]:
            self.samples.pop(0)

        if self.last_eval_t is not None and t - self.last_eval_t < c["eval_interval_s"]:
            r = self.last_reason
            self.last_reason = Reason(r.state, r.code, r.values, c["eval_interval_s"] - (t - self.last_eval_t))
            return current, self.last_reason, False
        self.last_eval_t = t

        if sun_target is None:
            self.persist_count = 0
            self.saturated_since = None
            moved = self._maybe_move(t, current, park_pose, None)
            return self._finish(park_pose if moved else current, moved, PARKED_NIGHT, "parked_night", {})

        ls = [s[1] for s in self.samples]
        rs = [s[2] for s in self.samples]
        left_m, right_m = _median(ls), _median(rs)
        total = left_m + right_m
        mean_light = total / 2.0
        totals = [ls[i] + rs[i] for i in range(len(ls))]
        n = len(totals)
        mean_t = sum(totals) / n if n else 0.0
        var = sum((x - mean_t) ** 2 for x in totals) / n if n else 0.0
        variability = (math.sqrt(var) / mean_t) if mean_t > 1e-6 else 1.0
        diff_ratio = (right_m - left_m) / total if total > 1e-6 else 0.0

        values = {
            "left": round(left_m, 3), "right": round(right_m, 3),
            "difference": round(diff_ratio, 3), "mean_light": round(mean_light, 3),
            "variability": round(variability, 3),
            "correction_deg": round(self.correction_deg, 2),
            "bias_deg": round(self.bias_deg, 2),
        }

        limit = c["max_correction_deg"] if max_correction is None else max_correction
        if mean_light < c["min_light"]:
            diffuse = "hold_cloudy_dim"
        elif variability > c["max_variability"]:
            diffuse = "hold_cloudy_variable"
        else:
            diffuse = None

        if diffuse:
            self.persist_count = 0
            self.persist_sign = 0
            self.correcting = False
            self.saturated_since = None
            state, code = HOLD_CLOUDY, diffuse
        else:
            code, state = self._learn_correction(t, diff_ratio, limit, learn_bias)

        desired = (sun_target[0] + self.bias_deg + self.correction_deg, sun_target[1])
        flags = {}
        moved = self._maybe_move(t, current, desired, flags)
        blocked = flags.get("blocked")
        if moved:
            if state == HOLD_DEADBAND:
                state, code = TRACKING, "tracking_followpath"
            values["moved_to_pan"] = round(desired[0], 2)
            return self._finish(desired, True, state, code, values)
        if blocked == "rate":
            return self._finish(current, False, HOLD_RATE_LIMIT, "hold_rate_limit", values)
        if blocked == "cost":
            if state == HOLD_CLOUDY:
                return self._finish(current, False, state, code, values)
            return self._finish(current, False, HOLD_RATE_LIMIT, "hold_cost", values)
        return self._finish(current, False, state, code, values)

    # ------------------------------------------------------------- internals
    def _learn_correction(self, t, diff_ratio, limit, learn_bias):
        c = self.cfg
        threshold = c["stop_threshold"] if self.correcting else c["start_threshold"]
        if abs(diff_ratio) <= threshold:
            self.persist_count = 0
            self.persist_sign = 0
            self.correcting = False
            self._track_saturation(t, limit, learn_bias)
            return "hold_deadband", HOLD_DEADBAND

        sign = 1 if diff_ratio > 0 else -1
        if sign != self.persist_sign:
            self.persist_sign = sign
            self.persist_count = 0
        self.persist_count += 1
        if self.persist_count < c["persistence_n"]:
            self._track_saturation(t, limit, learn_bias)
            return "tracking_confirming", HOLD_DEADBAND

        self.correcting = True
        step = c["correction_step_deg"] * (1 if c["right_is_positive_pan"] else -1) * sign
        self.correction_deg = max(-limit, min(limit, self.correction_deg + step))
        self._track_saturation(t, limit, learn_bias)
        return "tracking_correction", TRACKING

    def _track_saturation(self, t, limit, learn_bias):
        c = self.cfg
        if not learn_bias or abs(self.correction_deg) < 0.8 * limit:
            self.saturated_since = None
            return
        if self.saturated_since is None:
            self.saturated_since = t
        elif t - self.saturated_since >= c["bias_window_s"]:
            cap = c["bias_cap_deg"]
            self.bias_deg = max(-cap, min(cap, self.bias_deg + self.correction_deg))
            self.correction_deg = 0.0
            self.saturated_since = None
            self.persist_count = 0

    def _maybe_move(self, t, current, desired, flags):
        c = self.cfg
        err = max(abs(desired[0] - current[0]), abs(desired[1] - current[1]))
        if err < 0.5:
            return False
        while self.move_times and t - self.move_times[0] > 3600.0:
            self.move_times.pop(0)
        if ((self.last_move_t is not None and t - self.last_move_t < c["min_move_interval_s"])
                or len(self.move_times) >= c["max_moves_per_hour"]):
            if flags is not None:
                flags["blocked"] = "rate"
            return False
        if err < 6.0 and move_gain_wh(err, c) < move_cost_wh(err, c):
            if flags is not None:
                flags["blocked"] = "cost"
            return False
        self.last_move_t = t
        self.move_times.append(t)
        return True

    def _finish(self, pose, moved, state, code, values):
        r = Reason(state, code, values, self.cfg["eval_interval_s"])
        self.last_reason = r
        return pose, r, moved
