"""Annie Indigo standalone server: website chat, voice, Messenger porch.

Endpoints:
- GET  /         mobile friendly Annie test chat page
- GET  /health   uptime check
- POST /chat     website chat {session_id, access_code, message}
- POST /voice    multipart audio + session_id + access_code
- GET  /webhook  Meta verification handshake
- POST /webhook  Messenger events, same brain and caps

Environment variables, set in Render, never in code:
LLM_API_KEY, LLM_BASE_URL, LLM_MODEL, PAGE_ACCESS_TOKEN, VERIFY_TOKEN,
APP_SECRET, DATABASE_URL, ANNIE_ACCESS_CODES, ANNIE_CORS_ORIGINS,
ANNIE_RATE_LIMIT_PER_MINUTE.

COPPA and FERPA safety rules enforced in code: Annie never asks for,
captures, stores, or repeats a learner name or other personal
information, even if volunteered. Greeting offers exactly STEM
and Language directly. Lane caps are checked before any Groq
call. The 10 minutes are a gentle target, never a hard shutoff:
Annie finishes the current step, saves the exact place, and offers
keep going, save and pause, or wrap up. Demo mode has no timer for
school demonstrations. Input capped 500 characters, logs counts only.
"""
import base64
import hashlib
import hmac
import json
import logging
import os
import random
import re
import threading
import time
import unicodedata
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from flask import Flask, Response, abort, jsonify, request

from annie_brain import (CALIFORNIA_GUARD_ANSWER, CAPABILITIES_ANSWER, FALLBACK_ANSWER,
                         PERSONAL_INFO_ANSWER, is_personal_name_statement,
                         prediction_answer, random_word_answer,
                         LANGUAGE_STARTERS, MANTRA, PURCHASE_ANSWER,
                         COURSE_PRICING_ANSWER, is_course_pricing_question,
                         STEEL_LANGUAGES, STEEL_SINGLE_ANSWER, STEEL_WHEEL_ANSWER,
                         is_capability_question, is_greeting,
                         is_active_sentence_translation_candidate,
                         is_purchase_intent, known_translation_answer,
                         parse_bare_translation_request,
                         parse_translation_request, direct_script_answer,
                         direct_script_translation,
                         parse_contextual_translation_request,
                         is_direct_script_input,
                         AnnieBrain, is_california_guard_question,
                         is_steel_single_word, is_steel_wheel_question)
from counters import LANES, default_store, parse_access_codes
import voice as voice_mod

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("annie.server")

SEND_API = "https://graph.facebook.com/v21.0/me/messages"
MAX_INPUT = 500
SESSION_SECONDS = 600
WARN_SECONDS = 480
EXTENSION_SECONDS = 300
TIMER_WARN = (" Two minutes left in our 10 minute target. Let us "
              "finish this step strong. I will not stop you mid project.")
TIMER_WARN_RUSSIAN = ("\nTwo minutes left in our 10 minute target, let us finish this step strong. I will not stop you mid project. | "
    "\u041e\u0441\u0442\u0430\u043b\u043e\u0441\u044c \u0434\u0432\u0435 \u043c\u0438\u043d\u0443\u0442\u044b \u0434\u043e \u043d\u0430\u0448\u0435\u0439 \u0446\u0435\u043b\u0438, \u0437\u0430\u043a\u043e\u043d\u0447\u0438\u043c \u044d\u0442\u043e\u0442 \u0448\u0430\u0433 \u0441\u0438\u043b\u044c\u043d\u043e. | "
    "as-TAH-las dvyeh mee-NOO-tih DOH NAH-shey TSEH-lee, za-KOHN-cheem EH-tat shahk SEEL-na.")
TIMER_WRAP = ("\nThat is our 10 minute target, and we finished this step. "
              "Your place is saved right here. Say 'keep going' for five "
              "more minutes, 'save and pause' to resume at this exact "
              "step later, or 'wrap up' to close with the mantra.")
TIMER_CHOICES = ["Keep going", "Save and pause", "Wrap up"]
DEMO_ON_ANSWER = ("Demo mode is on. No timer will stop us mid project. "
                  "We can finish, switch projects, and wrap up only when "
                  "you say 'wrap up'. Say 'exit demo mode' to return to "
                  "the gentle 10 minute target.")
DEMO_OFF_ANSWER = ("Demo mode is off. We are back to the gentle 10 "
                   "minute target, and I still will not stop you mid "
                   "project.")
IDLE_SECONDS = 900
TZ = ZoneInfo("America/Chicago")

OVER_CAP = {
    "demo": ("Our demo time is full for today. Come back tomorrow, or "
             "join a Family, Teacher, or School lane to keep building."),
    "family": ("Your Family lane has used its messages for this month. "
               "It refills next month, or a Teacher lane gives more room."),
    "teacher": ("Your classroom lane has used its messages for this month. "
                "It refills next month, or a School lane pools more."),
    "school": ("Your school pool has used its messages for this month. "
               "It refills next month, or ask about a district pool."),
    "district": "Your district pool is full for this month. It refills next month.",
    "messenger": "Annie needs a rest for today. Come back tomorrow to build more.",
}
DAILY_FULL = ("That is a full day of building for this session. "
              "Rest, show a grown up what you made, and come back tomorrow.")

TEST_PAGE = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <meta name="color-scheme" content="light dark">
  <title>Annie Indigo Test Chat</title>
  <style>
    :root {
      color-scheme: light dark;
      --bg: #f4f1ff;
      --card: #ffffff;
      --ink: #241b4d;
      --muted: #625a82;
      --accent: #5b3df5;
      --accent-ink: #ffffff;
      --gold: #f2b705;
      --line: #ddd5ff;
      --annie: #eeeaff;
      --user: #5b3df5;
    }
    @media (prefers-color-scheme: dark) {
      :root {
        --bg: #17122d;
        --card: #241b45;
        --ink: #f7f3ff;
        --muted: #c9c0eb;
        --accent: #8b73ff;
        --accent-ink: #17122d;
        --line: #4b3d82;
        --annie: #332763;
        --user: #8b73ff;
      }
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      min-height: 100dvh;
      background: var(--bg);
      color: var(--ink);
      font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    }
    main {
      width: min(100%, 760px);
      min-height: 100dvh;
      margin: 0 auto;
      display: flex;
      flex-direction: column;
      background: var(--card);
    }
    header {
      padding: max(18px, env(safe-area-inset-top)) 18px 14px;
      border-bottom: 4px solid var(--gold);
    }
    h1 { margin: 0; font-size: clamp(1.65rem, 7vw, 2.4rem); line-height: 1.05; }
    header p { margin: 7px 0 0; color: var(--muted); line-height: 1.4; }
    .controls { padding: 12px 18px 0; }
    details {
      border: 1px solid var(--line);
      border-radius: 14px;
      padding: 10px 12px;
    }
    summary { cursor: pointer; font-weight: 700; min-height: 28px; }
    label { display: block; font-weight: 700; margin: 10px 0 6px; }
    input {
      width: 100%;
      min-height: 50px;
      border: 1px solid var(--line);
      border-radius: 12px;
      padding: 11px 13px;
      background: var(--card);
      color: var(--ink);
      font: inherit;
      font-size: 1rem;
    }
    input:focus, button:focus-visible, summary:focus-visible {
      outline: 3px solid var(--gold);
      outline-offset: 2px;
    }
    .hint, #status { color: var(--muted); font-size: .92rem; line-height: 1.4; }
    .hint { margin: 7px 0 2px; }
    #status { min-height: 1.3em; margin: 10px 18px 0; }
    #log {
      flex: 1;
      overflow-y: auto;
      padding: 16px 18px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .message {
      max-width: min(88%, 560px);
      padding: 11px 14px;
      border-radius: 18px;
      line-height: 1.45;
      white-space: pre-wrap;
      overflow-wrap: anywhere;
    }
    .annie { align-self: flex-start; background: var(--annie); border-bottom-left-radius: 5px; }
    .user { align-self: flex-end; background: var(--user); color: var(--accent-ink); border-bottom-right-radius: 5px; }
    .system { align-self: center; color: var(--muted); font-size: .92rem; text-align: center; }
    #quick {
      display: flex;
      gap: 10px;
      padding: 0 18px 12px;
    }
    button {
      border: 0;
      border-radius: 999px;
      min-height: 50px;
      padding: 11px 18px;
      background: var(--accent);
      color: var(--accent-ink);
      font: inherit;
      font-weight: 800;
      cursor: pointer;
      touch-action: manipulation;
    }
    button:disabled { cursor: not-allowed; opacity: .48; }
    #quick button { flex: 1; font-size: 1.05rem; }
    #quick button:last-child { background: var(--gold); color: #241b4d; }
    form {
      display: grid;
      grid-template-columns: minmax(0, 1fr) auto auto;
      gap: 9px;
      padding: 12px 18px max(14px, env(safe-area-inset-bottom));
      border-top: 1px solid var(--line);
      background: var(--card);
    }
    form label {
      position: absolute;
      width: 1px;
      height: 1px;
      overflow: hidden;
      clip: rect(0 0 0 0);
      white-space: nowrap;
    }
    #voice { background: var(--annie); color: var(--ink); }
    #voice.recording { background: #c62828; color: #fff; }
    .footer {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      padding: 0 18px 12px;
      color: var(--muted);
      font-size: .88rem;
    }
    #new-session {
      min-height: 40px;
      padding: 7px 13px;
      background: transparent;
      color: var(--accent);
      border: 1px solid var(--line);
    }
    @media (max-width: 520px) {
      form { grid-template-columns: minmax(0, 1fr) auto; }
      #voice { grid-column: 1 / -1; order: 3; }
      .message { max-width: 92%; }
    }
  </style>
