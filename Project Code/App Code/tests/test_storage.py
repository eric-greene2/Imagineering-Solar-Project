import csv
from datetime import datetime, timezone

import pytest

from solar_app.core.models import Calibration
from solar_app.services.demo_history import backfill
from solar_app.services.storage import Storage, rolling_summary


def make_storage():
    return Storage(":memory:")


def test_energy_and_averages():
    s = make_storage()
    base = 1_700_000_000.0
    for i in range(1, 361):                         # 1 hour at 10 s, constant 2 W / 1 W comparison
        s.insert(base + i * 10, 10.0, 2.0, 12.0, 0.17, 1.0)
    wh, comp = s.energy_wh(base, base + 3600)
    assert wh == pytest.approx(2.0, rel=1e-6)
    assert comp == pytest.approx(1.0, rel=1e-6)
    assert s.average_power(base, base + 3600) == pytest.approx(2.0)
    summary = rolling_summary(s, base + 3600, 0.0)
    assert summary["now_w"] == 2.0 and summary["avg_5min_w"] == pytest.approx(2.0)
    assert summary["avg_1h_w"] == pytest.approx(2.0)


def test_no_data_returns_none():
    s = make_storage()
    assert s.average_power(0, 100) is None
    assert s.daily_energy(0, 1e9, 0.0) == []


def test_daily_energy_groups_by_local_day():
    s = make_storage()
    day1 = datetime(2024, 6, 20, 12, tzinfo=timezone.utc).timestamp()
    day2 = datetime(2024, 6, 21, 12, tzinfo=timezone.utc).timestamp()
    s.insert(day1, 3600.0, 1.0, comparison_w=0.5)
    s.insert(day2, 3600.0, 2.0, comparison_w=1.0)
    days = s.daily_energy(day1 - 86400, day2 + 1, 0.0)
    assert [d.day for d in days] == ["2024-06-20", "2024-06-21"]
    assert days[0].tracked_wh == pytest.approx(1.0) and days[1].tracked_wh == pytest.approx(2.0)
    assert days[1].comparison_wh == pytest.approx(1.0)


def test_record_throttles_and_handles_time_going_backwards():
    from tests.test_simulated_device import make, run_hours
    dev, world, clock, p = make(speed=1.0)
    try:
        s = make_storage()
        tel = run_hours(dev, world, clock, 60 / 3600.0)   # 60 polls, 1 s apart
        stored = sum(1 for t in tel if s.record(t))
        assert 5 <= stored <= 7                            # about one per 10 s
        earlier = tel[0]
        earlier.timestamp = tel[0].timestamp.replace(year=2020)
        assert s.record(earlier) is True                   # backwards jump is accepted
    finally:
        p.stop()


def test_csv_export(tmp_path):
    s = make_storage()
    s.insert(1_700_000_000.0, 10.0, 2.5, 12.0, 0.2, 1.1, 45.0, 90.0, "auto")
    s.insert(1_700_000_010.0, 10.0, 2.6, 12.0, 0.2, None, 46.0, 90.0, "auto")
    out = tmp_path / "x.csv"
    assert s.export_csv(out) == 2
    rows = list(csv.reader(open(out, encoding="utf-8")))
    assert rows[0][0] == "timestamp_utc" and len(rows) == 3
    assert rows[2][4] == ""


def test_prune_removes_old_rows():
    s = make_storage()
    now = 1_700_000_000.0
    s.insert(now - 400 * 86400, 10.0, 1.0)
    s.insert(now - 10, 10.0, 1.0)
    assert s.prune(365, now) == 1
    assert s.count() == 1


def test_backfill_produces_daily_energy_with_tracker_beating_fixed_panel():
    s = make_storage()
    end = datetime(2024, 6, 20, 0, 0, tzinfo=timezone.utc)
    rows = backfill(s, end, days=3, latitude=42.36, longitude=-71.06, calibration=Calibration(), step_s=120.0)
    assert rows > 3 * 600
    days = s.daily_energy(end.timestamp() - 4 * 86400, end.timestamp(), 0.0)
    assert len(days) >= 3
    assert all(d.tracked_wh >= 0 for d in days)
    assert sum(d.tracked_wh for d in days) > 5.0
