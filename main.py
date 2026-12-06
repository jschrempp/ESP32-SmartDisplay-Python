"""
Capability demo for the ESP32-2432S028R "Cheap Yellow Display" (CYD), an
ST7789 panel board. Copy this file to the root of the device filesystem as
``main.py``.

It cycles through scenes that exercise the board's features:

  1. SPLASH  - boot banner and an animated colour sweep
  2. COLOR   - colour bars, a hue gradient, shapes and text rendering
  3. TOUCH   - drag on the panel to paint (XPT2046 resistive touch)
  4. MOTION  - bouncing balls with a live FPS readout
  5. SYSTEM  - panel, CPU, RAM, Wi-Fi status and uptime

Tap the NEXT button (bottom-right) to change scene, or let it auto-advance.
The RGB LED tracks the hue of whatever is on screen.

Hardware (same wiring as the Arduino/PlatformIO build):
  ST7789 240x320 SPI  : MOSI 13, SCLK 14, MISO 12, CS 15, DC 2, RST nc, BL 21
  XPT2046 touch SPI   : CLK 25, MOSI(DIN) 32, MISO(OUT) 39, CS 33, IRQ 36
  RGB LED (active low): R 4, G 16, B 17

Only the vendored MicroPython modules are used: ``st7789`` for the panel and
``framebuf`` indirectly; everything else is standard (machine, network, math,
time, gc).

Notes:
  * The panel runs on SPI(2) so SPI(1) is free for the touch panel. The display
    clock is kept at 26 MHz because this firmware rejects anything above
    ~26.67 MHz on the SPI master.
  * If X and Y appear swapped or skewed on your unit, adjust the touch
    calibration constants below.
  * Wi-Fi is optional: with no credentials the demo still runs, showing the
    Wi-Fi card as offline.
"""

import gc
import math
import time

from machine import Pin, SPI

import st7789

try:
    import network
except ImportError:
    network = None

try:
    import wifi_credentials as _wifi
except ImportError:
    _wifi = None

WIFI_HOSTNAME = getattr(_wifi, "WIFI_HOSTNAME", "esp32-display")

WIFI_NETWORKS = list(getattr(_wifi, "WIFI_NETWORKS", None) or [])
if not WIFI_NETWORKS and getattr(_wifi, "WIFI_SSID", ""):
    WIFI_NETWORKS = [(_wifi.WIFI_SSID, getattr(_wifi, "WIFI_PASS", ""))]

try:
    import vga1_bold_16x32 as FONT
except ImportError:
    FONT = None


# ---------------------------------------------------------------------------
# Pin map
# ---------------------------------------------------------------------------
TFT_MISO = 12
TFT_MOSI = 13
TFT_SCLK = 14
TFT_CS = 15
TFT_DC = 2
TFT_BL = 21

TOUCH_CLK = 25
TOUCH_CS = 33
TOUCH_DIN = 32
TOUCH_OUT = 39
TOUCH_IRQ = 36

LED_R = 4
LED_G = 16
LED_B = 17


# ---------------------------------------------------------------------------
# Layout and palette
# ---------------------------------------------------------------------------
W = 320
H = 240
HEADER_H = 34
NEXT_RECT = (W - 88, H - 36, 84, 34)

BG = st7789.color565(8, 10, 18)
HEADER_BG = st7789.color565(16, 20, 32)
ACCENT = st7789.color565(0, 220, 255)
SILVER = st7789.color565(150, 160, 180)
ORANGE = st7789.color565(255, 140, 0)

SCENES = ("SPLASH", "COLOR", "TOUCH", "MOTION", "SYSTEM")
SCENE_DURATION_MS = (3500, 6000, 15000, 8000, 8000)

TOUCH_RAW_GUARD_MIN = 200
TOUCH_RAW_GUARD_MAX = 3900
TOUCH_CAL_MIN = 250
TOUCH_CAL_MAX = 3800
TOUCH_SWAP_XY = True

FPS_WINDOW_MS = 500
NEXT_DEBOUNCE_MS = 350
NEXT_HIT_PAD = 6
WIFI_CONNECT_TIMEOUT_MS = 10000
TOUCH_IDLE_MS = 1500


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def clamp(value, low, high):
    if value < low:
        return low
    if value > high:
        return high
    return value


def map_range(value, in_low, in_high, out_low, out_high):
    return (value - in_low) * (out_high - out_low) // (in_high - in_low)


