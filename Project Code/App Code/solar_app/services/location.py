"""Device location through Qt Positioning (Windows Location Services)."""
from __future__ import annotations

from PySide6.QtCore import QObject, QTimer, Signal


class LocationProvider(QObject):
    """Ask for the device location once. Emits ``located`` or ``failed``.

    The user must have Windows location access enabled for desktop apps. On
    failure the UI falls back to a typed city, ZIP code or lat/long.
    """

    located = Signal(float, float)
    failed = Signal(str)

    TIMEOUT_MS = 15000

    def __init__(self, parent=None):
        super().__init__(parent)
        self._source = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(lambda: self._fail("Timed out waiting for the device location."))
        self._active = False

    def request(self) -> None:
        if self._active:
            return
        try:
            from PySide6.QtPositioning import QGeoPositionInfoSource
        except ImportError:
            self.failed.emit("Location support is not available in this installation.")
            return
        src = QGeoPositionInfoSource.createDefaultSource(self)
        if src is None:
            self.failed.emit("No location source found. Enter your location manually.")
            return
        self._source = src
        self._active = True
        src.positionUpdated.connect(self._on_position)
        src.errorOccurred.connect(self._on_error)
        src.setPreferredPositioningMethods(QGeoPositionInfoSource.PositioningMethod.AllPositioningMethods)
        self._timer.start(self.TIMEOUT_MS)
        src.requestUpdate(self.TIMEOUT_MS)

    def _cleanup(self) -> None:
        self._timer.stop()
        self._active = False
        if self._source is not None:
            try:
                self._source.positionUpdated.disconnect(self._on_position)
                self._source.errorOccurred.disconnect(self._on_error)
            except (RuntimeError, TypeError):
                pass
            self._source = None

    def _fail(self, msg: str) -> None:
        if not self._active:
            return
        self._cleanup()
        self.failed.emit(msg)

    def _on_position(self, info) -> None:
        if not self._active:
            return
        coord = info.coordinate()
        if not coord.isValid():
            self._fail("The device returned an invalid location.")
            return
        self._cleanup()
        self.located.emit(coord.latitude(), coord.longitude())

    def _on_error(self, error) -> None:
        name = getattr(error, "name", str(error))
        if "Access" in str(name):
            self._fail("Location access was denied. Allow it in Windows Settings > Privacy > Location, "
                       "or enter your location manually.")
        else:
            self._fail("Could not determine location (%s)." % name)
