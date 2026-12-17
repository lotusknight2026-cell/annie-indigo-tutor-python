"""Annie voice: Groq Whisper in, edge-tts out. Counts only logging."""
import asyncio
import logging
import os
import re
import tempfile

import requests

log = logging.getLogger("annie.voice")

WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "whisper-large-v3-turbo")


def strip_emojis(text):
    spoken = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]", " ", text)
    return re.sub(r"\s+", " ", spoken).strip()


def pick_voice(text):
    if re.search(r"[\u3040-\u30ff]", text):
        return "ja-JP-NanamiNeural"
    if re.search(r"[\u4e00-\u9fff]", text):
        return "zh-CN-XiaoxiaoNeural"
    if re.search(r"[\u0900-\u097f]", text):
        return "hi-IN-SwaraNeural"
    if re.search(r"[\u0400-\u04ff]", text):
        return "ru-RU-SvetlanaNeural"
    if re.search(r"[\u0600-\u06ff]", text):
        return "ar-SA-ZariyahNeural"
    return "en-US-AriaNeural"


def transcribe(audio_bytes, filename="voice.mp4", content_type="audio/mp4"):
    """Transcribe uploaded audio with Groq Whisper. Returns text or ''."""
    api_key = os.environ.get("LLM_API_KEY", "")
    if not api_key or not audio_bytes:
        return ""
    try:
        resp = requests.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": "Bearer " + api_key},
            files={"file": (filename, audio_bytes, content_type)},
            data={"model": WHISPER_MODEL},
            timeout=60,
        )
        log.info("whisper status=%s bytes=%s", resp.status_code, len(audio_bytes))
        if resp.status_code != 200:
            return ""
        return resp.json().get("text", "").strip()
    except Exception:
        log.warning("whisper_exception count=1")
        return ""


def synthesize(text):
    """Speak reply text, emojis stripped, capped 600 chars. Returns mp3 bytes."""
    spoken = strip_emojis(text)[:600]
    if not spoken:
        return b""
    try:
        import edge_tts
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f:
            path = f.name
        asyncio.run(edge_tts.Communicate(spoken, pick_voice(spoken)).save(path))
        with open(path, "rb") as f:
            data = f.read()
        os.unlink(path)
        log.info("tts bytes=%s", len(data))
        return data
    except Exception:
        log.warning("tts_exception count=1")
        return b""
