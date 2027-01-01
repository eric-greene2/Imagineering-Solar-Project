"""HTTP client for the Pico 2 W. See docs/pico-api.md for the contract."""
from __future__ import annotations

from typing import Any, Dict, Optional, Set

import requests

from ..core.models import DeviceMode, Pose, Telemetry
from .base import DeviceClient, DeviceError

API_VERSION = 1


class HttpDevice(DeviceClient):
    name = "Solar panel (Pico)"

    def __init__(self, host: str, port: int = 80, timeout_s: float = 3.0, session=None):
        host = (host or "").strip()
        if host.startswith("http://"):
            host = host[len("http://"):]
        self.base = "http://%s:%d" % (host.rstrip("/"), int(port))
        self.timeout_s = timeout_s
        self.session = session or requests.Session()
        self._caps: Set[str] = {"tracking", "power"}

    # ------------------------------------------------------------------ http
    def _request(self, method: str, path: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        url = self.base + path
        last: Optional[Exception] = None
        for _ in range(2):
            try:
                resp = self.session.request(method, url, json=payload, timeout=self.timeout_s)
                if resp.status_code >= 400:
                    raise DeviceError("Device returned HTTP %d for %s" % (resp.status_code, path))
                try:
                    data = resp.json()
                except ValueError:
                    raise DeviceError("Device sent an unreadable response for %s" % path)
                if not isinstance(data, dict):
                    raise DeviceError("Device sent an unexpected response for %s" % path)
                return data
            except DeviceError:
                raise
            except requests.RequestException as exc:
                last = exc
        raise DeviceError("Cannot reach the panel at %s (%s)" % (self.base, last))

    # ------------------------------------------------------------- interface
    def get_telemetry(self) -> Telemetry:
        data = self._request("GET", "/api/status")
        version = data.get("api_version")
        if version != API_VERSION:
            raise DeviceError("Unsupported device API version %r (app expects %d)" % (version, API_VERSION))
        try:
            tel = Telemetry.from_dict(data)
        except (KeyError, ValueError, TypeError) as exc:
            raise DeviceError("Device status is missing fields: %s" % exc)
        caps = data.get("capabilities")
        if isinstance(caps, list):
            self._caps = set(str(c) for c in caps)
        return tel

    def set_position(self, pan: float, tilt: float) -> None:
        self._request("POST", "/api/position", {"pan": float(pan), "tilt": float(tilt)})

    def set_mode(self, mode: DeviceMode) -> None:
        self._request("POST", "/api/mode", {"mode": mode.value})

    def stow(self, pose: Pose) -> None:
        self._request("POST", "/api/stow", {"pan": float(pose.pan), "tilt": float(pose.tilt)})

    def reset_bias(self) -> None:
        self._request("POST", "/api/reset_bias", {})

    def push_config(self, config: Dict[str, Any]) -> None:
        """Send location, calibration and the current time (see docs/pico-api.md)."""
        self._request("POST", "/api/config", config)

    def capabilities(self) -> Set[str]:
        return set(self._caps)

    def close(self) -> None:
        try:
            self.session.close()
        except Exception:
            pass
