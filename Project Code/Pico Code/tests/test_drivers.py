import pytest

from conftest import FakeADC, FakeI2C, FakePWM
from ina219 import INA219
from sensors import LightSensors
from servo import Servo


def test_ina219_configuration_and_readings():
    i2c = FakeI2C(volts=11.2, amps=0.28)
    ina = INA219(i2c, 0x40, 0.1, 0.4)
    assert i2c.regs[0] == ina.config_value
    assert ina.config_value & (1 << 13)                  # 32 V bus range
    assert (ina.config_value >> 11) & 0b11 == 0          # +-40 mV shunt range fits 0.4 A * 0.1 ohm
    assert i2c.regs[5] == ina.cal and ina.cal % 2 == 0
    v, a, w, ovf = ina.read()
    assert v == pytest.approx(11.2, abs=0.005)
    assert a == pytest.approx(0.28, abs=0.0005)
    assert w == pytest.approx(11.2 * 0.28, rel=0.005)
    assert not ovf


def test_ina219_recovers_calibration_after_brownout():
    i2c = FakeI2C(volts=9.0, amps=0.2)
    ina = INA219(i2c)
    i2c.brownout()
    v, a, w, _ = ina.read()
    assert i2c.regs[5] == ina.cal and a == pytest.approx(0.2, abs=0.0005)


def test_ina219_zero_current_at_night_and_missing_chip():
    i2c = FakeI2C(volts=0.3, amps=0.0002)
    ina = INA219(i2c)
    assert ina.read()[1] == 0.0
    i2c.present = False
    with pytest.raises(OSError):
        ina.read()


@pytest.mark.parametrize("max_a,pga", [(0.4, 0), (0.8, 1), (1.5, 2), (3.0, 3)])
def test_ina219_picks_range_for_current(max_a, pga):
    assert INA219(FakeI2C(), 0x40, 0.1, max_a).pga == pga


def test_servo_pulse_widths_and_speed_limit():
    pwm = FakePWM()
    s = Servo(pwm, 500, 2500, 50, speed_dps=30)
    assert pwm.f == 50
    s.jump_to(0)
    assert pwm.duty == int(500 * 50 * 65535 / 1e6)       # 0.5 ms of a 20 ms period
    s.jump_to(180)
    assert pwm.duty == int(2500 * 50 * 65535 / 1e6)
    s.jump_to(90)
    s.move_to(120)
    assert s.angle == 90
    s.step(0.5)
    assert s.angle == pytest.approx(105)                 # 30 deg/s for 0.5 s
    assert s.step(1.0) is True and s.angle == pytest.approx(120)
    assert s.step(1.0) is False


def test_servo_first_command_goes_straight_there_and_trim_clamps():
    pwm = FakePWM()
    s = Servo(pwm, trim_deg=5)
    s.move_to(178)
    assert s.angle is None and pwm.duty is None and s.needs_move()   # no pulse until the controller steps it
    s.step(0.04)
    assert s.angle == 178 and not s.needs_move()
    assert pwm.duty == int(2500 * 50 * 65535 / 1e6)       # 178 + 5 trim clamps to 180


def test_light_sensors_normalize_and_gain():
    l, r = FakeADC(0.30), FakeADC(0.15)
    ls = LightSensors(l, r, samples=8, full_scale=0.6, right_gain=2.0)
    left, right = ls.read()
    assert left == pytest.approx(0.5, abs=0.001) and right == pytest.approx(0.5, abs=0.001)
    l.level = 0.9
    assert ls.read()[0] == 1.0                            # clipped at full sun
