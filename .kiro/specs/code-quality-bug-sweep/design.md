# Code Quality Bug Sweep Bugfix Design

## Overview

The sweep fixes eleven groups of confirmed defects in the App Code (PySide6 package `solar_app`) and the Pico Code (MicroPython firmware). The defects fall into four kinds:

- **UI thread blocking**: demo history generation (1.1) and "Return to automatic, then close" (1.2).
- **Concurrency and timing**: weather fetcher races, a useless final sleep, and a microsecond mismatch (1.3, 1.4).
- **Encapsulation and state**: UI code reads the private `_override_since`, and `rolling_summary` reads `storage.db` (1.5, 1.6).
- **Firmware robustness**: flash wear from pose saves, a shared `reason.values` dict, and HTTP body-limit handling (1.7, 1.8, 1.9).
- **Housekeeping**: dead code and unused imports (1.10), and missing documentation (1.11).

Each fix is small and local. The strategy is to keep every public function name, signal, settings key, and HTTP endpoint unchanged (3.11). Where the output must stay identical (demo rows, weather snapshots, Pico JSON), the fix reuses the existing code path and adds a thin wrapper around it.

Constraints for all Pico changes: no `threading`, no `typing`, no f-strings, integer Unix time only, and every file must still compile with `tools/check_micropython.py` (12 files).

## Glossary

- **Bug_Condition (C)**: The condition that triggers a defect. Each group 1.N has its own `isBugCondition_N`.
- **Property (P)**: The desired behavior for inputs where C holds (requirements 2.N).
- **Preservation**: Behavior for inputs where C does not hold (requirements 3.N). It must be identical before and after the fix.
- **F / F'**: The original code and the fixed code.
- **backfill**: `services/demo_history.py::backfill`. Simulates N days and writes one row per step into `Storage`.
- **Slice**: A bounded chunk of backfill steps (a few hundred) executed in one event-loop turn, then control returns to Qt.
- **ConnectionManager**: `core/connection.py`. Owns the worker `QThread` that polls the device and runs commands. Emits `command_result(name, ok, msg)`.
- **AppController**: `core/controller.py`. Owns settings, storage, weather, hazard logic, and the override state.
- **_WeatherFetcher**: Helper in `core/controller.py` that runs `WeatherService.fetch` on a Python thread and coalesces requests.
- **Override grace period**: `OVERRIDE_GRACE_S` (4 s). After the app starts an override, the device needs a moment before its telemetry reports `MANUAL`.
- **Panel**: `Pico Code/panel.py`. Holds pose, mode, tracker, and the `Store`.
- **Pose save**: A call to `Panel._save`, which writes `state.json` to flash through `Store.update`.
- **MAX_BODY**: The maximum POST body size in bytes. Today `panel.py` uses 2048 and `server.py` uses 4096.

## Bug Details

### Bug Condition

Eleven conditions apply. They are independent, so each gets its own predicate and can be fixed and tested alone.

