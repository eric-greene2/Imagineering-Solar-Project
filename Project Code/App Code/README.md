# Solar Panel Controller (desktop app)

A Windows desktop app for the dual-axis solar tracker. It has six tabs:

- **Live Status**: the sun's real position above a live drawing of the panel, tracker state with an (i) explanation,
  power, light sensors and recent activity.
- **Weather**: local conditions from Open-Meteo, a 24-hour wind forecast, and the panel safety status.
- **Override**: set the base and top angles yourself, with a time limit and hazard warnings.
- **Statistics**: live and rolling average power, daily energy, history charts, comparison with a fixed panel, CSV export.
- **Calibration**: how the servo angles map to compass directions.
- **Settings**: theme, demo mode, connection, weather protection thresholds, override limit.

## Run it

Double-click **`Launch Solar App.bat`**. The first run creates a private Python environment and installs the libraries
(needs Python 3.10 or newer and an internet connection). Later runs start straight away.

The environment is created in `%USERPROFILE%\SolarController\venv` (outside OneDrive, so thousands of library files
are not synced). From a terminal in this folder: `%USERPROFILE%\SolarController\venv\Scripts\python -m solar_app`

## Demo mode

Demo mode is on by default. It simulates the panel, sun, clouds and weather, so every feature works without hardware.
In **Settings**:

- pick a scenario (clear, broken clouds, overcast, windstorm, thunderstorm with hail),
- speed up the clock (up to 10 minutes per second),
- jump to sunrise, noon, sunset or night.

On **Statistics**, "Generate 14 days of demo history" fills the charts. Demo data is stored separately from real data.

**Real weather in demo mode.** Set a location on the Weather tab (search a city or ZIP, type lat/long, or "Use my
location") and the demo switches to real Open-Meteo weather for that place. Real wind, storms and cloud cover then
drive the warnings, stowing and the simulated panel's shading, while the panel, clock, sun and history stay
simulated. Choosing a scenario, the "Back to simulated weather" button, or Settings > Demo mode > Weather switches back.

To test the real connection path without hardware, run `python -m solar_app.devices.mock_server`, turn demo mode off,
and set the address to `127.0.0.1` and the port to `8080`.

## Keyboard shortcuts

Press **F1** (or the Shortcuts button) for the full list. Highlights: Ctrl+1 to Ctrl+6 switch tabs, F5 refreshes the
weather, Ctrl+S saves settings, and on the Override tab Ctrl+Enter applies the position and Esc discards slider
changes. Override times can be typed as `45`, `1h30`, `1:30` or `none`.

## Weather protection

When wind, gusts, hail or a thunderstorm pass your limits, the app shows a countdown and then stows the panel flat,
facing away from the wind. In Settings you can switch to "stow automatically, no prompt". If you are in manual
override during a hazard, the app warns you if your position is exposed. Extreme hazards can end the override
(a setting, on by default).

## Location

The Weather tab's "Use my location" asks Windows for permission. If you decline or it fails, search for a city or ZIP
code, or enter latitude and longitude.

## Real panel

The firmware for the Pico 2 W is in `../Pico Code` (see its README for setup). When the app connects to it, it sends
its location, calibration and the current time, so the panel can track the sun on its own.

## Layout

```
solar_app/
  core/       models, settings, controller, background connection
  devices/    DeviceClient interface, SimulatedDevice, HttpDevice, mock Pico server
  services/   solar position, tracker policy, hazards, weather, storage, location
  ui/         one module per tab, theme, panel drawing
docs/         tracking strategy, Pico API contract
tests/        pytest suite (python -m pytest tests)
```

## Adding a device module later (for example, cleaning)

1. Add the new methods to `DeviceClient` (`devices/base.py`) with a default no-op, and a capability string.
2. Implement them in `SimulatedDevice` and `HttpDevice` and add the endpoints to `docs/pico-api.md`.
3. Add a tab or a card that shows only when `device.capabilities()` contains the new capability.

Existing tabs do not need changes.

## Tests and build

- `python -m pytest tests`
- `scripts/build_exe.bat` builds a standalone `dist\SolarPanelController\SolarPanelController.exe` with PyInstaller.
  Windows SmartScreen may warn about an unsigned app. Choose "More info", then "Run anyway".
- `python scripts/screenshots.py OUTDIR` renders every tab in every theme to PNG files.
