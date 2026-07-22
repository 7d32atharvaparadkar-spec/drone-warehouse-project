"""
Warehouse Drone Scan Server
---------------------------
Receives JPEG frames posted by the ESP32-CAM drone, decodes any QR codes /
barcodes found in them, and stores results in SQLite. Exposes a small REST
API that the AI agent (ai_agent.py) and any dashboard can query.

Run:
    pip install -r requirements.txt
    python server.py

Endpoints:
    POST /upload        <- ESP32 posts multipart image here
    GET  /scans          -> list recent scans (?limit=50)
    GET  /scans/<code>   -> history for one specific code
    GET  /stats           -> quick summary counts
"""

import sqlite3
import time
from datetime import datetime, timezone

import cv2
import numpy as np
from flask import Flask, request, jsonify, g
from pyzbar import pyzbar

DB_PATH = "warehouse_scans.db"

app = Flask(__name__)


# ---------- Database helpers ----------

def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS scans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            drone_id TEXT,
            code_data TEXT NOT NULL,
            code_type TEXT,
            timestamp TEXT NOT NULL
        )
    """)
    conn.commit()
    conn.close()


# ---------- Decoding ----------

def decode_codes(image_bytes: bytes):
    """Decode all QR codes / barcodes found in a JPEG image.
    Returns a list of dicts: {data, type}."""
    np_arr = np.frombuffer(image_bytes, np.uint8)
    img = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)
    if img is None:
        return []

    # Basic preprocessing helps a lot with in-flight motion blur / angle
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    gray = cv2.equalizeHist(gray)

    results = []
    for barcode in pyzbar.decode(gray):
        try:
            data = barcode.data.decode("utf-8")
        except UnicodeDecodeError:
            data = barcode.data.hex()
        results.append({"data": data, "type": barcode.type})
    return results


# ---------- Routes ----------

@app.route("/upload", methods=["POST"])
def upload():
    if "image" not in request.files:
        return jsonify({"error": "no image field in form-data"}), 400

    drone_id = request.form.get("drone_id", "unknown")
    image_bytes = request.files["image"].read()

    codes = decode_codes(image_bytes)
    ts = datetime.now(timezone.utc).isoformat()

    db = get_db()
    for c in codes:
        db.execute(
            "INSERT INTO scans (drone_id, code_data, code_type, timestamp) VALUES (?, ?, ?, ?)",
            (drone_id, c["data"], c["type"], ts),
        )
    db.commit()

    return jsonify({"found": len(codes), "codes": codes, "timestamp": ts})


@app.route("/scans", methods=["GET"])
def list_scans():
    limit = int(request.args.get("limit", 50))
    db = get_db()
    rows = db.execute(
        "SELECT * FROM scans ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    return jsonify([dict(r) for r in rows])


@app.route("/scans/<code>", methods=["GET"])
def scan_history(code):
    db = get_db()
    rows = db.execute(
        "SELECT * FROM scans WHERE code_data = ? ORDER BY id DESC", (code,)
    ).fetchall()
    return jsonify([dict(r) for r in rows])


@app.route("/stats", methods=["GET"])
def stats():
    db = get_db()
    total = db.execute("SELECT COUNT(*) c FROM scans").fetchone()["c"]
    unique = db.execute("SELECT COUNT(DISTINCT code_data) c FROM scans").fetchone()["c"]
    last = db.execute("SELECT timestamp FROM scans ORDER BY id DESC LIMIT 1").fetchone()
    return jsonify({
        "total_scans": total,
        "unique_packages": unique,
        "last_scan_at": last["timestamp"] if last else None,
    })


if __name__ == "__main__":
    init_db()
    # host="0.0.0.0" so the ESP32 on the same network can reach it
    app.run(host="0.0.0.0", port=5000, debug=True)
