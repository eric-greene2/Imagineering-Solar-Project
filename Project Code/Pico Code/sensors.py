# Left/right photoresistor voltage dividers on the ADC pins.
#
# Each photoresistor runs from 3V3 to the ADC pin, with a 1000 ohm resistor from the pin to GND.
# More light -> lower photoresistor resistance -> higher voltage on the pin.


class LightSensors:
    def __init__(self, adc_left, adc_right, samples=16, full_scale=0.6, left_gain=1.0, right_gain=1.0):
        """``adc_left``/``adc_right`` are machine.ADC objects (anything with read_u16())."""
        self.adc_left = adc_left
        self.adc_right = adc_right
        self.samples = max(1, samples)
        self.full_scale = full_scale
        self.left_gain = left_gain
        self.right_gain = right_gain
        self.raw = (0.0, 0.0)

    def _avg(self, adc):
        total = 0
        for _ in range(self.samples):
            total += adc.read_u16()
        return total / (self.samples * 65535.0)

    def read(self):
        """Return (left, right) light levels, 0 (dark) to 1 (full sun)."""
        rl, rr = self._avg(self.adc_left), self._avg(self.adc_right)
        self.raw = (rl, rr)
        left = min(1.0, rl * self.left_gain / self.full_scale)
        right = min(1.0, rr * self.right_gain / self.full_scale)
        return left, right
