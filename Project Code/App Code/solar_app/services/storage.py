"""SQLite history of power samples, plus the statistics queries built on it."""
from __future__ import annotations

import csv
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from ..core.models import Telemetry

MIN_RECORD_INTERVAL_S = 10.0     # do not store more often than this (telemetry time)
MAX_SAMPLE_INTERVAL_S = 3600.0   # gaps longer than this are not counted as energy


@dataclass
class DayEnergy:
    day: str                       # YYYY-MM-DD (local day)
    tracked_wh: float
    comparison_wh: Optional[float]


class Storage:
    def __init__(self, path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        if self.path != ":memory:":
            self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("""CREATE TABLE IF NOT EXISTS samples (
            ts REAL PRIMARY KEY, interval_s REAL NOT NULL, power_w REAL NOT NULL,
            voltage_v REAL, current_a REAL, comparison_w REAL,
            pan REAL, tilt REAL, mode TEXT)""")
        self.db.commit()
        self._last_ts: Optional[float] = None
        self._pending = 0
        self._last_commit = time.monotonic()
        row = self.db.execute("SELECT MAX(ts) FROM samples").fetchone()
        if row and row[0] is not None:
            self._last_ts = row[0]

    # ----------------------------------------------------------------- writes
    def record(self, tel: Telemetry) -> bool:
        ts = tel.timestamp.timestamp()
        if self._last_ts is not None:
            gap = ts - self._last_ts
            if 0 <= gap < MIN_RECORD_INTERVAL_S:
                return False
            if gap < 0:
                # clock jumped backwards (demo time jump): start a new run, count one nominal interval
                gap = MIN_RECORD_INTERVAL_S
            interval = min(gap, MAX_SAMPLE_INTERVAL_S)
        else:
            interval = MIN_RECORD_INTERVAL_S
        self.insert(ts, interval, tel.power_w, tel.voltage_v, tel.current_a,
                    tel.comparison_power_w, tel.pan, tel.tilt, tel.mode.value)
        return True

    def insert(self, ts, interval_s, power_w, voltage_v=None, current_a=None,
               comparison_w=None, pan=None, tilt=None, mode=None) -> None:
        self.db.execute("INSERT OR REPLACE INTO samples VALUES (?,?,?,?,?,?,?,?,?)",
                        (ts, interval_s, power_w, voltage_v, current_a, comparison_w, pan, tilt, mode))
        self._last_ts = ts
        self._pending += 1
        if self._pending >= 200 or time.monotonic() - self._last_commit > 5.0:
            self.flush()

    def flush(self) -> None:
        self.db.commit()
        self._pending = 0
        self._last_commit = time.monotonic()

    def clear(self) -> None:
        self.db.execute("DELETE FROM samples")
        self.flush()
        self._last_ts = None

    def prune(self, retention_days: int, now_ts: Optional[float] = None) -> int:
        now_ts = now_ts if now_ts is not None else time.time()
        cur = self.db.execute("DELETE FROM samples WHERE ts < ?", (now_ts - retention_days * 86400.0,))
        self.flush()
        return cur.rowcount

    def close(self) -> None:
        self.flush()
        self.db.close()

    # ------------------------------------------------------------------ reads
    def count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM samples").fetchone()[0]

    def latest_ts(self) -> Optional[float]:
        return self._last_ts

    def average_power(self, start_ts: float, end_ts: float) -> Optional[float]:
        """Time-weighted average power (W) over a window, or None with no data."""
        self.db.commit()
        row = self.db.execute(
            "SELECT SUM(power_w*interval_s), SUM(interval_s) FROM samples WHERE ts>? AND ts<=?",
            (start_ts, end_ts)).fetchone()
        if not row or not row[1]:
            return None
        return row[0] / row[1]

    def energy_wh(self, start_ts: float, end_ts: float) -> Tuple[float, Optional[float]]:
        self.db.commit()
        row = self.db.execute(
            "SELECT SUM(power_w*interval_s), SUM(comparison_w*interval_s), COUNT(comparison_w) "
            "FROM samples WHERE ts>? AND ts<=?", (start_ts, end_ts)).fetchone()
        tracked = (row[0] or 0.0) / 3600.0
        comp = (row[1] / 3600.0) if row and row[2] else None
        return tracked, comp

    def daily_energy(self, start_ts: float, end_ts: float, tz_offset_s: float) -> List[DayEnergy]:
        self.db.commit()
        rows = self.db.execute(
            "SELECT strftime('%Y-%m-%d', ts + ?, 'unixepoch') AS day, "
            "SUM(power_w*interval_s)/3600.0, SUM(comparison_w*interval_s)/3600.0, COUNT(comparison_w) "
            "FROM samples WHERE ts>? AND ts<=? GROUP BY day ORDER BY day",
            (tz_offset_s, start_ts, end_ts)).fetchall()
        return [DayEnergy(r[0], r[1] or 0.0, r[2] if r[3] else None) for r in rows]

    def series(self, start_ts: float, end_ts: float, max_points: int = 600):
        """Downsampled series: list of (ts, avg_power, avg_comparison_or_None)."""
        self.db.commit()
        span = max(1.0, end_ts - start_ts)
        bucket = max(MIN_RECORD_INTERVAL_S, span / max_points)
        rows = self.db.execute(
            "SELECT CAST(ts/? AS INTEGER) AS b, AVG(ts), AVG(power_w), AVG(comparison_w) "
            "FROM samples WHERE ts>? AND ts<=? GROUP BY b ORDER BY b",
            (bucket, start_ts, end_ts)).fetchall()
        return [(r[1], r[2], r[3]) for r in rows]

    def export_csv(self, path, start_ts: Optional[float] = None, end_ts: Optional[float] = None) -> int:
        self.db.commit()
        start_ts = -1e18 if start_ts is None else start_ts
        end_ts = 1e18 if end_ts is None else end_ts
        rows = self.db.execute(
            "SELECT ts, power_w, voltage_v, current_a, comparison_w, pan, tilt, mode "
            "FROM samples WHERE ts>=? AND ts<=? ORDER BY ts", (start_ts, end_ts)).fetchall()
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["timestamp_utc", "power_w", "voltage_v", "current_a",
                        "comparison_power_w", "pan_deg", "tilt_deg", "mode"])
            for r in rows:
                stamp = datetime.fromtimestamp(r[0], tz=timezone.utc).isoformat(timespec="seconds")
                w.writerow([stamp] + ["" if v is None else v for v in r[1:]])
        return len(rows)


def local_tz_offset_s(ts: Optional[float] = None) -> float:
    dt = datetime.fromtimestamp(ts if ts is not None else time.time()).astimezone()
    return dt.utcoffset().total_seconds()


def rolling_summary(storage: Storage, now_ts: float, tz_offset_s: float) -> Dict[str, Optional[float]]:
    """Averages used by the Statistics tab: now, 5 min, 1 hour, today (W) and today's Wh."""
    last = storage.db.execute(
        "SELECT power_w FROM samples WHERE ts<=? ORDER BY ts DESC LIMIT 1", (now_ts,)).fetchone()
    day_start = ((now_ts + tz_offset_s) // 86400) * 86400 - tz_offset_s
    wh, comp_wh = storage.energy_wh(day_start, now_ts)
    return {
        "now_w": last[0] if last else None,
        "avg_5min_w": storage.average_power(now_ts - 300, now_ts),
        "avg_1h_w": storage.average_power(now_ts - 3600, now_ts),
        "avg_today_w": storage.average_power(day_start, now_ts),
        "today_wh": wh,
        "today_comparison_wh": comp_wh,
    }
