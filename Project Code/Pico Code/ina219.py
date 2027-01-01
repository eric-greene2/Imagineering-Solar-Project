# INA219 current/voltage monitor driver (I2C). No external library needed.
#
# Wiring in the diagram: the panel's + goes to VIN+, VIN- goes to the 40 ohm load resistor, and the
# panel's - goes to GND. That is a high-side measurement: "bus voltage" is the voltage across the load.

_REG_CONFIG = 0x00
_REG_SHUNT = 0x01
_REG_BUS = 0x02
_REG_CURRENT = 0x04
_REG_CAL = 0x05

_BRNG_32V = 1 << 13               # bus range 0-32 V (a "12 V" panel can exceed 16 V with no load)
_ADC_12BIT_8X = 0b1011            # 12-bit, 8-sample average (about 4.3 ms per conversion)
_MODE_CONTINUOUS = 0b111          # shunt and bus, continuous


class INA219:
    def __init__(self, i2c, address=0x40, shunt_ohms=0.1, max_current_a=0.4):
        self.i2c = i2c
        self.address = address
        self.shunt_ohms = shunt_ohms
        # Pick the smallest shunt-voltage range (best resolution) that fits the expected current.
        max_shunt_v = max_current_a * shunt_ohms
        self.pga = 0
        for i, limit in enumerate((0.04, 0.08, 0.16, 0.32)):
            self.pga = i
            if max_shunt_v <= limit * 1.001:      # tolerance: 0.4 * 0.1 is 0.04000000000000001 in floats
                break
        # Calibration per the datasheet: Cal = trunc(0.04096 / (Current_LSB * R_shunt)).
        current_lsb = max_current_a / 32767.0
        self.cal = min(0xFFFE, int(0.04096 / (current_lsb * shunt_ohms))) & 0xFFFE
        self.current_lsb = 0.04096 / (self.cal * shunt_ohms)
        self.config_value = (_BRNG_32V | (self.pga << 11) | (_ADC_12BIT_8X << 7)
                             | (_ADC_12BIT_8X << 3) | _MODE_CONTINUOUS)
        self.configure()

    # ----------------------------------------------------------------- I2C
    def _write(self, reg, value):
        self.i2c.writeto_mem(self.address, reg, bytes(((value >> 8) & 0xFF, value & 0xFF)))

    def _read(self, reg, signed=False):
        b = self.i2c.readfrom_mem(self.address, reg, 2)
        v = (b[0] << 8) | b[1]
        if signed and v & 0x8000:
            v -= 0x10000
        return v

    def configure(self):
        self._write(_REG_CONFIG, self.config_value)
        self._write(_REG_CAL, self.cal)

    # -------------------------------------------------------------- readings
    def read(self):
        """Return (load_voltage_v, current_a, power_w, overflow). Raises OSError if the chip is missing."""
        # A brown-out resets the chip and clears the calibration, which makes the current read 0.
        if self._read(_REG_CAL) != self.cal:
            self.configure()
        bus = self._read(_REG_BUS)
        overflow = bool(bus & 0x01)
        volts = (bus >> 3) * 0.004
        if self.cal:
            amps = self._read(_REG_CURRENT, True) * self.current_lsb
        else:
            amps = self._read(_REG_SHUNT, True) * 0.00001 / self.shunt_ohms
        if abs(amps) < 0.0005:
            amps = 0.0              # ignore noise around zero (night)
        return volts, amps, max(0.0, volts * amps), overflow

    def shunt_voltage(self):
        return self._read(_REG_SHUNT, True) * 0.00001
