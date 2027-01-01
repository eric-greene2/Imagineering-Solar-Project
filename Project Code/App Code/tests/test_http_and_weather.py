import json

import pytest
import requests

from solar_app.core.models import DeviceMode, Pose
from solar_app.devices import mock_server
from solar_app.devices.base import DeviceError
from solar_app.devices.http_device import HttpDevice
from solar_app.devices.simulated import SimulatedDevice, SimWorld
from solar_app.services import weather as wx

RECORDED = {
    "current": {"time": "2024-06-20T15:00", "temperature_2m": 24.1, "precipitation": 0.0,
                "weather_code": 2, "cloud_cover": 40, "wind_speed_10m": 18.5, "wind_direction_10m": 250,
                "wind_gusts_10m": 33.2, "is_day": 1, "shortwave_radiation": 640.0},
    "hourly": {"time": ["2024-06-20T14:00", "2024-06-20T15:00", "2024-06-20T16:00"],
               "temperature_2m": [23, 24, 25], "precipitation": [0, 0, None], "weather_code": [1, 2, 95],
               "cloud_cover": [10, 40, 90], "wind_speed_10m": [15, 18, 30], "wind_gusts_10m": [25, 33, 70],
               "wind_direction_10m": [240, 250, 260]},
}


def test_parse_recorded_forecast():
    snap = wx.parse_forecast(RECORDED)
    assert snap.wind_gust_kmh == 33.2 and snap.wind_direction_deg == 250
    assert len(snap.forecast) == 2 and snap.forecast[0]["time"].startswith("2024-06-20T15")
    assert snap.forecast[1]["weather_code"] == 95 and snap.forecast[1]["precipitation_mm"] == 0.0
    assert wx.describe_code(96) == "Thunderstorm with hail" and wx.compass(250) == "WSW"


def test_parse_bad_response_raises():
    with pytest.raises(wx.WeatherError):
        wx.parse_forecast({"nope": 1})


class FakeSession:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), 0

    def get(self, url, params=None, timeout=None):
        self.calls += 1
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


class FakeResp:
    def __init__(self, data, status=200):
        self.data, self.status = data, status
        self.status_code = status

    def raise_for_status(self):
        if self.status >= 400:
            raise requests.HTTPError("boom")

    def json(self):
        return self.data


def test_weather_service_retries_caches_and_reports_offline(tmp_path, monkeypatch):
    monkeypatch.setattr(wx.time, "sleep", lambda s: None)
    cache = tmp_path / "wx.json"
    svc = wx.WeatherService(cache, FakeSession([requests.ConnectionError("down"), FakeResp(RECORDED)]))
    snap = svc.fetch(42.0, -71.0)
    assert snap.wind_speed_kmh == 18.5 and cache.exists()
    # new service, offline: cached value available, fetch raises
    svc2 = wx.WeatherService(cache, FakeSession([requests.ConnectionError("x")] * 3))
    assert svc2.last_snapshot is not None and svc2.last_snapshot.source == "cached"
    with pytest.raises(wx.WeatherError):
        svc2.fetch(42.0, -71.0)
    assert svc2.last_error


def test_geocode_parses_results():
    data = {"results": [{"name": "Boston", "admin1": "Massachusetts", "country": "United States",
                         "latitude": 42.36, "longitude": -71.06}]}
    svc = wx.WeatherService(None, FakeSession([FakeResp(data)]))
    res = svc.geocode("Boston")
    assert res[0]["name"] == "Boston, Massachusetts, United States" and res[0]["latitude"] == 42.36
    assert svc.geocode("  ") == []


@pytest.fixture()
def server():
    dev = SimulatedDevice(world=SimWorld(speed=60.0))
    srv, thread, dev = mock_server.start(dev)
    yield srv, dev
    srv.shutdown()


def test_http_device_end_to_end(server):
    srv, dev = server
    client = HttpDevice("127.0.0.1", srv.server_address[1])
    tel = client.get_telemetry()
    assert tel.mode == DeviceMode.AUTO and "comparison_panel" in client.capabilities()
    client.set_position(33, 77)
    assert dev.mode == DeviceMode.MANUAL
    client.stow(Pose(5, 90))
    assert dev.mode == DeviceMode.STOW
    client.set_mode(DeviceMode.AUTO)
    assert dev.mode == DeviceMode.AUTO


def test_http_device_errors(server):
    srv, _ = server
    bad = HttpDevice("127.0.0.1", 1, timeout_s=0.3)       # nothing listens there
    with pytest.raises(DeviceError):
        bad.get_telemetry()
    client = HttpDevice("127.0.0.1", srv.server_address[1])
    with pytest.raises(DeviceError):
        client._request("GET", "/api/missing")

    class WrongVersion:
        def request(self, *a, **k):
            return FakeResp({"api_version": 99})
        def close(self): pass
    with pytest.raises(DeviceError):
        HttpDevice("x", 1, session=WrongVersion()).get_telemetry()
