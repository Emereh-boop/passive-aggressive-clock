import asyncio
import io
import os
import sqlite3
from datetime import datetime, timezone
import edge_tts
from flask import Flask, request, send_file, jsonify
from flask_cors import CORS

app = Flask(__name__)
CORS(app)

ALLOWED_VOICES = {
    "en-US-BrianNeural": "Deadpan Male",
    "en-US-AvaNeural": "Disappointed Female",
}

DB_PATH = os.environ.get("DB_PATH", "/tmp/alarm_clock.db")


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                voice TEXT NOT NULL DEFAULT 'en-US-BrianNeural',
                ringtone TEXT NOT NULL DEFAULT 'ringtones/tone1.mp3',
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS alarms (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL,
                time_hhmm TEXT NOT NULL,
                repeat_days TEXT NOT NULL DEFAULT 'daily',
                label TEXT NOT NULL DEFAULT 'Wake Up',
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS alarm_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL,
                alarm_time TEXT NOT NULL,
                action TEXT NOT NULL,
                snooze_count INTEGER NOT NULL DEFAULT 0,
                line_spoken TEXT NOT NULL DEFAULT '',
                logged_at TEXT NOT NULL
            )
        """)
        conn.commit()


init_db()


@app.route("/", methods=["GET"])
def root():
    return jsonify({
        "service": "Passive-Aggressive Alarm Backend",
        "status": "ok",
        "voices": ALLOWED_VOICES,
    })


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok"})


@app.route("/tts", methods=["POST"])
def tts():
    data = request.get_json(force=True) or {}
    text = (data.get("text") or "").strip()
    voice = data.get("voice", "en-US-BrianNeural")
    rate = data.get("rate", "-5%")
    pitch = data.get("pitch", "-3Hz")

    if not text:
        return jsonify({"error": "No text provided"}), 400
    if voice not in ALLOWED_VOICES:
        voice = "en-US-BrianNeural"

    async def generate_mp3():
        communicate = edge_tts.Communicate(
            text=text,
            voice=voice,
            rate=rate,
            pitch=pitch,
        )
        buf = io.BytesIO()
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                buf.write(chunk["data"])
        buf.seek(0)
        return buf

    try:
        audio_buffer = asyncio.run(generate_mp3())
        return send_file(audio_buffer, mimetype="audio/mpeg", download_name="alarm.mp3")
    except Exception as exc:
        return jsonify({"error": "Edge-TTS upstream rejected request", "detail": str(exc)}), 502

@app.route("/api/user", methods=["POST"])
def upsert_user():
    data = request.get_json(force=True) or {}
    username = (data.get("username") or "").strip().lower()
    if not username:
        return jsonify({"error": "Username required"}), 400

    voice = data.get("voice", "en-US-BrianNeural")
    if voice not in ALLOWED_VOICES:
        voice = "en-US-BrianNeural"
    ringtone = data.get("ringtone", "ringtones/tone1.mp3")
    now = datetime.now(timezone.utc).isoformat()

    with get_db() as conn:
        existing = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        if existing:
            conn.execute(
                "UPDATE users SET voice = ?, ringtone = ? WHERE username = ?",
                (voice, ringtone, username),
            )
        else:
            conn.execute(
                "INSERT INTO users (username, voice, ringtone, created_at) VALUES (?, ?, ?, ?)",
                (username, voice, ringtone, now),
            )
        conn.commit()
        user = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        alarms = conn.execute(
            "SELECT * FROM alarms WHERE username = ? ORDER BY id DESC", (username,)
        ).fetchall()
        history = conn.execute(
            "SELECT * FROM alarm_history WHERE username = ? ORDER BY id DESC LIMIT 30",
            (username,),
        ).fetchall()

    return jsonify({
        "user": dict(user),
        "alarms": [dict(a) for a in alarms],
        "history": [dict(h) for h in history],
    })


@app.route("/api/alarms", methods=["GET", "POST"])
def manage_alarms():
    if request.method == "GET":
        username = (request.args.get("username") or "").strip().lower()
        if not username:
            return jsonify({"error": "Username required"}), 400
        with get_db() as conn:
            alarms = conn.execute(
                "SELECT * FROM alarms WHERE username = ? ORDER BY id DESC", (username,)
            ).fetchall()
        return jsonify({"alarms": [dict(a) for a in alarms]})

    data = request.get_json(force=True) or {}
    username = (data.get("username") or "guest").strip().lower()
    time_hhmm = (data.get("time_hhmm") or "").strip()
    repeat_days = (data.get("repeat_days") or "daily").strip()
    label = (data.get("label") or "Morning Judgment").strip()
    if not time_hhmm:
        return jsonify({"error": "time_hhmm required"}), 400

    now = datetime.now(timezone.utc).isoformat()
    with get_db() as conn:
        cur = conn.execute(
            "INSERT INTO alarms (username, time_hhmm, repeat_days, label, enabled, created_at) VALUES (?, ?, ?, ?, 1, ?)",
            (username, time_hhmm, repeat_days, label, now),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM alarms WHERE id = ?", (cur.lastrowid,)).fetchone()
    return jsonify({"alarm": dict(row)}), 201


@app.route("/api/alarms/<int:alarm_id>", methods=["PATCH", "DELETE"])
def modify_alarm(alarm_id):
    with get_db() as conn:
        if request.method == "DELETE":
            conn.execute("DELETE FROM alarms WHERE id = ?", (alarm_id,))
            conn.commit()
            return jsonify({"deleted": alarm_id})

        data = request.get_json(force=True) or {}
        enabled = 1 if data.get("enabled", True) else 0
        conn.execute("UPDATE alarms SET enabled = ? WHERE id = ?", (enabled, alarm_id))
        conn.commit()
        row = conn.execute("SELECT * FROM alarms WHERE id = ?", (alarm_id,)).fetchone()
    return jsonify({"alarm": dict(row) if row else None})


@app.route("/api/history", methods=["GET", "POST"])
def manage_history():
    if request.method == "GET":
        username = (request.args.get("username") or "guest").strip().lower()
        with get_db() as conn:
            rows = conn.execute(
                "SELECT * FROM alarm_history WHERE username = ? ORDER BY id DESC LIMIT 40",
                (username,),
            ).fetchall()
        return jsonify({"history": [dict(r) for r in rows]})

    data = request.get_json(force=True) or {}
    username = (data.get("username") or "guest").strip().lower()
    alarm_time = (data.get("alarm_time") or "").strip()
    action = (data.get("action") or "triggered").strip()
    snooze_count = int(data.get("snooze_count") or 0)
    line_spoken = (data.get("line_spoken") or "").strip()
    now = datetime.now(timezone.utc).isoformat()

    with get_db() as conn:
        cur = conn.execute(
            "INSERT INTO alarm_history (username, alarm_time, action, snooze_count, line_spoken, logged_at) VALUES (?, ?, ?, ?, ?, ?)",
            (username, alarm_time, action, snooze_count, line_spoken, now),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM alarm_history WHERE id = ?", (cur.lastrowid,)).fetchone()
    return jsonify({"entry": dict(row)}), 201


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)