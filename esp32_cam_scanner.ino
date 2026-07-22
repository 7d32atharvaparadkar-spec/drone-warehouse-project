/*
  ESP32-CAM Warehouse Drone Scanner
  ---------------------------------
  Board: AI-Thinker ESP32-CAM (adjust pins if using a different board)

  What it does:
  - Connects to WiFi
  - Every SCAN_INTERVAL_MS, grabs a JPEG frame from the camera
  - POSTs it to the server's /upload endpoint (multipart/form-data)
  - Server decodes QR/barcodes and stores results (see server.py)

  Why send raw images instead of decoding on-device:
  - ESP32 has limited RAM/CPU; QR/barcode libraries on-device are slow
    and unreliable at drone-flight speeds/angles.
  - The server (OpenCV + pyzbar) is far more robust and easy to update.

  Optional: wire a GPIO pin to your flight controller so it triggers a
  scan on demand (e.g., when hovering over a package) instead of on a
  fixed timer. See TRIGGER_PIN below.
*/

#include "esp_camera.h"
#include <WiFi.h>
#include <HTTPClient.h>

// ---------- USER CONFIG ----------
const char* WIFI_SSID     = "YOUR_WIFI_SSID";
const char* WIFI_PASSWORD = "YOUR_WIFI_PASSWORD";
const char* SERVER_URL    = "http://192.168.1.50:5000/upload"; // your server's IP:port
const char* DRONE_ID      = "drone-01";

const unsigned long SCAN_INTERVAL_MS = 2000; // scan every 2s (timer mode)
#define USE_GPIO_TRIGGER   false   // set true to scan only when TRIGGER_PIN goes HIGH
#define TRIGGER_PIN        13
// ----------------------------------

// AI-Thinker ESP32-CAM pin map
#define PWDN_GPIO_NUM     32
#define RESET_GPIO_NUM    -1
#define XCLK_GPIO_NUM      0
#define SIOD_GPIO_NUM     26
#define SIOC_GPIO_NUM     27
#define Y9_GPIO_NUM       35
#define Y8_GPIO_NUM       34
#define Y7_GPIO_NUM       39
#define Y6_GPIO_NUM       36
#define Y5_GPIO_NUM       21
#define Y4_GPIO_NUM       19
#define Y3_GPIO_NUM       18
#define Y2_GPIO_NUM        5
#define VSYNC_GPIO_NUM    25
#define HREF_GPIO_NUM     23
#define PCLK_GPIO_NUM     22

unsigned long lastScan = 0;

bool initCamera() {
  camera_config_t config;
  config.ledc_channel = LEDC_CHANNEL_0;
  config.ledc_timer   = LEDC_TIMER_0;
  config.pin_d0 = Y2_GPIO_NUM;  config.pin_d1 = Y3_GPIO_NUM;
  config.pin_d2 = Y4_GPIO_NUM;  config.pin_d3 = Y5_GPIO_NUM;
  config.pin_d4 = Y6_GPIO_NUM;  config.pin_d5 = Y7_GPIO_NUM;
  config.pin_d6 = Y8_GPIO_NUM;  config.pin_d7 = Y9_GPIO_NUM;
  config.pin_xclk  = XCLK_GPIO_NUM;
  config.pin_pclk  = PCLK_GPIO_NUM;
  config.pin_vsync = VSYNC_GPIO_NUM;
  config.pin_href  = HREF_GPIO_NUM;
  config.pin_sccb_sda = SIOD_GPIO_NUM;
  config.pin_sccb_scl = SIOC_GPIO_NUM;
  config.pin_pwdn  = PWDN_GPIO_NUM;
  config.pin_reset = RESET_GPIO_NUM;
  config.xclk_freq_hz = 20000000;
  config.pixel_format = PIXFORMAT_JPEG;

  // Higher resolution = better decode accuracy but slower/bigger upload.
  // SVGA (800x600) is a good balance for QR/barcode reading in flight.
  if (psramFound()) {
    config.frame_size = FRAMESIZE_SVGA;
    config.jpeg_quality = 10; // lower number = higher quality
    config.fb_count = 2;
  } else {
    config.frame_size = FRAMESIZE_VGA;
    config.jpeg_quality = 12;
    config.fb_count = 1;
  }

  esp_err_t err = esp_camera_init(&config);
  if (err != ESP_OK) {
    Serial.printf("Camera init failed: 0x%x\n", err);
    return false;
  }

  // Optional: improve sharpness/exposure for scanning small codes
  sensor_t* s = esp_camera_sensor_get();
  s->set_sharpness(s, 2);
  s->set_brightness(s, 1);
  return true;
}

void connectWiFi() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.print("Connecting to WiFi");
  while (WiFi.status() != WL_CONNECTED) {
    delay(400);
    Serial.print(".");
  }
  Serial.println("\nConnected: " + WiFi.localIP().toString());
}

void sendFrame(camera_fb_t* fb) {
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("WiFi not connected, skipping upload");
    return;
  }

  HTTPClient http;
  http.begin(SERVER_URL);

  String boundary = "----WarehouseDroneBoundary";
  String head = "--" + boundary + "\r\n"
    "Content-Disposition: form-data; name=\"drone_id\"\r\n\r\n" + String(DRONE_ID) + "\r\n"
    "--" + boundary + "\r\n"
    "Content-Disposition: form-data; name=\"image\"; filename=\"frame.jpg\"\r\n"
    "Content-Type: image/jpeg\r\n\r\n";
  String tail = "\r\n--" + boundary + "--\r\n";

  size_t totalLen = head.length() + fb->len + tail.length();
  uint8_t* body = (uint8_t*) malloc(totalLen);
  if (!body) {
    Serial.println("malloc failed, skipping upload");
    http.end();
    return;
  }
  memcpy(body, head.c_str(), head.length());
  memcpy(body + head.length(), fb->buf, fb->len);
  memcpy(body + head.length() + fb->len, tail.c_str(), tail.length());

  http.addHeader("Content-Type", "multipart/form-data; boundary=" + boundary);
  int code = http.POST(body, totalLen);
  Serial.printf("Upload response: %d\n", code);

  free(body);
  http.end();
}

void setup() {
  Serial.begin(115200);
  if (USE_GPIO_TRIGGER) pinMode(TRIGGER_PIN, INPUT);

  if (!initCamera()) {
    Serial.println("Camera failed, halting.");
    while (true) delay(1000);
  }
  connectWiFi();
}

void loop() {
  bool shouldScan = false;

  if (USE_GPIO_TRIGGER) {
    shouldScan = digitalRead(TRIGGER_PIN) == HIGH;
  } else {
    shouldScan = (millis() - lastScan >= SCAN_INTERVAL_MS);
  }

  if (shouldScan) {
    lastScan = millis();
    camera_fb_t* fb = esp_camera_fb_get();
    if (!fb) {
      Serial.println("Frame capture failed");
    } else {
      sendFrame(fb);
      esp_camera_fb_return(fb);
    }
  }

  // Reconnect WiFi if dropped (common on drones due to motor noise/vibration)
  if (WiFi.status() != WL_CONNECTED) {
    connectWiFi();
  }

  delay(50);
}
