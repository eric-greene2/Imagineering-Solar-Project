# Pico 2 W firmware (MicroPython)

Firmware for the Raspberry Pi Pico 2 W in the solar tracker. It reads the two photoresistors and the INA219,
moves the base and top servos, tracks the sun on its own, and serves the HTTP API the desktop app uses
(`App Code/docs/pico-api.md`). It needs no extra libraries.

## Wiring it expects (from the project diagram)

| Part | Pico pin | GPIO |
|---|---|---|
| Motor-Base servo signal (PWM) | 19 | GP14 |
| Motor-Top servo signal (PWM) | 20 | GP15 |
| Photoresistor1 (Left) divider midpoint | 31 | GP26 / ADC0 |
| PhotoResistor2 (Right) divider midpoint | 32 | GP27 / ADC1 |
| INA219 SDA | 26 | GP20 (I2C0) |
| INA219 SCL | 27 | GP21 (I2C0) |
| INA219 VCC | 36 | 3V3 |
| Grounds (servo pack, INA219, dividers) | 3, 38 or any GND | |

Each photoresistor goes from 3V3 to its ADC pin, with a 1000 ohm resistor from the pin to GND. The solar panel's +
goes to INA219 VIN+, VIN- goes through the 40 ohm load (RMonitor1) to GND, and the panel's - goes to GND. If you
change a pin, edit `config.py`.

### Things to check in the wiring

- **Pico battery (BT-PICO-2x).** In the diagram the battery's + appears to join the 3V3 rail (pin 36), not VSYS
  (pin 39). Feeding 3V3 directly skips the Pico's regulator, so the board browns out as two AA cells drop below about
  3 V. With USB plugged in, the Pico would also push 3.3 V back into the batteries. Connect the battery + to
  **VSYS (pin 39)** instead. VSYS accepts 1.8 to 5.5 V and has a diode that protects the USB side.
- **Servo ground.** The servo battery pack's - must connect to the Pico's GND, or the PWM signal has no reference.
  The diagram shows this. Check it on the real build.
- **Servo connector order.** The two servo symbols number their pins differently. On most hobby servos brown or black
  is GND, red is + (the 4xAA pack), and orange or yellow is the signal.
- **Photoresistor resistors.** With 1000 ohm fixed resistors, typical photoresistors give a fairly low voltage except in
  direct sun. The firmware compensates (see *Light sensor setup*). A 10 k resistor in each divider would give more
  range in ordinary daylight.
- **INA219 range.** The 40 ohm load on a 12 V panel draws about 0.3 A. The firmware is set for up to 0.4 A with the
  usual 0.1 ohm shunt, and a 32 V bus range because a "12 V" panel can read well above 12 V with little load.

## Files

