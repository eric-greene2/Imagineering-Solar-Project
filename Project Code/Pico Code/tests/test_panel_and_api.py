"""Panel behaviour and the HTTP API, including the desktop app's real client talking to the firmware."""
import asyncio
import json
import threading
import time
from datetime import datetime, timezone

import pytest

import compat
import sunpos
from conftest import FakeI2C, MemStore, make_config

NOON_BOSTON = int(datetime(2026, 6, 21, 16, 40, tzinfo=timezone.utc).timestamp())
NIGHT_BOSTON = int(datetime(2026, 6, 22, 4, 0, tzinfo=timezone.utc).timestamp())


def run_for(r, seconds, step=1.0):
    for _ in range(int(seconds / step)):
        r.clock.advance(step)
        r.panel.step()


def post(panel, path, data):
    return panel.handle("POST", path, json.dumps(data).encode())


def test_status_matches_app_telemetry_format(rig):
    from solar_app.core.models import Telemetry
    r = rig()
    run_for(r, 3)
    code, st = r.panel.handle("GET", "/api/status", b"")
    assert code == 200 and st["api_version"] == 1
    t = Telemetry.from_dict(json.loads(json.dumps(st)))
    assert t.voltage_v == pytest.approx(10.0, abs=0.01) and t.current_a == pytest.approx(0.25, abs=0.001)
    assert t.power_w == pytest.approx(2.5, rel=0.01)
    assert t.comparison_power_w is None
    assert "timestamp" not in st and st["clock"] is None          # clock not set yet


def test_app_config_sets_clock_location_and_calibration(rig, clock_reset):
    r = rig()
    code, _ = post(r.panel, "/api/config", {"latitude": 39.013, "longitude": -114.123, "unix_time": NOON_BOSTON,
                                           "calibration": {"base_heading_deg": 100.0, "tilt_sign": -1}})
    assert code == 200
    assert compat.clock_is_set() and abs(compat.unix_time() - NOON_BOSTON) < 3
    assert r.panel.latitude == 39.013 and r.panel.cal["base_heading_deg"] == 100.0 and r.panel.cal["tilt_sign"] == -1
    assert r.store.data["latitude"] == 39.013 and r.store.data["calibration"]["base_heading_deg"] == 100.0
    st = r.panel.status()
    assert st["timestamp"].startswith("2026-06-21T16:40") and st["clock"] == "app"


@pytest.mark.parametrize("body,code", [
    ({"pan": "x", "tilt": 1}, 400), ({"tilt": 1}, 400), ({"pan": True, "tilt": 1}, 400),
])
def test_bad_position_requests_are_rejected(rig, body, code):
    r = rig()
    assert post(r.panel, "/api/position", body)[0] == code
    assert r.panel.mode == "auto"


def test_other_bad_requests(rig):
    p = rig().panel
    assert p.handle("POST", "/api/position", b"{not json")[0] == 400
    assert p.handle("POST", "/api/position", b"[1,2]")[0] == 400
    assert p.handle("GET", "/api/nothing", b"")[0] == 404
    assert p.handle("PUT", "/api/status", b"")[0] == 405
    assert post(p, "/api/mode", {"mode": "manual"})[0] == 400
    assert post(p, "/api/config", {"latitude": 95, "longitude": 0})[0] == 400
    assert post(p, "/api/config", {"calibration": {"pan_min": 100, "pan_max": 50}})[0] == 400
    assert p.handle("POST", "/api/position", b"x" * 5000)[0] == 413


def test_manual_position_is_clamped_and_reached_in_sequence(rig):
    """The two servos must arrive one after the other, never at the same time."""
    r = rig()
    run_for(r, 2)
    start_pan, start_tilt = r.panel.pose()
    assert post(r.panel, "/api/position", {"pan": 250, "tilt": -20})[0] == 200
    assert r.panel.target() == (180.0, 0.0) and r.panel.mode == "manual"
    # Override the boot-settle so the test isn't waiting 2 s of sim time for each servo's first pulse.
    r.panel._boot_settle_ms = 0
    r.panel._servo_wait_until = 0   # clear any wait set during run_for (the boot settle from the base servo)

    # Let the servos run in 50 ms slices. At every step, at most one servo should be moving.
    import compat
    clock_ms = r.clock.ms
    for _ in range(2000):    # 2000 × 50 ms = 100 s; 2×180 deg at 30 dps + settle time fits in this
        before = r.panel.pose()
        r.clock.advance(0.05)
        r.panel.drive_servos(0.05, r.clock.ms)
        after = r.panel.pose()
        pan_moved = abs(after[0] - before[0]) > 0.01
        tilt_moved = abs(after[1] - before[1]) > 0.01
        assert not (pan_moved and tilt_moved), "both servos moved in the same 50 ms step"
        if after == (180.0, 0.0):
            break
    else:
        raise AssertionError("servos did not reach (180, 0) in 2000 steps; last pose: %s" % str(after))

    assert r.panel.status()["tracker_state"] == "manual"


def test_stow_survives_a_reboot_until_the_app_says_auto(rig):
    store = MemStore()
    r = rig(store=store)
    post(r.panel, "/api/stow", {"pan": 45, "tilt": 90})
    run_for(r, 10)
    assert r.panel.mode == "stow"
    r2 = rig(store=store)                               # power cut, reboot
    assert r2.panel.mode == "stow" and r2.panel.pose() == (45.0, 90.0)
    run_for(r2, 120)
    assert r2.panel.pose() == (45.0, 90.0) and r2.panel.status()["tracker_state"] == "stowed"
    post(r2.panel, "/api/mode", {"mode": "auto"})
    assert r2.panel.mode == "auto"
    r3 = rig(store=store)
    assert r3.panel.mode == "auto"


