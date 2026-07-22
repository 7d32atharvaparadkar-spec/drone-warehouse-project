# Warehouse Drone Scanner

A drone-mounted ESP32-CAM scans QR codes / barcodes on packages, streams the
images to a local server for decoding, and an AI agent sits on top to answer
questions and flag anomalies.

## Architecture

```
[Drone + ESP32-CAM] --WiFi (JPEG POST)--> [server.py: Flask + OpenCV + pyzbar]
                                                |
                                                v
                                        [SQLite: warehouse_scans.db]
                                                |
                                                v
                                    [ai_agent.py: Claude + tool use]
```

Why images are decoded server-side instead of on the ESP32:
- ESP32 has limited RAM/CPU; decoding libraries on-device are slow and less
  accurate at flight speeds/angles.
- The server can use OpenCV preprocessing (histogram equalization, etc.) and
  pyzbar, which is far more robust, and is easy to update without reflashing
  hardware.

## Files

- `esp32_cam_scanner.ino` — Arduino firmware for the ESP32-CAM. Captures a
  frame every 2 seconds (or on a GPIO trigger from your flight controller)
  and POSTs it to the server.
- `server.py` — Flask server: receives images, decodes codes, stores scans
  in SQLite, exposes a REST API (`/upload`, `/scans`, `/stats`).
- `ai_agent.py` — Command-line agent using the Anthropic API with tool use.
  Ask it things like `"any duplicate scans in the last hour?"` and it will
  query the server and answer.
- `requirements.txt` — Python dependencies.

## Setup

### 1. Server
```bash
pip install -r requirements.txt
python server.py
```
This starts the server on `0.0.0.0:5000`. Note the machine's local IP
(e.g. `192.168.1.50`) — the drone needs it.

### 2. ESP32-CAM firmware
1. Open `esp32_cam_scanner.ino` in Arduino IDE (install the `esp32` board
   package and select **AI Thinker ESP32-CAM** as the board).
2. Edit the top of the file:
   - `WIFI_SSID` / `WIFI_PASSWORD`
   - `SERVER_URL` → `http://<your-server-ip>:5000/upload`
3. Flash it. Use a USB-to-serial adapter (FTDI); connect GPIO0 to GND during
   flashing, then disconnect and reset to run normally.
4. Mount the module on the drone with the lens facing down/forward toward
   packages, with the antenna/WiFi path unobstructed by the frame.

### 3. AI agent
```bash
export ANTHROPIC_API_KEY=sk-...
python ai_agent.py "How many unique packages have we scanned today?"
```

## Practical notes for the drone build

- **Vibration & motion blur**: rolling-shutter cameras like the OV2640 blur
  easily on a moving drone. Use the GPIO-trigger mode (hover-and-scan) rather
  than continuous timer scanning for higher decode accuracy, and consider a
  small vibration-dampening mount for the camera.
- **WiFi range/reliability**: warehouses often have WiFi dead zones near
  metal shelving. If uploads fail often, consider adding a local buffer
  (save to SD card, retry later) or an on-board WiFi mesh extender.
- **Power**: ESP32-CAM draws more current when the WiFi radio is active
  during transmission — size the drone's power budget accordingly if it's
  running off the same battery as flight electronics (recommended: separate
  battery/BEC for the companion electronics).
- **Regulatory**: check local drone regulations for indoor commercial use
  in your warehouse's jurisdiction before flying routinely.

## Next steps you may want
- A live dashboard (simple HTML page polling `/scans` and `/stats`).
- Flight-path automation (e.g., MAVLink/ArduPilot integration) so the drone
  autonomously navigates aisles and only the scan-trigger logic above needs
  wiring to your flight controller.
- Package matching against a manifest/inventory system (compare scanned
  codes to an expected packing list) — the `ai_agent.py` tool-use pattern is
  the easiest place to add that.