| File | What it does |
|---|---|
| `main.py` | Starts everything at power-up: hardware, Wi-Fi, clock, HTTP server, control loop |
| `config.py` | **Your settings**: Wi-Fi, pins, servo pulse range, sensor scaling, location |
| `panel.py` | The controller: modes (auto, manual, stow), tracking decisions, HTTP API handling |
| `tracker.py` | Tracking policy that ignores short bright gaps in the clouds (same as the app's) |
| `sunpos.py` | Sun position and servo-angle conversions (same maths as the app) |
| `ina219.py`, `servo.py`, `sensors.py` | Hardware drivers |
| `server.py` | Small HTTP server |
| `wifi.py` | Joins your Wi-Fi, or starts the panel's own network |
| `store.py` | Saves settings and stow state to `state.json` on the Pico |
| `compat.py` | Clock helpers |
| `tests/`, `tools/` | PC-only. Don't copy these to the Pico |

## Setup

1. **Install MicroPython.** Download the latest `.uf2` for the **Raspberry Pi Pico 2 W** from
   <https://micropython.org/download/RPI_PICO2_W/>. Hold BOOTSEL while plugging in the USB cable, then drag the
   `.uf2` onto the `RP2350` drive that appears. The Pico restarts running MicroPython.
2. **Edit `config.py`.** Set `WIFI_SSID` and `WIFI_PASSWORD` for your network. To have the panel make its own
   network instead, leave `WIFI_SSID` empty. Campus Wi-Fi often blocks devices from reaching each other; a phone
   hotspot or the panel's own network avoids that.
3. **Copy the files.** In [Thonny](https://thonny.org), choose the MicroPython (Raspberry Pi Pico) interpreter, open
   each `.py` file from this folder (not `tests` or `tools`), and use *File > Save as... > Raspberry Pi Pico* with the
   same name. Or from a terminal:
   `pip install mpremote` then `mpremote cp main.py config.py panel.py tracker.py sunpos.py ina219.py servo.py sensors.py server.py wifi.py store.py compat.py :`
4. **Restart the Pico** (unplug and replug, or press Stop then Run in Thonny). Thonny's shell shows what happens, for
   example `wifi: connected, address 192.168.1.57` and `ready: ...`.
5. **Connect the app.** In the desktop app's Settings, turn off demo mode, enter the address from step 4 (or
   `192.168.4.1` when the panel runs its own network, after joining `SolarPanel-Setup` with password `sunshine123`),
   port 80, then press Test connection and Save. The app then sends its location, calibration and the current time
   to the panel.

You can also open the address in a browser to see the live status.

### Onboard LED

| LED | Meaning |
|---|---|
| Fast flicker at start-up | Joining Wi-Fi |
| One short blink every 2 s | Running, joined your Wi-Fi |
| Two short blinks every 2 s | Running its own network (`SolarPanel-Setup`) |
| No blinking | Not running. Check Thonny's shell for an error |

## First-time adjustments

1. **Servo range.** If a servo buzzes or strains at 0 or 180 degrees, narrow `SERVO_MIN_US` / `SERVO_MAX_US`
   (for example 600 and 2400). If a horn is mounted a few degrees off, use `SERVO_BASE_TRIM_DEG` / `SERVO_TOP_TRIM_DEG`.
2. **Calibration.** Use the app's Calibration tab (compass heading at base 0, rotation direction, flat angle). The app
   sends it to the panel, which stores it.
3. **Light sensor setup.** In full sun, with the panel pointed at the sun, look at `ldr_left` and `ldr_right` in the
   status (browser page or the app's Live Status bars). They should read close to 1.0 (100 %).
   - If both read low in full sun, lower `LDR_FULL_SCALE` (the raw reading that counts as full sun).
   - If one reads consistently higher than the other in the same light, adjust `LDR_LEFT_GAIN` / `LDR_RIGHT_GAIN`.
   - If the panel turns **away** from the brighter side, set `RIGHT_IS_POSITIVE_PAN = False`.
4. **Watchdog.** For outdoor use, set `USE_WATCHDOG = True` so the Pico reboots itself if it ever freezes. Leave it off
   while editing in Thonny: once started, the watchdog reboots the board about 8 s after you press Stop.

## How it behaves

- **Tracking on its own.** The panel follows the calculated sun path and fine-tunes the base by up to 10 degrees from
  the light sensors. Cloudy or flickering light is ignored, moves are rate-limited, and at night it parks facing east.
  This is the same policy as the app (`App Code/docs/tracking-strategy.md`); `tests/test_parity_with_app.py`
  checks that both make identical decisions.
- **Clock.** The sun path needs the time. The Pico gets it from the internet when it joins your Wi-Fi, or from the app
  when the app connects. Until then it steers by the light sensors alone, and the app's (i) button says so.
- **Weather protection comes from the app.** The app watches the weather and sends stow commands. A stowed panel stays
  stowed through reboots and power cuts until the app sends "auto". If the app isn't running, the panel keeps
  tracking but can't react to weather.
- **Manual override** is timed by the app. After a reboot the panel returns to automatic.
- **Problems don't stop it.** A missing INA219 or a bad reading is reported in the status (`errors`) and in the app,
  and tracking continues. The INA219 is re-initialised automatically after a brown-out.

## Testing on a PC (no Pico needed)

From this folder, with the app's Python environment:

```
python -m pytest tests -p no:qt       # firmware logic with fake hardware, plus the app's client against it
python tools/check_micropython.py     # compiles every file with the real MicroPython compiler (pip install mpy-cross)
```

The PC tests cover the drivers (INA219 register maths, servo pulses, sensor scaling), the panel's modes and
API, stow surviving a reboot, the no-clock fallback, and decision-for-decision parity with the app's tracker.
They can't test real servos, real light, or real Wi-Fi.
