# Bugfix Requirements Document

## Introduction

This sweep covers the App Code (PySide6 desktop app) and the Pico Code (MicroPython firmware). I read the code to confirm each suspected issue. Confirmed defects are grouped below. Each group has a current behavior, an expected behavior, and behavior that must not change.

Suspected issues that turned out not to be defects, so they are not listed below:

- `rolling_summary` does not show a stale "now" value. It reads through the same SQLite connection that wrote the rows, so uncommitted rows are visible. Only the direct use of `storage.db` is a problem (group 1.6).
- `rebuild_device` pruning is correct. The demo clock starts at wall time on every rebuild, so wall time is the right reference. Only the misleading conditional is a problem (group 1.6).
- There is no `QTimer.singleShot` call anywhere. Every timer is widget-owned already.
- `sunpos.py` already splits the Unix time into a whole day and a time of day to avoid 32-bit float loss. `compat.py` epoch detection is correct.
- The watchdog is created after Wi-Fi joins and is off by default, so it is not starved during the join. Only the unused `wdt` parameter of `wifi.connect` is a problem (group 1.10).
- The `server.py` calls (`start_server`, `readexactly`, `wait_closed`, `wait_for`) exist in MicroPython's asyncio. No defect was confirmed without hardware. Only the request-size handling is a problem (group 1.9).

Any issue found during the implementation that is a real bug, and not listed here, must be added to this document before it is fixed.

## Bug Analysis

### Current Behavior (Defect)

1.1 WHEN the user clicks "Generate 14 days of demo history" in `ui/stats_tab.py` THEN the system runs about 10,000 simulation steps on the UI thread after a single `processEvents` call. The window freezes and the progress dialog never updates, even though `backfill` accepts a `progress` callback.

1.2 WHEN the user closes the app during a real-panel manual override and chooses "Return to automatic, then close" THEN the system calls `self.ctl.device.set_mode(...)` on the UI thread. With an unreachable Pico this blocks for up to two 3-second HTTP timeouts with no feedback, and the `except Exception: pass` hides the failure.

1.3 WHEN `WeatherService.fetch` fails on its last attempt THEN the system sleeps before raising the error, which adds a delay for nothing. WHEN `parse_forecast` picks forecast rows THEN the system compares against `snap.timestamp.replace(minute=0, second=0)`, which leaves the microsecond field set.

1.4 WHEN the UI thread and the worker thread use `_WeatherFetcher` at the same time THEN the system reads and writes `_busy` and `_again` without a lock. A request can be lost or fetched twice.

1.5 WHEN `override_tab.py` needs to know if an override is running THEN the system reads the private attribute `ctl._override_since`. During the 4-second grace period `override_active()` (telemetry mode) and `_override_since` disagree, and the tab combines both with ad hoc checks.

1.6 WHEN `rolling_summary` builds the Statistics numbers THEN the system reaches into `storage.db` directly instead of using a `Storage` method. WHEN `rebuild_device` prunes history THEN the system uses `time.time() if not s.demo_mode else None`, where both branches mean wall time, so the code suggests a difference that does not exist.

1.7 WHEN the Pico receives any position, mode, or stow command THEN the system calls `store.update` on each one. A user dragging a manual control writes flash many times, which wears the flash.

1.8 WHEN the Pico has no clock THEN `Panel.step` adds `"no_clock"` to `reason.values`, and that dictionary is the same object held in the tracker's `last_reason` (the Pico tracker reuses it on cached checks, while the app tracker copies it). After the clock is set, cached reasons keep reporting `no_clock` until the next evaluation, up to `eval_interval_s`.

1.9 WHEN a client sends an invalid `Content-Length` THEN `server.py` answers 413 instead of 400. WHEN a body is between 2048 and 4096 bytes THEN the server limit (4096) and the panel limit (`MAX_BODY`, 2048) disagree. WHEN a client disconnects during `readexactly` THEN the server prints `http: EOFError` as if it were a fault.

1.10 WHEN a developer reads the code THEN the system shows dead or redundant code:
- unused attribute `_pending_stow_pose` and unused method `stow_pose_for_current_wind` in `core/controller.py`;
- an empty branch `elif self._state == "disconnected": pass` in `core/connection.py::_on_failed`, and redundant nested checks in `_set_state`;
- the unused starting value of `day_scenario` in `services/demo_history.py`;
- the unused `wdt` parameter of `wifi.connect` in the Pico code;
- candidate unused imports, to be re-checked by a tool: `local_tz_offset_s` (controller), `DeviceError` (mock_server), `Tuple` (hazard), `Iterable` (storage), `Pose` (calibration_tab), `Theme` (main_window), `List` (panel_view), `timezone` (stats_tab), `Signal` and `QVBoxLayout` (widgets), and unused names in some tests.

1.11 WHEN a new developer opens the project THEN the system gives little help. Many modules have no module docstring (all Pico modules and several tests), some public classes and functions have no docstring, and there is no developer guide that explains the data flow, how to extend the app, how to run tests, or how the Pico firmware is organized.

### Expected Behavior (Correct)

2.1 WHEN the user clicks "Generate 14 days of demo history" THEN the system SHALL generate the history off the UI thread, or in slices that return to the event loop. The progress dialog SHALL show real progress, the window SHALL stay responsive, and the same rows SHALL be written.

