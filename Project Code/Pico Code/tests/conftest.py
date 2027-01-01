"""Run the firmware on a PC with fake hardware. Usage (from Pico Code): python -m pytest tests"""
import pathlib
import sys
import types

import pytest

PICO = pathlib.Path(__file__).resolve().parents[1]
APP = PICO.parent / "App Code"
for p in (str(PICO), str(APP)):
    if p not in sys.path:
        sys.path.insert(0, p)

import config as real_config  # noqa: E402


class FakePWM:
    def __init__(self):
        self.f = None
        self.duty = None

    def freq(self, f):
        self.f = f

    def duty_u16(self, d):
        self.duty = d


class FakeADC:
    def __init__(self, level=0.3):
        self.level = level            # 0..1 of full ADC range

    def read_u16(self):
        return int(max(0.0, min(1.0, self.level)) * 65535)


class FakeI2C:
    """Register model of an INA219 with a load: set volts/amps, read what the chip would report."""

    def __init__(self, address=0x40, volts=10.0, amps=0.25, shunt=0.1):
        self.address = address
        self.regs = {0: 0x399F, 1: 0, 2: 0, 3: 0, 4: 0, 5: 0}
        self.volts, self.amps, self.shunt = volts, amps, shunt
        self.present = True
        self.writes = []

    def _update(self):
        shunt_v = self.amps * self.shunt
        self.regs[1] = int(round(shunt_v / 0.00001)) & 0xFFFF
        bus = int(self.volts / 0.004) << 3 | 0x02
        self.regs[2] = bus & 0xFFFF
        cal = self.regs[5]
        if cal:
            lsb = 0.04096 / (cal * self.shunt)
            self.regs[4] = int(round(self.amps / lsb)) & 0xFFFF
        else:
            self.regs[4] = 0

    def writeto_mem(self, addr, reg, data):
        if not self.present or addr != self.address:
            raise OSError(5, "EIO")
        self.regs[reg] = (data[0] << 8) | data[1]
        self.writes.append(reg)

    def readfrom_mem(self, addr, reg, n):
        if not self.present or addr != self.address:
            raise OSError(5, "EIO")
        self._update()
        v = self.regs[reg]
        return bytes(((v >> 8) & 0xFF, v & 0xFF))

    def brownout(self):
        self.regs[5] = 0


class MemStore:
    """store.Store without a file."""

    def __init__(self, data=None):
        self.data = dict(data or {})
        self.saves = 0

    def get(self, k, d=None):
        return self.data.get(k, d)

    def update(self, **values):
        self.data.update(values)
        self.saves += 1
        return True


class FakeClock:
    """compat.Monotonic driven by the test."""

    def __init__(self):
        self.ms = 0
        self._pending = 0.0

    def advance(self, s):
        self._pending += s

    def update(self):
        dt = self._pending
        self.ms += int(round(dt * 1000))
        self._pending = 0.0
        return dt

    @property
    def seconds(self):
        return self.ms // 1000


def make_config(**overrides):
    c = types.SimpleNamespace(**{k: getattr(real_config, k) for k in dir(real_config) if k.isupper()})
    c.CALIBRATION = dict(real_config.CALIBRATION)
    c.TRACKER = dict(real_config.TRACKER)
    for k, v in overrides.items():
        setattr(c, k, v)
    return c


@pytest.fixture()
def clock_reset():
    """Start each test like a Pico that just booted: clock not set (it reads 2000-01-01)."""
    import time
    import compat
    compat._offset = 946684800 - int(time.time())
    compat._set_by = None
    assert not compat.clock_is_set()
    yield compat
    compat._offset = 0
    compat._set_by = None


@pytest.fixture()
def rig(clock_reset):
    """A Panel wired to fake servos, light sensors and INA219."""
    from ina219 import INA219
    from panel import Panel
    from sensors import LightSensors
    from servo import Servo

    def build(store=None, cfg=None, i2c=None, power=True):
        cfg = cfg or make_config()
        pwm_b, pwm_t = FakePWM(), FakePWM()
        adc_l, adc_r = FakeADC(0.3), FakeADC(0.3)
        i2c = i2c or FakeI2C()
        ina = INA219(i2c, 0x40, 0.1, 0.4) if power else None
        clock = FakeClock()
        p = Panel(cfg, Servo(pwm_b, speed_dps=cfg.SERVO_SPEED_DPS), Servo(pwm_t, speed_dps=cfg.SERVO_SPEED_DPS),
                  LightSensors(adc_l, adc_r, 4, cfg.LDR_FULL_SCALE), ina, store if store is not None else MemStore(),
                  clock)
        return types.SimpleNamespace(panel=p, pwm_b=pwm_b, pwm_t=pwm_t, adc_l=adc_l, adc_r=adc_r, i2c=i2c,
                                     clock=clock, cfg=cfg, store=p.store)
    return build
