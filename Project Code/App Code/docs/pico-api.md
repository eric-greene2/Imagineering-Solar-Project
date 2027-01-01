# Pico 2 W HTTP API (version 1)

The desktop app (`solar_app/devices/http_device.py`) calls these endpoints. The firmware in `Project Code/Pico Code`
implements them with its own small HTTP server (`server.py`, `panel.py`). All bodies are JSON. Set the address and
port in the app's Settings tab. To try the app without hardware, run `python -m solar_app.devices.mock_server`
(port 8080) and turn demo mode off.

## `GET /api/status`

```json
{
  "api_version": 1,
  "firmware": "pico-0.1",
  "capabilities": ["tracking", "power"],
  "timestamp": "2026-06-20T15:04:05+00:00",
  "pan": 91.0,
  "tilt": 155.0,
  "mode": "auto",
  "tracker_state": "hold_cloudy",
  "tracker_code": "hold_cloudy_dim",
  "tracker_values": {"mean_light": 0.18, "variability": 0.05, "difference": 0.02},
  "next_check_s": 31.0,
  "ldr_left": 0.40,
  "ldr_right": 0.43,
  "voltage_v": 10.7,
  "current_a": 0.223,
  "power_w": 2.38,
  "comparison_power_w": null
}
```

| Field | Notes |
|---|---|
| `api_version` | Must be `1`. The app refuses other versions. |
| `timestamp` | ISO 8601, UTC. Optional. The app uses its own clock if missing. |
| `pan`, `tilt` | Servo angles in degrees, 0 to 180. |
| `mode` | `auto`, `manual` or `stow`. |
| `tracker_state` | `tracking`, `hold_cloudy`, `hold_deadband`, `hold_rate_limit`, `parked_night`, `stowed`, `manual`. |
| `tracker_code`, `tracker_values`, `next_check_s` | Reason data. See `docs/tracking-strategy.md`. Optional. |
| `ldr_left`, `ldr_right` | Normalized light level, 0 to 1. |
| `voltage_v`, `current_a`, `power_w` | From the INA219. |
| `comparison_power_w` | Power of the fixed comparison panel, or `null` if there is none. |
| `capabilities` | Optional list. Add `"comparison_panel"` when a second panel exists. A future cleaning system would add `"cleaning"`. |
| `clock`, `uptime_s`, `network`, `errors` | Extra diagnostics from the firmware (`clock` is `"ntp"`, `"app"` or `null`; `errors` maps a part to a message). The app ignores fields it doesn't know. |

The firmware leaves out `timestamp` until its clock is set.

## `POST /api/position`

Body `{"pan": 40.0, "tilt": 120.0}`. Moves to this pose and sets mode `manual` (tracking paused).

## `POST /api/stow`

Body `{"pan": 45.0, "tilt": 90.0}`. Moves to this pose and sets mode `stow`. The app computes the stow pose (flat,
facing away from the wind) from its calibration, so the Pico does not need weather data.

## `POST /api/mode`

Body `{"mode": "auto"}`. Resumes automatic tracking. Other modes are set through the endpoints above.

## `POST /api/reset_bias`

Body `{}`. Clears the tracker's learned offset.

## `POST /api/config`

Sent by the app when it connects and whenever the location or calibration changes:

```json
{"latitude": 42.36, "longitude": -71.06, "unix_time": 1798765432,
 "calibration": {"base_heading_deg": 90.0, "base_direction": 1, "tilt_flat_angle": 90.0, "tilt_sign": 1,
                 "pan_min": 0.0, "pan_max": 180.0, "tilt_min": 0.0, "tilt_max": 180.0, "stow_tilt_offset_deg": 0.0}}
```

All fields are optional. `unix_time` is whole seconds; it sets the Pico's clock when the Pico has no internet time.
The Pico saves the location and calibration to flash. Older firmware without this endpoint answers 404, which the app
reports but otherwise ignores.

## Errors

Return HTTP 4xx with `{"error": "message"}` for bad requests (400 bad values, 404 unknown path, 405 wrong method,
413 body over 2 KB). Return 200 and `{"ok": true}` for commands. The Pico clamps angles to the servo limits as a second
line of defense.

## Pico safety behavior (implemented in the firmware)

- Keep tracking on its own if the app is not connected.
- If the app has stowed the panel and then disappears, hold the stow pose, also across reboots. Do not resume tracking
  until the app sends `{"mode": "auto"}`.
- Manual mode is not kept across a reboot: the panel returns to automatic tracking.
- Optional watchdog (`USE_WATCHDOG` in `config.py`) reboots the Pico if the program freezes.
