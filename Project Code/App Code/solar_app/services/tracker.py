"""Reference tracking policy that avoids chasing short-lived bright spots.

Pure Python (no Qt, no numpy) so it can be ported to MicroPython on the Pico.
See ``docs/tracking-strategy.md`` for the reasoning.

Strategy summary:
* Follow the calculated sun path (feed-forward) as the baseline.
* Use the left/right photoresistors only to fine-tune the PAN axis, within a
  small correction window (default +/-10 degrees). There is no up/down sensor.
* Filter (median over a window), evaluate at a slow interval, and require the
  left/right difference to persist for several evaluations (with hysteresis).
* When light is dim or variable (clouds), the direction information is
  unreliable: hold the correction, follow only the calculated sun path.
* Rate-limit moves and skip moves whose energy cost beats the expected gain.
* A slow-learning bias absorbs a persistent offset (e.g. mounting error), with
  a hard cap. It does not learn under cloud.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from typing import Deque, Optional, Tuple

from ..core.models import Pose, TrackerReason, TrackerState


@dataclass
class TrackerConfig:
    eval_interval_s: float = 45.0        # how often the filtered sensors are evaluated
    start_threshold: float = 0.08        # |(R-L)/(R+L)| needed to start correcting
    stop_threshold: float = 0.04         # hysteresis: keep correcting until below this
    persistence_n: int = 3               # consecutive evaluations that must agree
    correction_step_deg: float = 1.5     # pan nudge per confirmed evaluation
    max_correction_deg: float = 10.0     # sensor fine-tune window around the sun path
    min_light: float = 0.25              # mean normalized light below this = diffuse/dim
    max_variability: float = 0.25        # std/mean of total light above this = unstable
    min_move_interval_s: float = 120.0   # minimum time between moves
    max_moves_per_hour: int = 20
    sun_min_elevation_deg: float = 3.0
    right_is_positive_pan: bool = True   # if True, "right brighter" means increase pan
    # slow-learning bias
    bias_window_s: float = 1200.0        # saturated correction must persist this long
    bias_cap_deg: float = 20.0
    # cost-benefit
    panel_rated_w: float = 3.6
    servo_power_w: float = 1.5
    servo_speed_dps: float = 60.0
    servo_settle_s: float = 0.5
    benefit_horizon_s: float = 300.0


@dataclass
class TrackerDecision:
    pose: Pose
    reason: TrackerReason
    moved: bool


def move_cost_wh(delta_deg: float, cfg: TrackerConfig) -> float:
    return cfg.servo_power_w * (abs(delta_deg) / cfg.servo_speed_dps + cfg.servo_settle_s) / 3600.0


def move_gain_wh(error_deg: float, cfg: TrackerConfig, irradiance_fraction: float = 1.0) -> float:
    loss = 1.0 - math.cos(math.radians(min(abs(error_deg), 89.0)))
    return cfg.panel_rated_w * irradiance_fraction * loss * cfg.benefit_horizon_s / 3600.0


def _median(values) -> float:
    s = sorted(values)
    n = len(s)
    if n == 0:
        return 0.0
    mid = n // 2
    return s[mid] if n % 2 else 0.5 * (s[mid - 1] + s[mid])


class Tracker:
    def __init__(self, cfg: Optional[TrackerConfig] = None):
        self.cfg = cfg or TrackerConfig()
        self.reset()

    # ------------------------------------------------------------------ state
    def reset(self) -> None:
        self.samples: Deque[Tuple[float, float, float]] = deque()
        self.last_eval_t: Optional[float] = None
        self.last_move_t: Optional[float] = None
        self.move_times: Deque[float] = deque()
        self.correction_deg = 0.0
        self.bias_deg = 0.0
        self.persist_count = 0
        self.persist_sign = 0
        self.correcting = False
        self.saturated_since: Optional[float] = None
        self.last_reason = TrackerReason(TrackerState.HOLD_DEADBAND, "starting")

    # ------------------------------------------------------------------- main
    def update(self, t: float, left: float, right: float, current: Pose,
               sun_target: Optional[Pose], park_pose: Pose) -> TrackerDecision:
        """Feed one sensor sample. Returns the pose the servos should hold."""
        cfg = self.cfg
        if self.samples and t < self.samples[-1][0] - 1e-6:
            # time went backwards (clock change or demo time jump): drop timing state
            self.samples.clear()
            self.last_eval_t = None
            self.last_move_t = None
            self.move_times.clear()
            self.persist_count = 0
            self.saturated_since = None
        self.samples.append((t, left, right))
        while self.samples and t - self.samples[0][0] > cfg.eval_interval_s:
            self.samples.popleft()

        if self.last_eval_t is not None and t - self.last_eval_t < cfg.eval_interval_s:
            nxt = cfg.eval_interval_s - (t - self.last_eval_t)
            r = self.last_reason
            self.last_reason = TrackerReason(r.state, r.code, dict(r.values), nxt)
            return TrackerDecision(current, self.last_reason, False)
        self.last_eval_t = t

        # Night or sun too low: park and stop learning.
        if sun_target is None:
            self.persist_count = 0
            self.saturated_since = None
            moved = self._maybe_move(t, current, park_pose, force_small=False)
            pose = park_pose if moved else current
            return self._finish(pose, moved, TrackerState.PARKED_NIGHT, "parked_night", {})

        ls = [s[1] for s in self.samples]
        rs = [s[2] for s in self.samples]
        left_m, right_m = _median(ls), _median(rs)
        total = left_m + right_m
        mean_light = total / 2.0
        totals = [a + b for a, b in zip(ls, rs)]
        mean_t = sum(totals) / len(totals) if totals else 0.0
        var = sum((x - mean_t) ** 2 for x in totals) / len(totals) if totals else 0.0
        variability = (math.sqrt(var) / mean_t) if mean_t > 1e-6 else 1.0
        diff_ratio = (right_m - left_m) / total if total > 1e-6 else 0.0

        values = {
            "left": round(left_m, 3), "right": round(right_m, 3),
            "difference": round(diff_ratio, 3), "mean_light": round(mean_light, 3),
            "variability": round(variability, 3),
            "correction_deg": round(self.correction_deg, 2),
            "bias_deg": round(self.bias_deg, 2),
        }

        diffuse_code = None
        if mean_light < cfg.min_light:
            diffuse_code = "hold_cloudy_dim"
        elif variability > cfg.max_variability:
            diffuse_code = "hold_cloudy_variable"

        if diffuse_code:
            self.persist_count = 0
            self.persist_sign = 0
            self.correcting = False
            self.saturated_since = None
            state = TrackerState.HOLD_CLOUDY
            code = diffuse_code
        else:
            code, state = self._learn_correction(t, diff_ratio)

        desired = Pose(
            pan=sun_target.pan + self.bias_deg + self.correction_deg,
            tilt=sun_target.tilt,
        )
        moved = self._maybe_move(t, current, desired, force_small=False, reason_values=values)
        blocked = values.pop("_blocked", None)
        if moved:
            if state == TrackerState.HOLD_DEADBAND:
                state, code = TrackerState.TRACKING, "tracking_followpath"
            values["moved_to_pan"] = round(desired.pan, 2)
            return self._finish(desired, True, state, code, values)

        if blocked == "rate":
            return self._finish(current, False, TrackerState.HOLD_RATE_LIMIT, "hold_rate_limit", values)
        if blocked == "cost":
            if state == TrackerState.HOLD_CLOUDY:
                return self._finish(current, False, state, code, values)
            return self._finish(current, False, TrackerState.HOLD_RATE_LIMIT, "hold_cost", values)
        return self._finish(current, False, state, code, values)

    # -------------------------------------------------------------- internals
    def _learn_correction(self, t: float, diff_ratio: float):
        cfg = self.cfg
        threshold = cfg.stop_threshold if self.correcting else cfg.start_threshold
        if abs(diff_ratio) <= threshold:
            self.persist_count = 0
            self.persist_sign = 0
            self.correcting = False
            self._track_saturation(t)
            return "hold_deadband", TrackerState.HOLD_DEADBAND

        sign = 1 if diff_ratio > 0 else -1
        if sign != self.persist_sign:
            self.persist_sign = sign
            self.persist_count = 0
        self.persist_count += 1
        if self.persist_count < cfg.persistence_n:
            self._track_saturation(t)
            return "tracking_confirming", TrackerState.HOLD_DEADBAND

        self.correcting = True
        step = cfg.correction_step_deg * (1 if cfg.right_is_positive_pan else -1) * sign
        self.correction_deg = max(-cfg.max_correction_deg,
                                  min(cfg.max_correction_deg, self.correction_deg + step))
        self._track_saturation(t)
        return "tracking_correction", TrackerState.TRACKING

    def _track_saturation(self, t: float) -> None:
        cfg = self.cfg
        saturated = abs(self.correction_deg) >= 0.8 * cfg.max_correction_deg
        if not saturated:
            self.saturated_since = None
            return
        if self.saturated_since is None:
            self.saturated_since = t
        elif t - self.saturated_since >= cfg.bias_window_s:
            new_bias = self.bias_deg + self.correction_deg
            self.bias_deg = max(-cfg.bias_cap_deg, min(cfg.bias_cap_deg, new_bias))
            self.correction_deg = 0.0
            self.saturated_since = None
            self.persist_count = 0

    def _maybe_move(self, t: float, current: Pose, desired: Pose, force_small: bool,
                    reason_values: Optional[dict] = None) -> bool:
        cfg = self.cfg
        d_pan = desired.pan - current.pan
        d_tilt = desired.tilt - current.tilt
        err = max(abs(d_pan), abs(d_tilt))
        if err < 0.5:
            return False

        # rate limits
        while self.move_times and t - self.move_times[0] > 3600.0:
            self.move_times.popleft()
        if self.last_move_t is not None and t - self.last_move_t < cfg.min_move_interval_s:
            if reason_values is not None:
                reason_values["_blocked"] = "rate"
            return False
        if len(self.move_times) >= cfg.max_moves_per_hour:
            if reason_values is not None:
                reason_values["_blocked"] = "rate"
            return False

        # cost-benefit (skipped for large errors so the panel never falls far behind)
        if not force_small and err < 6.0:
            if move_gain_wh(err, cfg) < move_cost_wh(err, cfg):
                if reason_values is not None:
                    reason_values["_blocked"] = "cost"
                return False

        self.last_move_t = t
        self.move_times.append(t)
        return True

    def _finish(self, pose: Pose, moved: bool, state: TrackerState, code: str, values: dict):
        values = {k: v for k, v in values.items() if not k.startswith("_")}
        reason = TrackerReason(state, code, values, self.cfg.eval_interval_s)
        self.last_reason = reason
        return TrackerDecision(pose, reason, moved)


# ------------------------------------------------------------------ explanations

def explain(reason: TrackerReason) -> str:
    """Plain-language explanation of why the tracker is in its current state."""
    v = reason.values
    nxt = ""
    if reason.next_check_s is not None:
        nxt = " Next check in about %d s." % round(reason.next_check_s)
    c = reason.code
    if v.get("no_clock"):
        base = explain(TrackerReason(reason.state, c, {k: x for k, x in v.items() if k != "no_clock"},
                                     reason.next_check_s))
        return base + (" The panel's clock isn't set yet, so it can't calculate the sun's path and is "
                       "steering by the light sensors alone. Connecting the app sets the clock.")
    if c == "tracking_correction":
        return ("The left and right light sensors disagree (difference %+.0f%%) and have for several "
                "checks in a row, so the panel is nudging its pan to even them out. Fine-tuning is "
                "limited to a small window around the calculated sun path.%s" % (v.get("difference", 0) * 100, nxt))
    if c == "tracking_followpath":
        return ("The panel is following the calculated sun path. It only moves when the pointing error "
                "is large enough that the extra power is worth the servo energy.%s" % nxt)
    if c == "tracking_confirming":
        return ("The sensors show a left/right difference, but it has not lasted long enough to trust. "
                "The panel waits so a brief bright patch does not pull it off course.%s" % nxt)
    if c == "hold_cloudy_dim":
        return ("It is dim (average light %.0f%%). In dim light the sensors cannot tell where the sun is, "
                "so the panel ignores them and only follows the calculated sun path.%s" % (v.get("mean_light", 0) * 100, nxt))
    if c == "hold_cloudy_variable":
        return ("The light is changing quickly (variability %.0f%%), as with broken clouds. The panel ignores "
                "short bright gaps so it does not waste energy chasing them.%s" % (v.get("variability", 0) * 100, nxt))
    if c == "hold_deadband":
        return ("The left and right sensors agree (difference %+.0f%%), so the panel is well aligned and "
                "does not need to move.%s" % (v.get("difference", 0) * 100, nxt))
    if c == "hold_rate_limit":
        return ("A move is wanted, but the panel limits how often it moves to save energy and reduce "
                "wear.%s" % nxt)
    if c == "hold_cost":
        return ("The pointing error is so small that moving would cost more servo energy than it would gain "
                "in extra power.%s" % nxt)
    if c == "parked_night":
        return "The sun is below the horizon, so the panel is parked facing the expected sunrise direction."
    if c == "stowed":
        return "The panel is stowed in a safe position because of a weather hazard."
    if c == "manual":
        return "You are controlling the panel manually from the Override tab. Automatic tracking is paused."
    return "Waiting for enough data to decide."
