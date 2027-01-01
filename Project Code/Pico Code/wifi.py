# Wi-Fi: join the configured network, or start the panel's own network if that fails.
import time

import network

try:
    import rp2
except ImportError:
    rp2 = None


class Net:
    def __init__(self):
        self.wlan = None
        self.mode = "offline"       # "station" | "access_point" | "offline"
        self.ip = None
        self.ssid = None

    def info(self):
        return {"mode": self.mode, "ip": self.ip, "ssid": self.ssid}


def _blink(led, n=1, ms=60):
    if led is None:
        return
    for _ in range(n):
        led.on()
        time.sleep_ms(ms)
        led.off()
        time.sleep_ms(ms)


def connect(cfg, led=None, wdt=None):
    net = Net()
    if rp2 is not None:
        try:
            rp2.country(cfg.WIFI_COUNTRY)
        except Exception:
            pass
    try:
        network.hostname(cfg.HOSTNAME)
    except Exception:
        pass

    if cfg.WIFI_SSID:
        wlan = network.WLAN(network.STA_IF)
        wlan.active(True)
        try:
            wlan.config(pm=wlan.PM_POWERSAVE)      # saves power between requests
        except Exception:
            pass
        print("wifi: joining", cfg.WIFI_SSID)
        wlan.connect(cfg.WIFI_SSID, cfg.WIFI_PASSWORD)
        deadline = time.ticks_add(time.ticks_ms(), cfg.WIFI_CONNECT_TIMEOUT_S * 1000)
        while time.ticks_diff(deadline, time.ticks_ms()) > 0:
            if wlan.isconnected():
                break
            if wdt is not None:
                wdt.feed()
            _blink(led, 1, 100)
            time.sleep_ms(300)
        if wlan.isconnected():
            net.wlan, net.mode, net.ssid = wlan, "station", cfg.WIFI_SSID
            net.ip = wlan.ifconfig()[0]
            print("wifi: connected, address", net.ip)
            return net
        print("wifi: could not join %s (status %s), starting own network" % (cfg.WIFI_SSID, wlan.status()))
        wlan.active(False)

    ap = network.WLAN(network.AP_IF)
    try:
        ap.config(ssid=cfg.AP_SSID, password=cfg.AP_PASSWORD)
    except Exception:
        ap.config(essid=cfg.AP_SSID, password=cfg.AP_PASSWORD)
    ap.active(True)
    for _ in range(50):
        if ap.active():
            break
        time.sleep_ms(100)
    net.wlan, net.mode, net.ssid = ap, "access_point", cfg.AP_SSID
    net.ip = ap.ifconfig()[0]
    print("wifi: own network '%s' at %s" % (cfg.AP_SSID, net.ip))
    return net


def sync_clock():
    """Set the clock from the internet (only works when joined to a network). Returns True on success."""
    try:
        import ntptime
        ntptime.settime()
        return True
    except Exception as exc:
        print("clock: NTP failed (%s); the app will send the time" % exc)
        return False


def keep_alive(net, cfg):
    """Rejoin the network if the connection dropped. Call every few seconds."""
    if net.mode != "station" or net.wlan is None:
        return
    if not net.wlan.isconnected():
        print("wifi: connection lost, reconnecting")
        try:
            net.wlan.connect(cfg.WIFI_SSID, cfg.WIFI_PASSWORD)
        except OSError:
            pass
    else:
        net.ip = net.wlan.ifconfig()[0]