**Formal Specification:**
```
FUNCTION isBugCondition_1_1(input)        // demo history
  INPUT: input of type UiAction
  OUTPUT: boolean
  RETURN input.action = "generate_demo_history"
         AND backfillRunsOnUiThreadWithoutReturningToEventLoop(input)
END FUNCTION

FUNCTION isBugCondition_1_2(input)        // close with override
  INPUT: input of type CloseRequest
  OUTPUT: boolean
  RETURN input.demoMode = false
         AND input.telemetryMode = MANUAL
         AND input.choice = "return_to_auto_then_close"
         AND device.set_mode is called synchronously on the UI thread
END FUNCTION

FUNCTION isBugCondition_1_3(input)        // weather fetch and forecast window
  INPUT: input of type WeatherCall
  OUTPUT: boolean
  RETURN (input.kind = "fetch" AND input.attempt = input.retries AND input.attemptFailed)
         OR (input.kind = "parse_forecast" AND input.snapshotTimestamp.microsecond != 0)
END FUNCTION

FUNCTION isBugCondition_1_4(input)        // fetcher races
  INPUT: input of type FetchRequestPair (UI call, worker completion)
  OUTPUT: boolean
  RETURN UI thread and worker thread touch _busy or _again with no lock between
         the check and the update
END FUNCTION

FUNCTION isBugCondition_1_5(input)        // override state
  INPUT: input of type UiQuery
  OUTPUT: boolean
  RETURN input.caller IN {override_tab, main_window}
         AND input.reads = "ctl._override_since"
END FUNCTION

FUNCTION isBugCondition_1_6(input)        // statistics and prune
  INPUT: input of type StorageUse
  OUTPUT: boolean
  RETURN input.caller = "rolling_summary" AND input.reads = "storage.db"
         OR input.caller = "rebuild_device" AND input.pruneNowExpr = "time.time() if not demo else None"
END FUNCTION

FUNCTION isBugCondition_1_7(input)        // flash wear
  INPUT: input of type PicoCommand
  OUTPUT: boolean
  RETURN input.path = "/api/position"
         AND input.clock.seconds - panel._last_pose_save < SAVE_POSE_MIN_INTERVAL_S
         AND store.update is called (flash written)
END FUNCTION

FUNCTION isBugCondition_1_8(input)        // no_clock aliasing
  INPUT: input of type PanelStep
  OUTPUT: boolean
  RETURN clockIsSet(input) = false
         AND panel.reason.values IS tracker.last_reason.values        // same object
         AND "no_clock" was written into it
END FUNCTION

FUNCTION isBugCondition_1_9(input)        // HTTP request limits
  INPUT: input of type HttpRequest
  OUTPUT: boolean
  RETURN (input.contentLength is not an integer)                      // answered 413, should be 400
         OR (2048 < input.bodyLength <= 4096)                         // server accepts, panel rejects
         OR (input.clientDisconnectsDuringRead)                       // prints "http: EOFError"
END FUNCTION

FUNCTION isBugCondition_1_10(input)       // dead code
  INPUT: input of type SourceItem
  OUTPUT: boolean
  RETURN input IN listedDeadCodeAndImports(1.10) AND toolConfirmsUnused(input)
END FUNCTION

FUNCTION isBugCondition_1_11(input)       // documentation
  INPUT: input of type PythonModuleOrPublicSymbol or DocFile
  OUTPUT: boolean
  RETURN (input has no docstring) OR (input.doc disagrees with current code)
END FUNCTION
```

### Examples

- **1.1**: Click "Generate 14 days of demo history". About 10,080 steps run in one call. The window shows "Not responding" and the dialog stays on a busy indicator. Expected: the dialog fills step by step and the window stays responsive.
- **1.2**: Pico is unreachable. The user chooses "Return to automatic, then close". The window hangs for up to 6 s, then closes, and the failure is swallowed. Expected: a short "Returning to automatic..." dialog, then a warning if it failed, with a choice to close anyway.
- **1.3**: `fetch(lat, lon, retries=2)` with a dead network sleeps 0.4 s, 0.8 s, and 1.2 s, then raises. Expected: sleeps 0.4 s and 0.8 s, then raises at once. `parse_forecast` with `timestamp = 10:00:00.250` compares against `10:00:00.250` with `minute=0, second=0`, so a row at `10:00:00` is dropped. Expected: that row is kept.
- **1.4**: `fetch(A)` on the UI thread races with the worker finishing. The worker sets `_busy = False` between the UI thread's `if self._busy` check and its `self._again = ...` write. The pending request is lost.
- **1.5**: A manual override is started in the app. Telemetry still says `AUTO` for up to 4 s. `override_tab` line 315 and line 377 combine `override_active()` and `_override_since` differently.
- **1.6**: `rolling_summary` calls `storage.db.execute("SELECT ... ORDER BY ts DESC ...")`.
- **1.7**: The user drags a slider. The app sends `/api/position` at several requests per second. Each one rewrites `state.json`. Expected: at most one write per interval.
- **1.8**: The Pico has no clock. `tracker.update` returns a cached `Reason` whose `values` dict is the tracker's own object. `reason.values["no_clock"] = 1` mutates it. After `/api/config` sets the time, the next cached reason still reports `no_clock`.
- **1.9**: `Content-Length: abc` gets 413. A 3000-byte POST passes the server and gets 413 from `panel.handle` with a different message. A client that hangs up mid-body causes `http: EOFError` in the log.
- **1.10**: `_pending_stow_pose` is assigned but never read. `elif self._state == "disconnected": pass` does nothing.
- **1.11**: `Pico Code/panel.py` has no module docstring, and `docs/developer-guide.md` does not exist.

## Expected Behavior

### Preservation Requirements