</head>
<body>
  <main>
    <header>
      <h1>Annie Indigo</h1>
      <p>Your STEEL WHEEL guide. No name or personal information asked. No email, no student account.</p>
    </header>

    <section class="controls" aria-label="Access">
      <details>
        <summary>Access code, optional</summary>
        <label for="access-code">Demo code or lane code</label>
        <input id="access-code" name="access_code" type="text" autocomplete="off"
               autocapitalize="characters" spellcheck="false"
               placeholder="Leave blank for demo">
        <p class="hint">Leave this blank to use the demo. A Family, Teacher, or School code uses that lane.</p>
      </details>
    </section>

    <p id="status" role="status">Demo ready.</p>
    <section id="log" aria-label="Chat with Annie" aria-live="polite"></section>

    <div id="quick" aria-label="Choose STEM or Language">
      <button type="button" data-choice="STEM">STEM</button>
      <button type="button" data-choice="Language">Language</button>
    </div>

    <form id="chat-form">
      <label for="message">Message</label>
      <input id="message" name="message" type="text" maxlength="500"
             autocomplete="off" enterkeyhint="send"
             placeholder="Choose STEM or Language, or type a message" required>
      <button id="send" type="submit">Send</button>
      <button id="voice" type="button" hidden>Voice</button>
    </form>

    <div class="footer">
      <span>10 minute target, finish the step, place saved</span>
      <button id="new-session" type="button">New session</button>
    </div>
  </main>

  <script>
    (() => {
      const log = document.querySelector("#log");
      const form = document.querySelector("#chat-form");
      const input = document.querySelector("#message");
      const codeInput = document.querySelector("#access-code");
      const sendButton = document.querySelector("#send");
      const voiceButton = document.querySelector("#voice");
      const quick = document.querySelector("#quick");
      const status = document.querySelector("#status");
      let sessionId = makeSessionId();
      let sessionState = "";
      let busy = false;
      let closed = false;
      let recorder = null;
      let recordingStream = null;
      let audioChunks = [];

      function makeSessionId() {
        if (window.crypto && typeof window.crypto.randomUUID === "function") {
          return window.crypto.randomUUID();
        }
        return "annie-" + Date.now().toString(36) + "-" +
          Math.random().toString(36).slice(2, 12);
      }

      function addMessage(text, who) {
        const item = document.createElement("div");
        item.className = "message " + who;
        item.textContent = text;
        log.appendChild(item);
        log.scrollTop = log.scrollHeight;
        return item;
      }

      function setBusy(value) {
        busy = value;
        const locked = value || closed;
        sendButton.disabled = locked;
        input.disabled = locked;
        quick.querySelectorAll("button").forEach((button) => {
          button.disabled = locked || button.dataset.ready !== "true";
        });
        if (!recorder || recorder.state !== "recording") {
          voiceButton.disabled = locked;
        }
      }

      function showButtons(buttons) {
        const choices = Array.isArray(buttons) && buttons.length
          ? buttons.slice(0, 5)
          : ["STEM", "Language"];
        quick.replaceChildren();
        choices.forEach((choice) => {
          const button = document.createElement("button");
          button.type = "button";
          button.textContent = choice;
          button.dataset.choice = choice;
          button.dataset.ready = Array.isArray(buttons) && buttons.length ? "true" : "false";
          button.disabled = busy || closed || button.dataset.ready !== "true";
          button.addEventListener("click", () => sendMessage(choice));
          quick.appendChild(button);
        });
      }

      function updateStatus(data) {
        const parts = [];
        if (data.lane) parts.push(data.lane.charAt(0).toUpperCase() + data.lane.slice(1) + " lane");
        if (Number.isFinite(data.remaining)) parts.push(data.remaining + " messages left");
        if (data.demo_mode) parts.push("Demo mode, no timer");
        else if (data.paused) parts.push("Saved, resume anytime");
        else if (data.wrap_pending) parts.push("Target reached, place saved");
        else if (Number.isFinite(data.session_minutes_left)) {
          parts.push(data.session_minutes_left + " minutes to target");
        }
        status.textContent = parts.length ? parts.join(". ") + "." : "Ready.";
      }

      function friendlyError(data, fallback) {
        if (data && data.error === "bad_access_code") {
          return "That access code did not work. Check it, or clear it to use the demo.";
        }
        if (data && data.error === "rate_limited") {
          return "Annie needs a short pause. Wait a minute and try again.";
        }
        if (data && data.error === "message_too_long") {
          return "That message is too long. Shorten it and try again.";
        }
        return fallback;
      }

      async function readJson(response) {
        try { return await response.json(); } catch (_) { return {}; }
      }

      function handleReply(data) {
        if (data.session_state) sessionState = data.session_state;
        closed = Boolean(data.closed) && !data.resume_available;
        if (data.text) addMessage(data.text, "annie");
        showButtons(data.buttons);
        updateStatus(data);
        input.placeholder = data.resume_available
          ? "Say resume to restart right here"
          : closed
            ? "Start a new session to build again"
            : "Type your message";
      }

      async function sendMessage(message) {
        const clean = String(message || "").trim();
        if (!clean || busy || closed) return;
        addMessage(clean, "user");
        input.value = "";
        setBusy(true);
        status.textContent = "Annie is thinking.";
        try {
          const response = await fetch("/chat", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({
              session_id: sessionId,
              session_state: sessionState,
              access_code: codeInput.value.trim(),
              message: clean
            })
          });
          const data = await readJson(response);
          if (!response.ok) {
            addMessage(friendlyError(data, "Annie could not answer just now. Try again."), "system");
            status.textContent = "Ready to try again.";
            return;
          }
          handleReply(data);
        } catch (_) {
          addMessage("The connection paused. Check your signal and try again.", "system");
          status.textContent = "Ready to try again.";
        } finally {
          // Always clear busy; setBusy keeps controls locked only when
          // the session is closed. Checking input.disabled here would
          // never re-enable, since setBusy(true) disabled it.
          setBusy(false);
          if (!closed) input.focus({preventScroll: true});
        }
      }

      form.addEventListener("submit", (event) => {
        event.preventDefault();
        sendMessage(input.value);
      });

      document.querySelector("#new-session").addEventListener("click", () => {
        if (recorder && recorder.state === "recording") recorder.stop();
        sessionId = makeSessionId();
        sessionState = "";
        busy = false;
        closed = false;
        log.replaceChildren();
        input.disabled = false;
        sendButton.disabled = false;
        voiceButton.disabled = false;
        input.value = "";
        input.placeholder = "Choose STEM or Language, or type a message";
        status.textContent = codeInput.value.trim() ? "Access code ready." : "Demo ready.";
        showButtons(["STEM", "Language"]);
        addMessage("Hi, I am Annie Indigo, your STEEL WHEEL guide. What shall we build today, STEM or Language?", "annie");
        input.focus({preventScroll: true});
      });

      function playAudio(base64) {
        if (!base64) return;
        try {
          const bytes = Uint8Array.from(atob(base64), (char) => char.charCodeAt(0));
          const url = URL.createObjectURL(new Blob([bytes], {type: "audio/mpeg"}));
          const audio = new Audio(url);
          audio.addEventListener("ended", () => URL.revokeObjectURL(url), {once: true});
          audio.play().catch(() => URL.revokeObjectURL(url));
        } catch (_) {
          // Text remains available if audio playback is blocked.
        }
      }

      async function sendVoice(blob) {
        setBusy(true);
        status.textContent = "Annie is listening.";
        const body = new FormData();
        body.append("session_id", sessionId);
        body.append("session_state", sessionState);
        body.append("access_code", codeInput.value.trim());
        body.append("audio", blob, "voice.webm");
        try {
          const response = await fetch("/voice", {method: "POST", body});
          const data = await readJson(response);
          if (!response.ok) {
            addMessage(friendlyError(data, "Annie could not hear that clearly. Try typing instead."), "system");
            status.textContent = "Ready to try again.";
            return;
          }
          handleReply(data);
          playAudio(data.audio_base64);
        } catch (_) {
          addMessage("Voice paused. You can keep building by typing.", "system");
          status.textContent = "Ready to type.";
        } finally {
          setBusy(false);
        }
      }

      if (navigator.mediaDevices && window.MediaRecorder) {
        voiceButton.hidden = false;
        voiceButton.addEventListener("click", async () => {
          if (recorder && recorder.state === "recording") {
            recorder.stop();
            return;
          }
          if (busy || closed) return;
          try {
            recordingStream = await navigator.mediaDevices.getUserMedia({audio: true});
            audioChunks = [];
            recorder = new MediaRecorder(recordingStream);
            recorder.addEventListener("dataavailable", (event) => {
              if (event.data.size) audioChunks.push(event.data);
            });
            recorder.addEventListener("stop", () => {
              recordingStream.getTracks().forEach((track) => track.stop());
              voiceButton.textContent = "Voice";
              voiceButton.classList.remove("recording");
              const blob = new Blob(audioChunks, {
                type: recorder.mimeType || "audio/webm"
              });
              recorder = null;
              if (blob.size) sendVoice(blob);
            }, {once: true});
            recorder.start();
            voiceButton.textContent = "Stop";
            voiceButton.classList.add("recording");
            status.textContent = "Recording. Tap Stop when you finish.";
          } catch (_) {
            addMessage("Microphone access is off. You can type instead.", "system");
            status.textContent = "Ready to type.";
          }
        });
      }

      showButtons(["STEM", "Language"]);
      addMessage("Hi, I am Annie Indigo, your STEEL WHEEL guide. What shall we build today, STEM or Language?", "annie");
    })();
  </script>
