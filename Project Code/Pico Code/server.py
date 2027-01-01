# Minimal HTTP server on asyncio (no extra libraries). One request per connection.
import json

try:
    import asyncio
except ImportError:                  # older MicroPython
    import uasyncio as asyncio

REASONS = {200: "OK", 400: "Bad Request", 404: "Not Found", 405: "Method Not Allowed",
           413: "Payload Too Large", 500: "Internal Server Error"}

PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Solar panel</title>
<meta name="viewport" content="width=device-width"></head>
<body style="font-family:sans-serif;max-width:40em;margin:2em auto">
<h2>Solar panel</h2><p>Firmware %s. This address is what the desktop app needs.</p>
<pre id="s">loading...</pre>
<script>
async function r(){try{const j=await (await fetch('/api/status')).json();
document.getElementById('s').textContent=JSON.stringify(j,null,1)}catch(e){}}
r();setInterval(r,2000)</script></body></html>"""


class HttpServer:
    def __init__(self, panel, port=80, host="0.0.0.0", timeout_s=5):
        self.panel = panel
        self.port = port
        self.host = host
        self.timeout_s = timeout_s
        self.server = None

    async def start(self):
        self.server = await asyncio.start_server(self._client, self.host, self.port)
        return self.server

    async def _client(self, reader, writer):
        try:
            await asyncio.wait_for(self._serve(reader, writer), self.timeout_s)
        except Exception as exc:          # timeouts, resets: just drop the connection
            if not isinstance(exc, (OSError, asyncio.TimeoutError)):
                print("http:", repr(exc))
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass

    async def _serve(self, reader, writer):
        line = await reader.readline()
        parts = line.decode().split()
        if len(parts) < 2:
            return
        method, path = parts[0].upper(), parts[1].split("?")[0]
        length = 0
        while True:
            h = await reader.readline()
            if not h or h in (b"\r\n", b"\n"):
                break
            name, _, value = h.decode().partition(":")
            if name.strip().lower() == "content-length":
                try:
                    length = int(value.strip())
                except ValueError:
                    length = -1
        if length < 0 or length > 4096:
            await self._send(writer, 413, json.dumps({"error": "request too large"}))
            return
        body = await reader.readexactly(length) if length else b""

        if method == "GET" and path in ("/", "/index.html"):
            await self._send(writer, 200, PAGE % self.panel.status()["firmware"], "text/html")
            return
        try:
            status, payload = self.panel.handle(method, path, body)
        except Exception as exc:
            print("api error:", repr(exc))
            status, payload = 500, {"error": "internal error"}
        await self._send(writer, status, json.dumps(payload))

    async def _send(self, writer, status, text, ctype="application/json"):
        data = text.encode()
        head = ("HTTP/1.1 %d %s\r\nContent-Type: %s\r\nContent-Length: %d\r\n"
                "Access-Control-Allow-Origin: *\r\nConnection: close\r\n\r\n"
                % (status, REASONS.get(status, "OK"), ctype, len(data)))
        writer.write(head.encode() + data)
        await writer.drain()
