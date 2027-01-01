# Tracking strategy

The reference implementation is `solar_app/services/tracker.py`. It has no Qt or numpy dependency so it can be
ported to MicroPython for the Pico. The simulator in demo mode runs this same code.

## Problem

Photoresistors alone make a tracker chase every bright patch. Under broken cloud a short gap of sun on one side makes
one sensor read higher. A naive controller turns toward it, then turns back when the cloud returns. Each move costs
servo energy and wears the gears, and the panel ends up pointing away from the real sun.

There are only left and right sensors, so only the **base (pan)** axis can be corrected from sensor data. The top
(tilt) axis always follows the calculated sun path.

## Policy

1. **Sun-path feed-forward.** The target pose comes from the sun position (NOAA algorithm, `solar_position.py`) for
   the panel's latitude, longitude and time. Without a clock fix the Pico can use the last time the app sent it.
2. **Limited sensor correction.** Sensors add a correction to the pan target, limited to +/-10 degrees
   (`max_correction_deg`). A bright patch cannot drag the panel far from the sun.
3. **Filtering and slow evaluation.** Samples are collected for `eval_interval_s` (45 s). The median of each side is
   used, which ignores one-sample spikes.
4. **Persistence and hysteresis.** A correction is applied only if the left/right difference exceeds
   `start_threshold` (8 %) for `persistence_n` (3) evaluations in a row, with the same sign. Once correcting, the
   difference must drop below the lower `stop_threshold` (4 %) to stop.
5. **Diffuse light hold.** If the mean light is below `min_light` (25 %), or the total light varies by more than
   `max_variability` (25 % std/mean) inside the window, the direction signal is unreliable. The tracker skips
   sensor correction, resets its persistence counter, and only follows the calculated sun path.
6. **Rate limits.** At least `min_move_interval_s` (120 s) between moves and at most `max_moves_per_hour` (20).
7. **Cost-benefit.** Moves of less than 6 degrees are made only if the extra energy over `benefit_horizon_s`
   (300 s) exceeds the servo energy for the move (`servo_power_w`, speed, settling time). A 1.5 degree error is
   not worth a move.
8. **Night.** If the sun is below `sun_min_elevation_deg` (3 degrees), the panel parks facing the sunrise direction
   (east, 30 degrees up by default) and nothing is learned.

## Persistent offset (slow-learning bias)

If the sensor correction stays near its limit (80 % or more) in the same direction for `bias_window_s` (20 min) in
bright, stable light, the tracker adds that correction to a **bias** and clears the correction. This absorbs a
mounting error or a calibration error. The bias is capped at +/-20 degrees. It is never learned under cloud. The
Calibration tab has a "Reset learned offset" button.

If clouds sit over the sun for a long time, the panel keeps following the calculated path and does not move toward
dim spots, so there is no reason to remove the +/-10 degree limit.

## State and reason codes

Each evaluation returns a state and a reason code plus the numbers behind it. The Live Status "i" button turns them
into plain language (`explain()` in `tracker.py`).

| State | Reason codes |
|---|---|
| Tracking the sun | `tracking_correction`, `tracking_followpath` |
| Holding (cloudy) | `hold_cloudy_dim`, `hold_cloudy_variable` |
| Holding (well aligned) | `hold_deadband`, `tracking_confirming` |
| Holding (saving energy) | `hold_rate_limit`, `hold_cost` |
| Parked (night) | `parked_night` |
| Stowed (hazard) | `stowed` |
| Manual override | `manual` |

## Tests

`tests/test_tracker.py` replays synthetic days: clear sky, broken cloud with misleading bright patches, overcast,
and a mounting offset. It asserts bounded move counts, no sensor correction under overcast or cloud, and bias learning
only in clear sky.
