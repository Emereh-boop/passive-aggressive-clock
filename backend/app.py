import asyncio
import io
import os
import edge_tts
from flask import Flask, request, send_file, jsonify
from flask_cors import CORS

app = Flask(__name__)
CORS(app)  # Allows your Vercel frontend to call this API

ALLOWED_VOICES = {
    "en-US-BrianNeural": "Deadpan Male",
    "en-US-AvaNeural": "Disappointed Female",
}

@app.route("/", methods=["GET"])
def root():
    return jsonify({
        "service": "Passive-Aggressive Alarm Edge-TTS Backend",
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

    audio_buffer = asyncio.run(generate_mp3())
    return send_file(audio_buffer, mimetype="audio/mpeg", download_name="alarm.mp3")

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)