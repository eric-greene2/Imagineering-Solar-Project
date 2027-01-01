"""Generate believable past days of data for demo mode."""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from ..core.models import Calibration
from ..devices.simulated import SimulatedDevice, SimWorld
from .storage import Storage

DAY_MIX = ["clear", "clear", "broken", "overcast", "clear", "broken", "clear"]


def backfill(storage: Storage, end: datetime, days: int, latitude: float, longitude: float,
             calibration: Optional[Calibration] = None, step_s: float = 60.0,
             mount_offset_deg: float = 3.0, seed: int = 11,
             progress: Optional[Callable[[int, int], None]] = None) -> int:
    """Simulate ``days`` full days ending at ``end`` and store one sample per ``step_s``.

    Returns the number of rows written. Existing rows in the range are replaced.
    """
    end = end.astimezone(timezone.utc)
    start = (end - timedelta(days=days)).replace(minute=0, second=0, microsecond=0)
    rng = random.Random(seed)
    world = SimWorld(latitude=latitude, longitude=longitude, scenario="clear", start=start, seed=seed)
    dev = SimulatedDevice(world=world, calibration=calibration, mount_offset_deg=mount_offset_deg, seed=seed)
    total_steps = int((end - start).total_seconds() / step_s)
    day_scenario = "clear"
    last_day = None
    rows = 0
    for i in range(total_steps):
        day = world.sim_time.date()
        if day != last_day:
            day_scenario = rng.choice(DAY_MIX)
            world.scenario = day_scenario
            last_day = day
        dev.advance_sim(step_s)
        tel = dev.snapshot()
        storage.insert(tel.timestamp.timestamp(), step_s, tel.power_w, tel.voltage_v, tel.current_a,
                       tel.comparison_power_w, tel.pan, tel.tilt, tel.mode.value)
        rows += 1
        if progress and i % 1440 == 0:
            progress(i, total_steps)
    storage.flush()
    return rows