def hsv_to_rgb(h, s=255, v=255):
    region, remainder = divmod(h, 60)
    remainder = remainder * 255 // 60
    p = (v * (255 - s)) >> 8
    q = (v * (255 - ((s * remainder) >> 8))) >> 8
    t = (v * (255 - ((s * (255 - remainder)) >> 8))) >> 8

    if region == 0:
        return v, t, p
    if region == 1:
        return q, v, p
    if region == 2:
        return p, v, t
    if region == 3:
        return p, q, v
    if region == 4:
        return t, p, v
    return v, p, q


def hsv_to_color(h, s=255, v=255):
    return st7789.color565(*hsv_to_rgb(h, s, v))


# ---------------------------------------------------------------------------
# XPT2046 resistive touch controller
# ---------------------------------------------------------------------------
class Touch:
    """XPT2046 over a dedicated SPI bus, mapped to screen pixels."""

    def __init__(self, spi, cs, irq=None):
        self._spi = spi
        self._cs = Pin(cs, Pin.OUT)
        self._cs.value(1)
        self._irq = Pin(irq, Pin.IN) if irq is not None else None

    def _read(self, command):
        self._cs.value(0)
        self._spi.write(bytes((command,)))
        data = self._spi.read(2)
        self._cs.value(1)
        return ((data[0] << 8) | data[1]) >> 3 & 0x0FFF

    def is_pressed(self):
        if self._irq is None:
            return True
        return self._irq.value() == 0

    def point(self):
        """Return an (x, y) screen coordinate, or None when not pressed."""
        if not self.is_pressed():
            return None

        raw_x = raw_y = 0
        for _ in range(3):
            raw_x = self._read(0xD0)
            raw_y = self._read(0x90)
            if (TOUCH_RAW_GUARD_MIN <= raw_x <= TOUCH_RAW_GUARD_MAX
                    and TOUCH_RAW_GUARD_MIN <= raw_y <= TOUCH_RAW_GUARD_MAX):
                break
        else:
            return None

        if TOUCH_SWAP_XY:
            raw_x, raw_y = raw_y, raw_x
        x = clamp(map_range(raw_x, TOUCH_CAL_MIN, TOUCH_CAL_MAX, 0, W), 0, W - 1)
        y = clamp(map_range(raw_y, TOUCH_CAL_MIN, TOUCH_CAL_MAX, 0, H), 0, H - 1)
        return x, y


