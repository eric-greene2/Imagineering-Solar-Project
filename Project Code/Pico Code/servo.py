# Hobby servo on a PWM pin, with a speed limit so the panel moves smoothly.


class Servo:
    def __init__(self, pwm, min_us=500, max_us=2500, freq=50, trim_deg=0.0, speed_dps=30.0):
        """``pwm`` is a machine.PWM (or anything with freq() and duty_u16())."""
        self.pwm = pwm
        self.min_us = min_us
        self.max_us = max_us
        self.freq = freq
        self.trim = trim_deg
        self.speed = speed_dps
        self.angle = None          # where the servo was last told to be
        self.target = None
        self.pwm.freq(freq)

    def _write(self, angle):
        a = angle + self.trim
        a = 0.0 if a < 0 else 180.0 if a > 180 else a
        us = self.min_us + (self.max_us - self.min_us) * a / 180.0
        self.pwm.duty_u16(int(us * self.freq * 65535 / 1000000))
        self.angle = angle

    def move_to(self, angle):
        """Set a new target. The servo travels there at ``speed_dps`` as ``step`` is called.

        Nothing is sent to the servo here. Until the first ``step`` (or ``jump_to``) the servo gets no
        pulses, so the controller decides when each servo starts moving.
        """
        self.target = angle

    def needs_move(self):
        """True if the servo hasn't reached its target yet (or has never been sent a position)."""
        return self.target is not None and (self.angle is None or self.angle != self.target)

    def jump_to(self, angle):
        self.target = angle
        self._write(angle)

    def step(self, dt_s):
        """Advance toward the target. Returns True while moving."""
        if self.target is None:
            return False
        if self.angle is None:
            self._write(self.target)   # first position ever: we don't know where it is, go straight there
            return True
        diff = self.target - self.angle
        if diff == 0:
            return False
        max_step = self.speed * dt_s
        if abs(diff) <= max_step:
            self._write(self.target)
        else:
            self._write(self.angle + (max_step if diff > 0 else -max_step))
        return True

    def release(self):
        """Stop sending pulses (the servo goes limp and draws less power)."""
        self.pwm.duty_u16(0)