2.2 WHEN the user chooses "Return to automatic, then close" during a real-panel manual override THEN the system SHALL send the command without blocking the UI thread, show feedback while it runs, and report a failure to the user. The user SHALL still be able to close anyway.

2.3 WHEN `WeatherService.fetch` fails on its last attempt THEN the system SHALL raise `WeatherError` without sleeping first. WHEN `parse_forecast` picks forecast rows THEN the system SHALL compare against the start of the current hour with the microsecond also set to 0.

2.4 WHEN the UI thread and the worker thread use `_WeatherFetcher` THEN the system SHALL protect `_busy` and `_again` so that no request is lost and none is fetched twice.

2.5 WHEN a UI module needs override state THEN the system SHALL provide a public method or property on the controller, and the UI SHALL use it instead of `_override_since`. The grace-period case SHALL have one documented answer.

2.6 WHEN `rolling_summary` needs the latest power THEN the system SHALL use a `Storage` method, not `storage.db`. WHEN `rebuild_device` prunes history THEN the system SHALL call `prune` with wall time and a comment that says why.

2.7 WHEN the Pico receives position commands THEN the system SHALL limit how often it writes the pose to flash, for example by saving a changed pose at most once per set interval. Mode changes and stow commands SHALL still be saved right away so a stow survives a reboot.

2.8 WHEN the Pico has no clock THEN the system SHALL mark the reason with `no_clock` on a copy, never on a dictionary the tracker still holds. Once the clock is set, the next status SHALL no longer report `no_clock`.

2.9 WHEN a client sends an invalid `Content-Length` THEN the system SHALL answer 400. The server and the panel SHALL use one body-size limit, defined in one place. WHEN a client disconnects early THEN the system SHALL drop the connection quietly.

2.10 WHEN a developer reads the code THEN the system SHALL have none of the dead code or unused imports listed in 1.10. Each item SHALL be re-verified before removal, and items that are used SHALL stay.

2.11 WHEN a new developer opens the project THEN the system SHALL give:
- a module docstring on every Python module, in plain, short sentences in American English;
- docstrings on public classes and functions that lack them;
- a developer guide at `App Code/docs/developer-guide.md` covering the data flow (DeviceClient, ConnectionManager, AppController signals, tabs), how to add a tab, a setting, or a device capability, how to run tests, and a short Pico Code section;
- `README.md`, `docs/pico-api.md`, and `docs/tracking-strategy.md` that match the current code, plus the Pico `README.md`.

### Unchanged Behavior (Regression Prevention)

3.1 WHEN demo history is generated THEN the system SHALL CONTINUE TO produce the same rows for the same inputs (same seed, step size, and day mix), with existing rows in the range replaced.

3.2 WHEN the app closes in demo mode, with no override, or when the user chooses "Close and leave it" or "Cancel" THEN the system SHALL CONTINUE TO behave as it does now, including "Cancel" keeping the window open.

3.3 WHEN a weather request succeeds on any attempt, or the geocoding search runs THEN the system SHALL CONTINUE TO return the same snapshot, cache it on disk, and keep retrying the configured number of times with the same request parameters. The 24-row forecast window SHALL stay the same for Open-Meteo data.

3.4 WHEN the location changes while a fetch is running THEN the system SHALL CONTINUE TO fetch the newest place afterward and ignore answers for an old place.

3.5 WHEN the user starts, extends, shortens, sets a time for, or cancels a manual override, or the limit runs out, THEN the system SHALL CONTINUE TO show the same banners, notices, and remaining time. An override started on the Pico SHALL still be picked up from telemetry.

3.6 WHEN the Statistics tab shows now, 5-minute, 1-hour, and today values, and WHEN history is pruned by retention days, THEN the system SHALL CONTINUE TO show the same numbers and delete the same rows.

3.7 WHEN the Pico receives `/api/position`, `/api/mode`, `/api/stow`, `/api/reset_bias`, or `/api/config` THEN the system SHALL CONTINUE TO move the panel and answer with the same JSON. A saved stow SHALL still survive a reboot, and the saved pose SHALL still be restored at start.

3.8 WHEN the Pico has a clock THEN the system SHALL CONTINUE TO produce the same tracker states, codes, and values as the app's tracker, and `test_parity_with_app.py` SHALL still pass.

3.9 WHEN the Pico serves `GET /`, `GET /api/status`, or a valid `POST` THEN the system SHALL CONTINUE TO return the same status codes and bodies, one request per connection.

3.10 WHEN the connection drops or recovers THEN the system SHALL CONTINUE TO emit the same `connecting`, `connected`, and `disconnected` states (two failed polls before `disconnected`). The watchdog SHALL CONTINUE TO be off by default.

3.11 WHEN the tests run THEN all 126 App Code tests (`python -m pytest tests -q`) and 42 Pico Code tests (`python -m pytest tests -q -p no:qt`) SHALL CONTINUE TO pass, and `python tools/check_micropython.py` SHALL CONTINUE TO compile all 12 files. Public function names, signals, settings keys, and the HTTP API SHALL stay unchanged unless a clause above requires a change.