**Unchanged Behaviors:**
- Demo history rows are identical for the same inputs (3.1).
- Close in demo mode, with no override, "Close and leave it", and "Cancel" behave as before (3.2).
- Successful weather fetches, retry count, request parameters, disk cache, geocoding, and the 24-row window for Open-Meteo data are unchanged (3.3). A location change during a fetch still triggers a refetch of the newest place and ignores stale answers (3.4).
- Override start, extend, shorten, set-time, cancel, expiry, banners, notices, and pickup of an override started on the Pico are unchanged (3.5).
- Statistics numbers and prune results are unchanged (3.6).
- Pico endpoints return the same JSON. A stow survives a reboot. The saved pose is restored at start (3.7).
- With a clock, the Pico tracker output equals the app tracker output, and `test_parity_with_app.py` passes (3.8).
- `GET /`, `GET /api/status`, and valid POSTs return the same status and body, one request per connection (3.9).
- Connection states and the "two failed polls before disconnected" rule are unchanged. The watchdog stays off by default (3.10).
- Public names, signals, settings keys, and the HTTP API are unchanged (3.11).

**Scope:**
All inputs outside the eleven bug conditions must be unaffected. This includes mouse and keyboard use of the UI outside the listed actions, successful commands, in-range request bodies, valid `Content-Length` values, and every mode/stow/reset/config command on the Pico.

## Hypothesized Root Cause

The causes are confirmed by reading the code. Each fix below names its cause.

1. **1.1 Synchronous call, ignored callback**: `StatsTab._backfill` calls `ctl.backfill_demo_history(14)` without passing `progress`. `backfill` is one long loop with no yield point. `QProgressDialog(…, 0, 0)` is a busy bar.
2. **1.2 Synchronous device call**: `closeEvent` calls `self.ctl.device.set_mode` directly instead of `ConnectionManager.send`, which runs on the worker thread. `except Exception: pass` hides the result.
3. **1.3 Loop ordering**: `time.sleep` sits after the failure handler with no `attempt < retries` check. `replace(minute=0, second=0)` omits `microsecond=0`.
4. **1.4 Missing lock**: `_busy` and `_again` are read and written by two threads in a check-then-set pattern.
5. **1.5 Leaky abstraction**: The controller has `override_active()` (telemetry-based) and `_override_since` (app-based), and no single public answer for the grace period.
6. **1.6 Leaky abstraction and a leftover conditional**: `rolling_summary` predates the `Storage` API. The `prune` call site has a conditional whose two branches are equal in effect.
7. **1.7 Save on every command**: `set_position` always calls `_save()`. `_save` has no rate limit. Only the periodic save is time-gated.
8. **1.8 Aliasing**: `Tracker` returns a cached `Reason` object. `Panel.step` mutates `reason.values` on that object.
9. **1.9 Two constants, two code paths**: `server.py` hard-codes 4096 and folds the `ValueError` case into `length = -1`, which is then rejected as "too large". `readexactly` raises `EOFError` (not `OSError`), so `_client` prints it.
10. **1.10 / 1.11 Accumulated leftovers**: Refactors left unused names. Documentation was never a work item.

## Correctness Properties

Property 1: Bug Condition - Demo history generation keeps the UI responsive

_For any_ "Generate demo history" action (isBugCondition_1_1 is true), the fixed code SHALL run backfill in slices that return to the Qt event loop, SHALL update a determinate progress dialog from the backfill progress callback, and SHALL write the same rows as before.

**Validates: Requirements 2.1**

Property 2: Bug Condition - Closing with "Return to automatic" does not block

_For any_ close request in real mode during a manual override where the user chooses "Return to automatic, then close" (isBugCondition_1_2 is true), the fixed code SHALL send the command through `ConnectionManager.send`, show feedback until `command_result` or a timeout, report a failure, and let the user close anyway.

**Validates: Requirements 2.2**

Property 3: Bug Condition - Weather fetch and forecast window

_For any_ weather call where isBugCondition_1_3 is true, the fixed code SHALL raise `WeatherError` after the last failed attempt without sleeping, and SHALL compare forecast rows against the start of the current hour with `microsecond=0`.

**Validates: Requirements 2.3**

Property 4: Bug Condition - Weather fetcher is thread-safe

_For any_ interleaving of `fetch` calls and worker completions (isBugCondition_1_4 is true), the fixed `_WeatherFetcher` SHALL never lose the latest requested place and SHALL never run two fetches at the same time.

**Validates: Requirements 2.4**

Property 5: Bug Condition - Public override state with one grace-period rule

_For any_ UI query about override state (isBugCondition_1_5 is true), the fixed code SHALL answer through a public `AppController` method whose result during the grace period is documented and the same for every caller.

