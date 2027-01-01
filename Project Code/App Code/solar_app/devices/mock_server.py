"""Local stand-in for the Pico's HTTP API, backed by the simulator.

Run it with:  python -m solar_app.devices.mock_server [--port 8080] [--scenario clear]
Then turn demo mode off in Settings and set the Pico address to 127.0.0.1, port 8080.
"""
from __future__ import annotations

import argparse
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional, Tuple

from ..core.models import DeviceMode, Pose
from .base import DeviceError
from .http_device import API_VERSION
from .simulated import SimulatedDevice, SimWorld, SCENARIOS


def make_handler(device: SimulatedDevice):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):   # keep the console quiet
            pass

        def _send(self, code: int, body: dict) -> None:
            raw = json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> Optional[dict]:
            try:
                n = int(self.headers.get("Content-Length", "0"))
                data = json.loads(self.rfile.read(n) or b"{}")
                return data if isinstance(data, dict) else None
            except (ValueError, TypeError):
                return None

        def do_GET(self):
            if self.path == "/api/status":
                body = device.get_telemetry().to_dict()
                body["api_version"] = API_VERSION
                body["capabilities"] = sorted(device.capabilities())
                self._send(200, body)
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            data = self._read_json()
            if data is None:
                return self._send(400, {"error": "invalid json"})
            try:
                if self.path == "/api/position":
                    device.set_position(float(data["pan"]), float(data["tilt"]))
                elif self.path == "/api/stow":
                    device.stow(Pose(float(data["pan"]), float(data["tilt"])))
                elif self.path == "/api/reset_bias":
                    device.reset_bias()
                elif self.path == "/api/config":
                    if "latitude" in data and "longitude" in data:
                        device.world.set_location(float(data["latitude"]), float(data["longitude"]))
                    if isinstance(data.get("calibration"), dict):
                        from ..core.models import Calibration
                        device.set_calibration(Calibration.from_dict(data["calibration"]))
                elif self.path == "/api/mode":
                    mode = DeviceMode(data["mode"])
                    if mode != DeviceMode.AUTO:
                        return self._send(400, {"error": "use /api/position or /api/stow"})
                    device.set_mode(mode)
                else:
                    return self._send(404, {"error": "not found"})
            except (KeyError, ValueError, TypeError):
                return self._send(400, {"error": "bad request"})
            self._send(200, {"ok": True})

    return Handler


def start(device: Optional[SimulatedDevice] = None, host: str = "127.0.0.1",
          port: int = 0) -> Tuple[ThreadingHTTPServer, threading.Thread, SimulatedDevice]:
    device = device or SimulatedDevice()
    server = ThreadingHTTPServer((host, port), make_handler(device))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, device


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--scenario", default="clear", choices=sorted(SCENARIOS))
    ap.add_argument("--speed", type=float, default=1.0)
    args = ap.parse_args()
    world = SimWorld(scenario=args.scenario, speed=args.speed)
    server, thread, _ = start(SimulatedDevice(world=world), port=args.port)
    print("Mock Pico API on http://127.0.0.1:%d  (Ctrl+C to stop)" % server.server_address[1])
    try:
        thread.join()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