def test_manual_mode_does_not_survive_a_reboot(rig):
    store = MemStore()
    r = rig(store=store)
    post(r.panel, "/api/position", {"pan": 30, "tilt": 120})
    assert rig(store=store).panel.mode == "auto"


def test_tracks_the_calculated_sun_when_the_clock_is_set(rig, clock_reset):
    r = rig()
    compat.set_clock(NOON_BOSTON)
    r.adc_l.level = r.adc_r.level = 0.5                  # bright, balanced
    run_for(r, 200)
    az, el = sunpos.sun_position(compat.unix_time(), r.panel.latitude, r.panel.longitude)
    paz, pel = sunpos.pose_to_direction(r.panel.pose()[0], r.panel.pose()[1], r.panel.cal)
    assert abs((paz - az + 180) % 360 - 180) < 3 and abs(pel - el) < 3
    assert r.panel.status()["tracker_state"] in ("tracking", "hold_deadband", "hold_rate_limit")


def test_parks_at_night(rig, clock_reset):
    r = rig()
    compat.set_clock(NIGHT_BOSTON)
    run_for(r, 100)
    assert r.panel.status()["tracker_state"] == "parked_night"
    assert r.panel.target() == pytest.approx(r.panel.park_pose())


def test_without_a_clock_it_steers_by_the_sensors_only(rig, clock_reset):
    r = rig()
    r.adc_l.level, r.adc_r.level = 0.2, 0.5               # right side much brighter
    run_for(r, 600)
    st = r.panel.status()
    assert st["tracker_values"].get("no_clock") == 1
    assert r.panel.target()[0] > 90.0                     # moved toward the brighter side
    assert r.panel.tracker.bias_deg == 0.0                # never learns an offset without a clock


def test_missing_or_failing_power_monitor_is_reported_not_fatal(rig):
    r = rig(power=False)
    run_for(r, 2)
    assert "power_monitor" in r.panel.status()["errors"] and r.panel.status()["power_w"] == 0
    i2c = FakeI2C()
    r2 = rig(i2c=i2c)
    run_for(r2, 2)
    i2c.present = False
    run_for(r2, 2)
    assert "not responding" in r2.panel.status()["errors"]["power_monitor"]
    i2c.present = True
    run_for(r2, 12)                                        # retried after 10 s
    assert "power_monitor" not in r2.panel.status()["errors"] and r2.panel.status()["power_w"] > 0


def test_reset_bias_and_persisted_bias(rig):
    store = MemStore({"bias_deg": 7.5})
    r = rig(store=store)
    assert r.panel.tracker.bias_deg == 7.5
    post(r.panel, "/api/reset_bias", {})
    assert r.panel.tracker.bias_deg == 0.0 and store.data["bias_deg"] == 0.0


def test_store_file_round_trip(tmp_path):
    from store import Store
    s = Store(str(tmp_path / "state.json"))
    s.update(mode="stow", stow_pose=[1, 2])
    assert Store(str(tmp_path / "state.json")).get("stow_pose") == [1, 2]
    (tmp_path / "bad.json").write_text("{oops")
    assert Store(str(tmp_path / "bad.json")).data == {}


# ------------------------------------------------------------ real HTTP, app client

@pytest.fixture()
def http_panel(rig):
    from server import HttpServer
    r = rig()
    run_for(r, 2)
    loop = asyncio.new_event_loop()
    srv = HttpServer(r.panel, port=0, host="127.0.0.1")
    server = loop.run_until_complete(srv.start())
    port = server.sockets[0].getsockname()[1]
    t = threading.Thread(target=loop.run_forever, daemon=True)
    t.start()
    yield r, port

    async def close():
        server.close()
        await server.wait_closed()
    asyncio.run_coroutine_threadsafe(close(), loop).result(3)
    loop.call_soon_threadsafe(loop.stop)
    t.join(2)
    loop.close()


def test_desktop_app_client_works_against_the_firmware(http_panel, clock_reset):
    from solar_app.core.models import DeviceMode, Pose
    from solar_app.devices.http_device import HttpDevice
    r, port = http_panel
    dev = HttpDevice("127.0.0.1", port, timeout_s=3)
    tel = dev.get_telemetry()
    assert tel.mode == DeviceMode.AUTO and tel.firmware.startswith("pico")
    dev.push_config({"latitude": 42.36, "longitude": -71.06, "unix_time": NOON_BOSTON,
                     "calibration": {"base_heading_deg": 90.0}})
    assert compat.clock_is_set()
    dev.set_position(33, 77)
    assert r.panel.mode == "manual" and r.panel.target() == (33.0, 77.0)
    dev.stow(Pose(10, 90))
    assert r.panel.mode == "stow"
    dev.set_mode(DeviceMode.AUTO)
    assert r.panel.mode == "auto"
    dev.reset_bias()
    tel = dev.get_telemetry()
    assert tel.timestamp.year == 2026


def test_browser_page_and_http_errors(http_panel):
    import requests
    r, port = http_panel
    page = requests.get("http://127.0.0.1:%d/" % port, timeout=3)
    assert page.status_code == 200 and "Solar panel" in page.text and "text/html" in page.headers["Content-Type"]
    bad = requests.post("http://127.0.0.1:%d/api/position" % port, data=b"nope", timeout=3)
    assert bad.status_code == 400 and "error" in bad.json()
    missing = requests.get("http://127.0.0.1:%d/api/zzz" % port, timeout=3)
    assert missing.status_code == 404