**Validates: Requirements 2.5**

Property 6: Bug Condition - Storage API and explicit prune time

_For any_ Statistics refresh or device rebuild (isBugCondition_1_6 is true), the fixed code SHALL read the latest power through a `Storage` method and SHALL call `prune` with wall time and an explanatory comment.

**Validates: Requirements 2.6**

Property 7: Bug Condition - Pose saves are rate limited

_For any_ sequence of `/api/position` commands (isBugCondition_1_7 is true), the fixed Panel SHALL write the pose to flash at most once per `SAVE_POSE_MIN_INTERVAL_S`, SHALL write pending changes at the next periodic save, and SHALL write stow, mode, reset_bias, and config changes immediately.

**Validates: Requirements 2.7**

Property 8: Bug Condition - no_clock never mutates shared state

_For any_ `Panel.step` without a clock (isBugCondition_1_8 is true), the fixed Panel SHALL add `no_clock` to a copy of `reason.values`, and after the clock is set the next status SHALL not report `no_clock`.

**Validates: Requirements 2.8**

Property 9: Bug Condition - HTTP request limits and errors

_For any_ request where isBugCondition_1_9 is true, the fixed server SHALL answer 400 for a bad `Content-Length`, SHALL use one `MAX_BODY` shared with the panel (413 above it), and SHALL close quietly on early disconnect.

**Validates: Requirements 2.9**

Property 10: Bug Condition - No confirmed dead code remains

_For any_ item in the 1.10 list that a static tool confirms as unused (isBugCondition_1_10 is true), the fixed code SHALL not contain it. Items the tool shows as used SHALL stay.

**Validates: Requirements 2.10**

Property 11: Bug Condition - Documentation is present and accurate

_For any_ Python module or public symbol without a docstring, and any doc file that disagrees with the code (isBugCondition_1_11 is true), the fixed project SHALL have a docstring or a corrected doc, and SHALL provide `docs/developer-guide.md`.

**Validates: Requirements 2.11**

Property 12: Preservation - Behavior outside the bug conditions is unchanged

_For any_ input where none of the bug conditions hold, the fixed code SHALL produce the same result as the original code, including identical demo rows, weather snapshots, override banners, statistics, Pico JSON, tracker parity, and connection states.

**Validates: Requirements 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8, 3.9, 3.10, 3.11**

## Fix Implementation

### Changes Required

**1.1 Demo history in slices (App Code)**

Threading choice. `Storage` uses one sqlite connection with `check_same_thread=False`, and the live recorder writes to it from the UI thread (`AppController._on_telemetry`). A worker thread that writes at the same time would share one connection across threads, and SQLite's commit in `flush()` would also commit the recorder's partial work. Slices on the UI thread avoid all of that: one thread, one connection, no locking. The cost is that each slice must be short. The simulation cost is about 10,080 steps in a fraction of a second to a few seconds, so 200-step slices keep each slice well under 50 ms.

Files: `services/demo_history.py`, `core/controller.py`, `ui/stats_tab.py`.

1. **Incremental API**: Add `class BackfillJob` (or generator `backfill_iter`) in `demo_history.py`. It holds the same state as today's local variables (`rng`, `world`, `dev`, `day_scenario`, `last_day`, `i`, `rows`). `run_slice(max_steps) -> bool` executes up to `max_steps` steps and returns `True` when done. `progress` is called with `(done, total)` after every slice. `finish()` calls `storage.flush()`.
2. **Same output**: `backfill(...)` keeps its signature and becomes `job = BackfillJob(...); while not job.run_slice(N): pass; return job.rows`. The per-step code is moved, not rewritten, so the rows match for the same seed (3.1). A test compares the old rows (captured golden values) with the new ones.
3. **Controller**: Add `AppController.start_demo_backfill(days, progress=None) -> Optional[BackfillJob]` that runs the same guard as `backfill_demo_history` (storage, demo mode, world) and builds the job with the same parameters (`step_s=120.0`, calibration, mount offset). `backfill_demo_history` stays and uses `backfill`, so existing callers and tests keep working.
4. **Recording during backfill**: The live recorder keeps running between slices on the same thread. Its rows are at "now" while backfill rows are in the past, and both use `INSERT OR REPLACE`. To keep the outcome deterministic, `BackfillJob` ends the range at the `end` given at start, and the recorder's rows are never inside that range unless they were already there (same as today). No pause is needed.
5. **UI**: `StatsTab._backfill` creates `QProgressDialog("Generating demo history...", None, 0, total, self)` with a determinate range, disables `backfill_btn` (prevents a double start), and starts a `QTimer` (interval 0, parented to the tab) whose slot runs one slice. The progress callback sets `dlg.setValue`. On completion it stops the timer, closes the dialog, re-enables the button, refreshes, and shows the existing messages. If the tab is destroyed or the mode changes to real mode (`device_rebuilt`) mid-run, the timer stops and the job is dropped after `flush()`.