# ---------------------------------------------------------------------------
# Demo application
# ---------------------------------------------------------------------------
class Demo:
    """Drives the panel, touch and RGB LED through a set of demo scenes."""

    def __init__(self):
        display_spi = SPI(
            2, baudrate=26_000_000, sck=Pin(TFT_SCLK),
            mosi=Pin(TFT_MOSI), miso=Pin(TFT_MISO), polarity=0, phase=0)
        self.d = st7789.ST7789(
            display_spi, 240, 320, reset=None,
            dc=Pin(TFT_DC, Pin.OUT), cs=Pin(TFT_CS, Pin.OUT),
            backlight=Pin(TFT_BL, Pin.OUT), rotation=1)

        touch_spi = SPI(
            1, baudrate=2_000_000, sck=Pin(TOUCH_CLK),
            mosi=Pin(TOUCH_DIN), miso=Pin(TOUCH_OUT), polarity=0, phase=0)
        self.touch = Touch(touch_spi, TOUCH_CS, TOUCH_IRQ)

        self.leds = (
            Pin(LED_R, Pin.OUT), Pin(LED_G, Pin.OUT), Pin(LED_B, Pin.OUT))
        for led in self.leds:
            led.value(1)

        self.wlan = None
        if network is not None:
            try:
                self.wlan = network.WLAN(network.STA_IF)
                self.wlan.active(True)
                try:
                    self.wlan.config(dhcp_hostname=WIFI_HOSTNAME)
                except (ValueError, OSError):
                    pass
            except Exception:
                self.wlan = None

        self.scene = 0
        self.scene_start = time.ticks_ms()
        self.hue = 0

        self._pressed = False
        self._point = (0, 0)
        self._paint_hue = 0
        self._last_touch_ms = 0
        self._last_next_ms = 0
        self._next_armed = True

        self._frames = 0
        self._fps = 0.0
        self._fps_ms = time.ticks_ms()

        self._balls = []
        self._last_motion_ms = 0
        self._system_ms = 0
        self._system_pending = []
        self._system_drawn = []

        self._font_missing = FONT is None
        self._net_index = 0
        self._net_connecting = False
        self._net_deadline = 0

    # -- lifecycle --------------------------------------------------------
    def run(self):
        self._enter_scene()
        while True:
            self._loop()

    def _loop(self):
        now = time.ticks_ms()

        self._poll_touch(now)
        self._step_scene(now)
        self._step_wifi(now)

        self.hue = (self.hue + 2) % 360
        self._update_leds()
        self._update_fps(now)

        if self._pressed:
            return
        if (self.scene == 2
                and time.ticks_diff(now, self._last_touch_ms) < TOUCH_IDLE_MS):
            return
        if (time.ticks_diff(now, self.scene_start)
                > SCENE_DURATION_MS[self.scene]):
            self._next_scene()

    def _next_scene(self):
        self.scene = (self.scene + 1) % len(SCENES)
        self._enter_scene()

    def _enter_scene(self):
        self.scene_start = time.ticks_ms()
        self._last_touch_ms = self.scene_start
        self._pressed = False
        self.d.fill(BG)
        if self.scene == 0:
            self._enter_splash()
        elif self.scene == 1:
            self._enter_color()
        elif self.scene == 2:
            self._enter_touch()
        elif self.scene == 3:
            self._enter_motion()
        else:
            self._enter_system()
        self._draw_chrome(SCENES[self.scene])

    # -- chrome -----------------------------------------------------------
    def _text(self, s, x, y, color, bg):
        if FONT is not None:
            self.d.text(FONT, s, x, y, color, bg)

    def _draw_chrome(self, title):
        d = self.d
        d.fill_rect(0, 0, W, HEADER_H, HEADER_BG)
        d.hline(0, HEADER_H - 1, W, ACCENT)
        self._text(title, 6, 1, ACCENT, HEADER_BG)

        bx, by, bw, bh = NEXT_RECT
        d.fill_rect(bx, by, bw, bh, HEADER_BG)
        d.rect(bx, by, bw, bh, ACCENT)
        self._text("NEXT", bx + 10, by + 1, ACCENT, HEADER_BG)

        self._draw_fps()

    def _draw_fps(self):
        label = "{} FPS".format(int(self._fps))
        x = W - len(label) * 16 - 6
        self.d.fill_rect(W - 6 * 16 - 6, 0, 6 * 16 + 6, HEADER_H - 1, HEADER_BG)
        self._text(label, x, 1, st7789.WHITE, HEADER_BG)

    def _update_fps(self, now):
        self._frames += 1
        elapsed = time.ticks_diff(now, self._fps_ms)
        if elapsed >= FPS_WINDOW_MS:
            self._fps = self._frames * 1000.0 / elapsed
            self._frames = 0
            self._fps_ms = now
            self._draw_fps()

    # -- input ------------------------------------------------------------
    def _in_next(self, x, y):
        bx, by, bw, bh = NEXT_RECT
        return (bx - NEXT_HIT_PAD <= x <= bx + bw + NEXT_HIT_PAD
                and by - NEXT_HIT_PAD <= y <= by + bh + NEXT_HIT_PAD)

    def _poll_touch(self, now):
        point = self.touch.point()
        if point is None:
            self._pressed = False
            self._next_armed = True
            return

        x, y = point
        self._last_touch_ms = now
        if self._in_next(x, y):
            if (self._next_armed
                    and time.ticks_diff(now, self._last_next_ms)
                    > NEXT_DEBOUNCE_MS):
                self._last_next_ms = now
                self._next_armed = False
                self._next_scene()
                self._pressed = True
            return

        self._next_armed = True
        if not self._pressed:
            self._pressed = True
            self._point = point
            self._scene_press(x, y)
        else:
            self._scene_drag(self._point, point)
            self._point = point

    def _scene_press(self, x, y):
        if self.scene == 2 and y > HEADER_H + 4 and y < NEXT_RECT[1]:
            self._paint_hue = (self._paint_hue + 37) % 360
            self._paint(x, y)

    def _scene_drag(self, start, end):
        if (self.scene == 2 and end[1] > HEADER_H + 4
                and end[1] < NEXT_RECT[1]):
            self._paint_line(start, end)

    # -- scenes -----------------------------------------------------------
    def _enter_splash(self):
        d = self.d
        self._text("ESP32", 112, 48, st7789.WHITE, BG)
        self._text("SMART", 96, 84, ACCENT, BG)
        self._text("DISPLAY", 72, 120, st7789.YELLOW, BG)
        for x in range(W):
            v = 140 + int(60 * math.sin(x * 0.05))
            d.fill_rect(x, H - 30, 1, 30, hsv_to_color(x * 360 // W, v=v))

    def _enter_color(self):
        d = self.d
        bars = (st7789.RED, ORANGE, st7789.YELLOW, st7789.GREEN,
                st7789.CYAN, st7789.BLUE, st7789.MAGENTA, st7789.WHITE)
        for i, color in enumerate(bars):
            d.fill_rect(i * 40, 36, 40, 22, color)

        for x in range(W):
            d.vline(x, 60, 24, hsv_to_color(x * 360 // W))

        self._text("TEXT 320x240", 6, 90, st7789.WHITE, BG)

        d.fill_rect(6, 126, 62, 34, st7789.GREEN)
        d.rect(74, 126, 62, 34, st7789.WHITE)
        self._fill_circle(170, 143, 18, st7789.CYAN)
        self._fill_circle(226, 143, 18, st7789.MAGENTA)
        self._fill_circle(226, 143, 14, BG)
        d.line(278, 160, 292, 126, st7789.YELLOW)
        d.line(292, 126, 308, 160, st7789.YELLOW)
        d.line(308, 160, 278, 160, st7789.YELLOW)

        self._text("COLOR DEMO", 6, 170, ACCENT, BG)

    def _enter_touch(self):
        self._paint_hue = 0
        self._text("DRAG TO PAINT", 64, HEADER_H + 8, SILVER, BG)

    def _paint(self, x, y):
        self.d.fill_rect(x - 3, y - 3, 7, 7, hsv_to_color(self._paint_hue))

    def _paint_line(self, start, end):
        x0, y0 = start
        x1, y1 = end
        dx = abs(x1 - x0)
        dy = -abs(y1 - y0)
        sx = 1 if x0 < x1 else -1
        sy = 1 if y0 < y1 else -1
        err = dx + dy
        color = hsv_to_color(self._paint_hue)
        while True:
            self.d.fill_rect(x0 - 2, y0 - 2, 5, 5, color)
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy

    def _enter_motion(self):
        self._balls = []
        self._last_motion_ms = time.ticks_ms()
        palette = (st7789.RED, st7789.GREEN, st7789.CYAN,
                   st7789.MAGENTA, st7789.YELLOW, ORANGE)
        self._ball_r = 6
        self._ball_size = 2 * self._ball_r + 1
        self._ball_sprites = {}
        for color in palette:
            self._ball_sprites[color] = self._make_ball_sprite(color)
        speeds = (60.0, 90.0, 120.0, 150.0, 180.0, 210.0, 90.0, 150.0)
        for i in range(8):
            angle = i * 0.9
            speed = speeds[i]
            vx = speed * math.cos(angle)
            vy = speed * math.sin(angle)
            if -5.0 < vx < 5.0:
                vx = 5.0 if vx >= 0 else -5.0
            if -5.0 < vy < 5.0:
                vy = 5.0 if vy >= 0 else -5.0
            self._balls.append([
                40 + i * 32, 60 + (i % 3) * 40, vx, vy,
                palette[i % len(palette)],
            ])

    def _make_ball_sprite(self, color):
        r = self._ball_r
        size = self._ball_size
        hi = (color >> 8) & 0xFF
        lo = color & 0xFF
        bhi = (BG >> 8) & 0xFF
        blo = BG & 0xFF
        rr = r * r
        buf = bytearray(size * size * 2)
        for dy in range(-r, r + 1):
            dx = int(math.sqrt(rr - dy * dy))
            row = (dy + r) * size
            for x in range(size):
                i = (row + x) * 2
                if -dx <= x - r <= dx:
                    buf[i], buf[i + 1] = hi, lo
                else:
                    buf[i], buf[i + 1] = bhi, blo
        return buf

    def _enter_system(self):
        self._system_ms = time.ticks_ms()
        lines = self._system_lines()
        self._system_drawn = list(lines)
        self._system_pending = list(enumerate(lines))

    def _system_lines(self):
        try:
            freq = "{} MHz".format(machine_freq_mhz())
        except Exception:
            freq = "CPU n/a"
        ram = "RAM {} KB".format(gc.mem_free() // 1024)
        return ("PANEL 320x240", "DRIVER ST7789", freq, ram, self._wifi_line())

    def _wifi_line(self):
        if self.wlan is None:
            return "WIFI n/a"
        try:
            if self.wlan.isconnected():
                return "IP " + self.wlan.ifconfig()[0]
        except Exception:
            pass
        if self._net_connecting or self._net_index < len(WIFI_NETWORKS):
            return "WIFI {}".format(min(self._net_index + 1, len(WIFI_NETWORKS)))
        return "WIFI offline"

    # -- Wi-Fi bring-up (non-blocking) ------------------------------------
    def _step_wifi(self, now):
        if self.wlan is None or self._net_index >= len(WIFI_NETWORKS):
            return
        if self.wlan.isconnected():
            self._net_connecting = False
            self._net_index = len(WIFI_NETWORKS)
            return
        if not self._net_connecting:
            self._start_next_network(now)
            return
        if time.ticks_diff(now, self._net_deadline) >= 0:
            try:
                self.wlan.disconnect()
            except Exception:
                pass
            self._net_connecting = False
            self._net_index += 1

    def _start_next_network(self, now):
        while self._net_index < len(WIFI_NETWORKS):
            entry = WIFI_NETWORKS[self._net_index]
            ssid = entry[0]
            password = entry[1] if len(entry) > 1 else ""
            if not ssid:
                self._net_index += 1
                continue
            try:
                self.wlan.connect(ssid, password)
            except Exception:
                self._net_index += 1
                continue
            self._net_connecting = True
            self._net_deadline = time.ticks_add(now, WIFI_CONNECT_TIMEOUT_MS)
            return

    def _draw_system_line(self, index, line):
        y = HEADER_H + 2 + index * 34
        self.d.fill_rect(6, y, W - 12, 32, BG)
        self._text(line, 6, y, st7789.WHITE, BG)

    def _step_system(self, now):
        if self._system_pending:
            index, line = self._system_pending.pop(0)
            self._draw_system_line(index, line)
            return

        if time.ticks_diff(now, self._system_ms) >= 500:
            self._system_ms = now
            lines = self._system_lines()
            for index in range(len(lines)):
                if lines[index] != self._system_drawn[index]:
                    self._system_drawn[index] = lines[index]
                    self._system_pending.append((index, lines[index]))

    # -- per-frame scene update ------------------------------------------
    def _step_scene(self, now):
        if self.scene == 0:
            self._step_splash(now)
        elif self.scene == 3:
            self._step_motion(now)
        elif self.scene == 4:
            self._step_system(now)

    def _step_splash(self, now):
        x = (time.ticks_diff(now, self.scene_start) // 4) % W
        self.d.fill_rect(0, 158, W, 6, BG)
        self.d.fill_rect(0, 158, x, 6, ACCENT)

    def _step_motion(self, now):
        dt = time.ticks_diff(now, self._last_motion_ms) / 1000.0
        self._last_motion_ms = now
        if dt <= 0.0:
            return
        if dt > 0.1:
            dt = 0.1

        d = self.d
        r = self._ball_r
        size = self._ball_size
        sprites = self._ball_sprites
        min_x, max_x = r + 4, W - r - 4
        min_y, max_y = HEADER_H + r + 4, H - r - 40
        for ball in self._balls:
            x, y, vx, vy, color = ball
            ix = int(x + 0.5)
            iy = int(y + 0.5)
            d.fill_rect(ix - r, iy - r, size, size, BG)

            x += vx * dt
            y += vy * dt
            if x <= min_x:
                x = min_x
                vx = -vx
            elif x >= max_x:
                x = max_x
                vx = -vx
            if y <= min_y:
                y = min_y
                vy = -vy
            elif y >= max_y:
                y = max_y
                vy = -vy
            ball[0], ball[1], ball[2], ball[3] = x, y, vx, vy

            ix = int(x + 0.5)
            iy = int(y + 0.5)
            d.blit_buffer(sprites[color], ix - r, iy - r, size, size)

    # -- drawing helpers --------------------------------------------------
    def _fill_circle(self, x0, y0, r, color):
        d = self.d
        rr = r * r
        for dy in range(-r, r + 1):
            dx = int(math.sqrt(rr - dy * dy))
            d.fill_rect(x0 - dx, y0 + dy, 2 * dx + 1, 1, color)

    # -- RGB LED ----------------------------------------------------------
    def _update_leds(self):
        r, g, b = hsv_to_rgb(self.hue)
        red, green, blue = self.leds
        red.value(0 if r > 127 else 1)
        green.value(0 if g > 127 else 1)
        blue.value(0 if b > 127 else 1)


def machine_freq_mhz():
    from machine import freq
    return freq() // 1_000_000


def main():
    demo = Demo()
    if demo._font_missing:
        print("Warning: no bitmap font module found; text will be skipped.")
    demo.run()


main()
