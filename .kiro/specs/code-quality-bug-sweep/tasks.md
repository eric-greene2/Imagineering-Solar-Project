# Implementation Plan

Conventions for every task below:

- `PY` means `%USERPROFILE%\SolarController\venv\Scripts\python.exe`.
- App Code directory: `Project Code/App Code`. Run `PY -m pytest tests -q` there.
- Pico Code directory: `Project Code/Pico Code`. Run `PY -m pytest tests -q -p no:qt` and `PY tools/check_micropython.py` there.
- Pico changes must stay MicroPython compatible: no `threading`, no `typing`, no f-strings, integer Unix time only.
- No task needs the user. If `hypothesis` is missing from the venv, use seeded `random` loops in ordinary pytest tests. Do not install a new dependency for tests. `pyflakes` is the one allowed install (task 9).
- Verified facts: the Pico `tracker.Reason` has the fields `state`, `code`, `values`, `next_check_s`, and its constructor is `Reason(state, code, values=None, next_check_s=None)`. In `App Code/solar_app/core/controller.py`, `rebuild_device` calls `self.storage.prune(s.retention_days, time.time() if not s.demo_mode else None)`.
- If a real bug turns up that is not in `bugfix.md`, add it to `bugfix.md` before fixing it.

## Overview

Tasks run in this order: exploration tests (1), preservation tests (2), App fixes (3 to 6), Pico fixes (7 to 8), dead code (9 to 10), documentation (11), final gate (12).

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1"] },
    { "id": 1, "tasks": ["2"] },
    { "id": 2, "tasks": ["3"] },
    { "id": 3, "tasks": ["4"] },
    { "id": 4, "tasks": ["5"] },
    { "id": 5, "tasks": ["6"] },
    { "id": 6, "tasks": ["7"] },
    { "id": 7, "tasks": ["8"] },
    { "id": 8, "tasks": ["9"] },
    { "id": 9, "tasks": ["10"] },
    { "id": 10, "tasks": ["11"] },
    { "id": 11, "tasks": ["12"] }
  ]
}
```

## Notes

- Tasks are sequential because later fixes reuse the same test files and the checkpoints gate each step.

## Tasks

- [ ] 1. Write bug condition exploration tests (App Code and Pico Code)
  - **Property 1: Bug Condition** - Confirmed defects 1.1 to 1.9 are reproducible
  - **CRITICAL**: These tests MUST FAIL on unfixed code. Failure confirms each bug exists.
  - **DO NOT attempt to fix the tests or the code when they fail**
  - **NOTE**: The tests encode the expected behavior, so they validate the fixes when they pass later
  - **GOAL**: Surface counterexamples for each `isBugCondition_N` in the design
  - **Scoped PBT Approach**: The bugs are deterministic, so scope each property to the concrete failing case. Use seeded `random` loops where the design asks for random inputs.
  - Capture golden outputs from the UNFIXED code first, before any source edit (used by task 2): backfill rows for a fixed seed and step, a weather snapshot from recorded JSON, Pico JSON for each endpoint, `rolling_summary` and `prune` results on a fixed data set. Store them as fixtures or literals in the test files.
  - App Code tests (add under `tests/`, offscreen Qt as in the existing UI tests):
    - 1.1: A `QTimer` probe firing every 10 ms must fire during Stats tab "Generate 14 days of demo history", and the progress dialog `setValue` must be called with increasing values. Expected failure: the probe never fires.
    - 1.2: Real mode, manual telemetry, fake device whose `set_mode` raises or sleeps. Choosing "Return to automatic, then close" must not call `device.set_mode` on the UI thread and must show a warning on failure. Expected failure: direct synchronous call.
    - 1.3: Patch `time.sleep` with a session that always fails. With `retries=2`, `sleep` must be called exactly 2 times. Also check that `parse_forecast` with `timestamp` at `10:00:00.250000` keeps the row at `10:00:00`. Expected failure: 3 sleeps, and the row is dropped.
    - 1.4: A service stub that blocks on an event, with `fetch` called from two threads behind a barrier. The last requested place must be fetched eventually and at most one fetch may run at a time. This may pass by luck on unfixed code. If it does, keep it as a regression guard and note that the race is timing dependent.
    - 1.5: After `set_manual` with telemetry still `AUTO`, `ctl.override_running()` must be true. It must be false after `cancel_override` once the grace period ends. Expected failure: method missing.
    - 1.6: `Storage.latest_power()` returns `None` for no rows and `(ts, power)` for the newest row. Expected failure: method missing. Also assert `rebuild_device` calls `prune` with a wall-time value in demo mode.
  - Pico Code tests (add under `tests/`):
    - 1.7: 20 `/api/position` commands with a fake clock advancing 0.1 s each and a counting `Store`. Writes must be at most 1 per `SAVE_POSE_MIN_INTERVAL_S`. Expected failure: 20 writes, or `SAVE_POSE_MIN_INTERVAL_S` missing.
    - 1.7 guard: After a debounced position, `/api/stow` writes at once with `mode == "stow"`. This passes before and after the fix.
    - 1.8: Run `Panel.step` with no clock, set the clock through `/api/config`, and call `status()` before the next evaluation. The reason must not contain `no_clock`, and `tracker.last_reason.values` must never contain it. Expected failure: `no_clock` is still reported.
    - 1.9: `Content-Length: abc` returns 400. A 3000-byte body returns 413 from the server using one shared `MAX_BODY`. An `EOFError` from `readexactly` prints nothing. Use in-memory fake reader and writer objects. Expected failure: 413 for `abc`, the 413 message comes from the panel, and `http: EOFError` is printed.
  - Run the new tests on UNFIXED code with the commands above. **EXPECTED OUTCOME**: The tests fail (this proves the bugs exist).
  - Document the counterexamples found (for example "sleep called 3 times with retries=2", "20 flash writes for 20 position commands") in a short comment at the top of each test.
  - Mark this task complete when the tests are written, run, and the failures are documented.
  - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 1.9_

- [ ] 2. Write preservation property tests (BEFORE implementing any fix)
  - **Property 2: Preservation** - Behavior outside the bug conditions is unchanged
  - **IMPORTANT**: Follow the observation-first methodology. Observe the UNFIXED code for inputs where no bug condition holds, then assert the observed output.
  - Use the golden outputs captured in task 1. Use seeded `random` loops (or `hypothesis` if it is already installed) for large input spaces.
  - App Code:
    - 3.1: Backfill rows for several seeds, step sizes, and day counts. The test calls the existing `backfill` (and `ctl.backfill_demo_history`) so it later also covers the sliced version. Include a parametrized slice-size check (1, 7, 200, larger than total) that is skipped until `BackfillJob` exists, or written against `backfill` only.
    - 3.2: Close paths for demo mode, non-manual telemetry, "Close and leave it", and "Cancel" (window stays open).
    - 3.3: A weather success on the first attempt and on the last attempt returns the same snapshot, writes the disk cache, and keeps the same request parameters. The 24-row window is unchanged for whole-hour timestamps. Geocoding search is unchanged.
    - 3.4: A location change during a fetch fetches the newest place afterward and ignores stale answers.
    - 3.5: Override start, extend, shorten, set-time, cancel, expiry, banners, notices, remaining time, and pickup of a Pico-started override.
    - 3.6: `rolling_summary` (now, 5-minute, 1-hour, today) and `prune` on a fixed data set.
    - 3.10: Connection states `connecting`, `connected`, and `disconnected` after two failed polls.
  - Pico Code:
    - 3.7: Same JSON for `/api/position`, `/api/mode`, `/api/stow`, `/api/reset_bias`, and `/api/config`. A stow persists across constructing a new `Panel` from the same `Store`. The saved pose is restored at start.
    - 3.8: With a clock, tracker states, codes, and values are unchanged. `test_parity_with_app.py` stays as it is.
    - 3.9: `GET /`, `GET /api/status`, and valid POST bodies (including exactly 2048 bytes and a typical config with calibration) return the same status and body, one request per connection.
    - 3.10: The watchdog is off by default.
  - Run all preservation tests on UNFIXED code. **EXPECTED OUTCOME**: Tests PASS (this confirms the baseline to preserve).
  - Run the full existing suites to confirm the baseline of 126 App tests and 42 Pico tests still passes with the new tests added.
  - Mark this task complete when the tests are written, run, and passing on unfixed code.
  - _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8, 3.9, 3.10, 3.11_

- [ ] 3. Fix App Code defects 1.3, 1.4, 1.6, 1.5 (weather, fetcher lock, storage API, override state)

  - [ ] 3.1 Fix 1.3: no final sleep, microsecond-safe forecast hour (`services/weather.py`)
    - In `WeatherService.fetch`, sleep only when `attempt < retries`. Keep the delay `0.4 * (attempt + 1)`. Raise `WeatherError` at once after the last failure.
    - In `parse_forecast`, compute `snap.timestamp.replace(minute=0, second=0, microsecond=0)` once, before the list comprehension.
    - _Bug_Condition: isBugCondition_1_3(input) from design_
    - _Expected_Behavior: expectedBehavior_1_3 (Property 3) from design_
    - _Preservation: Preservation Requirements 3.3 from design_
    - _Requirements: 1.3, 2.3, 3.3_

  - [ ] 3.2 Fix 1.4: lock `_WeatherFetcher` state (`core/controller.py`)
    - Add `self._lock = threading.Lock()`.
    - In `fetch`, take the lock, check `_busy`, then either store `_again` or set `_busy = True`. Release the lock before starting the thread.
    - In `run`, after the service call, take the lock, set `_busy = False`, and take `again` out of `_again`. Release the lock, then emit `done`, then call `self.fetch(*again)` if needed. Never emit signals or start threads while holding the lock.
    - Keep the rule that skips the refetch when `again == (lat, lon)`.
    - _Bug_Condition: isBugCondition_1_4(input) from design_
    - _Expected_Behavior: expectedBehavior_1_4 (Property 4) from design_
    - _Preservation: Preservation Requirements 3.4 from design_
    - _Requirements: 1.4, 2.4, 3.4_

  - [ ] 3.3 Fix 1.6: `Storage.latest_power` and explicit prune time
    - Add `Storage.latest_power() -> Optional[Tuple[float, float]]` in `services/storage.py`. It commits pending writes and runs the same `SELECT` that `rolling_summary` runs now.
    - Make `rolling_summary` call it. Keep the returned dict unchanged. Remove the direct `storage.db` access.
    - In `rebuild_device`, change the call to `self.storage.prune(s.retention_days, time.time())` and add the comment that demo data uses a demo clock starting at wall time on every rebuild, so wall time is the right cutoff for both modes.
    - _Bug_Condition: isBugCondition_1_6(input) from design_
    - _Expected_Behavior: expectedBehavior_1_6 (Property 6) from design_
    - _Preservation: Preservation Requirements 3.6 from design_
    - _Requirements: 1.6, 2.6, 3.6_

  - [ ] 3.4 Fix 1.5: public `override_running()` (`core/controller.py`, `ui/override_tab.py`, `ui/main_window.py`)
    - Add `AppController.override_running() -> bool`. Documented rule: true when the app has started an override (`_override_since is not None`, which includes the grace period) or when telemetry reports `MANUAL` (an override started on the Pico).
    - Keep `override_active()` (telemetry only) and document the difference in its docstring.
    - Replace the reads of `ctl._override_since` in `override_tab.py` (about lines 315, 325, 377) with `override_running()` and `override_remaining_s()`. Only add `override_started_by_app()` if a test shows it is needed.
    - In `main_window.py`, use `override_running()` only where it reads override state today.
    - Confirm with `grep` that no UI module references `_override_since`.
    - _Bug_Condition: isBugCondition_1_5(input) from design_
    - _Expected_Behavior: expectedBehavior_1_5 (Property 5) from design_
    - _Preservation: Preservation Requirements 3.5 from design_
    - _Requirements: 1.5, 2.5, 3.5_

  - [ ] 3.5 Verify the App exploration tests for 1.3, 1.4, 1.5, 1.6 now pass
    - **Property 1: Expected Behavior** - Weather, fetcher, storage, and override state
    - **IMPORTANT**: Re-run the SAME tests from task 1 for 1.3 to 1.6. Do NOT write new tests.
    - **EXPECTED OUTCOME**: Those tests PASS (the bugs are fixed)
    - _Requirements: 2.3, 2.4, 2.5, 2.6_

  - [ ] 3.6 Verify App preservation tests still pass
    - **Property 2: Preservation** - Weather, override, and statistics behavior
    - **IMPORTANT**: Re-run the SAME tests from task 2. Do NOT write new tests.
    - Run `PY -m pytest tests -q` in App Code.
    - **EXPECTED OUTCOME**: Tests PASS (no regressions)
    - _Requirements: 3.3, 3.4, 3.5, 3.6_

- [ ] 4. Checkpoint - App fixes 1.3, 1.4, 1.6, 1.5
  - Run `PY -m pytest tests -q` in App Code. All 126 existing tests and the new tests for 1.3 to 1.6 and their preservation tests must pass. Fix any failure before continuing.

- [ ] 5. Fix App Code defects 1.1 and 1.2 (UI thread blocking)

  - [ ] 5.1 Fix 1.1: sliced demo history backfill (`services/demo_history.py`, `core/controller.py`, `ui/stats_tab.py`)
    - Add `BackfillJob` in `demo_history.py`. It holds the state of today's local variables (`rng`, `world`, `dev`, `day_scenario`, `last_day`, step index, `rows`). `run_slice(max_steps) -> bool` runs up to `max_steps` steps and returns `True` when done. It calls `progress(done, total)` after each slice. `finish()` calls `storage.flush()` once.
    - Move the per-step code, do not rewrite it, so rows stay identical. Keep `backfill(...)` with the same signature, implemented as a loop over `run_slice`.
    - Add `AppController.start_demo_backfill(days, progress=None)` with the same guards and parameters (`step_s=120.0`, calibration, mount offset) as `backfill_demo_history`. Keep `backfill_demo_history` working with `backfill`.
    - In `StatsTab._backfill`, use a determinate `QProgressDialog("Generating demo history...", None, 0, total, self)`, disable `backfill_btn` while running, and drive one slice of about 200 steps per `QTimer` (interval 0, parented to the tab) tick. Update the dialog from the progress callback. On completion stop the timer, close the dialog, re-enable the button, refresh, and show the existing "Added N demo samples" message.
    - If the tab is destroyed or `device_rebuilt` switches to real mode mid-run, stop the timer, call `flush()`, and drop the job.
    - Do not use a worker thread for the database writes (one shared sqlite connection, see design).
    - _Bug_Condition: isBugCondition_1_1(input) from design_
    - _Expected_Behavior: expectedBehavior_1_1 (Property 1 in design) from design_
    - _Preservation: Preservation Requirements 3.1 from design_
    - _Requirements: 1.1, 2.1, 3.1_

  - [ ] 5.2 Fix 1.2: non-blocking "Return to automatic, then close" (`ui/main_window.py`)
    - Send the command with `self.ctl.connection.send("auto", lambda d: d.set_mode(DeviceMode.AUTO))` (or a small controller helper) so it runs on the worker thread.
    - Add `_return_to_auto_and_wait(timeout_ms=4000) -> tuple[bool, str]`. It shows a busy `QProgressDialog("Returning the panel to automatic...", None, 0, 0, self)`, runs a local `QEventLoop` that quits on `command_result` (filtered by name `"auto"`) or a single-shot `QTimer`, disconnects, and closes the dialog.
    - On failure or timeout, show `QMessageBox.warning` ("The panel did not confirm automatic mode") with "Close anyway" and "Stay open". "Close anyway" continues to `_save_window_state()` and `ctl.shutdown()`. "Stay open" calls `event.ignore()`.
    - Remove the `except Exception: pass` that hid the failure.
    - Keep demo mode, non-manual telemetry, "Close and leave it", and "Cancel" on their current paths. Use `tel is not None and tel.mode == MANUAL` for the prompt decision.
    - _Bug_Condition: isBugCondition_1_2(input) from design_
    - _Expected_Behavior: expectedBehavior_1_2 (Property 2 in design) from design_
    - _Preservation: Preservation Requirements 3.2 from design_
    - _Requirements: 1.2, 2.2, 3.2_

  - [ ] 5.3 Verify the App exploration tests for 1.1 and 1.2 now pass
    - **Property 1: Expected Behavior** - Responsive backfill and non-blocking close
    - **IMPORTANT**: Re-run the SAME tests from task 1 for 1.1 and 1.2. Do NOT write new tests.
    - Also run the integration checks from the design: the dialog value reaches its maximum, the row count equals the golden count, the button is enabled again, and "Close anyway" closes the window after a failed command.
    - **EXPECTED OUTCOME**: Those tests PASS (the bugs are fixed)
    - _Requirements: 2.1, 2.2_

  - [ ] 5.4 Verify preservation tests still pass
    - **Property 2: Preservation** - Backfill rows and close paths
    - **IMPORTANT**: Re-run the SAME tests from task 2. Do NOT write new tests. Enable the sliced-backfill checks (slice sizes 1, 7, 200, larger than total) against `BackfillJob`.
    - Run `PY -m pytest tests -q` in App Code.
    - **EXPECTED OUTCOME**: Tests PASS (no regressions, identical rows)
    - _Requirements: 3.1, 3.2_

- [ ] 6. Checkpoint - App Code complete for defects 1.1 to 1.6
  - Run `PY -m pytest tests -q` in App Code. All 126 existing tests and all new tests must pass. Fix any failure before continuing.

- [ ] 7. Fix Pico Code defects 1.8, 1.9, 1.7

  - [ ] 7.1 Fix 1.8: mark `no_clock` on a copy (`panel.py`)
    - In `Panel.step`, replace `reason.values["no_clock"] = 1` with a new reason: `values = dict(reason.values)`, set `values["no_clock"] = 1`, then `self.reason = Reason(reason.state, reason.code, values, reason.next_check_s)`. Import `Reason` from `tracker` if it is not imported yet.
    - Leave `tracker.last_reason` untouched. With a clock, the code path stays as it is.
    - No `typing`, no f-strings.
    - _Bug_Condition: isBugCondition_1_8(input) from design_
    - _Expected_Behavior: expectedBehavior_1_8 (Property 8) from design_
    - _Preservation: Preservation Requirements 3.8 from design_
    - _Requirements: 1.8, 2.8, 3.8_

  - [ ] 7.2 Fix 1.9: one body limit, 400 for bad `Content-Length`, quiet disconnect (`config.py`, `server.py`, `panel.py`)
    - Define `MAX_BODY = 2048` in `config.py`. Import it in `server.py` and `panel.py`. Keep `panel.MAX_BODY` as an alias so existing tests work.
    - In `server._serve`, parse `Content-Length` with `try/except ValueError`. Answer 400 with `{"error": "bad content-length"}` for a non-integer or negative value. Answer 413 when `length > MAX_BODY`. Keep the 413 check in `Panel.handle` as a second line of defense.
    - In `_client`, catch `EOFError` together with `OSError` and `asyncio.TimeoutError` so a client hang-up prints nothing.
    - Do not change `GET /`, `GET /api/status`, or valid POST handling.
    - _Bug_Condition: isBugCondition_1_9(input) from design_
    - _Expected_Behavior: expectedBehavior_1_9 (Property 9) from design_
    - _Preservation: Preservation Requirements 3.9 from design_
    - _Requirements: 1.9, 2.9, 3.9_

  - [ ] 7.3 Fix 1.7: rate limit pose saves (`config.py`, `panel.py`)
    - Add the integer `SAVE_POSE_MIN_INTERVAL_S = 5` to `config.py`. Keep `SAVE_POSE_EVERY_S`.
    - Change to `_save(self, force=False, **extra)`. If `force` is false and `clock.seconds - _last_pose_save < SAVE_POSE_MIN_INTERVAL_S`, set `self._pose_dirty = True` and return without writing. Otherwise write, clear `_pose_dirty`, and update `_last_pose_save`. Initialize `_pose_dirty = False` in `__init__`.
    - `set_position` keeps calling `_save()` (debounced). `set_auto`, `stow`, `reset_bias`, and `apply_config` write immediately (`force=True` or their existing `store.update`), so a stow survives a reboot.
    - In `step`, run the periodic save when `_pose_dirty` is true or `SAVE_POSE_EVERY_S` has passed, so the last manual position is written shortly after the user stops dragging.
    - Integer-only, no new imports, MicroPython compatible.
    - _Bug_Condition: isBugCondition_1_7(input) from design_
    - _Expected_Behavior: expectedBehavior_1_7 (Property 7) from design_
    - _Preservation: Preservation Requirements 3.7 from design_
    - _Requirements: 1.7, 2.7, 3.7_

  - [ ] 7.4 Verify the Pico exploration tests for 1.7, 1.8, 1.9 now pass
    - **Property 1: Expected Behavior** - Pico pose saves, no_clock, and request limits
    - **IMPORTANT**: Re-run the SAME tests from task 1 for 1.7 to 1.9. Do NOT write new tests.
    - Also run the full Pico flow check from the design: a burst of position requests, then stow, then a new `Panel` from the same `Store` file restores the pose and mode.
    - **EXPECTED OUTCOME**: Those tests PASS (the bugs are fixed)
    - _Requirements: 2.7, 2.8, 2.9_

  - [ ] 7.5 Verify Pico preservation tests still pass
    - **Property 2: Preservation** - Pico endpoints, parity, and server behavior
    - **IMPORTANT**: Re-run the SAME tests from task 2. Do NOT write new tests.
    - Run `PY -m pytest tests -q -p no:qt` and `PY tools/check_micropython.py` in Pico Code.
    - **EXPECTED OUTCOME**: Tests PASS and all 12 Pico files compile (no regressions)
    - _Requirements: 3.7, 3.8, 3.9_

- [ ] 8. Checkpoint - Pico fixes 1.8, 1.9, 1.7
  - In Pico Code run `PY -m pytest tests -q -p no:qt` and `PY tools/check_micropython.py`. All 42 existing tests and the new tests must pass, and all 12 files must compile. Fix any failure before continuing.

- [ ] 9. Remove dead code and unused imports (1.10)

  - [ ] 9.1 Install pyflakes and record the baseline
    - Run `PY -m pip install pyflakes` (allowed for this task).
    - In App Code run `PY -m pyflakes solar_app tests scripts run_app.py`. In Pico Code run `PY -m pyflakes .`. Save the reports as the source of truth. Only names pyflakes reports as unused are removed. Candidates it does not report stay.
    - _Bug_Condition: isBugCondition_1_10(input) from design_
    - _Requirements: 1.10, 2.10_

  - [ ] 9.2 Remove confirmed dead code and unused imports
    - Run `grep` (including `tests/`) to confirm there are no references, then remove `_pending_stow_pose` and `stow_pose_for_current_wind` from `core/controller.py`.
    - In `core/connection.py`, delete the empty `elif self._state == "disconnected": pass` branch and simplify the nested checks in `_set_state`. The same states and messages must be emitted.
    - In `services/demo_history.py`, drop the unused starting value of `day_scenario` (it is assigned on the first step). Keep the behavior identical.
    - In Pico `wifi.connect`, remove the `wdt` parameter and update its call in `main.py`. The watchdog stays off by default.
    - Remove the unused imports that pyflakes reports from the candidate list (`local_tz_offset_s`, `DeviceError`, `Tuple`, `Iterable`, `Pose`, `Theme`, `List`, `timezone`, `Signal`, `QVBoxLayout`, and unused names in tests). Also remove other pyflakes-reported unused names in the same files.
    - _Bug_Condition: isBugCondition_1_10(input) from design_
    - _Expected_Behavior: expectedBehavior_1_10 (Property 10) from design_
    - _Preservation: Preservation Requirements 3.10, 3.11 from design_
    - _Requirements: 1.10, 2.10, 3.10, 3.11_

  - [ ] 9.3 Verify cleanup
    - **Property 1: Expected Behavior** - No confirmed dead code remains
    - Re-run both pyflakes commands. **EXPECTED OUTCOME**: No unused import or unused name reports for the files in the 1.10 list. Any remaining report must be a name that is used (for example re-exported), and is noted in a code comment.
    - **Property 2: Preservation** - Run the App suite and both Pico commands. **EXPECTED OUTCOME**: All tests pass and all 12 Pico files compile.
    - _Requirements: 2.10, 3.10, 3.11_

- [ ] 10. Checkpoint - Dead code removed
  - Run `PY -m pytest tests -q` in App Code, and `PY -m pytest tests -q -p no:qt` plus `PY tools/check_micropython.py` in Pico Code. Everything must pass before documentation work starts.

- [ ] 11. Add documentation (1.11)

  - [ ] 11.1 Add module docstrings
    - Add a one-to-three sentence docstring at the top of every Python module in `solar_app`, `tests`, `scripts`, `run_app.py`, and every Pico module (including `tools/`). Use plain, short sentences in American English.
    - On the Pico, turn the existing top comment into a docstring and keep each to one or two lines to save RAM.
    - Do not put a docstring before a `from __future__` import.
    - _Bug_Condition: isBugCondition_1_11(input) from design_
    - _Requirements: 1.11, 2.11_

  - [ ] 11.2 Add public docstrings
    - Write a throwaway `ast` script (do not commit it) that lists public classes, functions, and methods without docstrings in both projects. Add short docstrings for each item. For the Pico, docstrings only on public items that are not on hot paths, and keep them short.
    - Add a small test (or reuse the script logic in a test) that checks every module has a docstring, in each project.
    - _Requirements: 1.11, 2.11_

  - [ ] 11.3 Write `App Code/docs/developer-guide.md`
    - Sections: layout of `solar_app` (`core`, `devices`, `services`, `ui`) and of the Pico files; data flow (`DeviceClient`, `ConnectionManager`, `AppController` signals, tabs); how to add a tab, a setting (model, store, UI, default, migration), and a device capability (status field, client method, capability flag); threading rules (worker thread, UI thread, weather fetcher lock, `Storage` on the UI thread only, sliced backfill); how to run tests with the three commands; a short Pico section (module roles, MicroPython constraints, flash-write policy from 1.7, the shared `MAX_BODY` from 1.9).
    - Base every statement on the code as it is after tasks 3 to 9. Plain, short sentences in American English.
    - _Requirements: 1.11, 2.11_

  - [ ] 11.4 Accuracy review of existing docs
    - Read `App Code/README.md`, `docs/pico-api.md`, `docs/tracking-strategy.md`, and `Pico Code/README.md` against the code. Fix every mismatch.
    - Include: the 400 response for a bad `Content-Length`, the shared 2048-byte body limit with 413 above it, the pose-save policy (`SAVE_POSE_MIN_INTERVAL_S`, immediate stow/mode saves), the `no_clock` behavior, the link to the developer guide, and the sliced demo history.
    - _Requirements: 1.11, 2.11_

  - [ ] 11.5 Verify documentation changes
    - **Property 1: Expected Behavior** - Documentation is present and accurate
    - Re-run the docstring check and confirm `docs/developer-guide.md` exists and its relative links resolve.
    - **Property 2: Preservation** - Run the App suite and both Pico commands. **EXPECTED OUTCOME**: All tests pass and all 12 Pico files compile after the docstring changes.
    - _Requirements: 2.11, 3.11_

- [ ] 12. Final checkpoint - Ensure all tests pass
  - Run `PY -m pytest tests -q` in App Code. All 126 previous tests plus the new tests must pass.
  - Run `PY -m pytest tests -q -p no:qt` and `PY tools/check_micropython.py` in Pico Code. All 42 previous tests plus the new tests must pass and all Pico files must compile.
  - Remove `__pycache__` and `.pytest_cache` folders created by the runs (in both projects, leaving tracked files alone).
  - Do not ask the user anything. If a failure cannot be fixed, record it clearly in the final report instead.