**1.2 Close with override without blocking (App Code)**

File: `ui/main_window.py`.

1. Replace the direct call with `self.ctl.return_to_auto_for_close()` or, to limit controller change, `self.ctl.connection.send("auto", lambda d: d.set_mode(DeviceMode.AUTO))`.
2. Wait in a small helper `_return_to_auto_and_wait(timeout_ms=4000) -> tuple[bool, str]`. It shows a `QProgressDialog("Returning the panel to automatic...", None, 0, 0, self)` (busy bar, no cancel), creates a local `QEventLoop`, connects `connection.command_result` (filtered by name `"auto"`) and a single-shot `QTimer` to `loop.quit`, runs `loop.exec()`, disconnects, and closes the dialog. The event loop keeps the window painting, so the UI is not frozen.
3. Timeout 4 s is longer than one HTTP timeout (3 s) so the normal failure case reports its own error. The worker is still single-threaded, so an in-flight poll delays the command by at most one poll.
4. On failure or timeout, show a `QMessageBox.warning` with text such as "The panel did not confirm automatic mode" and the buttons "Close anyway" and "Stay open". "Close anyway" continues with `_save_window_state()` and `ctl.shutdown()`. "Stay open" calls `event.ignore()`.
5. `Close and leave it`, `Cancel`, demo mode, and non-manual telemetry take the same paths as before (3.2).
6. The decision to show the dialog uses `self.ctl.override_running()` (see 1.5) so both UI files share one rule. The check `tel.mode == MANUAL` becomes `tel is not None and tel.mode == MANUAL`, kept as is, because closing is only relevant when the panel itself is in manual mode.

**1.3 Fetch retry sleep and forecast hour (App Code)**

File: `services/weather.py`.

1. In `fetch`, sleep only when `attempt < retries`. Delays stay `0.4 * (attempt + 1)`. The final failure sets `last_error` and raises `WeatherError` at once.
2. In `parse_forecast`, use `snap.timestamp.replace(minute=0, second=0, microsecond=0)` and compute it once before the list comprehension.
3. Tests patch `time.sleep` to count calls.

**1.4 Fetcher lock (App Code)**

File: `core/controller.py`, class `_WeatherFetcher`.

1. Add `self._lock = threading.Lock()`.
2. `fetch` takes the lock, checks `_busy`, and either stores `_again` or sets `_busy = True`. It releases the lock before starting the thread.
3. In `run`, after the service call, take the lock, set `_busy = False`, and take `again` out of `_again`. Release the lock, then emit `done`, then call `self.fetch(*again)` if needed. Never emit signals or start threads while holding the lock.
4. The rule "skip the refetch when `again == (lat, lon)`" stays (3.4).

**1.5 Public override state (App Code)**

Files: `core/controller.py`, `ui/override_tab.py`, `ui/main_window.py`.

1. Add `AppController.override_running() -> bool` with this documented rule: the override is running when the app has started one (`_override_since is not None`), which includes the grace period, or when the device reports `MANUAL` telemetry (an override started on the Pico). This matches what `override_tab` line 377 computes today (`_override_since is not None or telemetry MANUAL`).
2. Keep `override_active()` (telemetry-only) for existing callers and document the difference in its docstring. `override_running()` is the one for UI display.
3. `override_tab.py` lines 315, 325, and 377 use `override_running()`. Line 325 needs the "app-started" information only for time display, and `override_remaining_s()` already returns `None` when no override was started, so the private read goes away. If a test shows that a separate public `override_started_by_app()` is needed, it is added to this group.
4. `main_window.py` uses `override_running()` only where it now reads override state. The close prompt keeps telemetry-based logic (see 1.2).

**1.6 Storage API and prune (App Code)**

Files: `services/storage.py`, `core/controller.py`.

