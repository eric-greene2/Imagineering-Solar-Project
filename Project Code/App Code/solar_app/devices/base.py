"""Device interface. The UI only ever talks to a ``DeviceClient``.

Implementations: ``SimulatedDevice`` (demo mode) and ``HttpDevice`` (the Pico).
A future cleaning system would be added as an optional capability here (for
example ``capabilities()`` returning {"cleaning"}) plus new methods, without
changing the existing ones.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Set

from ..core.models import DeviceMode, Pose, Telemetry


class DeviceError(Exception):
    """Raised when the device cannot be reached or returns bad data."""


class DeviceClient(ABC):
    name: str = "device"

    @abstractmethod
    def get_telemetry(self) -> Telemetry: ...

    @abstractmethod
    def set_position(self, pan: float, tilt: float) -> None:
        """Move to an exact pose. Puts the device in manual mode."""

    @abstractmethod
    def set_mode(self, mode: DeviceMode) -> None:
        """Switch to automatic tracking (``AUTO``). ``MANUAL``/``STOW`` use the methods below."""

    @abstractmethod
    def stow(self, pose: Pose) -> None:
        """Go to a safe pose and hold it (mode becomes STOW)."""

    def reset_bias(self) -> None:
        """Clear the tracker's learned sun-path offset (optional)."""

    def push_config(self, config: dict) -> None:
        """Send location, calibration and time to the device (optional)."""

    def capabilities(self) -> Set[str]:
        return {"tracking", "power"}

    def close(self) -> None:
        pass
