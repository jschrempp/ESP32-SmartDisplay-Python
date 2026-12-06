# this project runs on the ESP32 board from
# this site: https://techbyzhizhu-coder.github.io/esp32-2.8inch-screen--manual/#specs
#
# Board: ESP32-2432S028R "Cheap Yellow Display" (CYD), ST7789 panel.
# LCD native size 240x320; SCK=14; MOSI=13; CS=15; DC=2; backlight=21.
# LCD reset is tied to ESP32 EN (no separate reset GPIO).
#
# Driver: russhughes/st7789py_mpy, vendored here as st7789.py.

from machine import Pin, SPI
import st7789

spi = SPI(1, baudrate=40000000,
          sck=Pin(14), mosi=Pin(13), miso=None)

backlight = Pin(21, Pin.OUT)

# Pass the panel's NATIVE size (240x320); rotation=1 gives landscape 320x240.
# The constructor already does hard_reset + init + fill and turns the
# backlight on, so do not call display.init() separately.
display = st7789.ST7789(
    spi, 240, 320,
    reset=None,
    dc=Pin(2, Pin.OUT),
    cs=Pin(15, Pin.OUT),
    backlight=backlight,
    rotation=1,
)

display.fill(st7789.BLACK)

font = None
for name in ("vga1_bold_16x32", "vga1_16x32", "vga2_16x32",
             "vga1_8x16", "vga2_8x16", "vga1_16x16"):
    try:
        font = __import__(name)
        break
    except ImportError:
        pass

if font is None:
    print("No bitmap font module found on the board.")
else:
    display.text(font, "hello", 10, 100, st7789.WHITE, st7789.BLACK)
    print("hello written using", font.__name__)

print("Finished.")