</body>
</html>
"""


def _hash(value):
    return hashlib.sha256(str(value).encode()).hexdigest()[:16]


def _state_secret():
    return (os.environ.get("ANNIE_SESSION_SECRET")
            or os.environ.get("LLM_API_KEY")
            or os.environ.get("VERIFY_TOKEN") or "annie-local-dev")


def encode_session_state(sess):
    # COPPA/FERPA: only activity state rides the token. No learner
    # identity or personal information exists in session state.
    raw = json.dumps({k: sess.get(k) for k in
                      ("stage", "path", "language", "topic", "stem_topic",
                       "stem_menu_options", "stem_saved_path", "stem_saved_stack",
                       "stem_saved_language",
                       "started", "warned", "pending_translation",
                       "last_phrase", "last_phrase_english",
                       "demo_mode", "wrap_pending", "paused",
                       "resume_available")},
                     separators=(",", ":")).encode()
    body = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    sig = hmac.new(_state_secret().encode(), body.encode(),
                   hashlib.sha256).hexdigest()[:32]
    return body + "." + sig


def decode_session_state(token):
    try:
        body, sig = str(token or "").rsplit(".", 1)
        expected = hmac.new(_state_secret().encode(), body.encode(),
                            hashlib.sha256).hexdigest()[:32]
        if not hmac.compare_digest(sig, expected):
            return None
        data = json.loads(base64.urlsafe_b64decode(
            body + "=" * (-len(body) % 4)))
        if data.get("stage") not in ("awaiting_name", "awaiting_path", "active"):
            return None
        # Legacy tokens migrate to the direct STEM/Language flow.
        # Whitelist activity fields only; discard anything else.
        return {
            "stage": ("awaiting_path" if data.get("stage") == "awaiting_name"
                      else data.get("stage")),
            "path": data.get("path"),
            "language": data.get("language"),
            "topic": data.get("topic"),
            "stem_topic": (data.get("stem_topic")
                           if isinstance(data.get("stem_topic"), str)
                           and len(data.get("stem_topic")) <= 64 else None),
            "stem_menu_options": ([x for x in data.get("stem_menu_options", [])
                                   if isinstance(x, str)
                                   and x in STEM_ACTIVITIES][:3]
                                  if isinstance(data.get("stem_menu_options"), list)
                                  else []),
            "stem_saved_path": (data.get("stem_saved_path")
                                if data.get("stem_saved_path") in ("STEM", "Language")
                                else None),
            "stem_saved_stack": ([{
                "path": x.get("path"), "topic": x.get("topic"),
                "language": x.get("language")}
                for x in data.get("stem_saved_stack", [])
                if isinstance(x, dict)
                and x.get("path") in ("STEM", "Language")
                and (x.get("topic") is None or isinstance(x.get("topic"), str))
                and (x.get("language") is None or isinstance(x.get("language"), str))][-5:]
                if isinstance(data.get("stem_saved_stack"), list) else []),
            "stem_saved_language": (data.get("stem_saved_language")
                                    if isinstance(data.get("stem_saved_language"), str)
                                    and len(data.get("stem_saved_language")) <= 40
                                    else None),
            "started": data.get("started"),
            "warned": bool(data.get("warned")),
            "pending_translation": data.get("pending_translation"),
            "last_phrase": (data.get("last_phrase")
                            if isinstance(data.get("last_phrase"), str)
                            and len(data.get("last_phrase")) <= 500
                            else None),
            "last_phrase_english": (
                data.get("last_phrase_english")
                if isinstance(data.get("last_phrase_english"), str)
                and len(data.get("last_phrase_english")) <= 500
                else None),
            "demo_mode": bool(data.get("demo_mode")),
            "wrap_pending": bool(data.get("wrap_pending")),
            "paused": bool(data.get("paused")),
            "resume_available": bool(data.get("resume_available")),
        }
    except Exception:
        return None


PRICING_ANSWER = (
    "The Indigo Creation Station Founding Lifetime Master Bundle is $997. "
    "STEEL WHEEL is $247 list, $197 founding, A.I. Student Academy is $97, Family is $297 founding, "
    "Teacher is $747 founding, and the Founding Pilot School is $2,997 credited "
    "toward a School License. What would you like to build next?")

# Locked Dec 20, 2026. Checked before PRICING_ANSWER so an Annie Offline
# prices question never falls into generic bundle pricing.
ANNIE_OFFLINE_PRICING_ANSWER = (
    "Annie Offline pricing, locked December 20, 2026: Teacher add on "
    "$497 per year, Founding Teacher $397 per year, runs on the teacher "
    "laptop. Building add on $2,497 per year. District add on $14,997 "
    "per year for up to 10 schools. One time setup $997, waived for "
    "Founding Pilot. District provides hardware. Teacher led, local "
    "only, no cloud student data, and district approval is required "
    "before student use. Quote conversation with Director Lotus Indigo "
    "Knight at Indigocreationsworldwide@outlook.com.")



# Deterministic starters: the path choice and first language pick never
# go to the LLM. On a fresh Render worker the brain history is empty,
# so the model (or its empty reply fallback) intermittently re-greeted
# and asked the first name again after STEM or Language was clicked.
PATH_REPLIES = {
    "STEM": ("Great choice. STEM it is. What shall we build "
             "first, a paper bridge, a paper airplane, or a tower that "
             "stands tall?"),
    "Language": ("Great choice. Language it is. Which language "
                 "shall we start with, Spanish, Japanese, French, or "
                 "another STEEL WHEEL language?"),
}

STEM_ACTIVITIES = {
    "paper_bridge": ("Paper Bridge", ("bridge", "paper bridge"), "two books, one sheet of paper, and a coin", "Put two books a hand apart and lay the paper across. Predict first: will it hold a coin? Answer yes, no, or maybe.", "Test it gently: place the coin in the middle of the paper bridge. What did you notice when the coin landed?", "Fold both long edges up like a tray, test again, and tell me what changed."),
    "paper_airplane": ("Paper Airplane", ("airplane", "plane", "paper airplane", "paper plane"), "one sheet of paper", "Fold one sheet in half, fold the top corners to the middle, fold the wings down, and predict: far or loopy?", "Throw gently once. Did it fly far, loop, or dive? What did you notice first?", "Change one wing bend, throw again, and tell me what changed."),
    "tower": ("Tower Challenge", ("tower", "tower challenge", "stacking tower"), "cups, blocks, or clean recycled containers", "Stack one layer at a time and predict how tall it can grow before it wobbles.", "Build and count the layers. Tell me your number when it first wobbles.", "Make the base wider, rebuild, and tell me whether it stood taller."),
    "shadow_puppet": ("Shadow Puppet", ("shadow puppet", "shadow puppets", "shadow theater", "shadow theatre"), "paper, a stick or pencil, and a flashlight or lamp", "Draw and cut out a simple character, tape it to a stick, and predict whether moving closer to the light makes its shadow bigger or smaller.", "Shine the light and move the puppet closer, then farther away. What happened to the shadow?", "Tell a tiny shadow story. Which movement made the character feel most alive?"),
    "sound_shaker": ("Sound Shaker", ("sound shaker", "shaker", "noise maker"), "a clean sealed container and dry beans, rice, or pasta", "Put a small handful inside, seal the container, and predict whether a few pieces or many pieces will sound louder.", "Shake gently, then try a different amount. Which sound did you like best, and why?", "Decorate the shaker and make a rhythm. How did the sound change your mood?"),
    "color_rainbow": ("Color Rainbow", ("color rainbow", "colour rainbow", "walking water", "rainbow bridge"), "cups, water, paper towels, and washable markers or food coloring", "Color the ends of a paper towel strip, dip each end in water, and predict which color will travel farthest.", "Watch the colors climb and meet. What new color appeared?", "Try a shorter or longer strip. What changed about the color journey?"),
    "float_boat": ("Float a Boat", ("float a boat", "foil boat", "boat", "floating boat"), "foil or a clean container, a bowl of water, and coins or small toys", "Shape a small boat and predict how many coins it can carry before it sinks.", "Float it and add one coin at a time. What number did you reach?", "Reshape the boat wider or taller and test again. What design carried more?"),
    "ramp_racer": ("Ramp Racer", ("ramp racer", "ramp race", "rolling ramp"), "books, cardboard, and a ball or toy car", "Make a gentle ramp and predict whether a higher ramp makes the racer faster or slower.", "Release it from the same spot each time. How far did it travel?", "Change the ramp height or surface and race again. What made the biggest difference?"),
    "spoon_catapult": ("Spoon Catapult", ("spoon catapult", "catapult"), "a spoon, a cup, tape, and a cotton ball or pompom", "Tape the spoon handle to the cup edge, rest a cotton ball in the spoon, and predict how far a gentle press will launch it. Soft launchers only.", "Press and release gently. Where did the cotton ball land?", "Change the press strength or angle and launch again. What helped your aim?"),
    "paper_pinwheel": ("Paper Pinwheel", ("paper pinwheel", "pinwheel"), "paper, scissors, a pencil, and a pin or paper fastener with grown up help", "Cut diagonal lines toward the center, fold every other corner in, attach it loosely, and predict which way it will spin when you blow.", "Blow gently, then stronger. How did the spin change?", "Decorate each blade with a pattern. Which colors looked best while spinning?"),
    "marble_maze": ("Marble Maze", ("marble maze", "maze", "ball maze"), "a shallow box, straws or cardboard strips, tape, and a marble or ball", "Tape walls inside the box to make a path and predict the easiest route from start to finish.", "Tilt the box slowly and guide the ball. Where did it get stuck?", "Move one wall and try again. Did your maze become easier or trickier?"),
    "balance_scale": ("Balance Scale", ("balance scale", "hanger scale", "scale"), "a hanger, string, two cups, and small household objects", "Tie one cup to each end of the hanger and predict which object will make its side go down.", "Add objects one at a time until the cups balance. What did you discover?", "Compare two mystery objects. Which one was heavier, and how do you know?"),
    "origami_animal": ("Origami Animal", ("origami animal", "origami", "paper animal"), "one square sheet of paper", "Choose a simple animal, fold slowly, and predict which fold will be the trickiest.", "Finish the folds and open the shape gently. What part looks most like your animal?", "Decorate it and give it a tiny paper home. What detail made it feel finished?"),
    "leaf_rubbing": ("Leaf Rubbing", ("leaf rubbing", "texture rubbing", "nature rubbing"), "a leaf or textured object, thin paper, and a crayon", "Place the leaf under the paper and predict which lines will show up strongest.", "Rub the crayon sideways across the paper. What patterns appeared?", "Make a second rubbing with another texture. How are the patterns different?"),
    "cup_telephone": ("Cup Telephone", ("cup telephone", "string telephone", "telephone cups"), "two cups and a long piece of string", "Poke a hole in each cup, tie the string through, pull it tight, and predict whether a loose or tight string carries voices better.", "Take turns speaking and listening. What words came through clearly?", "Try a longer string or a gentle bend. What changed about the sound?"),
    "balloon_rocket": ("Balloon Rocket", ("balloon rocket", "rocket balloon"), "a balloon, string, tape, and a straw", "Thread string through a straw, tape the straw to an inflated balloon, and predict which way it will zoom when released.", "Let go and watch the path. How far did it travel?", "Try more or less air and launch again. What changed about the flight?"),
    "toothpick_tower": ("Toothpick Tower", ("toothpick tower", "marshmallow tower", "stick tower"), "toothpicks or craft sticks and marshmallows, clay, or dough", "Connect sticks into triangles and predict whether triangles or squares will make a stronger tower.", "Build upward one section at a time. Where did it wobble first?", "Add one brace and test again. Did the tower stand stronger?"),
    "ice_melt_race": ("Ice Melt Race", ("ice melt race", "melting ice", "ice race"), "two ice cubes, two plates, and a sunny and shady spot", "Place one cube in sun and one in shade, then predict which will melt first.", "Check every few minutes and compare the puddles. What did you notice?", "Try ice on a towel and ice on a plate. Which surface changed the melt?"),
    "sink_or_float": ("Sink or Float", ("sink or float", "floating test", "sink float"), "a bowl of water and safe small household objects", "Choose three objects and predict sink or float for each one before testing.", "Place each object gently in the water. Which result surprised you?", "Sort the objects into sink and float groups. What pattern do you see?"),
    "magnet_hunt": ("Magnet Hunt", ("magnet hunt", "magnetic hunt", "magnet test"), "a magnet and safe household objects", "Predict which objects the magnet will attract before you test them.", "Touch the magnet to each object and sort yes or no. Which result surprised you?", "Test through paper or cardboard. How did distance change the pull?"),
    "paper_chain": ("Paper Chain", ("paper chain", "chain challenge"), "paper strips, tape or glue, and a ruler", "Make linked paper loops and predict how many loops you need to reach across a table or doorway.", "Measure your chain and count the loops. How close was your prediction?", "Try wider or thinner strips. Which chain felt stronger?"),
    "cushion_drop": ("Cushion Drop", ("cushion drop", "egg drop", "soft landing"), "a soft toy or ball, paper, tape, and cushions or towels", "Build a soft landing nest and predict whether your toy will bounce, roll, or stay put when dropped from a low height with grown up help.", "Drop it gently from the same low height. What happened on landing?", "Add one more cushion layer and test again. What improved the landing?"),
    "water_xylophone": ("Water Xylophone", ("water xylophone", "cup xylophone", "water music"), "cups, water, and a spoon", "Fill cups with different water levels and predict which cup will make the highest sound.", "Tap each cup gently and listen. Can you arrange the sounds from low to high?", "Make a tiny tune. Which water level gave your favorite note?"),
    "seed_sprout": ("Seed Sprout", ("seed sprout", "grow a seed", "bean sprout"), "a cup, cotton or paper towel, water, and a bean or seed", "Place the seed against the damp cotton and predict which part will appear first, root or sprout.", "Check each day and draw what changes. What did you notice first?", "Compare a seed with light and one with less light. How did they grow differently?"),
    "bubble_wand": ("Bubble Wand", ("bubble wand", "bubbles", "bubble shapes"), "dish soap, water, a cup, and a straw or pipe cleaner", "Shape a wand and predict whether a round or square wand makes round or square bubbles.", "Dip and blow gently. What shape did the bubble become?", "Try a bigger wand or a slower blow. What made the bubble last longer?"),
    "paper_kite": ("Paper Kite", ("paper kite", "kite"), "paper, sticks or straws, string, and tape", "Build a light kite, add a tail, and predict whether a longer tail helps it fly steadier.", "Walk gently outdoors or fan air across it. How did it move?", "Change the tail length and test again. What helped it stay balanced?"),
    "sundial_clock": ("Sundial Clock", ("sundial clock", "sundial", "shadow clock"), "paper, a pencil or stick, and sunlight", "Stand the stick upright on paper and predict where its shadow will point later.", "Mark the shadow tip, wait, and mark it again. How did the shadow move?", "Decorate the sundial and check another time. What pattern is forming?"),
    "rain_gauge": ("Rain Gauge", ("rain gauge", "rain meter", "weather gauge"), "a clear cup or bottle, a ruler, and tape", "Mark measurement lines on the cup and predict how much rain or poured water will reach the first line.", "Place it outside for rain or test with measured water. What level did you record?", "Check again later and compare. What changed, and what might explain it?"),
    "static_balloon": ("Static Balloon", ("static balloon", "balloon static", "static electricity"), "a balloon and small bits of tissue paper", "Rub the balloon on hair or fabric and predict whether it will pick up the tissue bits.", "Hold it near the tissue without touching. What happened?", "Try rubbing longer or shorter. How did the pull change?"),
    "rubber_band_guitar": ("Rubber Band Guitar", ("rubber band guitar", "box guitar", "string guitar"), "an open box and rubber bands of different thicknesses", "Stretch bands across the box and predict which band will make the lowest sound.", "Pluck each band gently. Which sounds were high, and which were low?", "Slide a pencil under one band to shorten it. How did the note change?"),
}
assert len(STEM_ACTIVITIES) == 30

def _activity_id_from_topic(topic):
    topic = str(topic or "")
    for suffix in ("_predict", "_test", "_retest", "_reflect"):
        if topic.endswith(suffix):
            topic = topic[:-len(suffix)]
            break
    return topic if topic in STEM_ACTIVITIES else None


def _activity_label(activity_id):
    return STEM_ACTIVITIES[activity_id][0]


def _random_stem_options(sess, shuffle=False):
    current = _activity_id_from_topic(sess.get("topic"))
    previous = [x for x in (sess.get("stem_menu_options") or [])
                if x in STEM_ACTIVITIES]
    pool = [x for x in STEM_ACTIVITIES if x != current]
    rng = random.SystemRandom()
    if shuffle and previous:
        fresh = [x for x in pool if x not in previous]
        # Guarantee a visibly new mix: at least two choices were not
        # in the menu the learner just shuffled away from.
        options = rng.sample(fresh, 2)
        options += rng.sample([x for x in pool if x not in options], 1)
        rng.shuffle(options)
        return options
    return rng.sample(pool, 3)


def _saved_back_label(sess):
    stack = sess.get("stem_saved_stack") or []
    top = stack[-1] if stack else {}
    if top.get("path") == "Language" or (not stack and sess.get("stem_saved_path") == "Language"):
        language = top.get("language") or sess.get("stem_saved_language") or "language"
        label = "Back to " + str(language)
        return label if len(label) <= 20 else "Back to language"
    saved = _activity_id_from_topic(top.get("topic") or sess.get("stem_topic"))
    if saved == "paper_bridge":
        return "Back to bridge"
    if saved:
        return "Back to project"
    return None


def stem_menu_buttons(sess):
    options = [x for x in (sess.get("stem_menu_options") or [])
               if x in STEM_ACTIVITIES]
    buttons = [_activity_label(x) for x in options[:3]]
    buttons.append("Shuffle choices")
    back = _saved_back_label(sess)
    buttons.append(back or "Language")
    return buttons


def stem_menu_text(sess, intro=None):
    options = [x for x in (sess.get("stem_menu_options") or [])
               if x in STEM_ACTIVITIES]
    lines = [intro or "Pick one STEM/STEAM build. I shuffled today's choices:"]
    for index, activity_id in enumerate(options[:3], 1):
        label, _aliases, materials, _start, _test, _reflect = (
            STEM_ACTIVITIES[activity_id])
        lines.append(f"{index}. {label}: {materials}.")
    lines.append("Tap a button, or say 1, 2, or 3. "
                 "Shuffle choices for a new mix.")
    back = _saved_back_label(sess)
    if back:
        lines.append("Your saved place is waiting. Say '" + back.lower()
                     + "' anytime to return to it.")
    return "\n".join(lines)


def open_stem_menu(sess, shuffle=False, intro=None):
    """Randomize three of exactly 30 generic household activities.

    Opening or shuffling the menu never advances the current step.
    The caller preserves the current project or language first.
    """
    sess["stem_menu_options"] = _random_stem_options(sess, shuffle=shuffle)
    sess["path"] = "STEM"
    sess["language"] = None
    sess["topic"] = "stem_project_menu"
    return stem_menu_text(sess, intro=intro), stem_menu_buttons(sess)


def preserve_stem_place(sess):
    """Save exact current project/language place on a small stack."""
    if sess.get("topic") == "stem_project_menu":
        return
    place = None
    if sess.get("path") == "STEM" and _activity_id_from_topic(sess.get("topic")):
        place = {"path": "STEM", "topic": sess.get("topic"),
                 "language": None}
        sess["stem_topic"] = sess.get("topic")
        sess["stem_saved_path"] = "STEM"
        sess["stem_saved_language"] = None
    elif sess.get("path") == "Language" and sess.get("language"):
        place = {"path": "Language", "topic": sess.get("topic"),
                 "language": sess.get("language")}
        sess["stem_topic"] = sess.get("topic")
        sess["stem_saved_path"] = "Language"
        sess["stem_saved_language"] = sess.get("language")
    if place:
        stack = sess.setdefault("stem_saved_stack", [])
        if not stack or stack[-1] != place:
            stack.append(place)
        del stack[:-5]


def is_stem_shuffle_request(message):
    low = re.sub(r"\s+", " ", (message or "").strip().lower()).strip(" .,!?")
    return low in ("shuffle choices", "shuffle", "shuffle activities",
                   "shuffle projects", "more choices", "different choices",
                   "new choices", "reroll", "roll again", "mix them up")


def parse_stem_activity_choice(message, options=None):
    """Activity id from a button label, alias, or menu number."""
    low = re.sub(r"\s+", " ", (message or "").strip().lower()).strip(" .,!?")
    low = re.sub(r"^(?:please )?(?:let'?s |lets )?"
                 r"(?:choose|pick|do|build|make|try|start|switch to|change to) "
                 r"(?:the )?", "", low)
    low = re.sub(r"^(?:the|a|an) ", "", low)
    numbers = {"1": 0, "2": 1, "3": 2, "one": 0, "two": 1, "three": 2,
               "first": 0, "second": 1, "third": 2,
               "option 1": 0, "option 2": 1, "option 3": 2,
               "number 1": 0, "number 2": 1, "number 3": 2}
    if options and low in numbers and numbers[low] < len(options):
        return options[numbers[low]]
    for activity_id, spec in STEM_ACTIVITIES.items():
        names = (spec[0].lower(),) + spec[1]
        if low in names:
            return activity_id
    return None


def start_stem_activity(sess, activity_id):
    label, _aliases, materials, start, _test, _reflect = (
        STEM_ACTIVITIES[activity_id])
    sess["path"] = "STEM"
    sess["language"] = None
    sess["stem_menu_options"] = []
    if activity_id == "paper_bridge":
        topic = "paper_bridge_predict"
        text = ("Let us build a paper bridge. Step one, put two books "
                "a hand apart. Step two, lay one sheet of paper across. "
                "Step three, predict first: will it hold a coin? "
                "Answer yes, no, or maybe.")
        buttons = ["Yes", "No", "Maybe", "More choices"]
    elif activity_id == "paper_airplane":
        topic = "paper_airplane"
        text = "Paper airplane time. You need " + materials + ". " + start
        buttons = ["More choices"]
    elif activity_id == "tower":
        topic = "tower"
        text = "Tower time. You need " + materials + ". " + start
        buttons = ["More choices"]
    else:
        topic = activity_id
        text = (label + " time. You need " + materials + ". " + start)
        buttons = ["More choices"]
    sess["topic"] = topic
    back = _saved_back_label(sess)
    if back and _activity_id_from_topic(sess.get("stem_topic")) != activity_id:
        buttons.append(back)
    return text, topic, buttons



def is_stem_project_menu_request(message):
    """Ask for STEM projects/activities without advancing the bridge.

    Tolerates common kid/parent typos (activites, activties,
    actvities, projcts) and word-order variants, anchored so
    translation or pricing asks are never hijacked.
    """
    low = (message or "").strip().lower().strip(" .,!?")
    low = re.sub(r"\s+", " ", low)
    for typo, fixed in (
            ("activites", "activities"), ("activties", "activities"),
            ("actvities", "activities"), ("activitites", "activities"),
            ("activitys", "activities"), ("activitie", "activity"),
            ("projcts", "projects"), ("proejcts", "projects"),
            ("projets", "projects"), ("projct", "project"),
            ("steem", "stem"), ("stemm", "stem"), ("steam", "stem")):
        low = re.sub(r"\b" + typo + r"\b", fixed, low)
    noun = r"(?:projects?|activit(?:y|ies)|builds?|experiments?)"
    patterns = (
        r"^(?:give me )?(?:a )?(?:build idea|stem idea|steam idea)$",
        r"^what (?:other )?(?:stem )?" + noun +
        r" (?:can|could|should) we (?:do|build|try|make)"
        r"(?: today)?(?: in stem)?$",
        r"^what (?:stem )?" + noun +
        r" (?:can|could|should) we (?:do|build|try|make) today"
        r"(?: in stem)?$",
        r"^what else can we (?:do|build|try|make)(?: today)?"
        r"(?: in stem)?$",
        r"^what can we (?:do|build|try|make)(?: today)? in stem$",
        r"^what stem can we (?:do|build|try|make)(?: today)?$",
        r"^(?:what )?(?:stem )?" + noun + r"(?: for)? today$",
        r"^(?:show|list|give me) (?:me )?(?:the )?(?:other )?"
        r"(?:stem )?" + noun + r"(?: for today| today)?$",
        r"^(?:another|a different|a new|other|more) "
        r"(?:stem )?" + noun + r"(?: please)?$",
        r"^(?:switch|change) (?:the )?(?:stem )?"
        + noun + r"(?: please)?$",
        r"^what (?:stem )?" + noun +
        r" (?:are there|do you have)(?: today)?$",
    )
    return any(re.match(pattern, low) for pattern in patterns)


# LANGUAGE_STARTERS imported from annie_brain: all 27, native plus
# pronunciation, with no learner-identity placeholder.

_PERSONAL_PROMPT_MARKERS = (
    "first name", "what's your name", "what is your name",
    "whats your name", "your name?", "what should i call you",
    "how old are you", "what school", "where do you live",
    "your email")

# Dead end fallback phrases that must never reach an active session.
_DEAD_END_MARKERS = ("circuits wiggled", "say that one more time")


def _is_personal_prompt(text):
    low = (text or "").lower()
    return any(marker in low for marker in _PERSONAL_PROMPT_MARKERS)


def _is_dead_end(text):
    low = (text or "").lower()
    return any(marker in low for marker in _DEAD_END_MARKERS)


def parse_language_switch(message):
    """Target language key for switch/change/speak commands, or None.

    Switch, change, speak, and language names are commands, never
    learner identity. Covers switch to French, change to Mandarin, speak
    Russian, talk in French, and let's speak Japanese.
    """
    low = (message or "").strip().lower().strip(" .,!?")
    langs = "|".join(sorted(LANGUAGE_STARTERS, key=len, reverse=True))
    patterns = (
        rf"^(?:please\s+)?(?:switch|change)(?:\s+(?:over|it|the language))?\s+(?:to|into)\s+({langs})(?:\s+please)?$",
        rf"^(?:please\s+)?(?:speak|talk|say it|use)\s+(?:in\s+)?({langs})(?:\s+please)?$",
        rf"^(?:let'?s|lets)\s+(?:speak|talk|use)\s+(?:in\s+)?({langs})(?:\s+please)?$",
        rf"^(?:in\s+)?({langs})\s+please$",
        rf"^(?:please\s+)?(?:can\s+you\s+)?teach\s+(?:me|us)\s+(?:in\s+)?({langs})(?:\s+please)?$",
        rf"^(?:i\s+want\s+to\s+learn|let'?s\s+learn|learn)\s+(?:in\s+)?({langs})(?:\s+please)?$",
    )
    for pattern in patterns:
        match = re.match(pattern, low)
        if match:
            return match.group(1)
    return None


def parse_language_answer(message):
    """Language named as an answer, including switch forms, or None."""
    switch = parse_language_switch(message)
    if switch:
        return switch
    low = (message or "").strip().lower().strip(" .,!?")
    low = re.sub(r"^(?:in|to)\s+", "", low)
    low = re.sub(r"\s+please$", "", low)
    aliases = {"chinese": "mandarin", "indonesian": "bahasa indonesia",
               "farsi": "persian"}
    low = aliases.get(low, low)
    return low if low in LANGUAGE_STARTERS else None


def _language_label(lang_key):
    labels = {"chinese": "Mandarin", "indonesian": "Bahasa Indonesia",
              "bahasa indonesia": "Bahasa Indonesia", "farsi": "Persian"}
    return labels.get(lang_key, lang_key.title())


def stem_return_prompt(sess, topic=None):
    """Current activity prompt for a translation interrupt during
    STEM: answer the word, then return to the exact bridge step
    with path, topic, and timer preserved."""
    topic = topic or sess.get("topic") or ""
    prompts = {
        "paper_bridge_predict": (
            "Predict first: will it hold a coin? "
            "Answer yes, no, or maybe."),
        "paper_bridge": (
            "Predict first: will it hold a coin? "
            "Answer yes, no, or maybe."),
        "paper_bridge_test": (
            "Test it gently: place the coin in the middle of the "
            "paper bridge. What did you notice when the coin landed?"),
        "paper_bridge_retest": (
            "Fold both long edges up like a tray, test the coin "
            "again, and tell me: did it hold longer this time?"),
        "paper_bridge_reflect": (
            "What small change made the biggest difference, and how "
            "did your feelings change when it worked?"),
        "paper_airplane": (
            "Predict: far or loopy? Throw gently and tell me what "
            "you noticed."),
        "paper_airplane_test": (
            "Did it fly far, loop, or dive? What did you notice first?"),
        "tower": (
            "Predict how tall before it wobbles. Test it, count the "
            "layers, and tell me your number."),
        "tower_test": (
            "Build one layer at a time, count as you go, and tell "
            "me your number when it first wobbles."),
    }
    if topic == "stem_project_menu":
        return stem_menu_text(sess)
    if topic in prompts:
        return prompts[topic]
    activity_id = _activity_id_from_topic(topic)
    if activity_id:
        spec = STEM_ACTIVITIES[activity_id]
        if topic.endswith("_test"):
            return spec[4]
        if topic.endswith("_reflect"):
            return spec[5]
        return spec[3]
    return PATH_REPLIES["STEM"]


def with_stem_return(sess, reply):
    if sess.get("path") == "STEM" and sess.get("stage") == "active":
        if sess.get("topic") == "stem_project_menu":
            return reply + "\nBack to our choices:\n" + stem_menu_text(sess)
        activity_id = _activity_id_from_topic(sess.get("topic"))
        label = "bridge" if activity_id == "paper_bridge" else "project"
        return reply + f"\nBack to our {label}: " + stem_return_prompt(sess)
    return reply


def with_language_return(sess, reply, target_language):
    """Translation interrupt during Mandarin answers, then returns
    to Mandarin without changing its state. Hindi for hello and
    Somali for goodbye both preserve the Mandarin prompt. Other
    active-language translations stay exact."""
    active = (sess.get("language") or "").lower()
    target = (target_language or "").lower()
    if (sess.get("stage") == "active" and sess.get("path") == "Language"
            and active == "mandarin" and target in LANGUAGE_STARTERS
            and target != active):
        prompt = "\n".join(
            LANGUAGE_STARTERS[active].splitlines()[-3:])
        return reply + f"\nBack to {_language_label(active)}: " + prompt
    return reply


def deterministic_continuation(sess, message):
    """Known follow ups answered in code, zero LLM spend.

    Returns (text, topic) or None. Covers the live Dec 17 flows:
    STEM build idea into paper bridge steps, Spanish hola practice,
    and gentle troubleshooting, so a Groq hiccup or a fresh worker
    can never strand the session. Topic rides the signed state token.
    """
    low = (message or "").lower()
    topic = sess.get("topic")
    if sess.get("path") == "STEM":
        prediction = prediction_answer(message)
        if is_stem_shuffle_request(message) or is_stem_project_menu_request(message):
            preserve_stem_place(sess)
            text, buttons = open_stem_menu(
                sess, shuffle=is_stem_shuffle_request(message)
                or topic == "stem_project_menu")
            return text, "stem_project_menu", buttons
        if topic == "stem_project_menu":
            if re.match(r"^(?:back|return|go back) to (?:the )?(?:bridge|project|stem|building|language)(?: please)?$", low.strip(" .,!?")):
                # Handler restores saved places before caps; this is a
                # deterministic safety net for direct continuation calls.
                saved_topic = sess.get("stem_topic") or "paper_bridge_predict"
                return ("Back to our project: " +
                        stem_return_prompt(sess, saved_topic), saved_topic,
                        ["More choices"])
            choice = parse_stem_activity_choice(
                message, sess.get("stem_menu_options") or [])
            if choice:
                return start_stem_activity(sess, choice)
            return None
        choice = parse_stem_activity_choice(message)
        if choice and choice != _activity_id_from_topic(topic):
            preserve_stem_place(sess)
            return start_stem_activity(sess, choice)
        if (str(topic or "").startswith("paper_bridge")
                and any(k in low for k in ("bent", "fell", "collapsed", "broke",
                                  "sagged", "did not hold", "didn't hold"))):
            return (f"That bend is data. Fold the paper edges up "
                    "like little walls, test the coin again, and tell me: "
                    "did it hold longer this time?",
                    "paper_bridge_retest")
        if any(k in low for k in ("build idea", "idea", "what shall we build",
                                  "what can we build", "build something")):
            preserve_stem_place(sess)
            text, buttons = open_stem_menu(sess)
            return text, "stem_project_menu", buttons
        activity_id = _activity_id_from_topic(topic)
        if activity_id not in (None, "paper_bridge", "paper_airplane", "tower"):
            spec = STEM_ACTIVITIES[activity_id]
            if topic == activity_id:
                return ("Great prediction. " + spec[4],
                        activity_id + "_test", ["More choices"])
            if topic == activity_id + "_test":
                return ("Good noticing. " + spec[5],
                        activity_id + "_reflect", ["More choices"])
            if topic == activity_id + "_reflect":
                preserve_stem_place(sess)
                text, buttons = open_stem_menu(
                    sess, intro="You engineered that. How did your feelings change when it worked? Pick another STEM/STEAM build. I shuffled today's choices:")
                return text, "stem_project_menu", buttons
        if topic == "paper_airplane" and (prediction or len(low.split()) <= 4):
            return ("Good prediction. Throw it gently once, then "
                    "tell me: did it fly far, loop, or dive? What "
                    "did you notice first?", "paper_airplane_test",
                    ["More choices"])
        if topic == "paper_airplane_test":
            preserve_stem_place(sess)
            text, buttons = open_stem_menu(
                sess, intro="Good noticing. What small change made the biggest difference? Pick another STEM/STEAM build. I shuffled today's choices:")
            return text, "stem_project_menu", buttons
        if topic == "tower" and (prediction or any(ch.isdigit() for ch in low)
                                 or len(low.split()) <= 4):
            return ("Good prediction. Build one layer at a time, "
                    "count as you go, and tell me your number when "
                    "it first wobbles.", "tower_test", ["More choices"])
        if topic == "tower_test":
            preserve_stem_place(sess)
            text, buttons = open_stem_menu(
                sess, intro="Good noticing. What small change made the biggest difference? Pick another STEM/STEAM build. I shuffled today's choices:")
            return text, "stem_project_menu", buttons
        if prediction and not topic:
            text, buttons = open_stem_menu(sess)
            return text, "stem_project_menu", buttons
        if topic in ("paper_bridge", "paper_bridge_predict") and prediction:
            openings = {
                "yes": "Great prediction: yes, it will hold.",
                "no": "Great prediction: no, it will not hold.",
                "maybe": "Maybe is a perfect scientist prediction.",
            }
            return (openings[prediction] +
                    " Now test it gently: place the coin in the "
                    "middle of the paper bridge. What did you notice "
                    "when the coin landed?", "paper_bridge_test",
                    ["More choices"])
        if topic == "paper_bridge_test" and prediction:
            if prediction == "yes":
                return ("It held, strong engineering. Now fold both "
                        "long edges up like a tray, move the books a "
                        "little wider, and predict again. How wide can "
                        "your bridge stretch before it bends?",
                        "paper_bridge_retest", ["More choices"])
            if prediction == "no":
                return ("That result is data. Fold both long edges "
                        "up like little walls, test the coin again, "
                        "and tell me: did it hold longer this time?",
                        "paper_bridge_retest")
            return ("Let us look closely and test once more, slowly. "
                    "Did the paper stay flat, bend a little, or fold? "
                    "What did you notice?", "paper_bridge_test",
                    ["More choices"])
        if topic == "paper_bridge_retest" and prediction:
            if prediction == "yes":
                return ("It held longer, strong engineering. What "
                        "small change made the biggest difference, and "
                        "how did your feelings change when it worked?",
                        "paper_bridge_reflect", ["More choices"])
            if prediction == "no":
                return ("Still bending is useful data. What one small "
                        "change could we test next: shorter bridge, "
                        "taller walls, or another sheet?",
                        "paper_bridge_reflect", ["More choices"])
            return ("Maybe means we need one more careful test. "
                    "Watch the middle of the paper as the coin lands. "
                    "What changes first?", "paper_bridge_retest",
                    ["More choices"])
        if topic == "paper_bridge_reflect":
            preserve_stem_place(sess)
            text, buttons = open_stem_menu(
                sess, intro="You engineered that. Pick another STEM/STEAM build. I shuffled today's choices:")
            return text, "stem_project_menu", buttons
        if (str(topic or "").startswith("paper_bridge")
                and topic != "paper_bridge_predict"
                and any(k in low for k in ("held", "worked", "done",
                                           "finished", "it did"))):
            return (f"It held, strong engineering. Now move the "
                    "books a little wider and predict again. How wide can "
                    "your bridge stretch before it bends?",
                    "paper_bridge_retest")
    if sess.get("path") == "Language":
        if re.match(r"^(?:what|how|why|when|where|can|do|does|is|are|say)\b",
                    low.strip()):
            return None
        language = (sess.get("language") or "").lower()
        if language == "russian":
            # Every Russian line: English | Cyrillic | Pronunciation.
            if any(k in low for k in ("privet", "\u043f\u0440\u0438\u0432\u0435\u0442")):
                return (f"Hello! | \u041f\u0440\u0438\u0432\u0435\u0442! | pree-VYET!\n"
                        "How do you feel today? | \u041a\u0430\u043a \u0442\u044b \u0441\u0435\u0433\u043e\u0434\u043d\u044f \u0441\u0435\u0431\u044f \u0447\u0443\u0432\u0441\u0442\u0432\u0443\u0435\u0448\u044c? | kahk tih see-VOHD-nya see-BYA CHOOST-voo-yesh?",
                        "russian_feelings")
            if topic == "russian_feelings" and any(k in low for k in (
                    "khorosho", "normalno", "plokho", "good", "okay", "ok",
                    "bad", "fine", "great", "\u0445\u043e\u0440\u043e\u0448\u043e",
                    "\u043d\u043e\u0440\u043c\u0430\u043b\u044c\u043d\u043e", "\u043f\u043b\u043e\u0445\u043e")):
                return (f"Good to hear! | \u0425\u043e\u0440\u043e\u0448\u043e \u0441\u043b\u044b\u0448\u0430\u0442\u044c! | ha-ra-SHOH SLIH-shat!\n"
                        "Now say thank you. | \u0422\u0435\u043f\u0435\u0440\u044c \u0441\u043a\u0430\u0436\u0438: \u0441\u043f\u0430\u0441\u0438\u0431\u043e. | tee-PYEHR ska-ZHEE: spa-SEE-ba.",
                        "russian_thanks")
            if any(k in low for k in ("spasibo", "\u0441\u043f\u0430\u0441\u0438\u0431\u043e")):
                return (f"You are welcome! | \u041f\u043e\u0436\u0430\u043b\u0443\u0439\u0441\u0442\u0430! | pa-ZHAH-loo-sta!\n"
                        "Now we count: one, two, three. | \u0422\u0435\u043f\u0435\u0440\u044c \u0441\u0447\u0438\u0442\u0430\u0435\u043c: \u043e\u0434\u0438\u043d, \u0434\u0432\u0430, \u0442\u0440\u0438. | tee-PYEHR shee-TAH-yem: ah-DEEN, dvah, tree.\n"
                        "Can you repeat it? | \u041c\u043e\u0436\u0435\u0448\u044c \u043f\u043e\u0432\u0442\u043e\u0440\u0438\u0442\u044c? | MOH-zhesh pa-vta-REECH?",
                        "russian_counting")
            if topic == "russian_counting" and any(k in low for k in (
                    "odin", "dva", "tri", "\u043e\u0434\u0438\u043d",
                    "\u0434\u0432\u0430", "\u0442\u0440\u0438")):
                return (f"Well done! | \u041c\u043e\u043b\u043e\u0434\u0435\u0446! | ma-la-DYETS!\n"
                        "What do you like to build? | \u0427\u0442\u043e \u0442\u044b \u043b\u044e\u0431\u0438\u0448\u044c \u0441\u0442\u0440\u043e\u0438\u0442\u044c? | shtoh tih LYOO-beesh STROH-eet?",
                        "russian_building")
            if topic == "russian_building":
                return ("Great idea! | \u041e\u0442\u043b\u0438\u0447\u043d\u0430\u044f \u0438\u0434\u0435\u044f! | at-LEECH-na-ya ee-DYEH-ya!\n"
                        "What color will your build be? | \u041a\u0430\u043a\u043e\u0433\u043e \u0446\u0432\u0435\u0442\u0430 \u0431\u0443\u0434\u0435\u0442 \u0442\u0432\u043e\u044f \u043f\u043e\u0441\u0442\u0440\u043e\u0439\u043a\u0430? | ka-KOH-va TSVYEH-ta BOO-deet tva-YA pa-STROY-ka?",
                        "russian_color")
            if topic == "russian_color":
                return (f"Beautiful choice! | \u041a\u0440\u0430\u0441\u0438\u0432\u044b\u0439 \u0432\u044b\u0431\u043e\u0440! | kra-SEE-vih VHIH-bar!\n"
                        "What shall we build from this color? | \u0427\u0442\u043e \u043c\u044b \u043f\u043e\u0441\u0442\u0440\u043e\u0438\u043c \u0438\u0437 \u044d\u0442\u043e\u0433\u043e \u0446\u0432\u0435\u0442\u0430? | shtoh mih pa-STROH-eem eez EH-ta-va TSVYEH-ta?",
                        "russian_building_idea")
        if language == "spanish" or "spanish" in low:
            if "gracias" in low:
                return (f"\u00a1De nada!\nDEH NAH-dah!\nMeaning: You are welcome!\n"
                        "Cuenta conmigo: uno, dos, tres.\n"
                        "KWEN-tah kohn-MEE-goh: OO-noh, dohs, tres.\nMeaning: Count with me: one, two, three.",
                        "spanish_practice")
            if any(k in low for k in ("hola", "hello", "practice",
                                      "say it", "again")):
                return (f"\u00a1Muy bien!\nMOO-ee bee-EN!\nMeaning: Very good!\n"
                        "Ahora di gracias.\nah-OH-rah dee GRAH-see-ahs.\nMeaning: Now say thank you.",
                        "spanish_practice")
    return None


def generic_continuation(sess, message=""):
    """Socratic continuation when the LLM reply is unusable."""
    if is_greeting(message) or is_capability_question(message):
        return CAPABILITIES_ANSWER
    if re.match(r"^(?:what|how|why|when|where|can|do|does|is|are)\b",
                (message or "").lower().strip()):
        return FALLBACK_ANSWER
    if (sess.get("path") == "Language"
            and (sess.get("language") or "").lower() == "russian"):
        return (f"Good practice! | \u0425\u043e\u0440\u043e\u0448\u0430\u044f \u043f\u0440\u0430\u043a\u0442\u0438\u043a\u0430! | ha-ROH-sha-ya PRAHK-tee-ka!\n"
                "Say hello one more time, slow and proud. | \u0421\u043a\u0430\u0436\u0438 \u043f\u0440\u0438\u0432\u0435\u0442 \u0435\u0449\u0451 \u0440\u0430\u0437, \u043c\u0435\u0434\u043b\u0435\u043d\u043d\u043e \u0438 \u0433\u043e\u0440\u0434\u043e. | ska-ZHEE pree-VYET yesh-CHOH rahs, MYED-leen-na ee GOR-da.\n"
                "Which word was easiest? | \u041a\u0430\u043a\u043e\u0435 \u0441\u043b\u043e\u0432\u043e \u0431\u044b\u043b\u043e \u0441\u0430\u043c\u044b\u043c \u043b\u0451\u0433\u043a\u0438\u043c? | ka-KOH-yeh SLOH-va BIH-la SAH-mihm LYOHK-keem?")
    if sess.get("path") == "Language" and sess.get("language"):
        starter = LANGUAGE_STARTERS.get(sess["language"].lower())
        if starter:
            return starter
    if sess.get("path") == "STEM":
        return (f"Good building. What did you notice just now, "
                "and what is one small change we can test next?")
    return (f"Good thinking. We chose {sess.get('path')}. What "
            "did you notice, and what shall we try next?")


class AnnieService:
    """State machine plus caps. Pure enough to test with a fake clock."""

    def __init__(self, brain=None, store=None, access_codes=None,
                 lanes=None, clock=None, rate_limit=None):
        self.brain = brain or AnnieBrain()
        self.store = store or default_store()
        self.access_codes = (access_codes if access_codes is not None
                             else parse_access_codes())
        self.lanes = lanes or LANES
        self.clock = clock or time.time
        self.rate_limit = rate_limit or int(
            os.environ.get("ANNIE_RATE_LIMIT_PER_MINUTE", "20"))
        self.sessions = {}
        self.rate_hits = {}
        self.lock = threading.Lock()

    def lane_for(self, access_code):
        """Returns (lane, monthly_cap, code_key) or None for a bad code."""
        if not access_code:
            return "demo", self.lanes["demo"]["monthly"], "demo"
        spec = self.access_codes.get(access_code)
        if spec is None:
            return None
        lane = spec["lane"] if spec["lane"] in self.lanes else "family"
        monthly = spec.get("monthly")
        if monthly is None:
            monthly = self.lanes[lane]["monthly"]
        return lane, monthly, "code:" + _hash(access_code)

    def check_rate(self, bucket):
        now = self.clock()
        with self.lock:
            hits = [t for t in self.rate_hits.get(bucket, [])
                    if now - t < 60]
            if len(hits) >= self.rate_limit:
                self.rate_hits[bucket] = hits
                return False
            hits.append(now)
            self.rate_hits[bucket] = hits
            return True

    def _periods(self):
        now = datetime.fromtimestamp(self.clock(), TZ)
        return now.strftime("%Y-%m"), now.strftime("%Y-%m-%d")

    def _handle_inner(self, session_id, access_code, message, identity="web", demo_key=None, session_state=None):
        """Returns (status_code, payload dict). No content is logged."""
        message = (message or "").strip()
        if len(message) > MAX_INPUT:
            return 400, {"error": "message_too_long", "max": MAX_INPUT}
        resolved = self.lane_for(access_code)
        if resolved is None:
            log.info("chat bad_code count=1")
            return 403, {"error": "bad_access_code"}
        lane, monthly_cap, code_key = resolved
        if identity == "messenger":
            lane, monthly_cap, code_key = "messenger", None, "messenger"
        now = self.clock()
        with self.lock:
            sess = self.sessions.get(session_id)
            restored = decode_session_state(session_state)
            if restored:
                # Signed client state wins: Render may route each request
                # to a different worker with empty in memory sessions.
                sess = {"stage": restored["stage"],
                        "path": restored.get("path"),
                        "language": restored.get("language"),
                        "topic": restored.get("topic"),
                        "stem_topic": restored.get("stem_topic"),
                        "stem_menu_options": restored.get("stem_menu_options") or [],
                        "stem_saved_path": restored.get("stem_saved_path"),
                        "stem_saved_language": restored.get("stem_saved_language"),
                        "stem_saved_stack": restored.get("stem_saved_stack") or [],
                        "started": restored.get("started"),
                        "warned": bool(restored.get("warned")),
                        "demo_mode": bool(restored.get("demo_mode")),
                        "wrap_pending": bool(restored.get("wrap_pending")),
                        "paused": bool(restored.get("paused")),
                        "resume_available": bool(restored.get("resume_available")),
                        "pending_translation": (restored.get("pending_translation") if isinstance(restored.get("pending_translation"), str) and len(restored.get("pending_translation")) <= 500 else None),
                        "last_phrase": restored.get("last_phrase"),
                        "last_phrase_english": restored.get("last_phrase_english"),
                        "last": now}
            if (sess and now - sess.get("last", now) > IDLE_SECONDS
                    and not (sess.get("demo_mode") or sess.get("paused")
                             or sess.get("resume_available"))):
                self.brain.clear(session_id)
                sess = None
            if sess is None:
                sess = {"stage": "awaiting_path", "path": None,
                        "language": None, "topic": None,
                        "stem_topic": None, "stem_menu_options": [],
                        "stem_saved_path": None,
                        "stem_saved_language": None, "stem_saved_stack": [],
                        "started": None, "last": now, "warned": False,
                        "pending_translation": None,
                        "last_phrase": None,
                        "last_phrase_english": None,
                        "demo_mode": False,
                        "wrap_pending": False, "paused": False,
                        "resume_available": False}
            sess["last"] = now
            self.sessions[session_id] = sess

        just_chose_path = None

        def payload(text, buttons=None, remaining=None, closed=False):
            minutes_left = None
            if sess["started"] and not sess.get("demo_mode"):
                minutes_left = max(
                    0, round((SESSION_SECONDS - (now - sess["started"])) / 60, 1))
            return {"text": text, "buttons": buttons or [],
                    "lane": lane, "remaining": remaining,
                    "session_state": encode_session_state(sess),
                    "session_minutes_left": minutes_left, "closed": closed,
                    "demo_mode": bool(sess.get("demo_mode")),
                    "wrap_pending": bool(sess.get("wrap_pending")),
                    "paused": bool(sess.get("paused")),
                    "resume_available": bool(sess.get("resume_available"))}


        if is_greeting(message):
            # Hi/hello resets stale language practice and is never
            # purchase intent or a personal-information prompt.
            self.brain.clear(session_id)
            sess["path"] = None
            sess["language"] = None
            sess["topic"] = None
            sess["stem_topic"] = None
            sess["stem_menu_options"] = []
            sess["stem_saved_path"] = None
            sess["stem_saved_language"] = None
            sess["stem_saved_stack"] = []
            sess["pending_translation"] = None
            sess["last_phrase"] = None
            sess["last_phrase_english"] = None
            sess["started"] = None
            sess["warned"] = False
            sess["wrap_pending"] = False
            sess["paused"] = False
            sess["resume_available"] = False
            sess["stage"] = "awaiting_path"
            greeting = "Hi, I'm Annie Indigo, your STEEL WHEEL guide. "
            return 200, payload(
                greeting + CAPABILITIES_ANSWER +
                " What shall we build today, STEM or Language?",
                buttons=["STEM", "Language"])

        if is_capability_question(message):
            # English capabilities, never stale Russian greeting and
            # never a name/personal-information prompt.
            sess["path"] = None
            sess["language"] = None
            sess["topic"] = None
            sess["stem_topic"] = None
            sess["stem_menu_options"] = []
            sess["stem_saved_path"] = None
            sess["stem_saved_language"] = None
            sess["stem_saved_stack"] = []
            sess["pending_translation"] = None
            sess["last_phrase"] = None
            sess["last_phrase_english"] = None
            sess["started"] = None
            sess["warned"] = False
            sess["wrap_pending"] = False
            sess["paused"] = False
            sess["resume_available"] = False
            sess["stage"] = "awaiting_path"
            return 200, payload(CAPABILITIES_ANSWER,
                                buttons=["STEM", "Language"])

        if (is_direct_script_input(message)
                and not is_personal_name_statement(message)):
            # Bare script is translation input, never learner identity.
            # A known phrase becomes the previous phrase, so a follow
            # up "translate that to english" has its context, even on
            # a fresh worker via the signed activity token. Unknown
            # bare script is never stored.
            english = direct_script_translation(message)
            if english:
                sess["last_phrase"] = message.strip(" .!?।。")
                sess["last_phrase_english"] = english
            return 200, payload(with_stem_return(
                sess, self.brain.direct_script_reply(message)))

        contextual_target = parse_contextual_translation_request(message)
        if contextual_target:
            # "Translate that" uses the previous phrase, never the
            # course fallback. No previous phrase asks for one.
            last = sess.get("last_phrase")
            english = sess.get("last_phrase_english")
            if last and english and contextual_target == "english":
                reply = f"{last} means '{english}' in English."
            elif english:
                reply = self.brain.translate_sentence(
                    english, contextual_target)
            elif last:
                reply = self.brain.translate_sentence(
                    last, contextual_target)
            else:
                reply = "What phrase should I translate?"
                if sess["stage"] == "awaiting_path":
                    return 200, payload(reply,
                                        buttons=["STEM", "Language"])
                return 200, payload(with_stem_return(sess, reply))
            return 200, payload(with_stem_return(
                sess, with_language_return(
                    sess, reply, contextual_target)))

        if re.match(r"^(?:back|return|go\s+back)\s+to\s+(?:the\s+)?"
                    r"(?:bridge|project|stem|building|language)(?:\s+please)?$",
                    message.strip().lower().strip(" .,!?")):
            stack = sess.get("stem_saved_stack") or []
            target_word = message.strip().lower().strip(" .,!?").split()[-1]
            top = {}
            if target_word == "bridge":
                for index in range(len(stack) - 1, -1, -1):
                    if _activity_id_from_topic(stack[index].get("topic")) == "paper_bridge":
                        top = stack.pop(index); break
            elif target_word == "language":
                for index in range(len(stack) - 1, -1, -1):
                    if stack[index].get("path") == "Language":
                        top = stack.pop(index); break
            elif stack:
                top = stack.pop()
            if top.get("path") == "Language" or (not top and sess.get("stem_saved_path") == "Language" and sess.get("stem_saved_language")):
                language = top.get("language") or sess["stem_saved_language"]
                sess["stage"] = "active"; sess["path"] = "Language"
                sess["language"] = language
                sess["topic"] = top.get("topic") or sess.get("stem_topic") or f"{language.lower()}_practice"
                sess["stem_menu_options"] = []
                if not sess.get("started"):
                    sess["started"] = now
                starter = LANGUAGE_STARTERS.get(language.lower(), "")
                return 200, payload("Back to " + language + ":\n" + starter)
            saved_topic = top.get("topic") or sess.get("stem_topic")
            if not saved_topic and sess.get("topic") != "stem_project_menu":
                saved_topic = sess.get("topic")
            if saved_topic or sess.get("path") == "STEM":
                sess["stage"] = "active"; sess["path"] = "STEM"
                sess["language"] = None; sess["topic"] = saved_topic
                sess["stem_menu_options"] = []
                next_stem = next((x for x in reversed(stack)
                                  if x.get("path") == "STEM"), None)
                sess["stem_topic"] = next_stem.get("topic") if next_stem else None
                if not sess.get("started"):
                    sess["started"] = now
                label = ("bridge" if _activity_id_from_topic(saved_topic)
                         == "paper_bridge" else "project")
                return 200, payload(
                    f"Back to our {label}: " + stem_return_prompt(sess),
                    buttons=["More choices"])
            return 200, payload(
                "No project is saved yet. What shall we build today, "
                "STEM or Language?", buttons=["STEM", "Language"])

        pending_phrase = sess.get("pending_translation")
        language_answer = parse_language_answer(message)
        if pending_phrase and language_answer:
            # The language answer completes the preserved sentence.
            # Never replace it with that language's greeting lesson.
            sess["pending_translation"] = None
            translated = self.brain.translate_sentence(
                pending_phrase, language_answer)
            if sess.get("path") == "STEM" and sess.get("stage") == "active":
                # Translation interrupt: answer, return to the
                # bridge step, never switch path or topic.
                return 200, payload(with_stem_return(sess, translated))
            sess["stage"] = "active"
            sess["path"] = "Language"
            sess["language"] = _language_label(language_answer)
            sess["topic"] = f"{language_answer}_practice"
            if not sess.get("started"):
                sess["started"] = now
            return 200, payload(translated)

        bare_phrase = parse_bare_translation_request(message)
        if bare_phrase and not is_purchase_intent(message):
            active_language = (sess.get("language") or "").lower()
            if (sess["stage"] == "active" and sess.get("path") == "Language"
                    and active_language
                    and active_language != "english"):
                sess["pending_translation"] = None
                return 200, payload(self.brain.translate_sentence(
                    bare_phrase, active_language))
            sess["pending_translation"] = bare_phrase
            return 200, payload(with_stem_return(
                sess,
                f'Which language should I say "{bare_phrase}" in?'))

        parsed_translation = parse_translation_request(message)
        translated = (self.brain.translate_sentence(*parsed_translation)
                      if parsed_translation else None)
        if translated:
            sess["pending_translation"] = None
            if not is_personal_name_statement(parsed_translation[0]):
                sess["last_phrase"] = parsed_translation[0]
                sess["last_phrase_english"] = parsed_translation[0]
            # English framing only, regardless of session language.
            # Never append a name or personal-information prompt.
            if sess["stage"] == "awaiting_path":
                return 200, payload(translated, buttons=["STEM", "Language"])
            return 200, payload(with_stem_return(
                sess, with_language_return(
                    sess, translated, parsed_translation[1])))

        if is_steel_single_word(message):
            # Single word steel or wheel: locked STEEL WHEEL info plus link.
            if sess["stage"] == "awaiting_path":
                return 200, payload(STEEL_SINGLE_ANSWER,
                                    buttons=["STEM", "Language"])
            return 200, payload(STEEL_SINGLE_ANSWER)

        if is_purchase_intent(message):
            # Purchase intent wins before language, switch, and
            # path handling. Always English links, never translation.
            if sess["stage"] == "awaiting_path":
                return 200, payload(PURCHASE_ANSWER,
                                    buttons=["STEM", "Language"])
            return 200, payload(PURCHASE_ANSWER)

        switch_lang = parse_language_switch(message)
        if switch_lang:
            label = _language_label(switch_lang)
            # Preserve only activity state and timer. From
            # awaiting_path this starts Language; active STEM or
            # another language switches deterministically.
            saved_bridge = (sess.get("topic")
                            if sess.get("path") == "STEM"
                            and sess.get("topic") != "stem_project_menu"
                            else None)
            if saved_bridge:
                preserve_stem_place(sess)
            sess["stem_menu_options"] = []
            sess["stage"] = "active"
            sess["path"] = "Language"
            sess["language"] = label
            sess["topic"] = f"{switch_lang}_practice"
            if not sess.get("started"):
                sess["started"] = now
            starter = LANGUAGE_STARTERS[switch_lang]
            if saved_bridge and re.match(
                    r"(?:please\s+)?(?:can\s+you\s+)?teach\s+(?:me|us)\b"
                    r"|(?:i\s+want\s+to\s+learn|let'?s\s+learn|learn)\b",
                    message.strip().lower()):
                starter += ("\nYour bridge is saved. Say 'back to "
                            "bridge' anytime to return to it.")
            return 200, payload(starter)

        if is_personal_name_statement(message):
            # Discard the statement entirely. No value is extracted,
            # echoed, stored in session/history, or sent to the LLM.
            if sess["stage"] == "awaiting_path":
                return 200, payload(PERSONAL_INFO_ANSWER,
                                    buttons=["STEM", "Language"])
            return 200, payload(PERSONAL_INFO_ANSWER)

        if is_california_guard_question(message):
            # Exact locked California guard, deterministic, zero LLM.
            # Before the path choice, keep both buttons and never
            # append a personal-information prompt. Active sessions
            # fall through to caps, then the exact branch below.
            if sess["stage"] == "awaiting_path":
                return 200, payload(CALIFORNIA_GUARD_ANSWER,
                                    buttons=["STEM", "Language"])

        if is_steel_wheel_question(message):
            # Exact locked answer, deterministic, never truncated.
            # Before the path choice, keep both buttons and never
            # append a personal-information prompt. Active sessions
            # fall through to caps, then the exact branch below.
            if sess["stage"] == "awaiting_path":
                return 200, payload(STEEL_WHEEL_ANSWER,
                                    buttons=["STEM", "Language"])

        if (sess["stage"] == "active" and sess.get("path") == "Language"
                and (sess.get("language") or "").lower() not in ("", "english")
                and is_active_sentence_translation_candidate(message)):
            # Bare English sentence during active practice translates
            # into the active language. No greeting lesson repeat.
            sess["pending_translation"] = None
            return 200, payload(self.brain.translate_sentence(
                message.strip(" .!?"), sess["language"].lower()))

        if (sess["stage"] == "awaiting_path"
                and (is_stem_project_menu_request(message)
                     or is_stem_shuffle_request(message))):
            sess["stage"] = "active"
            if not sess.get("started"):
                sess["started"] = now
            text, buttons = open_stem_menu(sess)
            return 200, payload(text, buttons=buttons)
        if sess["stage"] == "awaiting_path":
            direct_activity = parse_stem_activity_choice(message)
            if direct_activity:
                sess["stage"] = "active"
                if not sess.get("started"):
                    sess["started"] = now
                text, _topic, buttons = start_stem_activity(
                    sess, direct_activity)
                return 200, payload(text, buttons=buttons)

        if sess["stage"] == "awaiting_path" and language_answer:
            lang = language_answer
            sess["stage"] = "active"
            sess["path"] = "Language"
            sess["language"] = _language_label(lang)
            sess["topic"] = f"{lang}_practice"
            sess["started"] = now
            return 200, payload(LANGUAGE_STARTERS[lang])
        if sess["stage"] == "awaiting_path":
            low = message.lower().strip(" .,!?")
            if re.match(r"^(?:choose\s+)?stem(?:\s+please)?$", low):
                path = "STEM"
            elif re.match(r"^(?:choose\s+)?language(?:\s+please)?$", low):
                path = "Language"
            else:
                if len(message.split()) == 1:
                    return 200, payload(random_word_answer(message),
                                        buttons=["STEM", "Language"])
                return 200, payload(FALLBACK_ANSWER,
                                    buttons=["STEM", "Language"])
            sess["stage"] = "active"
            sess["path"] = path
            if not sess.get("started"):
                sess["started"] = now
            just_chose_path = path

        # Active session: caps, then brain. The timer wrapper
        # processes this reply first and never hard stops mid step.
        month, day = self._periods()
        daily_cap = self.lanes[lane]["daily_name"]
        daily_key = f"{code_key}:session:{_hash(session_id)}"
        if identity == "messenger":
            daily_key = f"messenger:{_hash(session_id)}"
        if lane == "demo":
            daily_key = f"demo:{_hash(demo_key or session_id)}"
        daily_used = self.store.get(daily_key, day)
        demo_bypass_caps = bool(sess.get("demo_mode")) and lane != "demo"
        if daily_used >= daily_cap and not demo_bypass_caps:
            log.info("chat daily_cap lane=%s count=1", lane)
            sess["paused"] = True; sess["resume_available"] = True
            sess["wrap_pending"] = False
            return 200, payload(
                DAILY_FULL + " Your place is saved right here. Say "
                "'resume' when the lane refills to restart at this "
                "exact step.", buttons=["Resume", "Start over"],
                remaining=0)
        monthly_used = 0
        if monthly_cap is not None:
            monthly_used = self.store.get(code_key, month)
            if monthly_used >= monthly_cap and not demo_bypass_caps:
                log.info("chat monthly_cap lane=%s count=1", lane)
                sess["paused"] = True; sess["resume_available"] = True
                sess["wrap_pending"] = False
                return 200, payload(
                    OVER_CAP[lane] + " Your place is saved right here. "
                    "Say 'resume' when the lane refills to restart at "
                    "this exact step.", buttons=["Resume", "Start over"],
                    remaining=0)

        self.store.increment(daily_key, day)
        if monthly_cap is not None:
            monthly_used = self.store.increment(code_key, month)
        low = message.lower()
        continuation = (None if just_chose_path
                        else deterministic_continuation(sess, message))
        if just_chose_path == "STEM":
            text, buttons = open_stem_menu(
                sess, intro="Great choice. STEM it is. Pick one STEM/STEAM build. I shuffled today's choices:")
            reply = {"text": text, "quick_replies": buttons}
        elif just_chose_path:
            reply = {"text": PATH_REPLIES[just_chose_path], "quick_replies": []}
        elif is_stem_shuffle_request(message) or is_stem_project_menu_request(message):
            preserve_stem_place(sess)
            text, buttons = open_stem_menu(
                sess, shuffle=is_stem_shuffle_request(message)
                or sess.get("topic") == "stem_project_menu")
            reply = {"text": text, "quick_replies": buttons}
        elif low.strip(" .,!?") in ("stem", "language"):
            # Repeating the chosen path restates it deterministically.
            # Language with a chosen language restates that starter,
            # preserving only activity language.
            repeat_path = "STEM" if low.strip(" .,!?") == "stem" else "Language"
            sess["path"] = repeat_path
            if repeat_path == "Language" and sess.get("language"):
                lang_key = sess["language"].lower()
                reply = {"text": LANGUAGE_STARTERS[lang_key], "quick_replies": []}
            elif repeat_path == "STEM":
                preserve_stem_place(sess)
                text, buttons = open_stem_menu(sess)
                reply = {"text": text, "quick_replies": buttons}
            else:
                reply = {"text": PATH_REPLIES[repeat_path], "quick_replies": []}
        elif is_california_guard_question(message):
            reply = {"text": CALIFORNIA_GUARD_ANSWER,
                     "quick_replies": [], "exact": True}
        elif is_steel_wheel_question(message):
            reply = {"text": STEEL_WHEEL_ANSWER, "quick_replies": [],
                     "exact": True}
        elif ("offline" in low
              and any(k in low for k in ("price", "pricing", "prices",
                                         "cost", "how much", "tier",
                                         "tiers", "add on", "addon"))):
            # Offline tiers first: generic bundle pricing must never
            # answer an Annie Offline prices question.
            reply = {"text": ANNIE_OFFLINE_PRICING_ANSWER,
                     "quick_replies": []}
        elif is_course_pricing_question(message):
            reply = {"text": COURSE_PRICING_ANSWER, "quick_replies": []}
        elif any(k in low for k in ("price", "pricing", "cost", "how much")):
            reply = {"text": PRICING_ANSWER, "quick_replies": []}
        elif parse_stem_activity_choice(
                message, sess.get("stem_menu_options") or []) and (
                sess.get("topic") == "stem_project_menu"
                or sess.get("path") != "Language"
                or re.match(r"^(?:please )?(?:let'?s |lets )?(?:choose|pick|do|build|make|try|start|switch to|change to)\b",
                            message.strip().lower())):
            choice = parse_stem_activity_choice(
                message, sess.get("stem_menu_options") or [])
            if sess.get("topic") != "stem_project_menu":
                preserve_stem_place(sess)
            text, _topic, buttons = start_stem_activity(sess, choice)
            reply = {"text": text, "quick_replies": buttons}
        elif language_answer:
            # A bare language name starts or switches language from
            # any path, including Spanish right after STEM.
            lang = language_answer
            saved_bridge = (sess.get("topic")
                            if sess.get("path") == "STEM"
                            and sess.get("topic") != "stem_project_menu"
                            else None)
            if saved_bridge:
                preserve_stem_place(sess)
            sess["stem_menu_options"] = []
            sess["path"] = "Language"
            sess["language"] = _language_label(lang)
            sess["topic"] = f"{lang}_practice"
            reply = {"text": LANGUAGE_STARTERS[lang],
                     "quick_replies": []}
        elif continuation:
            # Known follow up: deterministic steps, zero LLM spend, so
            # Groq empty or error replies cannot strand the session.
            text_cont, sess["topic"] = continuation[:2]
            reply = {"text": text_cont,
                     "quick_replies": list(continuation[2])
                     if len(continuation) > 2 else []}
        elif len(message.split()) == 1:
            # Bare unknown word: translation/course offer, never
            # captured as identity and never sent to the LLM. This
            # sits after timer and cap checks so limits still win.
            reply = {"text": random_word_answer(message),
                     "quick_replies": []}
        else:
            lang_note = (f" Chosen language is {sess['language']}, reply "
                         f"in {sess['language']} unless they switch."
                         if sess.get("language") else "")
            if sess.get("language"):
                lang_note += (" Pronunciation format is mandatory for "
                              "all 27 STEEL WHEEL languages: each "
                              "target-language phrase first in native "
                              "script, then Line 2 pronunciation in English letters, then Line 3 English meaning.  Japanese hiragana "
                              "plus syllable respelling, Mandarin simplified "
                              "plus English syllable respelling and pinyin in parentheses, never pinyin alone, Russian English | Cyrillic | "
                              "Pronunciation on every line, and the same native plus "
                              "pronunciation pairing for every other "
                              "language.")
            context = (f"[Session context: no personal information collected, "
                       f"chosen path is {sess.get('path')}.{lang_note} "
                       f"Never ask for, capture, store, or repeat a learner name or personal information.] "
                       f"{message}")
            reply = self.brain.respond(session_id, context)
            if _is_personal_prompt(reply["text"]) or _is_dead_end(reply["text"]):
                # LLM drift, empty reply, or provider error fallback on
                # a fresh worker: never ask for personal information and never
                # surface a dead end mid session. Continue Socratically.
                log.info("chat fallback_guard lane=%s count=1", lane)
                reply = {"text": generic_continuation(sess, message),
                         "quick_replies": []}
        text = reply["text"]
        remaining = None
        if monthly_cap is not None:
            remaining = max(0, monthly_cap - monthly_used)
        elif lane == "demo":
            remaining = max(0, daily_cap - daily_used - 1)
        log.info("chat ok lane=%s count=1", lane)
        return 200, payload(text, buttons=reply.get("quick_replies") or [], remaining=remaining)


    def _resume_buttons(self, sess):
        if sess.get("topic") == "stem_project_menu":
            return stem_menu_buttons(sess)
        if sess.get("path") == "STEM":
            return ["More choices"]
        return []

    def _resume_prompt(self, sess):
        if sess.get("topic") == "stem_project_menu":
            return stem_menu_text(sess)
        if sess.get("path") == "STEM":
            return stem_return_prompt(sess)
        if sess.get("path") == "Language" and sess.get("language"):
            starter = LANGUAGE_STARTERS.get(sess["language"].lower())
            if starter:
                return starter
        return "What shall we build today, STEM or Language?"

    def handle(self, session_id, access_code, message, identity="web",
               demo_key=None, session_state=None):
        """Gentle timer wrapper around the activity state machine.

        Ten minutes is a target, never a hard shutoff. The current
        reply is processed first, finishing the step, then Annie
        saves the exact place and offers keep going, save and
        pause, or wrap up. Demo mode removes the timer for school
        demonstrations. Activity state only rides the signed token.
        """
        message = (message or "").strip()
        if len(message) > MAX_INPUT or self.lane_for(access_code) is None:
            return self._handle_inner(session_id, access_code, message,
                                      identity, demo_key, session_state)
        lane = self.lane_for(access_code)[0]
        if identity == "messenger":
            lane = "messenger"
        now = self.clock()
        with self.lock:
            sess = self.sessions.get(session_id)
            restored = decode_session_state(session_state)
            if restored:
                sess = dict(restored)
            if (sess and now - sess.get("last", now) > IDLE_SECONDS
                    and not (sess.get("demo_mode") or sess.get("paused")
                             or sess.get("resume_available"))):
                sess = None
            if sess is None:
                sess = {"stage": "awaiting_path", "path": None,
                        "language": None, "topic": None,
                        "stem_topic": None, "stem_menu_options": [],
                        "stem_saved_path": None,
                        "stem_saved_language": None, "stem_saved_stack": [], "started": None,
                        "warned": False, "pending_translation": None,
                        "last_phrase": None,
                        "last_phrase_english": None,
                        "demo_mode": False, "wrap_pending": False,
                        "paused": False, "resume_available": False}
            for key in ("demo_mode", "wrap_pending", "paused",
                        "resume_available"):
                sess[key] = bool(sess.get(key))
            sess["last"] = now
            self.sessions[session_id] = sess

        def command_payload(text, buttons=None, closed=False):
            minutes = None
            if sess.get("started") and not sess.get("demo_mode"):
                minutes = max(0, round(
                    (SESSION_SECONDS - (now - sess["started"])) / 60, 1))
            return 200, {
                "text": text, "buttons": buttons or [], "lane": lane,
                "remaining": None,
                "session_state": encode_session_state(sess),
                "session_minutes_left": minutes, "closed": closed,
                "demo_mode": bool(sess.get("demo_mode")),
                "wrap_pending": bool(sess.get("wrap_pending")),
                "paused": bool(sess.get("paused")),
                "resume_available": bool(sess.get("resume_available"))}

        cmd = re.sub(r"\s+", " ", message.lower()).strip(" .,!?")
        demo_on = cmd in ("demo mode", "school demo", "start demo mode",
                          "demo mode on", "turn on demo mode",
                          "start school demo")
        demo_off = cmd in ("exit demo mode", "demo mode off",
                           "turn off demo mode", "end demo mode",
                           "end demo")
        start_over = cmd in ("start over", "restart", "new session",
                             "start again")
        resume = cmd in ("resume", "resume where we left off",
                         "continue where we left off",
                         "pick up where we left off")
        keep_going = cmd in ("keep going", "continue",
                             "five more minutes", "5 more minutes",
                             "more time", "keep building")
        save_pause = cmd in ("save and pause", "save", "pause",
                             "save my place", "pause here")
        wrap_up = cmd in ("wrap up", "wrap", "finish up",
                          "close session", "end session")
        if demo_on:
            sess["demo_mode"] = True; sess["paused"] = False
            sess["wrap_pending"] = False; sess["resume_available"] = False
            if not sess.get("started"):
                sess["started"] = now
            reply = DEMO_ON_ANSWER
            if sess.get("path"):
                reply += "\n" + self._resume_prompt(sess)
                return command_payload(
                    reply, buttons=self._resume_buttons(sess))
            return command_payload(
                reply + " What shall we build today, STEM or Language?",
                buttons=["STEM", "Language"])
        if demo_off:
            sess["demo_mode"] = False; sess["started"] = now
            sess["warned"] = False; sess["wrap_pending"] = False
            reply = DEMO_OFF_ANSWER
            if sess.get("path"):
                reply += "\n" + self._resume_prompt(sess)
            return command_payload(
                reply, buttons=self._resume_buttons(sess))
        if start_over:
            demo = bool(sess.get("demo_mode"))
            self.brain.clear(session_id)
            sess.update({"stage": "awaiting_path", "path": None,
                         "language": None, "topic": None,
                         "stem_topic": None, "stem_menu_options": [],
                         "stem_saved_path": None,
                         "stem_saved_language": None, "stem_saved_stack": [], "started": None,
                         "warned": False, "pending_translation": None,
                         "last_phrase": None,
                         "last_phrase_english": None,
                         "demo_mode": demo, "wrap_pending": False,
                         "paused": False, "resume_available": False})
            return command_payload(
                "Fresh start. Hi, I'm Annie Indigo, your STEEL WHEEL "
                "guide. What shall we build today, STEM or Language?",
                buttons=["STEM", "Language"])
        if keep_going and sess.get("wrap_pending"):
            sess["wrap_pending"] = False; sess["resume_available"] = False
            sess["started"] = now - (SESSION_SECONDS - EXTENSION_SECONDS)
            sess["warned"] = True
            return command_payload(
                "Five more minutes. We keep building right here.\n" +
                self._resume_prompt(sess),
                buttons=self._resume_buttons(sess))
        if resume or (keep_going and (sess.get("paused")
                                      or sess.get("resume_available"))):
            if sess.get("path") or sess.get("resume_available"):
                sess["stage"] = "active"; sess["paused"] = False
                sess["wrap_pending"] = False
                sess["resume_available"] = False
                sess["started"] = now; sess["warned"] = False
                return command_payload(
                    "Welcome back. We saved your place, so we restart "
                    "right here.\n" + self._resume_prompt(sess),
                    buttons=self._resume_buttons(sess))
            return command_payload(
                "No saved place yet. What shall we build today, "
                "STEM or Language?", buttons=["STEM", "Language"])
        if save_pause and (sess.get("path") or sess.get("wrap_pending")):
            sess["paused"] = True; sess["resume_available"] = True
            sess["wrap_pending"] = False
            return command_payload(
                "Saved right here. Show a grown up what you made. "
                "When you are ready, say 'resume' and we restart at "
                "this exact step. " + MANTRA,
                buttons=["Resume", "Start over"])
        if wrap_up and (sess.get("path") or sess.get("wrap_pending")
                        or sess.get("demo_mode")):
            sess["paused"] = True; sess["resume_available"] = True
            sess["wrap_pending"] = False
            return command_payload(
                "We will wrap up here, with your place saved. Show a "
                "grown up what you made. Say 'resume' anytime to "
                "restart at this exact step. " + MANTRA,
                buttons=["Resume", "Start over"], closed=True)
        if sess.get("paused"):
            return command_payload(
                "Your place is saved right here. Say 'resume' to "
                "restart at this exact step, or 'start over' for a "
                "fresh build.", buttons=["Resume", "Start over"])
        if sess.get("wrap_pending"):
            # Any other reply means keep building: extend quietly
            # and process it. Never punish the current step.
            sess["wrap_pending"] = False; sess["resume_available"] = False
            sess["started"] = now - (SESSION_SECONDS - EXTENSION_SECONDS)
            sess["warned"] = True
            session_state = encode_session_state(sess)

        status, payload = self._handle_inner(
            session_id, access_code, message, identity, demo_key,
            session_state)
        if status != 200 or not isinstance(payload, dict):
            return status, payload
        state = decode_session_state(payload.get("session_state"))
        if not state:
            return status, payload
        state["last"] = now
        if is_greeting(message) or is_capability_question(message):
            state["started"] = None; state["warned"] = False
            state["wrap_pending"] = False; state["paused"] = False
            state["resume_available"] = False
        elif payload.get("closed"):
            # Natural activity completion, not a timer shutoff.
            state["paused"] = False; state["wrap_pending"] = False
            state["resume_available"] = False
            if not payload.get("buttons"):
                payload["buttons"] = ["Start over"]
        elif payload.get("paused"):
            pass
        elif not state.get("demo_mode") and state.get("started") is not None:
            elapsed = now - state["started"]
            if elapsed >= SESSION_SECONDS:
                state["wrap_pending"] = True
                state["resume_available"] = True
                payload["text"] = payload.get("text", "") + TIMER_WRAP
                payload["buttons"] = list(TIMER_CHOICES)
            elif elapsed >= WARN_SECONDS and not state.get("warned"):
                state["warned"] = True
                payload["text"] = payload.get("text", "") + (
                    TIMER_WARN_RUSSIAN
                    if (state.get("language") or "").lower() == "russian"
                    else TIMER_WARN)
        payload["session_state"] = encode_session_state(state)
        payload["demo_mode"] = bool(state.get("demo_mode"))
        payload["wrap_pending"] = bool(state.get("wrap_pending"))
        payload["paused"] = bool(state.get("paused"))
        payload["resume_available"] = bool(state.get("resume_available"))
        payload["session_minutes_left"] = (
            None if state.get("demo_mode") or not state.get("started")
            else max(0, round(
                (SESSION_SECONDS - (now - state["started"])) / 60, 1)))
        with self.lock:
            self.sessions[session_id] = state
        return status, payload


def create_app(service=None, transcribe_fn=None, synthesize_fn=None):
    app = Flask(__name__)
    svc = service or AnnieService()
    transcribe_fn = transcribe_fn or voice_mod.transcribe
    synthesize_fn = synthesize_fn or voice_mod.synthesize
    cors_origins = [o.strip() for o in
                    os.environ.get("ANNIE_CORS_ORIGINS", "").split(",")
                    if o.strip()]

    @app.after_request
    def cors(resp):
        origin = request.headers.get("Origin", "")
        if origin and origin in cors_origins:
            resp.headers["Access-Control-Allow-Origin"] = origin
            resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
            resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        return resp

    @app.route("/chat", methods=["OPTIONS"])
    @app.route("/voice", methods=["OPTIONS"])
    def preflight():
        return "", 204

    @app.get("/")
    def test_chat_page():
        response = Response(TEST_PAGE, mimetype="text/html")
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'unsafe-inline'; "
            "style-src 'unsafe-inline'; connect-src 'self'; "
            "media-src blob: data:; base-uri 'none'; form-action 'self'")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.get("/health")
    def health():
        return {"status": "ok", "annie": "awake"}, 200

    @app.post("/chat")
    def chat():
        data = request.get_json(silent=True) or {}
        session_id = str(data.get("session_id") or "")[:80]
        if not session_id:
            return jsonify(error="session_id_required"), 400
        bucket = _hash(request.remote_addr or "unknown")
        if not svc.check_rate(bucket):
            return jsonify(error="rate_limited"), 429
        status, payload = svc.handle(
            session_id, str(data.get("access_code") or ""),
            str(data.get("message") or ""),
            demo_key=request.remote_addr or session_id,
            session_state=str(data.get("session_state") or ""))
        return jsonify(payload), status

    @app.post("/voice")
    def voice():
        session_id = str(request.form.get("session_id") or "")[:80]
        if not session_id:
            return jsonify(error="session_id_required"), 400
        bucket = _hash(request.remote_addr or "unknown")
        if not svc.check_rate(bucket):
            return jsonify(error="rate_limited"), 429
        audio = request.files.get("audio")
        if audio is None:
            return jsonify(error="audio_required"), 400
        heard = transcribe_fn(audio.read(), audio.filename or "voice.mp4",
                              audio.content_type or "audio/mp4")
        if not heard:
            return jsonify(text="I could not hear that clearly. "
                                "Try one more time, nice and slow?",
                           buttons=[], audio_base64=""), 200
        status, payload = svc.handle(
            session_id, str(request.form.get("access_code") or ""), heard,
            demo_key=request.remote_addr or session_id,
            session_state=str(request.form.get("session_state") or ""))
        payload = dict(payload)
        audio_bytes = synthesize_fn(payload.get("text", "")) \
            if status == 200 else b""
        payload["audio_base64"] = base64.b64encode(audio_bytes).decode()
        payload["audio_mime"] = "audio/mpeg"
        return jsonify(payload), status

    @app.get("/webhook")
    def verify():
        mode = request.args.get("hub.mode")
        token = request.args.get("hub.verify_token")
        challenge = request.args.get("hub.challenge")
        if mode == "subscribe" and challenge and \
                token == os.environ.get("VERIFY_TOKEN", "") and token:
            return challenge, 200
        abort(403)

    def valid_signature():
        secret = os.environ.get("APP_SECRET", "")
        if not secret:
            return True
        signature = request.headers.get("X-Hub-Signature-256", "")
        expected = "sha256=" + hmac.new(
            secret.encode(), request.get_data(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(signature, expected)

    def send_messenger(psid, text, buttons=None):
        token = os.environ.get("PAGE_ACCESS_TOKEN", "")
        if not token:
            log.warning("messenger no_token count=1")
            return
        message = {"text": text}
        if buttons:
            message["quick_replies"] = [
                {"content_type": "text", "title": b, "payload": b.upper()}
                for b in buttons]
        resp = requests.post(
            SEND_API, params={"access_token": token},
            json={"recipient": {"id": psid}, "messaging_type": "RESPONSE",
                  "message": message}, timeout=10)
        log.info("messenger send status=%s count=1", resp.status_code)

    def handle_messenger_voice(psid, url):
        try:
            audio = requests.get(url, timeout=30)
            audio.raise_for_status()
            heard = transcribe_fn(audio.content)
        except Exception:
            heard = ""
        if not heard:
            send_messenger(psid, "I could not hear that clearly. "
                                 "Try one more time, nice and slow?")
            return
        status, payload = svc.handle(psid, "", heard, identity="messenger")
        send_messenger(psid, payload.get("text", ""), payload.get("buttons"))
        audio_bytes = synthesize_fn(payload.get("text", ""))
        token = os.environ.get("PAGE_ACCESS_TOKEN", "")
        if audio_bytes and token:
            requests.post(
                SEND_API, params={"access_token": token},
                data={"recipient": json.dumps({"id": psid}),
                      "message": json.dumps({"attachment": {
                          "type": "audio",
                          "payload": {"is_reusable": False}}})},
                files={"filedata": ("annie.mp3", audio_bytes, "audio/mpeg")},
                timeout=60)

    @app.post("/webhook")
    def webhook():
        if not valid_signature():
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
                text = (message.get("quick_reply", {}).get("payload")
                        or message.get("text", "")).strip()
                if not text:
                    for att in message.get("attachments", []):
                        if att.get("type") == "audio":
                            url = att.get("payload", {}).get("url", "")
                            if url:
                                threading.Thread(
                                    target=handle_messenger_voice,
                                    args=(psid, url), daemon=True).start()
                    continue
                status, payload = svc.handle(psid, "", text,
                                             identity="messenger")
                send_messenger(psid, payload.get("text", ""),
                               payload.get("buttons"))
        return "ok", 200

    app.annie_service = svc
    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "10000")))
