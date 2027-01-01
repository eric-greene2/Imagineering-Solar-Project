# Solar tracker settings. This is the only file you normally need to edit.
# Pin numbers are GPIO numbers ("GP14"), not the physical pin numbers printed in the diagram.

# ----------------------------------------------------------------- Wi-Fi
# Join an existing network. Leave WIFI_SSID empty to make the panel create its own network instead
# (SSID below, address 192.168.4.1, which is the desktop app's default address).
WIFI_SSID = ""
WIFI_PASSWORD = ""
WIFI_COUNTRY = "US"
WIFI_CONNECT_TIMEOUT_S = 20
HOSTNAME = "solarpanel"

# The panel's own network, used when WIFI_SSID is empty or the connection fails.
AP_SSID = "SolarPanel-Setup"
AP_PASSWORD = "sunshine123"        # at least 8 characters
HTTP_PORT = 80

# ----------------------------------------------- pins (from the wiring diagram)
PIN_SERVO_BASE = 14      # Motor-Base servo signal: GP14, physical pin 19
PIN_SERVO_TOP = 15       # Motor-Top servo signal:  GP15, physical pin 20
PIN_LDR_LEFT = 26        # Photoresistor1 (Left) divider:   GP26 / ADC0, physical pin 31
PIN_LDR_RIGHT = 27       # PhotoResistor2 (Right) divider:  GP27 / ADC1, physical pin 32
I2C_ID = 0               # GP20/GP21 belong to I2C0
PIN_I2C_SDA = 20         # INA219 SDA: GP20, physical pin 26
PIN_I2C_SCL = 21         # INA219 SCL: GP21, physical pin 27
I2C_FREQ = 100000

# --------------------------------------------------------------- INA219
INA219_ADDRESS = 0x40    # default address (A0 and A1 not bridged)
INA219_SHUNT_OHMS = 0.1  # the R100 shunt resistor on common INA219 boards
INA219_MAX_CURRENT_A = 0.4   # the panel is rated 300 mA; 12 V / 40 ohm load = 0.3 A

# ---------------------------------------------------------------- servos
SERVO_FREQ_HZ = 50
SERVO_MIN_US = 500       # pulse width at 0 degrees. Common hobby servos use 500-2500 us.
SERVO_MAX_US = 2500      # If a servo buzzes at an end stop, narrow this range (e.g. 600-2400).
SERVO_SPEED_DPS = 30     # how fast the panel moves (degrees per second). Slower = gentler on the batteries.
SERVO_BASE_TRIM_DEG = 0.0    # small corrections if a horn is mounted a few degrees off
SERVO_TOP_TRIM_DEG = 0.0
# Only one servo moves at a time. "top_first" tilts the panel first, then turns the base; going to a
# stow, that lays the panel flat before it rotates. Use "base_first" to swap the order.
SERVO_ORDER = "top_first"
SERVO_SETTLE_S = 0.5         # pause after one servo arrives before the other starts
SERVO_BOOT_SETTLE_S = 2.0    # at power-up each servo jumps to its saved position; wait this long between them

# --------------------------------------------------------- light sensors
LDR_SAMPLES = 16         # ADC readings averaged per sample
LDR_FULL_SCALE = 0.6     # raw reading (0-1) that counts as full sun. See README "Light sensor setup".
LDR_LEFT_GAIN = 1.0      # match the two sensors if one reads higher in the same light
LDR_RIGHT_GAIN = 1.0
# True if a brighter RIGHT sensor means the base servo should move to a HIGHER angle.
# If the panel turns away from the light, set this to False.
RIGHT_IS_POSITIVE_PAN = True

# ---------------------------------------------------- location and mounting
# The desktop app sends its location and calibration when it connects, and they are saved on the
# Pico. These are only the starting values.
LATITUDE = 42.3601
LONGITUDE = -71.0589
CALIBRATION = {
    "base_heading_deg": 90.0,   # compass direction the panel faces at base 0 degrees (90 = east)
    "base_direction": 1,        # 1 = higher base angle turns clockwise seen from above, -1 = counter-clockwise
    "tilt_flat_angle": 90.0,    # top servo angle at which the panel lies flat
    "tilt_sign": 1,             # 1 or -1, which way a higher top angle tilts the panel
    "pan_min": 0.0, "pan_max": 180.0,
    "tilt_min": 0.0, "tilt_max": 180.0,
    "stow_tilt_offset_deg": 0.0,
}
PARK_AZIMUTH = 90.0      # where the panel waits at night (east, for sunrise)
PARK_ELEVATION = 30.0

# ------------------------------------------------------------- behaviour
SAMPLE_INTERVAL_MS = 1000    # how often the sensors are read
TRACKER = {}                 # optional overrides, e.g. {"eval_interval_s": 60, "max_moves_per_hour": 10}
SAVE_POSE_EVERY_S = 1800     # how often the current position is saved to flash (limits flash wear)

# The watchdog reboots the Pico if the program freezes. Leave it off while you are editing code in
# Thonny (pressing Stop would otherwise reboot the board after 8 seconds). Turn it on for outdoor use.
USE_WATCHDOG = False
