# Solar tracker firmware for the Raspberry Pi Pico 2 W (MicroPython).
# Runs automatically at power-up. Settings are in config.py. See README.md.
import gc
import sys

import machine
from machine import ADC, I2C, PWM, Pin

try:
    import asyncio
except ImportError:
    import uasyncio as asyncio

import compat
import config
import wifi
from ina219 import INA219
from panel import Panel
from sensors import LightSensors
from server import HttpServer
from servo import Servo
from store import Store


def build_panel(store):
    c = config
    base = Servo(PWM(Pin(c.PIN_SERVO_BASE)), c.SERVO_MIN_US, c.SERVO_MAX_US, c.SERVO_FREQ_HZ,
                 c.SERVO_BASE_TRIM_DEG, c.SERVO_SPEED_DPS)
    top = Servo(PWM(Pin(c.PIN_SERVO_TOP)), c.SERVO_MIN_US, c.SERVO_MAX_US, c.SERVO_FREQ_HZ,
                c.SERVO_TOP_TRIM_DEG, c.SERVO_SPEED_DPS)
    light = LightSensors(ADC(Pin(c.PIN_LDR_LEFT)), ADC(Pin(c.PIN_LDR_RIGHT)), c.LDR_SAMPLES,
                         c.LDR_FULL_SCALE, c.LDR_LEFT_GAIN, c.LDR_RIGHT_GAIN)
    power = None
    try:
        i2c = I2C(c.I2C_ID, sda=Pin(c.PIN_I2C_SDA), scl=Pin(c.PIN_I2C_SCL), freq=c.I2C_FREQ)
        found = i2c.scan()
        if c.INA219_ADDRESS in found:
            power = INA219(i2c, c.INA219_ADDRESS, c.INA219_SHUNT_OHMS, c.INA219_MAX_CURRENT_A)
        else:
            print("ina219: not found at 0x%02x (I2C devices: %s)" % (c.INA219_ADDRESS, [hex(a) for a in found]))
    except OSError as exc:
        print("ina219: setup failed:", exc)
    return Panel(c, base, top, light, power, store)


async def control_loop(panel, wdt):
    """Once per SAMPLE_INTERVAL_MS: read sensors and power, and decide where the servos should go."""
    while True:
        try:
            panel.step(drive=False)
        except Exception as exc:
            sys.print_exception(exc)
        if wdt is not None:
            wdt.feed()
        await asyncio.sleep_ms(config.SAMPLE_INTERVAL_MS)


async def servo_loop(panel):
    """Every 40 ms: move the servos (one at a time) so the speed limit gives smooth motion."""
    clock = compat.Monotonic()
    while True:
        try:
            dt = clock.update()
            panel.drive_servos(dt, clock.ms)
        except Exception as exc:
            sys.print_exception(exc)
        await asyncio.sleep_ms(40 if panel.servos_moving() else 200)


async def network_loop(panel, net):
    while True:
        await asyncio.sleep(15)
        wifi.keep_alive(net, config)
        panel.network = net.info()
        gc.collect()


async def heartbeat(led, net):
    # one short blink every 2 s = joined your Wi-Fi; two blinks = running its own network
    while True:
        blinks = 1 if net.mode == "station" else 2
        for _ in range(blinks):
            led.on()
            await asyncio.sleep_ms(60)
            led.off()
            await asyncio.sleep_ms(140)
        await asyncio.sleep_ms(2000)


async def run(panel, net, led):
    wdt = machine.WDT(timeout=8000) if config.USE_WATCHDOG else None
    server = HttpServer(panel, config.HTTP_PORT)
    await server.start()
    print("ready: open http://%s/ in a browser, or enter %s in the app's Settings" % (net.ip, net.ip))
    asyncio.create_task(control_loop(panel, wdt))
    asyncio.create_task(servo_loop(panel))
    asyncio.create_task(network_loop(panel, net))
    asyncio.create_task(heartbeat(led, net))
    while True:
        await asyncio.sleep(60)


def main():
    led = Pin("LED", Pin.OUT)
    led.on()
    store = Store("state.json")
    panel = build_panel(store)                  # servos go to their saved position first
    net = wifi.connect(config, led)
    if net.mode == "station" and wifi.sync_clock():
        compat.mark_ntp()
    panel.network = net.info()
    led.off()
    try:
        asyncio.run(run(panel, net, led))
    except KeyboardInterrupt:                   # Stop pressed in Thonny
        print("stopped")
    finally:
        panel._save()
        asyncio.new_event_loop()


main()