1. Add `Storage.latest_power() -> Optional[Tuple[float, float]]` (timestamp and power) that commits pending writes and runs the same `SELECT` that `rolling_summary` uses today. `rolling_summary` calls it and keeps its return dict unchanged (3.6).
2. In `rebuild_device`, call `self.storage.prune(s.retention_days, time.time())` with a comment: "Demo data uses a demo clock that starts at wall time on every rebuild, so wall time is the correct cutoff for both modes."

**1.7 Pose-save debounce (Pico Code)**

Files: `config.py`, `panel.py`, `tests/`.

1. Add `SAVE_POSE_MIN_INTERVAL_S = 5` to `config.py` (int). The existing `SAVE_POSE_EVERY_S` periodic save stays.
2. Change `_save(self, force=False, **extra)`. If `force` is false and `clock.seconds - _last_pose_save < SAVE_POSE_MIN_INTERVAL_S`, set `self._pose_dirty = True` and return without writing. Otherwise write, clear `_pose_dirty`, and update `_last_pose_save`.
3. `set_position` calls `_save()` (debounced). `set_auto`, `stow`, `reset_bias`, and `apply_config` either use `force=True` or bypass `_save` (`apply_config` already calls `store.update`). A stow therefore always reaches flash at once, so it survives a reboot (3.7).
4. In `step`, the periodic block saves when `_pose_dirty` is true or when `SAVE_POSE_EVERY_S` has passed, so the last manual position is written within the interval after the user stops dragging. The condition stays integer-only and allocation-light.
5. `Store.update` already skips the write when nothing changed, so repeated identical saves cost nothing.
6. No new imports. The change is compatible with MicroPython.

**1.8 no_clock on a copy (Pico Code)**

File: `panel.py`, method `step`.

Replace `reason.values["no_clock"] = 1` with a new `Reason` built from the tracker's reason: copy `values` with `dict(reason.values)`, add `no_clock`, and construct `Reason(reason.state, reason.code, values, reason.next_check_s)` (use the real `Reason` field names from `tracker.py`). Assign that to `self.reason`. `tracker.last_reason` stays untouched. With a clock, the code path is unchanged (3.8).

**1.9 One body limit and clean errors (Pico Code)**

Files: `config.py` (or `panel.py`), `server.py`, `panel.py`.

1. Define `MAX_BODY = 2048` in one module that both files import. `panel.py` already has it, and `server.py` already imports `panel` indirectly through the object it receives, so the least invasive place is `config.py` (`MAX_BODY`), imported by both. `panel.MAX_BODY` stays as an alias so existing tests keep working.
2. In `server._serve`, parse `Content-Length` with `try/except ValueError` and answer 400 (`{"error": "bad content-length"}`) for a non-integer or negative value. Answer 413 when `length > MAX_BODY`. `handle` keeps its own 413 check as a second line of defense.
3. In `_client`, catch `EOFError` together with `OSError` and `asyncio.TimeoutError` so a client hang-up is silent.
4. `GET`, `GET /api/status`, and valid POST paths are not touched (3.9). The 2048 limit already fits every valid app request (config with calibration is well under 1 KB), which a test confirms.

**1.10 Dead code and imports (both)**

1. Install pyflakes into the venv (`python -m pip install pyflakes`, allowed) and run `python -m pyflakes solar_app tests scripts run_app.py` in App Code and `python -m pyflakes .` in Pico Code. The pyflakes report is the source of truth. Only names it reports as unused are removed. Names on the candidate list that it does not report (for example a name used in a type comment or re-exported) stay.
2. Remove `_pending_stow_pose` and `stow_pose_for_current_wind` after `grep` confirms no references, including tests.
3. In `core/connection.py`, delete the empty `elif ... "disconnected": pass` branch and simplify the nested checks in `_set_state` without changing which states and messages are emitted (3.10).
4. In `demo_history.py`, drop the unused starting value of `day_scenario` only if it is not read before its first assignment in the loop (it is assigned on the first step). If it is moved into `BackfillJob` for 1.1, the initial value is simply not carried over.
5. In Pico `wifi.connect`, remove the `wdt` parameter and update the one call site in `main.py`. The watchdog stays off by default (3.10).
6. Run the full test suites and `check_micropython.py` afterward.

**1.11 Documentation (both)**

