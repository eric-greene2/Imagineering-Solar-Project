"""Background polling of a DeviceClient so the UI never blocks on network calls."""
from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot

from ..devices.base import DeviceClient, DeviceError


class _Worker(QObject):
    polled = Signal(object)                 # Telemetry
    poll_failed = Signal(str)
    command_done = Signal(str, bool, str)   # name, ok, message

    def __init__(self):
        super().__init__()
        self.device: Optional[DeviceClient] = None

    @Slot()
    def poll(self):
        dev = self.device
        if dev is None:
            return
        try:
            self.polled.emit(dev.get_telemetry())
        except DeviceError as exc:
            self.poll_failed.emit(str(exc))
        except Exception as exc:                      # never let the thread die
            self.poll_failed.emit("Unexpected error: %s" % exc)

    @Slot(str, object)
    def run_command(self, name: str, fn: Callable[[DeviceClient], None]):
        dev = self.device
        if dev is None:
            self.command_done.emit(name, False, "No device connected")
            return
        try:
            fn(dev)
            self.command_done.emit(name, True, "")
        except DeviceError as exc:
            self.command_done.emit(name, False, str(exc))
        except Exception as exc:
            self.command_done.emit(name, False, "Unexpected error: %s" % exc)


class ConnectionManager(QObject):
    telemetry = Signal(object)
    state_changed = Signal(str, str)          # "connected" | "disconnected" | "connecting", message
    command_result = Signal(str, bool, str)

    _poll_request = Signal()
    _command_request = Signal(str, object)

    def __init__(self, parent=None, poll_interval_s: float = 1.0):
        super().__init__(parent)
        self._thread = QThread()
        self._worker = _Worker()
        self._worker.moveToThread(self._thread)
        self._poll_request.connect(self._worker.poll)
        self._command_request.connect(self._worker.run_command)
        self._worker.polled.connect(self._on_polled)
        self._worker.poll_failed.connect(self._on_failed)
        self._worker.command_done.connect(self.command_result)
        self._thread.start()
        self._inflight = False
        self._state = "connecting"
        self._failures = 0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self.set_interval(poll_interval_s)

    # ---------------------------------------------------------------- control
    def set_interval(self, seconds: float) -> None:
        self._timer.setInterval(max(100, int(seconds * 1000)))

    def set_device(self, device: Optional[DeviceClient]) -> None:
        old = self._worker.device
        self._worker.device = device
        self._failures = 0
        self._inflight = False
        self._set_state("connecting", "Connecting to %s..." % (device.name if device else "nothing"))
        if old is not None and old is not device:
            try:
                old.close()
            except Exception:
                pass
        if device is None:
            self._timer.stop()
        else:
            self._timer.start()
            self._tick()

    def send(self, name: str, fn: Callable[[DeviceClient], None]) -> None:
        self._command_request.emit(name, fn)

    def shutdown(self) -> None:
        self._timer.stop()
        self._thread.quit()
        self._thread.wait(3000)
        dev = self._worker.device
        if dev is not None:
            try:
                dev.close()
            except Exception:
                pass

    # --------------------------------------------------------------- internals
    def _tick(self) -> None:
        if self._inflight:
            return
        self._inflight = True
        self._poll_request.emit()

    def _set_state(self, state: str, message: str = "") -> None:
        if state != self._state or message:
            changed = state != self._state
            self._state = state
            if changed or message:
                self.state_changed.emit(state, message)

    @Slot(object)
    def _on_polled(self, tel) -> None:
        self._inflight = False
        self._failures = 0
        if self._state != "connected":
            self._set_state("connected", "Connected")
        self.telemetry.emit(tel)

    @Slot(str)
    def _on_failed(self, msg: str) -> None:
        self._inflight = False
        self._failures += 1
        if self._failures >= 2 and self._state != "disconnected":
            self._set_state("disconnected", msg)
        elif self._state == "disconnected":
            pass
