# ESP32 Smart Display (CYD) — MicroPython Demo

Interactive capability demo for the **ESP32-2432S028R "Cheap Yellow Display"**
(2.8" ST7789 panel, XPT2046 touch, RGB LED) running MicroPython.

`main.py` cycles five scenes: SPLASH, COLOR, TOUCH (drag to paint), MOTION
(bouncing balls + FPS), and SYSTEM (panel/CPU/RAM/Wi-Fi). Tap **NEXT**
(bottom-right) to skip; the RGB LED tracks the on-screen hue.

## Hardware / pins

| Signal        | GPIO                          |
| ------------- | ----------------------------- |
| ST7789 LCD    | SCK 14, MOSI 13, MISO 12, CS 15, DC 2, BL 21 (reset tied to EN) |
| XPT2046 touch | CLK 25, DIN 32, OUT 39, CS 33, IRQ 36 |
| RGB LED (active low) | R 4, G 16, B 17        |

The panel runs on SPI(2) at 26 MHz (this firmware rejects >~26.67 MHz); touch
runs on SPI(1) at 2 MHz.

## Files

- `main.py` — the demo app (runs on boot)
- `st7789.py` — vendored MicroPython ST7789 driver
- `vga1_bold_16x32.py` — bitmap font
- `mainHello.py` — minimal "hello" sanity test
- `wifi_credentials.py.example` — copy to `wifi_credentials.py` (optional)
- `ESP32_GENERIC-*.bin` — MicroPython firmware to flash

## Setup

1. Flash the MicroPython firmware to the board (e.g. via esptool or the
   MicroPico extension in VS Code).
2. Copy `main.py`, `st7789.py`, and `vga1_bold_16x32.py` to the device.
3. Optional Wi-Fi: copy `wifi_credentials.py.example` to
   `wifi_credentials.py` and fill in `WIFI_HOSTNAME` and the `WIFI_NETWORKS`
   list (up to three `(ssid, password)` entries). At boot the demo tries each
   in order and keeps the first that connects; empty SSIDs are skipped. Without
   it the demo still runs (SYSTEM shows Wi-Fi offline).
4. Reset the board; `main.py` starts the demo automatically.

## Tuning

If touch axes are swapped or offset, adjust `TOUCH_SWAP_XY` and
`TOUCH_CAL_MIN` / `TOUCH_CAL_MAX` near the top of `main.py`.


# IMPORTANT INFO ON SWITCHING FROM ARDUINO MODE 
Flashing Arduino/PlatformIO overwrites the MicroPython interpreter on the ESP32's flash memory. Whenever you switch back from Arduino to MicroPython, re-flash the ESP32 Generic .bin firmware once (via Thonny or esptool.py --chip esp32 write_flash -z 0x1000 esp32-xxx.bin), and then VS Code can push .py files immediately.

Switching with CLI ...

Choose the standard build: On the MicroPython ESP32 download page
https://micropython.org/download/esp32/ then scroll to the Releases section at the top and click the .bin link next to the latest stable version (such as v1.29.0)

esptool.py --chip esp32 --port /dev/cu.usbserial-XXXX erase_flash

esptool.py --chip esp32 --port /dev/cu.usbserial-XXXX --baud 460800 write_flash -z 0x1000 ESP32_GENERIC-20260824-v1.29.0.bin

# MicroPico
MicroPico works cleanly with standard ESP32 MicroPython boards over serial on macOS:

1. Install the Extension: In VS Code (Cmd+Shift+X), search for MicroPico (by Paul Ober) and install it.
2. Initialize Your Workspace: Open your project folder in VS Code, press Cmd+Shift+P to open the Command Palette, and run MicroPico: Configure project. (If you do this by right clicking on a file in the VSC explorer it will throw an error. If you want to use the context menu, do it on the top level Folder name.)
3. Connect to the Board: Look at the bottom status bar—click the port selector (or run MicroPico: Connect) and choose your /dev/cu.usbserial-* port.
4. Run or Upload Code:
	• Test immediately in RAM: Open any .py file and click Run in the bottom status bar to execute it live on the ESP32 without saving.
	• Push files to flash: Right-click any .py file (or folder) in the VS Code Explorer and select Upload file to Pico (it uploads straight to the ESP32's / root filesystem; name it main.py to auto-run on boot).