1. **Module docstrings**: Add a one-to-three sentence docstring at the top of every Python module in `solar_app`, `tests`, `scripts`, and every Pico module. Use plain, short sentences in American English. On the Pico, the existing top comment becomes a docstring. Docstrings cost a little RAM on a microcontroller, so each Pico docstring is kept to one or two lines. `mpy-cross` strips nothing automatically, so `check_micropython.py` also runs after this change.
2. **Public symbols**: Use pyflakes-adjacent checking with a small throwaway `ast` script (not committed) that lists public classes, functions, and methods without docstrings. Add short docstrings for those.
3. **`docs/developer-guide.md`** (new) with these sections:
   - Layout of `solar_app` (`core`, `devices`, `services`, `ui`) and of the Pico files.
   - Data flow: `DeviceClient` (HTTP, simulated) to `ConnectionManager` (worker thread, poll and commands) to `AppController` (signals) to tabs.
   - How to add a tab, a setting (model, store, UI, default, migration), and a device capability (status field, client method, capability flag).
   - Threading rules (worker thread, UI thread, the weather fetcher lock, `Storage` is used from the UI thread only).
   - How to run tests: App `python -m pytest tests -q`; Pico `python -m pytest tests -q -p no:qt`; `python tools/check_micropython.py`.
   - Pico section: module roles, MicroPython constraints, flash-write policy from 1.7, and the request limit from 1.9.
4. **Accuracy review**: Read `README.md`, `docs/pico-api.md`, `docs/tracking-strategy.md`, and the Pico `README.md` against the code. Fix mismatches, including the new 400 response for a bad `Content-Length`, the shared body limit, and the save policy.

## Testing Strategy

### Validation Approach

Two phases. First, write the new tests and run them on the unfixed code to confirm each one fails for the expected reason. Second, apply each fix and confirm the new tests pass and the existing 126 App tests and 42 Pico tests still pass. `check_micropython.py` runs after every Pico change.

Commands (Windows, venv python `%USERPROFILE%\SolarController\venv\Scripts\python.exe`):
- App Code: `python -m pytest tests -q`
- Pico Code: `python -m pytest tests -q -p no:qt` and `python tools/check_micropython.py`

### Exploratory Bug Condition Checking

**Goal**: Show the defects on unfixed code and confirm or refute the root causes.

**Test Plan**: One small test per defect that encodes the expected behavior. Run on unfixed code and record the failure.

**Test Cases**:
1. **Backfill progress/responsiveness**: Run the Stats tab backfill with a `QTimer` probe that fires every 10 ms. Assert that the probe fires during generation and that `setValue` is called with increasing values (fails: the probe never fires).
2. **Close with auto, unreachable device**: Use a fake device whose `set_mode` sleeps or raises. Assert `closeEvent` does not call `device.set_mode` on the UI thread and shows a warning on failure (fails: direct call).
3. **Fetch no final sleep**: Patch `time.sleep` and a session that always fails. Assert `sleep` is called `retries` times (fails: called `retries + 1` times).
4. **parse_forecast microseconds**: A snapshot timestamp with `microsecond=250000` and a row at the top of the hour is kept (fails).
5. **Fetcher race**: Use a service stub that blocks on an event. Hammer `fetch` from two threads with a barrier. Assert the last requested place is eventually fetched and at most one fetch runs at a time (may fail intermittently on unfixed code).
6. **Override grace rule**: After `set_manual` with telemetry still `AUTO`, `override_running()` is true. It is false after `cancel_override` plus grace expiry (fails: method missing).
7. **Pico debounce**: Send 20 `/api/position` commands with a fake clock advancing 0.1 s each and a counting `Store`. Assert writes are at most 1 per interval (fails: 20 writes).
8. **Pico stow immediate**: After a debounced position, `/api/stow` writes at once with `mode == "stow"` (passes before and after, guards the fix).
9. **no_clock aliasing**: Run `step` with no clock, set the clock, and call `status()` before the next evaluation. Assert no `no_clock` (fails).
10. **Server limits**: `Content-Length: abc` returns 400 (fails: 413). A 3000-byte body returns 413 from one shared limit (fails: the message comes from the panel). An `EOFError` during `readexactly` prints nothing (fails).

**Expected Counterexamples**:
- The UI probe never fires during backfill, `set_mode` runs on the UI thread, `sleep` is called one extra time, and the Pico writes flash once per command.
- If a test passes on unfixed code when it should fail (for example the fetcher race), keep it as a regression guard and record that the race is timing-dependent.

### Fix Checking

**Goal**: For every input where a bug condition holds, the fixed code gives the expected behavior.

**Pseudocode:**
```
FOR ALL input WHERE isBugCondition_N(input) DO
  result := fixed(input)
  ASSERT expectedBehavior_N(result)
END FOR
```

