"""
CDTP Robot Evaluator — FastAPI Backend (Android + BLE Edition)
Telemetry arrives from the frontend (which reads BLE directly).
WebSocket bridge, ArUco tracking, SQLite results, auto-HTTPS.
"""

import asyncio
import hashlib
import json
import math
import os
import sqlite3
import ssl
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import cv2
import numpy as np
import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from starlette.websockets import WebSocketState

# ──────────────────────────────────────────────
# App setup
# ──────────────────────────────────────────────
app = FastAPI(title="CDTP Robot Evaluator")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

BASE_DIR = Path(__file__).resolve().parent
VIDEOS_DIR = BASE_DIR / "videos"
VIDEOS_DIR.mkdir(exist_ok=True)
DB_PATH = BASE_DIR / "results.db"
CERT_DIR = BASE_DIR / "certs"

# ──────────────────────────────────────────────
# Self-signed certificate generation (for HTTPS)
# ──────────────────────────────────────────────

def ensure_ssl_certs() -> tuple[str, str]:
    """Generate a self-signed cert if none exists. Returns (certfile, keyfile)."""
    CERT_DIR.mkdir(exist_ok=True)
    cert_file = CERT_DIR / "server.crt"
    key_file = CERT_DIR / "server.key"

    if cert_file.exists() and key_file.exists():
        return str(cert_file), str(key_file)

    from cryptography import x509
    from cryptography.x509.oid import NameOID
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    import datetime as dt
    import ipaddress

    print("[SSL] Generating self-signed certificate...")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    # Collect all local IPs for the SAN
    import socket
    hostname = socket.gethostname()
    local_ips = set()
    try:
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            local_ips.add(info[4][0])
    except Exception:
        pass
    local_ips.add("127.0.0.1")

    san_entries = [
        x509.DNSName("localhost"),
        x509.DNSName(hostname),
    ]
    for ip in local_ips:
        try:
            san_entries.append(x509.IPAddress(ipaddress.ip_address(ip)))
        except ValueError:
            pass

    subject = issuer = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, f"CDTP-{hostname}"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "CDTP Robot Evaluator"),
    ])
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(dt.datetime.now(dt.timezone.utc))
        .not_valid_after(dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=365))
        .add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
        .sign(key, hashes.SHA256())
    )

    key_file.write_bytes(key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    ))
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))

    print(f"[SSL] Certificate saved to {cert_file}")
    print(f"[SSL] SANs: {[str(s) for s in san_entries]}")
    return str(cert_file), str(key_file)

# ──────────────────────────────────────────────
# SQLite helpers
# ──────────────────────────────────────────────

