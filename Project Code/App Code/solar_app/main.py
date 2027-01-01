"""Entry point: python -m solar_app"""
from __future__ import annotations

import logging
import sys
import traceback


def _setup_logging() -> None:
    from .core.settings import app_data_dir
    logging.basicConfig(filename=str(app_data_dir() / "app.log"), level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")

    def hook(exc_type, exc, tb):
        logging.error("Unhandled error:\n%s", "".join(traceback.format_exception(exc_type, exc, tb)))
        try:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.critical(None, "Something went wrong",
                                 "The app hit an unexpected error:\n\n%s\n\nDetails were saved to app.log in "
                                 "%%APPDATA%%\\SolarController." % exc)
        except Exception:
            pass

    sys.excepthook = hook


def main() -> int:
    from PySide6.QtWidgets import QApplication

    from .core.controller import AppController
    from .ui.main_window import MainWindow
    from .ui.theme import apply_theme

    app = QApplication(sys.argv)
    app.setApplicationName("Solar Panel Controller")
    _setup_logging()
    ctl = AppController()
    apply_theme(app, ctl.settings.theme)
    win = MainWindow(ctl)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
