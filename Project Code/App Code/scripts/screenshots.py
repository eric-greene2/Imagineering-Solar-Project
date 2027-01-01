"""Render every tab in each theme to PNG files (offscreen). Usage: python scripts/screenshots.py OUTDIR"""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication  # noqa: E402

from solar_app.core.controller import AppController  # noqa: E402
from solar_app.core.settings import SettingsStore  # noqa: E402
from solar_app.ui.main_window import MainWindow  # noqa: E402
from solar_app.ui.theme import apply_theme  # noqa: E402


def pump(app, seconds):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


def main():
    out = Path(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp())
    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp())
    app = QApplication([])
    store = SettingsStore(tmp / "settings.json")
    store.settings.sim_speed = 60.0
    ctl = AppController(store, tmp)
    apply_theme(app, "eco")
    win = MainWindow(ctl)
    win.show()
    ctl.jump_time("noon")
    pump(app, 2.0)
    ctl.backfill_demo_history(7)
    for theme in ("eco", "dark", "basic"):
        win.set_theme(theme)
        ctl.settings.theme = theme
        pump(app, 1.0)
        for i in range(win.tabs.count()):
            win.tabs.setCurrentIndex(i)
            pump(app, 0.5)
            win.grab().save(str(out / ("%s_%d.png" % (theme, i))))
    # windstorm in eco theme for the banner
    win.set_theme("eco")
    ctl.settings.theme = "eco"
    ctl.set_scenario("windstorm")
    ctl.settings.sim_speed = 300.0
    ctl.world.speed = 300.0
    pump(app, 5.0)
    win.tabs.setCurrentIndex(0)
    pump(app, 0.5)
    win.grab().save(str(out / "eco_storm_live.png"))
    ctl.shutdown()
    print("saved to", out)


if __name__ == "__main__":
    main()