def get_db():
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS test_results (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            task                TEXT    NOT NULL,
            start_time          TEXT    NOT NULL,
            end_time            TEXT,
            duration            REAL,
            distance            REAL,
            final_tilt          REAL,
            charging_detected   INTEGER DEFAULT 0,
            charging_detect_time REAL,
            medication_box_ok   INTEGER,
            result              TEXT,
            video_path          TEXT,
            video_hash          TEXT,
            created_at          TEXT    NOT NULL
        )
    """)
    conn.commit()
    conn.close()


init_db()

# ──────────────────────────────────────────────
# Shared telemetry state (written by WS from frontend BLE data)
# ──────────────────────────────────────────────

telemetry = {
    "tilt": 0.0,
    "charging": False,
    "last_update": 0.0,
    "connection_warning": False,
}

# ──────────────────────────────────────────────
# Active test state (one test at a time)
# ──────────────────────────────────────────────

active_test: dict = {}

# ──────────────────────────────────────────────
# ArUco setup
# ──────────────────────────────────────────────

ARUCO_DICT = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
ARUCO_PARAMS = cv2.aruco.DetectorParameters()
MARKER_SIZE = 0.10  # metres

# Dummy camera calibration (focal 800 px, principal point 320×240)
CAMERA_MATRIX = np.array([
    [800,   0, 320],
    [  0, 800, 240],
    [  0,   0,   1]
], dtype=np.float64)
DIST_COEFFS = np.zeros((5, 1), dtype=np.float64)

# ──────────────────────────────────────────────
# Telemetry watchdog (>2 s gap = warning)
# ──────────────────────────────────────────────

async def telemetry_watchdog():
    while True:
        await asyncio.sleep(0.5)
        if telemetry["last_update"] > 0 and (time.time() - telemetry["last_update"]) > 2.0:
            telemetry["connection_warning"] = True


@app.on_event("startup")
async def on_startup():
    asyncio.create_task(telemetry_watchdog())

# ──────────────────────────────────────────────
# Motion analysis helpers
# ──────────────────────────────────────────────

def compute_distance(positions: list[dict]) -> float:
    total = 0.0
    for i in range(1, len(positions)):
        dx = positions[i]["x"] - positions[i - 1]["x"]
        dz = positions[i]["z"] - positions[i - 1]["z"]
        total += math.sqrt(dx * dx + dz * dz)
    return total


def classify_motion(positions: list[dict]):
    if len(positions) < 2:
        return "Static Balance", "—"

    recent = positions[-5:] if len(positions) >= 5 else positions
    dx = recent[-1]["x"] - recent[0]["x"]
    dz = recent[-1]["z"] - recent[0]["z"]
    dist = math.sqrt(dx * dx + dz * dz)

    prev_dist = 0.0
    if len(positions) >= 10:
        older = positions[-10:-5]
        if len(older) >= 2:
            odx = older[-1]["x"] - older[0]["x"]
            odz = older[-1]["z"] - older[0]["z"]
            prev_dist = math.sqrt(odx * odx + odz * odz)

    if dist < 0.02:
        state = "Static Balance"
    elif abs(dx) > 0.03 and abs(dz) < 0.02:
        state = "Turning"
    elif dist < prev_dist * 0.5 and prev_dist > 0.03:
        state = "Rebalancing"
    else:
        state = "Moving"

    if abs(dx) > abs(dz):
        direction = "Right" if dx > 0 else "Left"
    else:
        direction = "Forward" if dz > 0 else "Backward"

    if dist < 0.02:
        direction = "—"

    return state, direction

# ──────────────────────────────────────────────
# ArUco frame processing
# ──────────────────────────────────────────────

def process_frame(jpeg_bytes: bytes) -> Optional[dict]:
    arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
    frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if frame is None:
        return None

    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    corners, ids, _ = cv2.aruco.detectMarkers(gray, ARUCO_DICT, parameters=ARUCO_PARAMS)

    if ids is None or len(ids) == 0:
        return None

    rvecs, tvecs, _ = cv2.aruco.estimatePoseSingleMarkers(
        corners, MARKER_SIZE, CAMERA_MATRIX, DIST_COEFFS
    )
    tvec = tvecs[0][0]
    return {"x": float(tvec[0]), "y": float(tvec[1]), "z": float(tvec[2]), "t": time.time()}

# ──────────────────────────────────────────────
# WebSocket endpoint
# ──────────────────────────────────────────────

@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()

    async def send_status():
        """Push status to client at ~2 Hz."""
        while ws.client_state == WebSocketState.CONNECTED:
            elapsed = 0.0
            if active_test.get("start_ts"):
                elapsed = time.time() - active_test["start_ts"]

            positions = active_test.get("positions", [])
            dist = compute_distance(positions)
            state, direction = classify_motion(positions)

            payload = {
                "type": "status",
                "tilt": telemetry["tilt"],
                "charging": telemetry["charging"],
                "connection_warning": telemetry["connection_warning"],
                "distance_traveled": round(dist, 3),
                "motion_state": state,
                "direction": direction,
                "elapsed_time": round(elapsed, 1),
                "test_active": bool(active_test.get("test_id")),
            }
            try:
                await ws.send_json(payload)
            except Exception:
                break
            await asyncio.sleep(0.5)

    sender_task = asyncio.create_task(send_status())

    try:
        while True:
            data = await ws.receive()
            if data.get("type") == "websocket.disconnect":
                break

            # ── Binary = JPEG frame for ArUco ──
            raw = data.get("bytes")
            if raw and active_test.get("test_id"):
                result = process_frame(raw)
                if result:
                    active_test.setdefault("positions", []).append(result)

            # ── Text = JSON messages (telemetry from BLE, etc.) ──
            text = data.get("text")
            if text:
                try:
                    msg = json.loads(text)
                    if msg.get("type") == "telemetry":
                        telemetry["tilt"] = float(msg.get("tilt", 0.0))
                        telemetry["charging"] = bool(msg.get("charging", False))
                        telemetry["last_update"] = time.time()
                        telemetry["connection_warning"] = False

                        # Track first charging detection for active test
                        if telemetry["charging"] and active_test.get("test_id") \
                                and active_test.get("charging_first_ts") is None:
                            active_test["charging_first_ts"] = time.time()
                except json.JSONDecodeError:
                    pass

    except WebSocketDisconnect:
        pass
    finally:
        sender_task.cancel()

# ──────────────────────────────────────────────
# REST API
# ──────────────────────────────────────────────

@app.post("/api/start_test")
async def start_test(body: dict):
    task = body.get("task", "Static Balance")
    now = datetime.now(timezone.utc).isoformat()
    conn = get_db()
    cur = conn.execute(
        "INSERT INTO test_results (task, start_time, created_at) VALUES (?, ?, ?)",
        (task, now, now),
    )
    conn.commit()
    test_id = cur.lastrowid
    conn.close()

    active_test.clear()
    active_test.update({
        "test_id": test_id,
        "task": task,
        "start_ts": time.time(),
        "positions": [],
        "charging_first_ts": None,
    })
    return {"test_id": test_id, "status": "started"}


@app.post("/api/end_test")
async def end_test(
    test_id: int = Form(...),
    medication_box_ok: bool = Form(False),
    video: UploadFile = File(...),
):
    end_ts = time.time()
    now = datetime.now(timezone.utc).isoformat()
    start_ts = active_test.get("start_ts", end_ts)
    duration = end_ts - start_ts
    positions = active_test.get("positions", [])
    distance = compute_distance(positions)
    task = active_test.get("task", "")
    charging_first_ts = active_test.get("charging_first_ts")

    # Read & hash video
    video_bytes = await video.read()
    video_hash = hashlib.sha256(video_bytes).hexdigest()
    video_filename = f"{test_id}_{video_hash}.webm"
    video_path = VIDEOS_DIR / video_filename
    video_path.write_bytes(video_bytes)

    # ── Auto-grading ──
    result = "Fail"
    reason = ""

    if task == "Static Balance":
        if 28.0 <= duration <= 32.0:
            if distance < 0.3:
                result = "Pass"
                reason = f"Balanced for {duration:.1f}s, drift {distance:.2f}m"
            else:
                reason = f"Excessive movement: {distance:.2f}m"
        else:
            reason = f"Duration {duration:.1f}s outside 28-32s window"

    elif task == "Robot Guidance":
        if 0.8 <= distance <= 1.2:
            result = "Pass"
            reason = f"Distance {distance:.2f}m in range"
        else:
            reason = f"Distance {distance:.2f}m outside 0.8-1.2m"

    elif task == "Charging":
        if charging_first_ts is not None:
            delay = charging_first_ts - start_ts
            if delay <= 5.0:
                result = "Pass"
                reason = f"Charging detected in {delay:.1f}s"
            else:
                reason = f"Charging detected after {delay:.1f}s (>5s)"
        else:
            reason = "Charging never detected"

    elif task == "Integrated Task":
        if medication_box_ok:
            result = "Pass"
            reason = "Medication box transported successfully"
        else:
            reason = "Medication box fell or not confirmed"

    # ── Persist ──
    conn = get_db()
    conn.execute("""
        UPDATE test_results SET
            end_time = ?, duration = ?, distance = ?,
            final_tilt = ?, charging_detected = ?,
            charging_detect_time = ?,
            medication_box_ok = ?,
            result = ?, video_path = ?, video_hash = ?
        WHERE id = ?
    """, (
        now, round(duration, 2), round(distance, 3),
        round(telemetry["tilt"], 2),
        1 if charging_first_ts is not None else 0,
        round(charging_first_ts - start_ts, 2) if charging_first_ts else None,
        1 if medication_box_ok else 0,
        result, video_filename, video_hash,
        test_id,
    ))
    conn.commit()
    conn.close()

    active_test.clear()

    return {
        "test_id": test_id,
        "task": task,
        "result": result,
        "reason": reason,
        "duration": round(duration, 2),
        "distance": round(distance, 3),
        "video_hash": video_hash,
    }


@app.get("/api/reports")
async def get_reports():
    conn = get_db()
    rows = conn.execute("SELECT * FROM test_results ORDER BY id DESC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


@app.get("/api/reports/{test_id}/video")
async def get_video(test_id: int):
    conn = get_db()
    row = conn.execute("SELECT video_path FROM test_results WHERE id = ?", (test_id,)).fetchone()
    conn.close()
    if not row or not row["video_path"]:
        return JSONResponse({"error": "not found"}, 404)
    path = VIDEOS_DIR / row["video_path"]
    if not path.exists():
        return JSONResponse({"error": "file missing"}, 404)
    return FileResponse(path, media_type="video/webm", filename=row["video_path"])


# ──────────────────────────────────────────────
# Serve frontend
# ──────────────────────────────────────────────

@app.get("/")
async def index():
    return FileResponse(BASE_DIR / "index.html", media_type="text/html")


# ──────────────────────────────────────────────
# Entry point — HTTPS with auto-generated cert
# ──────────────────────────────────────────────
if __name__ == "__main__":
    import socket

    cert_file, key_file = ensure_ssl_certs()

    # Print access URLs
    hostname = socket.gethostname()
    local_ips = set()
    try:
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            local_ips.add(info[4][0])
    except Exception:
        pass

    print("\n" + "=" * 50)
    print("  CDTP Robot Evaluator — Android BLE Edition")
    print("=" * 50)
    print(f"\n  Open on your Android phone (Chrome):\n")
    for ip in sorted(local_ips):
        if not ip.startswith("127."):
            print(f"    👉  https://{ip}:8000")
    print(f"\n    Local: https://localhost:8000")
    print(f"\n  ⚠  Accept the self-signed certificate warning")
    print(f"     in Chrome when prompted (tap Advanced → Proceed)")
    print("=" * 50 + "\n")

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=8000,
        ssl_keyfile=key_file,
        ssl_certfile=cert_file,
    )