### Preservation Checking

**Goal**: For every input where no bug condition holds, the fixed code behaves like the original.

**Pseudocode:**
```
FOR ALL input WHERE NOT isBugCondition_N(input) DO
  ASSERT original(input) = fixed(input)
END FOR
```

**Testing Approach**: Property-based testing fits preservation where the input space is large (backfill parameters, position sequences, request bodies). The project does not list a property-based library, so first check the venv for `hypothesis`. If it is missing, use seeded `random` loops inside ordinary pytest tests, with fixed seeds for repeatability. Do not add a new dependency without asking.

**Test Plan**: Capture golden outputs from the unfixed code before each change (backfill rows for a fixed seed, a weather snapshot from a recorded JSON, Pico JSON for each endpoint), then assert equality after the fix.

**Test Cases**:
1. **Backfill rows**: Rows from `backfill` (sliced) equal the golden rows for the same seed, step, and days, for several slice sizes (1, 7, 200, larger than total).
2. **Close paths**: Demo mode, non-manual, "Close and leave it", and "Cancel" behave as before.
3. **Weather success and cache**: A successful first or last attempt returns the same snapshot and writes the cache. The 24-row window is unchanged for whole-hour timestamps.
4. **Location change during fetch**: Newest place is fetched afterward. Stale answers are ignored.
5. **Override flows**: Start, extend, shorten, set-time, cancel, expiry, and Pico-started overrides show the same banners and remaining times.
6. **Statistics**: `rolling_summary` and `prune` return the same numbers on a fixed data set.
7. **Pico endpoints**: Same JSON for position, mode, stow, reset_bias, and config. A stow persists across constructing a new `Panel` from the same `Store`. The last debounced pose is restored after the next periodic save.
8. **Parity**: `test_parity_with_app.py` passes unchanged.
9. **Server**: `GET /`, `GET /api/status`, and valid POST bodies return the same status and body.
10. **Connection states**: `connecting`, `connected`, and `disconnected` after two failed polls are unchanged.

### Unit Tests

- `BackfillJob.run_slice` returns `False` until done, calls `progress` with increasing `(done, total)`, and calls `flush` once at the end.
- `_WeatherFetcher` lock: a request made while busy is stored and fetched once after completion. Identical requests do not refetch.
- `override_running()` in each of four states: none, app-started during grace, app-started with `MANUAL` telemetry, Pico-started.
- `Storage.latest_power()` with no rows, one row, and several rows.
- `Panel._save` debounce: within interval (no write, dirty set), after interval (write), `force` (write).
- `Panel.step` without a clock: `tracker.last_reason.values` has no `no_clock`, while `panel.reason.values` has it.
- `HttpServer._serve`: bad, negative, and oversized `Content-Length`, exactly `MAX_BODY` (accepted), and `MAX_BODY + 1` (413), using in-memory fake reader and writer objects.
- A docstring check (throwaway script, or a small test) that every module has a docstring.

### Property-Based Tests

- For random slice sizes and seeds, sliced backfill rows equal single-call rows (1.1, 3.1).
- For random command sequences (position, auto, stow, reset_bias, config) with a random clock, the final stored `state.json` equals the state the original code would have stored once the periodic save has run, and stow always persists immediately (1.7, 3.7).
- For random Content-Length strings and body sizes, the status is 400 for non-integers, 413 above `MAX_BODY`, and otherwise the same as `panel.handle` (1.9, 3.9).
- For random fetch/complete interleavings of the fetcher with a fake service, the last requested place is always fetched and there is never more than one running fetch (1.4, 3.4).

### Integration Tests

- Offscreen Qt test (`QT_QPA_PLATFORM=offscreen` as the existing UI tests use): click "Generate 14 days of demo history", pump the event loop, and assert the dialog value reaches the maximum, the row count equals the golden count, the button is enabled again, and the label shows "Added N demo samples".
- Offscreen Qt test: real mode, manual telemetry, fake device that fails. Choose "Return to automatic, then close" and assert the warning appears and that "Close anyway" closes the window.
- Full Pico flow: build `Panel` with `Store` on a temporary file and `HttpServer` with fake streams. Send a burst of position requests, then stow, then reboot (new `Panel` from the same file), and assert the restored pose and mode.
- Final gate: 126 + new App tests pass, 42 + new Pico tests pass, `check_micropython.py` compiles all 12 files, and `pyflakes` reports no unused imports or names in the files on the 1.10 list.
