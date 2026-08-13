"""
ConsultBae take-home — Task 3: Mini audio collection app.

A person enters name + phone, records/uploads audio, it gets stored on
disk, analyzed (duration, sample rate, bitrate, loudness, rough noise
estimate) and a row is written into the SAME database Task 1 built
(db/consultbae.db) — audio_submissions is linked to `people` by
name+phone match if one already exists, else a new person is created.

Run:
    pip install -r requirements.txt
    python audio_app/app.py
Then open http://localhost:5001
"""
import os
import re
import sqlite3
import uuid
from pathlib import Path

import numpy as np
import soundfile as sf
from flask import Flask, jsonify, render_template, request, send_from_directory
from pydub import AudioSegment

BASE = Path(__file__).resolve().parent
PROJECT_ROOT = BASE.parent
DB_PATH = PROJECT_ROOT / "db" / "consultbae.db"
UPLOAD_DIR = BASE / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024  # 25 MB cap per submission


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def norm_phone(phone):
    digits = re.sub(r"\D", "", phone or "")
    return digits[-10:] if len(digits) >= 10 else digits


def find_or_create_person(conn, name, phone):
    p = norm_phone(phone)
    row = conn.execute("SELECT person_id FROM people WHERE phone = ?", (p,)).fetchone()
    if row:
        return row["person_id"]
    cur = conn.execute(
        "INSERT INTO people (full_name, phone) VALUES (?, ?)", (name.strip(), p)
    )
    conn.commit()
    return cur.lastrowid


def analyze_audio(path: Path):
    """Returns duration_sec, sample_rate_hz, bitrate_kbps, loudness_db, noise_estimate.
    Converts to WAV first (via pydub/ffmpeg) so this works for any upload
    format (webm/ogg/mp3/wav) coming from MediaRecorder or a file picker."""
    wav_path = path.with_suffix(".analysis.wav")
    audio = AudioSegment.from_file(path)
    audio.export(wav_path, format="wav")

    data, sample_rate = sf.read(wav_path)
    if data.ndim > 1:
        data = data.mean(axis=1)  # collapse to mono for loudness/noise calc

    duration_sec = len(data) / sample_rate

    # Bitrate: approximate from the ORIGINAL uploaded file size (real-world
    # bitrate depends on codec/container, not just PCM rate).
    file_size_bits = path.stat().st_size * 8
    bitrate_kbps = (file_size_bits / duration_sec / 1000) if duration_sec > 0 else 0

    # Loudness (dBFS, RMS-based) — standard rough loudness proxy.
    rms = np.sqrt(np.mean(np.square(data))) if len(data) else 0
    loudness_db = 20 * np.log10(rms) if rms > 0 else -96.0

    # Very rough noise/quality estimate: compare RMS of the quietest 10%
    # of frames (proxy for noise floor) against overall RMS -> a crude
    # "signal to noise" style score. Not lab-grade, just a usable signal.
    frame_len = max(int(sample_rate * 0.02), 1)  # 20ms frames
    n_frames = len(data) // frame_len
    if n_frames > 4:
        frames = data[: n_frames * frame_len].reshape(n_frames, frame_len)
        frame_rms = np.sqrt(np.mean(np.square(frames), axis=1))
        noise_floor = np.percentile(frame_rms, 10)
        signal_level = np.percentile(frame_rms, 90)
        if noise_floor > 0:
            snr_db = 20 * np.log10((signal_level + 1e-9) / (noise_floor + 1e-9))
        else:
            snr_db = 96.0
        if snr_db > 30:
            noise_estimate = f"clean (~{snr_db:.0f} dB est. SNR)"
        elif snr_db > 15:
            noise_estimate = f"moderate background noise (~{snr_db:.0f} dB est. SNR)"
        else:
            noise_estimate = f"noisy (~{snr_db:.0f} dB est. SNR)"
    else:
        noise_estimate = "clip too short to estimate"

    wav_path.unlink(missing_ok=True)
    return {
        "duration_sec": round(duration_sec, 2),
        "sample_rate_hz": sample_rate,
        "bitrate_kbps": round(bitrate_kbps, 1),
        "loudness_db": round(float(loudness_db), 1),
        "noise_estimate": noise_estimate,
    }


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/submissions")
def submissions_page():
    return render_template("submissions.html")


@app.route("/api/submit", methods=["POST"])
def api_submit():
    name = request.form.get("name", "").strip()
    phone = request.form.get("phone", "").strip()
    audio_file = request.files.get("audio")

    if not name or not phone:
        return jsonify({"error": "Name and phone are required."}), 400
    if not audio_file:
        return jsonify({"error": "No audio received."}), 400

    ext = os.path.splitext(audio_file.filename or "")[1] or ".webm"
    stored_name = f"{uuid.uuid4().hex}{ext}"
    stored_path = UPLOAD_DIR / stored_name
    audio_file.save(stored_path)

    try:
        metrics = analyze_audio(stored_path)
    except Exception as e:
        return jsonify({"error": f"Could not analyze audio: {e}"}), 422

    conn = get_db()
    person_id = find_or_create_person(conn, name, phone)
    conn.execute(
        """INSERT INTO audio_submissions
           (person_id, name, phone, file_path, duration_sec, sample_rate_hz,
            bitrate_kbps, loudness_db, noise_estimate)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (person_id, name, phone, stored_name, metrics["duration_sec"],
         metrics["sample_rate_hz"], metrics["bitrate_kbps"], metrics["loudness_db"],
         metrics["noise_estimate"]),
    )
    conn.commit()
    conn.close()
    return jsonify({"ok": True, "metrics": metrics})


@app.route("/api/submissions")
def api_submissions():
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM audio_submissions ORDER BY submitted_at DESC"
    ).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


@app.route("/uploads/<path:filename>")
def serve_upload(filename):
    return send_from_directory(UPLOAD_DIR, filename)


if __name__ == "__main__":
    if not DB_PATH.exists():
        raise SystemExit(
            f"Database not found at {DB_PATH}. Run `python src/merge_pipeline.py` first."
        )
    app.run(debug=True, port=5001)
