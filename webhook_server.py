"""Annie Indigo Messenger webhook server.

Meta Messenger Platform direct connection for Annie Indigo, the multi
language STEEL WHEEL STEAM tutor of Indigo Creations Worldwide.

How it works:
- GET  /webhook  : Meta verification handshake (hub.challenge).
- POST /webhook  : incoming Messenger events. Each text message goes to
  Annie's brain (annie_brain.py) and the reply is sent back through the
  Messenger Send API with the Page Access Token.
- GET  /health   : uptime check for Render.

Environment variables (set in Render, never in code):
- PAGE_ACCESS_TOKEN : token from the Meta developer app.
- VERIFY_TOKEN      : any secret string Lotus chooses, entered in both
                      the Meta app webhook settings and Render.
- APP_SECRET        : optional, for X-Hub-Signature-256 verification.

Annie's rules carried from v1 and v3:
- Captures a first name first. Email capture stays off. Asking for
  email at the start is sus.
- Offers exactly STEM and Language after the name.
- Replies in the user's language, no English default.
- Activities about 10 minutes, household items only, Socratic.
- Closes the session herself after one activity.
- Never sends the same reply twice in a row.
"""
import asyncio
import hashlib
import hmac
import json
import os
import re
import tempfile
import threading

import requests
from flask import Flask, abort, request

from annie_brain import AnnieBrain

app = Flask(__name__)
brain = AnnieBrain()

PAGE_ACCESS_TOKEN = os.environ.get("PAGE_ACCESS_TOKEN", "")
VERIFY_TOKEN = os.environ.get("VERIFY_TOKEN", "")
APP_SECRET = os.environ.get("APP_SECRET", "")
SEND_API = "https://graph.facebook.com/v21.0/me/messages"


@app.get("/health")
def health():
    return {"status": "ok", "annie": "awake"}, 200


@app.get("/webhook")
def verify():
    mode = request.args.get("hub.mode")
    token = request.args.get("hub.verify_token")
    challenge = request.args.get("hub.challenge")
    if mode == "subscribe" and token == VERIFY_TOKEN and challenge:
        return challenge, 200
    abort(403)


def _valid_signature() -> bool:
    if not APP_SECRET:
        return True
    signature = request.headers.get("X-Hub-Signature-256", "")
    expected = "sha256=" + hmac.new(
        APP_SECRET.encode(), request.get_data(), hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(signature, expected)


def send_text(psid: str, text: str) -> None:
    if not PAGE_ACCESS_TOKEN:
        app.logger.warning("PAGE_ACCESS_TOKEN not set, reply not sent: %s", text)
        return
    resp = requests.post(
        SEND_API,
        params={"access_token": PAGE_ACCESS_TOKEN},
        json={
            "recipient": {"id": psid},
            "messaging_type": "RESPONSE",
            "message": {"text": text},
        },
        timeout=10,
    )
    app.logger.warning("Send API %s: %s", resp.status_code, resp.text[:300])


def send_quick_replies(psid: str, text: str, options: list[str]) -> None:
    if not PAGE_ACCESS_TOKEN:
        app.logger.warning("PAGE_ACCESS_TOKEN not set, quick replies not sent")
        return
    resp = requests.post(
        SEND_API,
        params={"access_token": PAGE_ACCESS_TOKEN},
        json={
            "recipient": {"id": psid},
            "messaging_type": "RESPONSE",
            "message": {
                "text": text,
                "quick_replies": [
                    {"content_type": "text", "title": o, "payload": o.upper()}
                    for o in options
                ],
            },
        },
        timeout=10,
    )

LLM_API_KEY = os.environ.get("LLM_API_KEY", "")


def transcribe_audio(url):
    """Download a Messenger voice note and transcribe with Groq Whisper."""
    audio = requests.get(url, timeout=30)
    audio.raise_for_status()
    resp = requests.post(
        "https://api.groq.com/openai/v1/audio/transcriptions",
        headers={"Authorization": "Bearer " + LLM_API_KEY},
        files={"file": ("voice.mp4", audio.content, "audio/mp4")},
        data={"model": "whisper-large-v3-turbo"},
        timeout=60,
    )
    print("Whisper", resp.status_code, resp.text[:200], flush=True)
    return resp.json().get("text", "").strip()


def send_voice(psid, text):
    """Speak Annie reply as a Messenger voice note with edge-tts."""
    try:
        import edge_tts
        path = tempfile.mktemp(suffix=".mp3")
        spoken = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]", " ", text)
        spoken = re.sub(r"\s+", " ", spoken).strip()
        if not spoken:
            return
        voice = "en-US-AriaNeural"
        if re.search(r"[\u3040-\u30ff]", spoken):
            voice = "ja-JP-NanamiNeural"
        elif re.search(r"[\u4e00-\u9fff]", spoken):
            voice = "zh-CN-XiaoxiaoNeural"
        elif re.search(r"[\u0900-\u097f]", spoken):
            voice = "hi-IN-SwaraNeural"
        elif re.search(r"[\u0400-\u04ff]", spoken):
            voice = "ru-RU-SvetlanaNeural"
        elif re.search(r"[\u0600-\u06ff]", spoken):
            voice = "ar-SA-ZariyahNeural"
        asyncio.run(edge_tts.Communicate(spoken[:600], voice).save(path))
        with open(path, "rb") as f:
            resp = requests.post(
                SEND_API,
                params={"access_token": PAGE_ACCESS_TOKEN},
                data={
                    "recipient": json.dumps({"id": psid}),
                    "message": json.dumps({"attachment": {"type": "audio", "payload": {"is_reusable": False}}}),
                },
                files={"filedata": ("annie.mp3", f, "audio/mpeg")},
                timeout=60,
            )
        print("Voice send", resp.status_code, resp.text[:200], flush=True)
    except Exception as e:
        print("Voice exception", repr(e), flush=True)


def handle_voice(psid, url):
    try:
        heard = transcribe_audio(url)
    except Exception as e:
        print("Transcribe exception", repr(e), flush=True)
        heard = ""
    if not heard:
        send_text(psid, "I could not hear that clearly. Try one more time, nice and slow?")
        return
    reply = brain.respond(psid, heard)
    if reply.get("quick_replies"):
        send_quick_replies(psid, reply["text"], reply["quick_replies"])
    else:
        send_text(psid, reply["text"])
    send_voice(psid, reply["text"])


@app.post("/webhook")
def webhook():
    if not _valid_signature():
        abort(403)
    data = request.get_json(silent=True) or {}
    if data.get("object") != "page":
        return "ok", 200
    for entry in data.get("entry", []):
        for event in entry.get("messaging", []) + entry.get("standby", []):
            psid = event.get("sender", {}).get("id")
            if not psid:
                continue
            message = event.get("message", {})
            text = message.get("text", "").strip()
            quick = message.get("quick_reply", {}).get("payload", "")
            user_text = quick or text
            if not user_text:
                for att in message.get("attachments", []):
                    if att.get("type") == "audio":
                        url = att.get("payload", {}).get("url", "")
                        if url:
                            threading.Thread(target=handle_voice, args=(psid, url), daemon=True).start()
                continue
            reply = brain.respond(psid, user_text)
            if reply.get("quick_replies"):
                send_quick_replies(psid, reply["text"], reply["quick_replies"])
            else:
                send_text(psid, reply["text"])
    return "ok", 200


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "10000")))
