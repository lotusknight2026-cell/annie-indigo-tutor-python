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
                         parse_bare_translation_request, is_incomplete_translation_request,
                         TRANSLATION_PROMPT_ANSWER,
                         parse_translation_request, parse_translation_target_answer,
                         EXTRA_COMMON_PHRASE_TRANSLATIONS,
                         known_translation_for_phrase,
                         parse_phrase_only_country_command,
                         direct_script_answer,
                         direct_script_translation,
                         parse_contextual_translation_request,
                         is_direct_script_input,
                         AnnieBrain, is_california_guard_question,
                         culture_answer, culture_superpower_answer, CULTURE_CITIES,
                         kira_award_stamp,
                         CULTURE_COUNTRIES, heart_answer,
                         is_steel_single_word, is_steel_wheel_question,
                         STEM_STEAM_ANSWER, STEEL_WHEEL_LINK_ANSWER,
                         ENGLISH_FALLBACK_ANSWER, is_stem_steam_question,
                         is_what_language_question, is_english_question,
                         romanized_thanks_answer, is_music_request_text,
                         shuffle_reminder, is_door_yes, is_door_no,
                         door_story_city, city_story_prompt,
                         city_story_buttons, is_story_yes,
                         is_story_no, story_language_for_city,
                         is_story_english_choice,
                         is_story_language_choice, direct_city_story,
                         story_next_buttons, story_next_text, story_end_buttons,
                         is_learn_five_words,
                         learn_five_words_language, five_words_text,
                         is_try_another_door, DOOR_STORY_CITY,
                         TIMER_EIGHT_CHOICES, timer_language,
                         timer_next_country, timer_warn_text,
                         timer_break_text, DOOR_MUSIC_COUNTRY, SAFETY_QA_ANSWER,
                         is_safety_question, kira_feed_answer,
                         kira_feed_button, stem_activity_intro,
                         stem_step_text, stem_choices)
from counters import LANES, default_store, parse_access_codes
import voice as voice_mod

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("annie.server")

SEND_API = "https://graph.facebook.com/v21.0/me/messages"
MAX_INPUT = 500
SESSION_SECONDS = 600
WARN_SECONDS = 480
EXTENSION_SECONDS = 300
TIMER_WARN = ("\n\nYou\u2019ve learned so much! 2 minutes left. "
              "Want to do Music or 5 Words?")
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
  <title>Annie Indigo, 27 Door Lobby</title>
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

.lobby{background:radial-gradient(circle at 50% -10%,#ffe9a8,#7b5cff 45%,#241b4d 100%);color:#fff;padding:16px;border-radius:0 0 24px 24px}
.lobby h2{margin:2px 0;font-size:clamp(1.5rem,5vw,2.3rem)}
.lobby .sub{margin:4px 0 10px;color:#efeaff}
.lobby-top{display:flex;gap:14px;align-items:center;flex-wrap:wrap}
.mascots{display:flex;align-items:flex-end;gap:2px}
.progress{flex:1;min-width:180px}.bar{height:14px;background:#ffffff33;border-radius:99px;overflow:hidden}.bar i{display:block;height:100%;width:0;background:linear-gradient(90deg,#f2b705,#ffd95e);transition:width .5s}
.doors{display:grid;grid-template-columns:repeat(9,minmax(0,1fr));gap:8px;margin:14px 0}
.door{position:relative;display:flex;flex-direction:column;align-items:center;min-width:0;min-height:122px;border:3px solid #00000033;border-radius:52px 52px 12px 12px;color:#fff;cursor:pointer;padding:10px 5px 9px;font:inherit;box-shadow:0 6px 14px #0006,inset 0 0 0 3px #ffffff55,inset 0 -18px 24px #0005;transition:transform .35s}
.door::before{content:"";position:absolute;inset:8px;border:2px dashed #ffffff88;border-radius:44px 44px 8px 8px;background:repeating-linear-gradient(45deg,#ffffff14 0 6px,transparent 6px 12px)}
.door:hover,.door:focus-visible{transform:translateY(-4px) scale(1.03);outline:3px solid #f2b705}
.door .glyph{position:relative;z-index:1;flex:0 0 auto;max-width:calc(100% - 24px);margin:0 0 6px;background:#fff;color:#241b4d;border-radius:99px;min-width:26px;min-height:26px;line-height:26px;font-weight:900;padding:0 6px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.door b{position:relative;z-index:1;display:block;width:100%;font-size:.82rem;line-height:1.12;text-shadow:0 1px 3px #000;overflow-wrap:anywhere}
.door span{position:relative;z-index:1;display:block;width:100%;font-size:.72rem;line-height:1.2;opacity:.95;overflow-wrap:anywhere}
.door .carve{display:block;font-size:.62rem;opacity:.85;margin-top:3px}
.door.visited::after{content:"★";position:absolute;z-index:2;right:5px;top:5px;color:#ffd95e;font-size:1.2rem;text-shadow:0 0 8px #f2b705}
.doors.shuffling .door{animation:floaty .7s ease-in-out}
@keyframes floaty{0%{transform:translateY(0) rotate(0)}40%{transform:translateY(-14px) rotate(-3deg)}100%{transform:translateY(0) rotate(0)}}
.lobby-nav{display:flex;gap:10px;flex-wrap:wrap}
.lobby-nav button{flex:1;min-width:150px;min-height:56px;border:0;border-radius:999px;font:inherit;font-weight:900;cursor:pointer;background:#f2b705;color:#241b4d;padding:10px}
.lobby-nav button:nth-child(2){background:#fff}.lobby-nav button:nth-child(3){background:#7ee08a}
.teacher{display:none;background:#fff;color:#241b4d;border-radius:16px;padding:14px;margin-top:12px}
.teacher.open{display:block}.teacher a,.teacher button{display:inline-block;margin:4px;padding:10px 16px;border-radius:99px;background:#5b3df5;color:#fff;font-weight:800;text-decoration:none;border:0;font:inherit;cursor:pointer}
@media(max-width:760px){.doors{grid-template-columns:repeat(3,minmax(0,1fr));gap:7px}.door{min-height:116px;padding-inline:4px}.door b{font-size:.8rem}.door span{font-size:.7rem}}@media(max-width:380px){.doors{gap:5px}.door{min-height:112px;border-radius:42px 42px 10px 10px}.door .glyph{max-width:calc(100% - 18px);min-width:22px;min-height:24px;line-height:24px;padding-inline:4px}.door.visited::after{right:3px;top:3px;font-size:1rem}}
.speak-btn{display:inline-block;margin-left:8px;min-height:34px;padding:4px 12px;border-radius:999px;border:2px solid #5b3df5;background:#fff;color:#241b4d;font:inherit;font-weight:900;cursor:pointer;vertical-align:middle}
#mute-btn{min-height:44px}
.mascots.speaking svg:last-child{animation:kira-wag .45s ease-in-out infinite alternate;transform-origin:50% 90%}
.mascots.speaking svg:first-child{animation:annie-bob .6s ease-in-out infinite alternate}
@keyframes kira-wag{from{transform:rotate(-4deg) translateY(0)}to{transform:rotate(5deg) translateY(-4px)}}
@keyframes annie-bob{from{transform:translateY(0)}to{transform:translateY(-3px)}}
@media(prefers-reduced-motion:reduce){.mascots.speaking svg{animation:none}}

@media(prefers-reduced-motion:reduce){.doors.shuffling .door{animation:none}.door{transition:none}}

  </style>
</head>
<body>
  <main>
    <header>
      <h1>Annie Indigo</h1>
      <p>Your STEEL WHEEL guide. No name or personal information asked. No email, no student account.</p>
    </header>

<section class="lobby" id="lobby" aria-label="27 Door Lobby">
 <div class="lobby-top">
  <div class="mascots" aria-hidden="true">
   <svg width="74" height="86" viewBox="0 0 74 86"><circle cx="37" cy="26" r="20" fill="#8d5a3b"/><path d="M14 24a23 23 0 0 1 46 0l-6-16a28 20 0 0 0-34 0z" fill="#241b4d"/><circle cx="30" cy="27" r="3" fill="#b388ff"/><circle cx="44" cy="27" r="3" fill="#b388ff"/><path d="M30 36q7 6 14 0" stroke="#fff" fill="none" stroke-width="3" stroke-linecap="round"/><path d="M18 84l7-34h24l7 34z" fill="#4b2fd6"/><rect x="43" y="52" width="20" height="26" rx="3" fill="#241b4d" stroke="#f2b705"/><text x="53" y="69" text-anchor="middle" fill="#ffd95e" font-size="13">★</text></svg>
   <svg width="62" height="62" viewBox="0 0 62 62"><path d="M14 18L8 4l16 8M48 18l6-14-16 8" fill="#cfd8dc"/><circle cx="31" cy="34" r="22" fill="#eceff1"/><circle cx="23" cy="32" r="3" fill="#1565c0"/><circle cx="39" cy="32" r="3" fill="#1565c0"/><ellipse cx="31" cy="42" rx="6" ry="4" fill="#90a4ae"/><path d="M12 52q19 10 38 0l-4 8H16z" fill="#7b5cff"/><rect x="42" y="44" width="15" height="13" rx="3" fill="#8d5a3b"/><text x="49" y="54" text-anchor="middle" fill="#ffd95e" font-size="9">★</text></svg>
  </div>
  <div style="flex:2;min-width:220px"><h2>Annie Indigo's World Library</h2>
  <p class="sub"><strong>Where to, Explorer?</strong> 27 doors, 27 languages. Every login, the world shuffles! Works 100% offline.</p>
  <p class="sub" id="kira-line">Kira: Mystery Door energy today!</p></div>
  <div class="progress"><strong id="progress-label">0/27 doors visited this session</strong><div class="bar"><i id="progress-bar"></i></div></div>
 </div>
 <div class="doors" id="doors" role="list" aria-label="27 language doors"></div>
 <nav class="lobby-nav" aria-label="Lobby choices">
  <button type="button" id="random-door">🎲 Random Door</button>
  <button type="button" id="pick-door">✋ Pick Your Door</button>
  <button type="button" id="teacher-mode">🍎 Teacher Mode</button>
 </nav>
 <div class="teacher" id="teacher-panel">
  <strong>Teacher Mode</strong>
  <p>Printable Kira stamp grid, passport, and session controls. No student names, ever.</p>
  <a href="/stamp-grid" target="_blank" rel="noopener">Print stamp grid</a>
  <button type="button" id="teacher-passport">My passport</button>
  <button type="button" id="teacher-demo">Demo mode</button>
  <button type="button" id="teacher-shuffle">Shuffle doors</button>
 </div>
</section>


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

/* Annie offline voice: Piper on this computer, else device local voice. */
const VOICE_MAP = {"spanish": ["es-MX", "¡Hola!", "¡Hola! Welcome to Mexico City! I am Annie. Let us explore!"], "japanese": ["ja-JP", "こんにちは！", "こんにちは！ Welcome to Tokyo! I am Annie. Let us explore!"], "hindi": ["hi-IN", "नमस्ते！", "नमस्ते！ Welcome to Delhi! I am Annie. Let us explore!"], "french": ["fr-FR", "Bonjour !", "Bonjour ! Welcome to Paris! I am Annie. Let us explore!"], "mandarin": ["zh-CN", "你好！", "你好！ Welcome to Beijing! I am Annie. Let us explore!"], "arabic": ["ar-SA", "مرحبا！", "مرحبا！ Welcome to Cairo! I am Annie. Let us explore!"], "portuguese": ["pt-BR", "Olá!", "Olá! Welcome to Sao Paulo! I am Annie. Let us explore!"], "russian": ["ru-RU", "Привет!", "Привет! Welcome to Moscow! I am Annie. Let us explore!"], "bahasa-indonesia": ["id-ID", "Halo!", "Halo! Welcome to Jakarta! I am Annie. Let us explore!"], "vietnamese": ["vi-VN", "Xin chào!", "Xin chào! Welcome to Hanoi! I am Annie. Let us explore!"], "german": ["de-DE", "Hallo!", "Hallo! Welcome to Berlin! I am Annie. Let us explore!"], "korean": ["ko-KR", "안녕하세요!", "안녕하세요! Welcome to Seoul! I am Annie. Let us explore!"], "italian": ["it-IT", "Ciao!", "Ciao! Welcome to Rome! I am Annie. Let us explore!"], "tamil": ["ta-IN", "வணக்கம்!", "வணக்கம்! Welcome to Chennai! I am Annie. Let us explore!"], "thai": ["th-TH", "สวัสดี!", "สวัสดี! Welcome to Bangkok! I am Annie. Let us explore!"], "gujarati": ["gu-IN", "નમસ્તે!", "નમસ્તે! Welcome to Ahmedabad! I am Annie. Let us explore!"], "polish": ["pl-PL", "Cześć!", "Cześć! Welcome to Warsaw! I am Annie. Let us explore!"], "ukrainian": ["uk-UA", "Привіт!", "Привіт! Welcome to Kyiv! I am Annie. Let us explore!"], "persian": ["fa-IR", "سلام!", "سلام! Welcome to Tehran! I am Annie. Let us explore!"], "turkish": ["tr-TR", "Merhaba!", "Merhaba! Welcome to Istanbul! I am Annie. Let us explore!"], "telugu": ["te-IN", "నమస్కారం!", "నమస్కారం! Welcome to Hyderabad! I am Annie. Let us explore!"], "marathi": ["mr-IN", "नमस्कार!", "नमस्कार! Welcome to Pune! I am Annie. Let us explore!"], "bengali": ["bn-BD", "হ্যালো!", "হ্যালো! Welcome to Dhaka! I am Annie. Let us explore!"], "urdu": ["ur-PK", "السلام علیکم!", "السلام علیکم! Welcome to Karachi! I am Annie. Let us explore!"], "english": ["en-US", "Hello!", "Hello! Welcome to Chicago! I am Annie. Let us explore!"], "somali": ["so-SO", "Salaam!", "Salaam! Welcome to Mogadishu! I am Annie. Let us explore!"], "latin": ["la", "Salve!", "Salve! Welcome to Vatican City! I am Annie. Let us explore!"]};
let annieMuted=false;try{annieMuted=sessionStorage.getItem('annie-muted')==='1'}catch(e){}
const PIPER_READY=false;let voiceLang='english', userInteracted=false, currentAudio=null, suppressAutoSpeak=false;
function kiraSpeaking(on){const m=document.querySelector('.mascots');if(m)m.classList.toggle('speaking',!!on)}
function kiraChirp(){if(annieMuted)return;try{const C=window.AudioContext||window.webkitAudioContext;if(!C)return;const c=new C();[880,1318].forEach((hz,i)=>{const o=c.createOscillator(),g=c.createGain();o.type='sine';o.frequency.value=hz;const t=c.currentTime+i*.13;g.gain.setValueAtTime(.07,t);g.gain.exponentialRampToValueAtTime(.001,t+.16);o.connect(g).connect(c.destination);o.start(t);o.stop(t+.17)})}catch(e){}}
function cleanSpoken(t){return String(t||'').replace(/https?:\/\/\S+/g,'the link on screen').replace(/Now playing:[^\n]*/g,' ').replace(/\u266b\s*Shuffle/g,' ').replace(/Hear Annie/g,' ').replace(/[\u2605\u25cf\u25b2\u2665\u25a1*|]/g,' ').replace(/\s+/g,' ').trim().slice(0,900)}
function detectVoiceLang(t){const s=String(t||'');
 if(/Meaning:/.test(s))return'english';
 if(/[\u3040-\u30ff]/.test(s))return'japanese';if(/[\uac00-\ud7af]/.test(s))return'korean';
 if(/[\u4e00-\u9fff]/.test(s))return'mandarin';if(/[\u0e00-\u0e7f]/.test(s))return'thai';
 if(/[\u0a80-\u0aff]/.test(s))return'gujarati';
 if(/[\u0b80-\u0bff]/.test(s))return'tamil';
 if(/[\u0c00-\u0c7f]/.test(s))return'telugu';
 if(/[\u0980-\u09ff]/.test(s))return'bengali';
 if(/[\u0900-\u097f]/.test(s))return voiceLang==='marathi'?'marathi':'hindi';if(/[\u0600-\u06ff]/.test(s))return voiceLang==='urdu'||voiceLang==='persian'?voiceLang:'arabic';
 if(/[\u0400-\u04ff]/.test(s))return voiceLang==='ukrainian'?'ukrainian':'russian';
 if(/^[\x00-\x7F\s.,!?'"]+$/.test(s)&&/\b(the|is|are|you|we|look|welcome|meaning|stamp|kira|annie)\b/i.test(s))return'english';
 return voiceLang}
function stopSpeaking(){if(currentAudio){try{currentAudio.pause()}catch(e){}currentAudio=null}
 if(window.speechSynthesis)try{speechSynthesis.cancel()}catch(e){}kiraSpeaking(false)}
function pickAnnieVoice(voices,bcp){
 const female=/zira|samantha|aria|jenny|michelle|amy|joanna|salli|ivy|kendra|kimberly|emma|karen|moira|tessa|fiona|veena|lekha|heera|swara|priya|aditi|raveena|female|woman|google uk english female|google us english|microsoft aria|microsoft jenny|microsoft michelle/i;
 const male=/david|daniel|alex|fred|mark|guy|christopher|eric|brian|matthew|justin|joey|kevin|stephen|ryan|brandon|jason|tony|andrew|arthur|george|thomas|ravi|hemant|\bmale\b|\bman\b/i;
 const lang2=bcp.slice(0,2).toLowerCase();
 const score=v=>{const vl=(v.lang||'').toLowerCase();let n=0;
  if(vl.startsWith(lang2))n+=60; if(vl===bcp.toLowerCase())n+=25;
  if(female.test(v.name))n+=80; if(male.test(v.name))n-=120;
  if(vl.startsWith('en')&&female.test(v.name))n+=35;
  if(v.default)n+=2; return n};
 return (voices||[]).slice().sort((a,b)=>score(b)-score(a))[0]||null}
function deviceSpeak(text,langKey){return new Promise(resolve=>{
 if(!window.speechSynthesis){kiraSpeaking(false);resolve();return}
 const bcp=(VOICE_MAP[langKey]||VOICE_MAP.english)[0];
 const chunks=String(text).match(/[^.!?\n]+[.!?]?/g)||[text];
 let idx=0,done=false;
 const finish=()=>{if(!done){done=true;kiraSpeaking(false);resolve()}};
 const speakNext=()=>{
  if(idx>=chunks.length){finish();return}
  const part=chunks[idx++].trim();if(!part){speakNext();return}
  const u=new SpeechSynthesisUtterance(part);u.lang=bcp;
  u.rate=.98;u.pitch=1.25;u.volume=1;
  u.voice=pickAnnieVoice(speechSynthesis.getVoices()||[],bcp);
  u.onend=speakNext;u.onerror=speakNext;
  try{speechSynthesis.resume()}catch(e){}
  speechSynthesis.speak(u)};
 const begin=()=>{speakNext();setTimeout(finish,30000)};
 if((speechSynthesis.getVoices()||[]).length)begin();
 else{let waited=false;const go=()=>{if(!waited){waited=true;begin()}};
  speechSynthesis.onvoiceschanged=go;
  let tries=0;const poll=setInterval(()=>{tries++;
   if((speechSynthesis.getVoices()||[]).length||tries>15){
    clearInterval(poll);go()}},100)}})}
async function speakAnnie(text,langKey){
 const raw=String(text||'');
 if(annieMuted||!raw.trim())return;stopSpeaking();kiraSpeaking(true);
 window.__annieSpeaking=true;
 try{
  const lines=raw.split(/\n+/).map(x=>x.trim()).filter(Boolean);
  const hasMeaning=lines.some(l=>/^Meaning:/i.test(l));
  if(hasMeaning&&lines.length>1&&!langKey){
   for(const line of lines){
    if(annieMuted)break;
    const clean=cleanSpoken(line);if(!clean)continue;
    const isMeaning=/^Meaning:/i.test(line);
    const isPron=/^[A-Za-z][A-Za-z' -]*[!?.]?$/.test(line)&&/[A-Z]{2,}/.test(line);
    const key=(isMeaning||isPron)?'english':detectVoiceLang(line);
    voiceLang=key;
    await deviceSpeak(clean,key);
   }
   return;
  }
  const clean=cleanSpoken(raw);if(!clean)return;
  const key=langKey||detectVoiceLang(clean);voiceLang=key;
  try{if(!PIPER_READY)throw 0;
   const r=await fetch('/speak',{method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({text:clean,language:key})});
   const j=await r.json();
   if(j.ok&&j.audio_base64){
    const played=await new Promise(resolve=>{
     const bytes=Uint8Array.from(atob(j.audio_base64),
      c=>c.charCodeAt(0));
     const url=URL.createObjectURL(
      new Blob([bytes],{type:'audio/wav'}));
     currentAudio=new Audio(url);let settled=false;
     const done=ok=>{if(!settled){settled=true;
      URL.revokeObjectURL(url);resolve(ok)}};
     currentAudio.onended=()=>done(true);
     currentAudio.onerror=()=>done(false);
     currentAudio.play().then(()=>{}).catch(()=>done(false))});
    if(played)return;
   }
  }catch(e){}
  await deviceSpeak(clean,key);
 }finally{window.__annieSpeaking=false;kiraSpeaking(false)}}
function addReplay(el,text,langKey){const b=document.createElement('button');b.type='button';
 b.className='speak-btn';b.textContent='🔊 Hear Annie';if(b.setAttribute)b.setAttribute('aria-label','Hear Annie say this again');
 b.onclick=()=>{userInteracted=true;window.__annieInteracted=true;b.textContent='🔊 Speaking...';setTimeout(()=>{b.textContent='🔊 Hear Annie'},2500);if(annieMuted){annieMuted=false;try{sessionStorage.setItem('annie-muted','0')}catch(e){}const mb=document.getElementById('mute-btn');if(mb)mb.textContent='🔊 Voice on'}speakAnnie(text,langKey)};if(el.appendChild)el.appendChild(b)}
function mountMute(){const header=document.querySelector('header');if(!header||document.getElementById('mute-btn'))return;
 const b=document.createElement('button');b.type='button';b.id='mute-btn';
 const paint=()=>{b.textContent=annieMuted?'🔇 Voice off':'🔊 Voice on';
  if(b.setAttribute)b.setAttribute('aria-pressed',annieMuted?'true':'false');
  if(b.setAttribute)b.setAttribute('aria-label',annieMuted?'Turn Annie voice on':'Mute Annie voice for the classroom')};
 paint();b.onclick=()=>{annieMuted=!annieMuted;try{sessionStorage.setItem('annie-muted',annieMuted?'1':'0')}catch(e){}
  if(annieMuted)stopSpeaking();paint()};if(header.appendChild)header.appendChild(b)}
mountMute();if(window.speechSynthesis)speechSynthesis.getVoices();
window.annieIsMuted=()=>annieMuted;
window.annieMarkInteracted=()=>{userInteracted=true};
window.annieSpeak=(t,k)=>speakAnnie(t,k);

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

      function addMessage(text, who, langKey) {
        const item = document.createElement("div");
        item.className = "message " + who;
        item.textContent = text;
        if (who === "annie") { addReplay(item, text, langKey);
          if (userInteracted && !suppressAutoSpeak)
            speakAnnie(text, langKey); }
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
          button.addEventListener("click", () => {
            if (String(choice).includes("Music Shuffle")) {
              userInteracted = true; window.__annieInteracted = true;
              if (window.anniePlayMusic) window.anniePlayMusic();
            } else sendMessage(choice);
          });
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
        if (data.text) addMessage(data.text, "annie",
                                  data.voice_lang);
        if (data.open_door && window.annieRevealDoor)
          window.annieRevealDoor(data.open_door);
        else if (data.scroll_top)
          window.scrollTo({top: 0, behavior: "smooth"});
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
        if (!clean) return;
        if (clean.includes("Music Shuffle") || /^(?:\u266b\s*)?(?:please\s+)?(?:play|shuffle|hear|listen to|start)?\s*(?:some\s+|a\s+|the\s+|country\s+)?(?:music|song|clip)(?:\s+shuffle|\s+please)?[.!?]*$/i.test(clean)) {
          userInteracted = true; window.__annieInteracted = true;
          input.value = "";
          if (window.anniePlayMusic) window.anniePlayMusic();
          return;
        }
        if (busy || closed) return;
        userInteracted = true;
        addMessage(clean, "user");
        input.value = "";
        setBusy(true);
        status.textContent = "Annie is thinking.";
        const ctl = (typeof AbortController !== "undefined") ? new AbortController() : null;
        const timer = ctl ? setTimeout(() => ctl.abort(), 12000) : null;
        try {
          const response = await fetch("/chat", {
            method: "POST",
            signal: ctl ? ctl.signal : undefined,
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
            showButtons(["STEM", "Language", "Try Another Door"]);
            status.textContent = "Ready to try again.";
            return;
          }
          handleReply(data);
        } catch (_) {
          addMessage("Annie could not reach her lesson brain just now. " +
            "If you are offline, open ANNIE OFFLINE - DOUBLE CLICK.html. " +
            "Or restart START ANNIE and leave the black window open, " +
            "then tap a door again.", "system");
          showButtons(["STEM", "Language", "Try Another Door"]);
          status.textContent = "Ready to try again.";
        } finally {
          if (timer) clearTimeout(timer);
          // Always clear busy; setBusy keeps controls locked only when
          // the session is closed. Checking input.disabled here would
          // never re-enable, since setBusy(true) disabled it.
          setBusy(false);
          if (!closed) input.focus({preventScroll: true});
        }
      }

      window.annieSendMessage=(label)=>{if(closed){closed=false;busy=false}if(busy){setTimeout(()=>window.annieSendMessage(label),650);return}sendMessage(label)};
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
        addMessage("Welcome! I'm Annie Indigo. Where would you like to explore today?", "annie");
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
        const ctl = (typeof AbortController !== "undefined") ? new AbortController() : null;
        const timer = ctl ? setTimeout(() => ctl.abort(), 30000) : null;
        try {
          const response = await fetch("/voice", {method: "POST", body,
            signal: ctl ? ctl.signal : undefined});
          const data = await readJson(response);
          if (!response.ok) {
            addMessage(friendlyError(data, "Annie could not hear that clearly. Try typing instead."), "system");
            status.textContent = "Ready to try again.";
            return;
          }
          suppressAutoSpeak = true; handleReply(data); suppressAutoSpeak = false;
          if (!annieMuted) { kiraSpeaking(true); playAudio(data.audio_base64); }
        } catch (_) {
          addMessage("Voice paused. You can keep building by typing.", "system");
          status.textContent = "Ready to type.";
          showButtons(["STEM", "Language", "Try Another Door"]);
        } finally {
          if (timer) clearTimeout(timer);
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


const LOBBY_DOORS = [{"id": "lang_01_spanish", "language": "Spanish", "language_key": "spanish", "native_name": "Español", "color": "#FF5722", "carving_style": "Talavera tiles", "example_cities": "Mexico City or Madrid", "script_glyph": "¡", "tone": 392}, {"id": "lang_02_japanese", "language": "Japanese", "language_key": "japanese", "native_name": "にほんご", "color": "#D32F2F", "carving_style": "Torii gate", "example_cities": "Tokyo", "script_glyph": "あ", "tone": 440}, {"id": "lang_03_hindi", "language": "Hindi", "language_key": "hindi", "native_name": "हिन्दी", "color": "#7B1FA2", "carving_style": "Mandala", "example_cities": "Delhi or Mumbai", "script_glyph": "अ", "tone": 466}, {"id": "lang_04_french", "language": "French", "language_key": "french", "native_name": "Français", "color": "#9C27B0", "carving_style": "Fleur carving", "example_cities": "Paris or Dakar", "script_glyph": "é", "tone": 494}, {"id": "lang_05_mandarin", "language": "Mandarin", "language_key": "mandarin", "native_name": "中文", "color": "#F9A825", "carving_style": "Lanterns", "example_cities": "Beijing or Taipei", "script_glyph": "你", "tone": 523}, {"id": "lang_06_arabic", "language": "Arabic", "language_key": "arabic", "native_name": "العربية", "color": "#009688", "carving_style": "Geometric tiles", "example_cities": "Cairo or Riyadh", "script_glyph": "س", "tone": 554}, {"id": "lang_07_portuguese", "language": "Portuguese", "language_key": "portuguese", "native_name": "Português", "color": "#1976D2", "carving_style": "Carnival feathers", "example_cities": "Sao Paulo or Lisbon", "script_glyph": "ã", "tone": 587}, {"id": "lang_08_russian", "language": "Russian", "language_key": "russian", "native_name": "Русский", "color": "#78909C", "carving_style": "Onion domes", "example_cities": "Moscow", "script_glyph": "Я", "tone": 622}, {"id": "lang_09_bahasa-indonesia", "language": "Bahasa Indonesia", "language_key": "bahasa-indonesia", "native_name": "Bahasa Indonesia", "color": "#00897B", "carving_style": "Batik waves", "example_cities": "Jakarta", "script_glyph": "B", "tone": 659}, {"id": "lang_10_vietnamese", "language": "Vietnamese", "language_key": "vietnamese", "native_name": "Tiếng Việt", "color": "#2E7D32", "carving_style": "Lotus", "example_cities": "Hanoi", "script_glyph": "ê", "tone": 698}, {"id": "lang_11_german", "language": "German", "language_key": "german", "native_name": "Deutsch", "color": "#1B5E20", "carving_style": "Castle stone", "example_cities": "Berlin or Vienna", "script_glyph": "ü", "tone": 740}, {"id": "lang_12_korean", "language": "Korean", "language_key": "korean", "native_name": "한국어", "color": "#E91E63", "carving_style": "Hanok roof lines", "example_cities": "Seoul", "script_glyph": "한", "tone": 784}, {"id": "lang_13_italian", "language": "Italian", "language_key": "italian", "native_name": "Italiano", "color": "#FF7043", "carving_style": "Colosseum arches", "example_cities": "Rome", "script_glyph": "à", "tone": 831}, {"id": "lang_14_tamil", "language": "Tamil", "language_key": "tamil", "native_name": "தமிழ்", "color": "#AD1457", "carving_style": "Kolam dots", "example_cities": "Chennai", "script_glyph": "அ", "tone": 880}, {"id": "lang_15_thai", "language": "Thai", "language_key": "thai", "native_name": "ไทย", "color": "#43A047", "carving_style": "Temple spires", "example_cities": "Bangkok", "script_glyph": "ก", "tone": 932}, {"id": "lang_16_gujarati", "language": "Gujarati", "language_key": "gujarati", "native_name": "ગુજરાતી", "color": "#FB8C00", "carving_style": "Kite diamonds", "example_cities": "Ahmedabad", "script_glyph": "અ", "tone": 988}, {"id": "lang_17_polish", "language": "Polish", "language_key": "polish", "native_name": "Polski", "color": "#C62828", "carving_style": "Folk flowers", "example_cities": "Warsaw", "script_glyph": "ł", "tone": 1047}, {"id": "lang_18_ukrainian", "language": "Ukrainian", "language_key": "ukrainian", "native_name": "Українська", "color": "#0288D1", "carving_style": "Pysanka patterns", "example_cities": "Kyiv", "script_glyph": "ї", "tone": 1109}, {"id": "lang_19_persian", "language": "Persian", "language_key": "persian", "native_name": "فارسی", "color": "#6A1B9A", "carving_style": "Garden arches", "example_cities": "Tehran", "script_glyph": "پ", "tone": 1175}, {"id": "lang_20_turkish", "language": "Turkish", "language_key": "turkish", "native_name": "Türkçe", "color": "#B71C1C", "carving_style": "Mosque tiles", "example_cities": "Istanbul", "script_glyph": "ğ", "tone": 1245}, {"id": "lang_21_telugu", "language": "Telugu", "language_key": "telugu", "native_name": "తెలుగు", "color": "#5E35B1", "carving_style": "Four arches", "example_cities": "Hyderabad", "script_glyph": "అ", "tone": 1319}, {"id": "lang_22_marathi", "language": "Marathi", "language_key": "marathi", "native_name": "मराठी", "color": "#EF6C00", "carving_style": "Warli figures", "example_cities": "Pune or Mumbai", "script_glyph": "म", "tone": 1397}, {"id": "lang_23_bengali", "language": "Bengali", "language_key": "bengali", "native_name": "বাংলা", "color": "#00838F", "carving_style": "River waves", "example_cities": "Dhaka or Kolkata", "script_glyph": "অ", "tone": 1480}, {"id": "lang_24_urdu", "language": "Urdu", "language_key": "urdu", "native_name": "اردو", "color": "#33691E", "carving_style": "Calligraphy arches", "example_cities": "Karachi", "script_glyph": "ا", "tone": 1568}, {"id": "lang_25_english", "language": "English", "language_key": "english", "native_name": "English", "color": "#0D47A1", "carving_style": "City skyline", "example_cities": "Chicago or London", "script_glyph": "A", "tone": 1661}, {"id": "lang_26_somali", "language": "Somali", "language_key": "somali", "native_name": "Soomaali", "color": "#00ACC1", "carving_style": "Acacia and sun", "example_cities": "Mogadishu", "script_glyph": "S", "tone": 1760}, {"id": "lang_27_latin", "language": "Latin", "language_key": "latin", "native_name": "Latina", "color": "#311B92", "carving_style": "Marble columns", "example_cities": "Vatican City or Rome", "script_glyph": "L", "tone": 1865}];
const doorsEl=document.getElementById?document.getElementById('doors'):null;
let visited=[];try{visited=JSON.parse(sessionStorage.getItem('annie-doors')||'[]')}catch(e){visited=[]}
function shuffleDoors(a){a=a.slice();for(let i=a.length-1;i>0;i--){const j=Math.floor(Math.random()*(i+1));[a[i],a[j]]=[a[j],a[i]]}return a}
function doorTone(hz){try{const C=window.AudioContext||window.webkitAudioContext;if(!C)return;const c=doorTone.ctx||(doorTone.ctx=new C());if(c.state==='suspended')c.resume();[1,1.25,1.5].forEach((m,i)=>{const o=c.createOscillator(),g=c.createGain(),f=c.createBiquadFilter();o.type='triangle';o.frequency.value=Math.min(880,hz*m);f.type='lowpass';f.frequency.value=1800;const t=c.currentTime+i*.09;g.gain.setValueAtTime(0,t);g.gain.linearRampToValueAtTime(.05,t+.03);g.gain.exponentialRampToValueAtTime(.001,t+.5);o.connect(f);f.connect(g);g.connect(c.destination);o.start(t);o.stop(t+.55)})}catch(e){}}
function updateProgress(){document.getElementById('progress-label').textContent=visited.length+'/27 doors visited this session';document.getElementById('progress-bar').style.width=(visited.length/27*100)+'%'}
function renderDoors(){doorsEl.innerHTML='';shuffleDoors(LOBBY_DOORS).forEach(d=>{const b=document.createElement('button');b.type='button';b.className='door'+(visited.includes(d.id)?' visited':'');b.style.background='linear-gradient(160deg,'+d.color+','+d.color+'bb)';b.setAttribute('aria-label',d.language+' door, '+d.carving_style+', example cities '+d.example_cities);b.innerHTML='<span class="glyph"></span><b></b><span class="native"></span><span class="carve"></span>';b.querySelector('.glyph').textContent=d.script_glyph;b.querySelector('b').textContent=d.language;b.querySelector('.native').textContent=d.native_name;b.querySelector('.carve').textContent=d.carving_style+' · '+d.example_cities;b.onclick=()=>openDoor(d);doorsEl.appendChild(b)});doorsEl.classList.remove('shuffling');void doorsEl.offsetWidth;doorsEl.classList.add('shuffling');updateProgress()}
function openDoor(d){userInteracted=true;window.__annieInteracted=true;window.__annieSelectedKey=d.language_key;document.querySelectorAll('.door').forEach(el=>{if((el.getAttribute('aria-label')||'').startsWith(d.language+' door'))el.classList.add('opening')});if(window.annieRevealKira)window.annieRevealKira(d);doorTone(d.tone);kiraChirp();voiceLang=d.language_key;if(!visited.includes(d.id)){visited.push(d.id);try{sessionStorage.setItem('annie-doors',JSON.stringify(visited))}catch(e){}}document.getElementById('kira-line').textContent='Kira: STAMP TIME energy! '+d.language+' door, '+d.example_cities+'.';updateProgress();renderDoorsKeep();log.scrollIntoView({behavior:'smooth'});if(window.annieSendMessage)window.annieSendMessage('teach me '+d.language_key);else sendMessage('teach me '+d.language_key)}
function renderDoorsKeep(){doorsEl.querySelectorAll('.door').forEach(el=>{if(visited.some(id=>el.getAttribute('aria-label').startsWith(LOBBY_DOORS.find(d=>d.id===id).language+' door')))el.classList.add('visited')})}
const _rb=document.getElementById?document.getElementById('random-door'):null;if(_rb)_rb.onclick=()=>{renderDoors();const d=LOBBY_DOORS[Math.floor(Math.random()*LOBBY_DOORS.length)];setTimeout(()=>openDoor(d),450)};
const _pb=document.getElementById?document.getElementById('pick-door'):null;if(_pb)_pb.onclick=()=>{doorsEl.scrollIntoView({behavior:'smooth',block:'center'});const f=doorsEl.querySelector('.door');if(f)f.focus()};
const _tm=document.getElementById?document.getElementById('teacher-mode'):null;if(_tm)_tm.onclick=()=>document.getElementById('teacher-panel').classList.toggle('open');
const _ts=document.getElementById?document.getElementById('teacher-shuffle'):null;if(_ts)_ts.onclick=renderDoors;
const _tp=document.getElementById?document.getElementById('teacher-passport'):null;if(_tp)_tp.onclick=()=>{log.scrollIntoView({behavior:'smooth'}); sendMessage('my passport')};
const _td=document.getElementById?document.getElementById('teacher-demo'):null;if(_td)_td.onclick=()=>{log.scrollIntoView({behavior:'smooth'}); sendMessage('demo mode')};
/* Kira virtual pet + cultural dress-up. Offline, cosmetic badges in localStorage only. */
const KIRA_OUTFITS = [{"language_key": "spanish", "city": "Mexico City", "place": "Mexico", "outfit": "a Talavera tile bandana", "color1": "#1565c0", "color2": "#ff8f00", "pattern": "tiles", "accessory": "bandana", "badge": "Mexico City Explorer"}, {"language_key": "japanese", "city": "Tokyo", "place": "Japan", "outfit": "a kimono sash with cherry blossoms", "color1": "#c62828", "color2": "#f8bbd0", "pattern": "flowers", "accessory": "sash", "badge": "Tokyo Explorer"}, {"language_key": "hindi", "city": "Delhi", "place": "India", "outfit": "a kurta vest with gold trim", "color1": "#7b1fa2", "color2": "#ffd54f", "pattern": "dots", "accessory": "vest", "badge": "Delhi Explorer"}, {"language_key": "french", "city": "Paris", "place": "France", "outfit": "a beret and a striped scarf", "color1": "#3949ab", "color2": "#ffffff", "pattern": "stripes", "accessory": "beret", "badge": "Paris Explorer"}, {"language_key": "mandarin", "city": "Beijing", "place": "China", "outfit": "a lantern red vest with gold trim", "color1": "#b71c1c", "color2": "#ffd54f", "pattern": "diamonds", "accessory": "vest", "badge": "Beijing Explorer"}, {"language_key": "arabic", "city": "Cairo", "place": "Egypt", "outfit": "a geometric tile bandana", "color1": "#00897b", "color2": "#ffe082", "pattern": "tiles", "accessory": "bandana", "badge": "Cairo Explorer"}, {"language_key": "portuguese", "city": "Sao Paulo", "place": "Brazil", "outfit": "a carnival feather collar", "color1": "#0277bd", "color2": "#26c6da", "pattern": "waves", "accessory": "collar", "badge": "Sao Paulo Explorer"}, {"language_key": "russian", "city": "Moscow", "place": "Russia", "outfit": "a warm winter scarf with folk flowers", "color1": "#78909c", "color2": "#ef5350", "pattern": "flowers", "accessory": "scarf", "badge": "Moscow Explorer"}, {"language_key": "bahasa-indonesia", "city": "Jakarta", "place": "Indonesia", "outfit": "a batik wave bandana", "color1": "#00695c", "color2": "#a1887f", "pattern": "waves", "accessory": "bandana", "badge": "Jakarta Explorer"}, {"language_key": "vietnamese", "city": "Hanoi", "place": "Vietnam", "outfit": "a lotus pink sash", "color1": "#2e7d32", "color2": "#f48fb1", "pattern": "flowers", "accessory": "sash", "badge": "Hanoi Explorer"}, {"language_key": "german", "city": "Berlin", "place": "Germany", "outfit": "a castle green scarf", "color1": "#1b5e20", "color2": "#c5e1a5", "pattern": "checks", "accessory": "scarf", "badge": "Berlin Explorer"}, {"language_key": "korean", "city": "Seoul", "place": "South Korea", "outfit": "a hanbok inspired ribbon sash", "color1": "#ad1457", "color2": "#80cbc4", "pattern": "stripes", "accessory": "sash", "badge": "Seoul Explorer"}, {"language_key": "italian", "city": "Rome", "place": "Italy", "outfit": "a coral scarf with a laurel pin", "color1": "#e64a19", "color2": "#aed581", "pattern": "dots", "accessory": "scarf", "badge": "Rome Explorer"}, {"language_key": "tamil", "city": "Chennai", "place": "India", "outfit": "a kolam dot bandana", "color1": "#880e4f", "color2": "#ffffff", "pattern": "dots", "accessory": "bandana", "badge": "Chennai Explorer"}, {"language_key": "thai", "city": "Bangkok", "place": "Thailand", "outfit": "a golden temple sash", "color1": "#2e7d32", "color2": "#ffd54f", "pattern": "diamonds", "accessory": "sash", "badge": "Bangkok Explorer"}, {"language_key": "gujarati", "city": "Ahmedabad", "place": "India", "outfit": "a kite diamond bandana", "color1": "#ef6c00", "color2": "#fff59d", "pattern": "diamonds", "accessory": "bandana", "badge": "Ahmedabad Explorer"}, {"language_key": "polish", "city": "Warsaw", "place": "Poland", "outfit": "a folk flower vest", "color1": "#c62828", "color2": "#ffffff", "pattern": "flowers", "accessory": "vest", "badge": "Warsaw Explorer"}, {"language_key": "ukrainian", "city": "Kyiv", "place": "Ukraine", "outfit": "an embroidered folk vest", "color1": "#1565c0", "color2": "#ef5350", "pattern": "checks", "accessory": "vest", "badge": "Kyiv Explorer"}, {"language_key": "persian", "city": "Tehran", "place": "Iran", "outfit": "a garden teal vest with paisley", "color1": "#006064", "color2": "#ba68c8", "pattern": "waves", "accessory": "vest", "badge": "Tehran Explorer"}, {"language_key": "turkish", "city": "Istanbul", "place": "Turkey", "outfit": "a turquoise tile vest", "color1": "#00838f", "color2": "#80deea", "pattern": "tiles", "accessory": "vest", "badge": "Istanbul Explorer"}, {"language_key": "telugu", "city": "Hyderabad", "place": "India", "outfit": "a purple vest with gold arches", "color1": "#4527a0", "color2": "#ffd54f", "pattern": "diamonds", "accessory": "vest", "badge": "Hyderabad Explorer"}, {"language_key": "marathi", "city": "Pune", "place": "India", "outfit": "a Warli art bandana", "color1": "#e65100", "color2": "#ffffff", "pattern": "dots", "accessory": "bandana", "badge": "Pune Explorer"}, {"language_key": "bengali", "city": "Dhaka", "place": "Bangladesh", "outfit": "a river wave scarf", "color1": "#00695c", "color2": "#80cbc4", "pattern": "waves", "accessory": "scarf", "badge": "Dhaka Explorer"}, {"language_key": "urdu", "city": "Karachi", "place": "Pakistan", "outfit": "a green vest with gold arches", "color1": "#1b5e20", "color2": "#ffd54f", "pattern": "tiles", "accessory": "vest", "badge": "Karachi Explorer"}, {"language_key": "english", "city": "Chicago", "place": "the United States", "outfit": "a skyline raincoat", "color1": "#0d47a1", "color2": "#90caf9", "pattern": "stripes", "accessory": "raincoat", "badge": "Chicago Explorer"}, {"language_key": "somali", "city": "Mogadishu", "place": "Somalia", "outfit": "a woven colorful shawl bandana", "color1": "#0097a7", "color2": "#ff8f00", "pattern": "stripes", "accessory": "bandana", "badge": "Mogadishu Explorer"}, {"language_key": "latin", "city": "Vatican City", "place": "ancient Rome", "outfit": "a laurel wreath and marble sash", "color1": "#311b92", "color2": "#a5d6a7", "pattern": "dots", "accessory": "wreath", "badge": "Vatican City Explorer"}];
let kiraKey='english', kiraCelebrateAt=0;
function kiraOutfit(k){return KIRA_OUTFITS.find(o=>o.language_key===k)||KIRA_OUTFITS[24]}
function kiraSVG(o){const pid='kp-'+o.language_key;
 const pats={stripes:'<rect width="8" height="8" fill="'+o.color1+'"/><rect width="4" height="8" fill="'+o.color2+'"/>',
 dots:'<rect width="10" height="10" fill="'+o.color1+'"/><circle cx="3" cy="3" r="1.8" fill="'+o.color2+'"/><circle cx="8" cy="8" r="1.8" fill="'+o.color2+'"/>',
 diamonds:'<rect width="12" height="12" fill="'+o.color1+'"/><path d="M6 1 11 6 6 11 1 6Z" fill="'+o.color2+'"/>',
 tiles:'<rect width="12" height="12" fill="'+o.color2+'"/><rect x="1" y="1" width="10" height="10" fill="none" stroke="'+o.color1+'" stroke-width="2"/><circle cx="6" cy="6" r="2" fill="'+o.color1+'"/>',
 waves:'<rect width="14" height="10" fill="'+o.color1+'"/><path d="M0 5 Q3 1 7 5 T14 5" fill="none" stroke="'+o.color2+'" stroke-width="2"/>',
 flowers:'<rect width="12" height="12" fill="'+o.color1+'"/><circle cx="6" cy="6" r="2" fill="'+o.color2+'"/><circle cx="6" cy="2.5" r="1.6" fill="'+o.color2+'"/><circle cx="6" cy="9.5" r="1.6" fill="'+o.color2+'"/><circle cx="2.5" cy="6" r="1.6" fill="'+o.color2+'"/><circle cx="9.5" cy="6" r="1.6" fill="'+o.color2+'"/>',
 checks:'<rect width="10" height="10" fill="'+o.color1+'"/><rect width="5" height="5" fill="'+o.color2+'"/><rect x="5" y="5" width="5" height="5" fill="'+o.color2+'"/>'};
 const acc={bandana:'<path d="M22 30 Q50 8 78 30 L72 40 Q50 26 28 40Z" fill="'+o.color1+'"/><circle cx="72" cy="38" r="5" fill="'+o.color2+'"/>',
 beret:'<ellipse cx="50" cy="24" rx="24" ry="9" fill="'+o.color1+'"/><rect x="47" y="12" width="6" height="7" rx="3" fill="'+o.color1+'"/><path d="M30 78 Q50 88 70 78 L70 90 Q50 99 30 90Z" fill="'+o.color2+'"/>',
 sash:'<path d="M28 74 L72 96 L66 108 L24 86Z" fill="'+o.color2+'"/><circle cx="68" cy="96" r="6" fill="'+o.color1+'"/>',
 vest:'<path d="M30 72 Q50 82 70 72 L74 104 Q50 112 26 104Z" fill="'+o.color1+'"/><path d="M50 78 L50 106" stroke="'+o.color2+'" stroke-width="4"/>',
 scarf:'<path d="M28 70 Q50 82 72 70 L72 82 Q50 94 28 82Z" fill="'+o.color1+'"/><rect x="60" y="80" width="11" height="24" rx="5" fill="'+o.color2+'"/>',
 collar:'<path d="M24 72 Q50 92 76 72 L70 88 Q50 102 30 88Z" fill="'+o.color2+'"/><path d="M30 76 L22 62 M50 84 L50 66 M70 76 L78 62" stroke="'+o.color1+'" stroke-width="6" stroke-linecap="round"/>',
 raincoat:'<path d="M28 70 Q50 80 72 70 L76 106 Q50 114 24 106Z" fill="'+o.color1+'"/><path d="M50 76 L50 108" stroke="'+o.color2+'" stroke-width="4"/><circle cx="50" cy="88" r="3" fill="'+o.color2+'"/>',
 wreath:'<path d="M26 34 Q50 12 74 34" fill="none" stroke="#558b2f" stroke-width="6" stroke-linecap="round"/><path d="M28 74 L72 96 L66 108 L24 86Z" fill="'+o.color2+'"/>'};
 return '<svg viewBox="0 0 100 118" aria-hidden="true"><defs><pattern id="'+pid+'" width="12" height="12" patternUnits="userSpaceOnUse">'+pats[o.pattern]+'</pattern></defs>'
 +'<path class="kira-tail" d="M76 92 Q98 86 92 62 Q104 88 84 104Z" fill="#b0bec5"/>'
 +'<path d="M28 34 L18 8 L42 22 M72 34 L82 8 L58 22" fill="#cfd8dc"/><path d="M30 30 L24 16 L38 24 M70 30 L76 16 L62 24" fill="#f8bbd0"/>'
 +'<circle cx="50" cy="48" r="30" fill="#eceff1"/><ellipse cx="50" cy="92" rx="27" ry="24" fill="url(#'+pid+')"/>'
 +acc[o.accessory]
 +'<g class="kira-pupils"><circle cx="39" cy="46" r="4" fill="#1565c0"/><circle cx="61" cy="46" r="4" fill="#1565c0"/></g>'
 +'<ellipse cx="50" cy="57" rx="7" ry="5" fill="#78909c"/><path class="kira-mouth" d="M43 65 Q50 70 57 65" stroke="#455a64" fill="none" stroke-width="3" stroke-linecap="round"/>'
 +'<g class="kira-earpaws"><circle cx="20" cy="42" r="9" fill="#cfd8dc"/><circle cx="80" cy="42" r="9" fill="#cfd8dc"/></g>'
 +'<rect x="68" y="88" width="20" height="16" rx="4" fill="#8d5a3b"/><text x="78" y="100" text-anchor="middle" fill="#ffd95e" font-size="11">★</text></svg>'}
function kiraTone(f0,f1,delay,dur,type,vol){if(annieMuted)return;try{const C=window.AudioContext||window.webkitAudioContext;if(!C)return;
 const c=kiraTone.ctx||(kiraTone.ctx=new C());if(c.state==='suspended')c.resume();
 const o=c.createOscillator(),g=c.createGain(),t=c.currentTime+delay;o.type=type||'sine';
 o.frequency.setValueAtTime(f0,t);o.frequency.exponentialRampToValueAtTime(Math.max(40,f1),t+dur);
 g.gain.setValueAtTime(vol||.07,t);g.gain.exponentialRampToValueAtTime(.001,t+dur);
 o.connect(g).connect(c.destination);o.start(t);o.stop(t+dur+.02)}catch(e){}}
function kiraBark(){kiraTone(320,140,0,.16,'triangle',.12);kiraTone(360,160,.2,.16,'triangle',.1)}
function kiraPurr(){[0,.15,.3].forEach(d=>kiraTone(95,72,d,.16,'sine',.09))}
function kiraBadges(){try{return JSON.parse(localStorage.getItem('kira-badges-v1')||'[]')}catch(e){return[]}}
function kiraSaveBadge(k){const b=kiraBadges();if(!b.includes(k)){b.push(k);
 try{localStorage.setItem('kira-badges-v1',JSON.stringify(b))}catch(e){}return true}return false}
function kiraClearBadges(){try{localStorage.removeItem('kira-badges-v1')}catch(e){}
 const s=document.getElementById('kira-badge-shelf');if(s)s.textContent='Badges cleared. Cosmetic only, nothing was ever sent anywhere.';
 const p=document.getElementById('kira-badge-popup');if(p)p.remove()}
function kiraPaint(){const o=kiraOutfit(kiraKey);
 document.querySelectorAll('.kira-pet-art').forEach(el=>{el.innerHTML=kiraSVG(o)});
 const cap=document.getElementById('kira-pet-caption');if(cap)cap.textContent='Kira · '+o.city;
 const pet=document.getElementById('kira-pet');if(pet)pet.setAttribute('aria-label','Pet Kira. She is wearing '+o.outfit+' from '+o.place+'.')}
function kiraHearts(n){const pet=document.getElementById('kira-pet');if(!pet)return;
 for(let i=0;i<(n||5);i++){const h=document.createElement('span');h.className='kira-heart';h.textContent=i%2?'★':'♥';
  h.style.left=(18+Math.random()*55)+'%';h.style.animationDelay=(i*.09)+'s';pet.appendChild(h);
  setTimeout(()=>h.remove(),1600)}}
function kiraCelebrate(){const now=Date.now();if(now-kiraCelebrateAt<4000)return;kiraCelebrateAt=now;
 const pet=document.getElementById('kira-pet');if(!pet)return;pet.classList.remove('kira-jump');void pet.offsetWidth;
 pet.classList.add('kira-jump');kiraHearts(7);kiraBark()}
function kiraBadgePopup(o){const old=document.getElementById('kira-badge-popup');if(old)old.remove();
 const p=document.createElement('div');p.id='kira-badge-popup';p.setAttribute('role','dialog');
 p.setAttribute('aria-label','Badge earned, '+o.badge);
 p.innerHTML='<div class="kira-badge-art"></div><strong>Badge Earned!</strong><span></span>'
  +'<small>Cosmetic only. Saved on this device only. Clear anytime in Teacher Mode.</small>'
  +'<button type="button">Keep exploring</button>';
 p.querySelector('.kira-badge-art').innerHTML=kiraSVG(o);
 p.querySelector('span').textContent=o.badge+' · Kira is wearing '+o.outfit;
 p.querySelector('button').onclick=()=>p.remove();document.body.appendChild(p);
 setTimeout(()=>{if(p.parentNode)p.remove()},9000)}
function kiraShelf(){const s=document.getElementById('kira-badge-shelf');if(!s)return;const b=kiraBadges();
 s.textContent=b.length?('My badges on this device: '+b.map(k=>k==='break'?'Break Badge':kiraOutfit(k).badge).join(', ')+'.')
  :'No badges yet on this device. Finish a door adventure to earn one.'}
function kiraAnnieLine(o){const line='Look! Kira is wearing clothes from '+o.place+' today! She has '+o.outfit+'.';
 const kl=document.getElementById('kira-line');if(kl)kl.textContent='Kira: '+line}
function kiraDress(key,announce){kiraKey=key;kiraPaint();
 const pet=document.getElementById('kira-pet');
 if(pet){pet.classList.remove('kira-run');void pet.offsetWidth;pet.classList.add('kira-run')}
 if(announce)kiraAnnieLine(kiraOutfit(key))}
window.KIRA_OUTFITS=KIRA_OUTFITS;window.kiraSVG=kiraSVG;window.kiraDress=kiraDress;
(function mountKira(){
 if(!document.head||!document.body||!document.createElement)return;
 const style=document.createElement('style');style.textContent=
 '#kira-pet{position:fixed;right:12px;bottom:128px;z-index:999;display:block!important;visibility:visible!important;opacity:1!important;width:104px;min-height:0;padding:6px 6px 2px;border:3px solid #f2b705;border-radius:22px;background:#241b4dee;color:#fff;cursor:pointer;box-shadow:0 8px 22px #0007;font:inherit}'
 +'#kira-pet svg{width:76px;height:90px;display:block;margin:auto}'
 +'#kira-pet-caption{display:block;font-size:.68rem;font-weight:800;line-height:1.15;padding:2px}'
 +'.kira-tail{transform-origin:78px 96px;animation:kira-tailwag .7s ease-in-out infinite alternate}'
 +'@keyframes kira-tailwag{from{transform:rotate(-7deg)}to{transform:rotate(9deg)}}'
 +'#kira-pet.kira-jump{animation:kira-jump .65s ease-in-out 2}'
 +'@keyframes kira-jump{0%,100%{transform:translateY(0)}45%{transform:translateY(-26px) rotate(-3deg)}}'
 +'#kira-pet.kira-run{animation:kira-run 1s ease-in-out}'
 +'@keyframes kira-run{0%{transform:translateX(0)}35%{transform:translateX(-46px) translateY(-8px)}70%{transform:translateX(-18px)}100%{transform:translateX(0)}}'
 +'.kira-earpaws{opacity:0;transition:opacity .25s}#kira-pet.kira-pout .kira-earpaws{opacity:1}'
 +'#kira-pet.kira-pout .kira-mouth{d:path("M43 69 Q50 64 57 69")}'
 +'.kira-heart{position:absolute;bottom:78px;color:#ff80ab;font-size:18px;pointer-events:none;animation:kira-float 1.5s ease-out forwards}'
 +'@keyframes kira-float{to{transform:translateY(-56px) rotate(14deg);opacity:0}}'
 +'#kira-icon-btn{min-height:44px}'
 +'#kira-badge-popup{position:fixed;left:50%;top:16%;transform:translateX(-50%);z-index:80;width:min(320px,90vw);background:#fff;color:#241b4d;border:4px solid #f2b705;border-radius:24px;padding:16px;text-align:center;box-shadow:0 18px 44px #0008;display:flex;flex-direction:column;gap:7px;align-items:center}'
 +'#kira-badge-popup svg{width:110px;height:130px}#kira-badge-popup strong{font-size:1.35rem}'
 +'#kira-badge-popup button{min-height:46px;border:0;border-radius:999px;padding:0 20px;background:#5b3df5;color:#fff;font:inherit;font-weight:900;cursor:pointer}'
 +'@media(max-width:640px){#kira-pet{width:84px;right:8px;bottom:150px}#kira-pet svg{width:60px;height:71px}}'
 +'@media(prefers-reduced-motion:reduce){.kira-tail,#kira-pet.kira-jump,#kira-pet.kira-run,.kira-heart{animation:none}}';
 document.head.appendChild(style);
 const pet=document.createElement('button');pet.type='button';pet.id='kira-pet';
 pet.innerHTML='<span class="kira-pet-art"></span><span id="kira-pet-caption">Kira</span>';
 pet.onclick=()=>{userInteracted=true;kiraHearts(6);kiraPurr();
  pet.classList.remove('kira-jump');void pet.offsetWidth;pet.classList.add('kira-jump')};
 document.body.appendChild(pet);
 const header=document.querySelector('header');
 if(header&&!document.getElementById('kira-icon-btn')){const b=document.createElement('button');
  b.type='button';b.id='kira-icon-btn';b.textContent='🐺 Kira';
  b.setAttribute('aria-label','Pet Kira');b.onclick=()=>pet.click();header.appendChild(b)}
 const teacher=document.getElementById('teacher-panel');
 if(teacher&&!document.getElementById('kira-badge-shelf')){
  const shelf=document.createElement('p');shelf.id='kira-badge-shelf';teacher.appendChild(shelf);
  const show=document.createElement('button');show.type='button';show.textContent='My badges';
  show.onclick=kiraShelf;teacher.appendChild(show);
  const clear=document.createElement('button');clear.type='button';clear.textContent='Clear badges';
  clear.onclick=()=>{kiraClearBadges()};teacher.appendChild(clear);kiraShelf()}
 kiraPaint();
 document.addEventListener('mousemove',e=>{const dx=(e.clientX/innerWidth-.5)*5,dy=(e.clientY/innerHeight-.5)*4;
  document.querySelectorAll('.kira-pupils').forEach(g=>g.setAttribute('transform','translate('+dx+' '+dy+')'))});
 document.addEventListener('click',e=>{
  const door=e.target.closest?e.target.closest('.door'):null;
  if(door){const label=door.getAttribute('aria-label')||'';
   const doors103=window.LOBBY_DOORS||(typeof LOBBY_DOORS!=='undefined'?LOBBY_DOORS:[]);
  const d=doors103.find(x=>label.startsWith(x.language+' door'));
   if(d)setTimeout(()=>kiraDress(d.language_key,true),60)}
  if(e.target.id==='mute-btn')setTimeout(()=>{pet.classList.toggle('kira-pout',!!annieMuted);
   if(annieMuted)kiraHearts(2)},60)},true);
 const logEl=document.getElementById('log');
 if(logEl&&window.MutationObserver){new MutationObserver(muts=>{
  muts.forEach(m=>m.addedNodes.forEach(n=>{const t=(n.textContent||'');
   if(/you got it|correct|great job|well done|badge unlocked|stamp time/i.test(t))kiraCelebrate();
   if(/earned a break badge/i.test(t)){
    const o={...kiraOutfit(kiraKey),badge:'Break Badge',outfit:'her cozy break scarf'};
    if(kiraSaveBadge('break'))kiraBadgePopup(o);kiraShelf()}
   else if(/badge unlocked|explorer badge|stamp time/i.test(t)){
    const o=kiraOutfit(kiraKey);if(kiraSaveBadge(kiraKey))kiraBadgePopup(o);kiraShelf()}}))})
  .observe(logEl,{childList:true})}
 setInterval(()=>{if(userInteracted&&!annieMuted&&!document.hidden)kiraChirp()},50000);
})();

window.LOBBY_DOORS=LOBBY_DOORS;window.annieOpenDoor=openDoor;
if(doorsEl)renderDoors();

      showButtons(["STEM", "Language"]);
      addMessage("Welcome! I'm Annie Indigo. Where would you like to explore today?", "annie");
    })();
  
/* Annie polish v1.0.1: badge note, Kira reveal, chat toggle, female voice preference, original offline music shuffle. */
(function anniePolish(){
 if(!document.body||document.getElementById('annie-polish'))return;
 const style=document.createElement('style');style.id='annie-polish-style';style.textContent=
 '#badge-note{margin:8px 0;padding:9px 12px;border-radius:999px;background:#fff3bf;color:#241b4d;font-weight:900;text-align:center}'+
 '#kira-reveal{display:none;align-items:center;gap:14px;margin:12px 0;padding:12px;border-radius:20px;background:#ffffff22;border:2px solid #ffd95e;color:#fff}'+
 '#kira-reveal.show{display:flex}#kira-reveal-art{width:92px;height:92px;flex:0 0 92px}#kira-reveal-art svg{width:100%;height:100%}'+
 '#chat-toggle{position:sticky;bottom:0;z-index:40;display:flex;gap:10px;padding:10px 12px;background:#fff;border-top:2px solid #ddd5ff}'+
 '#chat-toggle button{flex:1;min-height:52px}#music-shuffle{background:#0f766e!important;color:#fff!important}'+
 '#now-playing{font-weight:900;margin:6px 0 0}';
 document.head.appendChild(style);
 const lobby=document.querySelector('.lobby');
 if(lobby&&!document.getElementById('badge-note')){
  const note=document.createElement('p');note.id='badge-note';
  note.textContent='Kira awards badges as you complete activities!';
  const sub=lobby.querySelector('.sub');sub?sub.after(note):lobby.prepend(note);
  const reveal=document.createElement('section');reveal.id='kira-reveal';reveal.className='show';
  reveal.setAttribute('aria-live','polite');
  reveal.innerHTML='<div id="kira-reveal-art" aria-hidden="true"></div><div><strong id="kira-reveal-title">Kira is ready to explore!</strong><p id="kira-reveal-text">Open a door to see her outfit.</p><button type="button" id="music-shuffle">♫ Shuffle</button><p id="now-playing"></p></div>';
  const doors=document.getElementById('doors');doors?doors.before(reveal):lobby.appendChild(reveal);
 }
 const log=document.getElementById('log');
 if(log&&!document.getElementById('chat-toggle')){
  const nav=document.createElement('nav');nav.id='chat-toggle';
  nav.setAttribute('aria-label','Switch between Language and STEM chat');
  ['Language','STEM'].forEach(label=>{const b=document.createElement('button');b.type='button';
   b.textContent=label;b.dataset.path=label;
   b.setAttribute('aria-pressed','false');
   b.onclick=()=>{nav.querySelectorAll('button').forEach(x=>
     x.setAttribute('aria-pressed',x===b?'true':'false'));
    if(window.annieMarkInteracted)window.annieMarkInteracted();
    if(window.annieSendMessage)window.annieSendMessage(label);
    else if(typeof sendMessage==='function')sendMessage(label);
    else if(typeof send==='function')send(label)};nav.appendChild(b)});
  log.after(nav);
 }

 const quickEl=document.getElementById('quick');
 function dedupeNav(){if(!quickEl)return;
  const labels=[...quickEl.querySelectorAll('button')].map(b=>b.textContent.trim());
  const dup=labels.length>0&&labels.every(l=>l==='STEM'||l==='Language');
  quickEl.style.display=dup?'none':''}
 if(quickEl&&window.MutationObserver)
  new MutationObserver(dedupeNav).observe(quickEl,{childList:true});
 dedupeNav();
 const MUSIC={
 english:['USA','Blues Guitar + Harmonica',[196,233,262,294,349,392],'blues',92],
 spanish:['Mexico','Mariachi Trumpet + Guitar',[294,370,440,494,587,740],'mariachi',132],
 japanese:['Japan','Koto + Shakuhachi',[262,294,349,392,523,587],'koto',76],
 hindi:['India','Sitar + Tabla',[262,277,330,392,466,523],'sitar',104],
 french:['France','Accordion',[262,330,392,440,523,659],'accordion',112],
 mandarin:['China','Guzheng',[262,294,330,392,440,523],'guzheng',88],
 arabic:['Egypt','Oud',[220,262,311,349,392,466],'oud',96],
 portuguese:['Brazil','Berimbau + Samba Drums',[196,262,330,392,494,587],'berimbau',128],
 russian:['Russia','Balalaika',[294,370,440,554,587,740],'balalaika',144],
 'bahasa-indonesia':['Indonesia','Gamelan',[262,294,330,392,494,587],'gamelan',84],
 vietnamese:['Vietnam','Dan Bau',[262,330,392,494,587,659],'danbau',72],
 german:['Germany','Xylophone',[523,587,659,784,880,1047],'xylophone',120],
 korean:['Korea','Gayageum',[196,262,294,330,392,440],'gayageum',80],
 italian:['Italy','Mandolin',[440,523,659,784,880,1047],'mandolin',138],
 tamil:['India','Veena',[262,294,349,392,466,523],'veena',92],
 thai:['Thailand','Ranat',[330,392,440,523,659,784],'ranat',132],
 gujarati:['India','Harmonium',[262,330,392,440,523,587],'harmonium',96],
 polish:['Poland','Folk Fiddle',[294,370,440,554,659,740],'fiddle',126],
 ukrainian:['Ukraine','Bandura',[262,330,392,494,587,659],'bandura',108],
 persian:['Iran','Santur',[262,311,392,466,587,698],'santur',116],
 turkish:['Turkey','Oud',[220,262,294,349,415,466],'oud',100],
 telugu:['India','Veena',[247,294,349,392,440,523],'veena',88],
 marathi:['India','Harmonium',[247,330,392,440,494,587],'harmonium',100],
 bengali:['Bangladesh','Ektara',[262,392,523,659,784,1047],'ektara',104],
 urdu:['Pakistan','Rubab',[220,262,311,392,466,523],'rubab',98],
 somali:['Somalia','Kaban',[262,330,392,494,587,659],'kaban',110],
 latin:['Italy','Mandolin',[392,494,587,740,784,988],'mandolin',124]};
let selectedKey='english',musicNodes=[],musicTimer=null,lastVariant=-1;
function stopMusic(){musicNodes.forEach(n=>{try{n.stop()}catch(e){}});musicNodes=[];
 if(musicTimer)clearTimeout(musicTimer);musicTimer=null}
window.annieStopMusic=stopMusic;

/* Annie v1.0.8: original royalty-free instrument-style
   synthesis. Every door has its own timbre, rhythm, scale,
   and playing technique. No recordings, no generic piano. */
function playMusic(seconds){
 if(typeof seconds!=='number'||!isFinite(seconds)||seconds<=0)seconds=13.2;
 const label=document.getElementById('now-playing');
 const muted=window.annieIsMuted?window.annieIsMuted():
  (typeof annieMuted!=='undefined'&&annieMuted);
 if(muted){stopMusic();
  if(label)label.textContent='Music is muted. Turn Voice on to listen.';
  return}
 const key=window.__annieSelectedKey||selectedKey;
 const spec=MUSIC[key];
 if(!spec){if(label)label.textContent='Music coming soon!';return}
 stopMusic();
 let variant=Math.floor(Math.random()*3);
 if(variant===lastVariant)variant=(variant+1)%3;
 lastVariant=variant;
 const AC=window.AudioContext||window.webkitAudioContext;
 if(!AC){if(label)label.textContent='Music coming soon!';return}
 const ctx=window.__annieMusicCtx||(window.__annieMusicCtx=new AC());
 if(ctx.state==='suspended')ctx.resume();
 const master=ctx.createGain();master.gain.value=.17;
 const comp=ctx.createDynamicsCompressor();
 master.connect(comp);comp.connect(ctx.destination);
 const delay=ctx.createDelay(1);delay.delayTime.value=.24;
 const fb=ctx.createGain();fb.gain.value=.18;
 const wet=ctx.createGain();wet.gain.value=.12;
 delay.connect(fb);fb.connect(delay);delay.connect(wet);
 wet.connect(master);
 const scale=spec[2],profile=spec[3],tempo=spec[4];
 const step=30/tempo,steps=Math.floor((seconds||13.2)/step),t0=ctx.currentTime+.06;
 const noiseBuf=ctx.createBuffer(1,ctx.sampleRate*.25,ctx.sampleRate);
 const nd=noiseBuf.getChannelData(0);
 for(let i=0;i<nd.length;i++)nd[i]=(Math.random()*2-1)*(1-i/nd.length);
 const tone=(freq,start,dur,o)=>{
  o=o||{};const out=ctx.createGain();
  const filt=ctx.createBiquadFilter();
  filt.type=o.filter||'lowpass';filt.frequency.value=o.cutoff||3200;
  filt.Q.value=o.q||.7;filt.connect(out);out.connect(master);
  if(o.echo)out.connect(delay);
  const peak=o.vol||.3,attack=o.attack||.015;
  out.gain.setValueAtTime(0,start);
  out.gain.linearRampToValueAtTime(peak,start+attack);
  if(o.sustain)out.gain.setValueAtTime(peak*.82,start+dur*.62);
  out.gain.exponentialRampToValueAtTime(.001,start+dur);
  (o.harmonics||[[1,1,o.type||'sine']]).forEach(h=>{
   const osc=ctx.createOscillator();osc.type=h[2];
   osc.frequency.setValueAtTime(freq*h[0],start);
   if(o.bend)osc.frequency.exponentialRampToValueAtTime(
    freq*h[0]*o.bend,start+Math.min(dur,o.bendTime||dur*.7));
   const hg=ctx.createGain();hg.gain.value=h[1];
   osc.connect(hg);hg.connect(filt);
   if(o.vibrato){const lfo=ctx.createOscillator(),lg=ctx.createGain();
    lfo.frequency.value=o.vibrato;lg.gain.value=freq*.012;
    lfo.connect(lg);lg.connect(osc.frequency);
    lfo.start(start);lfo.stop(start+dur+.05);musicNodes.push(lfo)}
   osc.start(start);osc.stop(start+dur+.06);musicNodes.push(osc)});
  if(o.tremolo){const lfo=ctx.createOscillator(),lg=ctx.createGain();
   lfo.frequency.value=o.tremolo;lg.gain.value=peak*.38;
   lfo.connect(lg);lg.connect(out.gain);
   lfo.start(start);lfo.stop(start+dur+.05);musicNodes.push(lfo)}};
 const noise=(start,dur,vol,type,freq,q)=>{
  const src=ctx.createBufferSource();src.buffer=noiseBuf;
  const f=ctx.createBiquadFilter();f.type=type||'highpass';
  f.frequency.value=freq||6000;f.Q.value=q||.8;
  const g=ctx.createGain();g.gain.setValueAtTime(vol,start);
  g.gain.exponentialRampToValueAtTime(.001,start+dur);
  src.connect(f);f.connect(g);g.connect(master);
  src.start(start);src.stop(start+dur+.03);musicNodes.push(src)};
 const drum=(start,kind,vol)=>{
  vol=vol||.18;
  if(kind==='kick'||kind==='surdo')
   tone(kind==='surdo'?82:105,start,.28,{vol:vol,bend:.52,
    harmonics:[[1,1,'sine']]});
  else if(kind==='tabla'){
   tone(185,start,.22,{vol:vol,bend:1.28,
    harmonics:[[1,1,'sine'],[2.76,.28,'sine']]});
   noise(start,.06,vol*.35,'bandpass',2600,2)}
  else if(kind==='frame'){
   tone(130,start,.2,{vol:vol,bend:.72,
    harmonics:[[1,1,'sine'],[1.9,.2,'triangle']]});
   noise(start,.08,vol*.3,'bandpass',900,1)}
  else if(kind==='agogo')
   tone(880,start,.18,{vol:vol,cutoff:6500,
    harmonics:[[1,1,'square'],[1.48,.45,'sine']]});
  else noise(start,kind==='shaker'?.09:.13,vol,
   kind==='shaker'?'highpass':'bandpass',
   kind==='shaker'?7600:1900,1.2)};
 const pluck=(freq,start,vol,bright,decay,bend)=>{
  tone(freq,start,decay||.65,{vol:vol||.34,cutoff:bright||3600,
   bend:bend,echo:true,harmonics:[[1,1,'triangle'],
   [2,.42,'sine'],[3,.18,'sawtooth'],[4.2,.07,'sine']]});
  noise(start,.035,.045,'highpass',5200)};
 const strum=(root,start,vol,bright)=>{
  [1,1.25,1.5,2].forEach((m,j)=>
   pluck(root*m,start+j*.035,vol||.2,bright||3000,.8))};
 const patterns={
  blues:[0,2,3,2,4,3,2,1],dance:[0,2,4,2,5,4,2,3],
  pluck:[0,4,3,5,4,2,3,1],run:[0,1,2,3,4,5,4,3],
  folk:[0,2,4,5,4,2,1,2],slow:[0,3,2,4,3,1,2,0],
  metal:[4,2,5,3,4,1,3,2],bounce:[0,0,3,0,4,3,2,0]};
 const family={blues:'blues',mariachi:'dance',koto:'slow',
  sitar:'pluck',accordion:'folk',guzheng:'run',oud:'slow',
  berimbau:'bounce',balalaika:'dance',gamelan:'metal',
  danbau:'slow',xylophone:'run',gayageum:'slow',
  mandolin:'dance',veena:'pluck',ranat:'run',
  harmonium:'folk',fiddle:'folk',bandura:'run',
  santur:'metal',ektara:'bounce',rubab:'pluck',kaban:'folk'};
 let phrase=patterns[family[profile]||'folk'].slice();
 if(variant===1)phrase=phrase.slice(3).concat(phrase.slice(0,3));
 if(variant===2)phrase=phrase.slice().reverse();
 const noteAt=i=>scale[phrase[i%phrase.length]%scale.length]*
  (i>=steps*.72&&variant===2?2:1);
 const root=scale[0]/2;
 for(let i=0;i<steps;i++){
  const start=t0+i*step,freq=noteAt(i),beat=i%4===0,off=i%2===1;
  if(profile==='blues'){
   pluck(freq,start,.34,2400,.72,i%8===6?1.12:1);
   if(off){[1,1.5,2].forEach(m=>tone(freq*m,start,step*1.15,
    {vol:.16,cutoff:3100,filter:'bandpass',q:1.6,vibrato:6.2,
     bend:i%8===3?.94:1.03,attack:.03,sustain:true,
     harmonics:[[1,1,'square'],[2,.42,'sawtooth'],[3,.16,'sine']]}));
    noise(start,step*.8,.05,'bandpass',1800,1.2)}
   if(beat)drum(start,'kick',.2);if(i%4===2)drum(start,'snap',.13);
   if(off)drum(start,'shaker',.035)}
  else if(profile==='mariachi'){
   if(i%2===0)tone(freq*2,start,step*1.7,{vol:.24,cutoff:3400,
    filter:'bandpass',q:1.1,vibrato:5.8,attack:.035,sustain:true,
    harmonics:[[1,1,'sawtooth'],[2,.38,'sawtooth'],[3,.14,'sine']]});
   if(beat)strum(root*2,start,.17,2800);
   if(i%4===2)strum(root*2.25,start,.13,2800);
   if(beat)drum(start,'frame',.12)}
  else if(profile==='koto'){
   pluck(freq,start,.32,4200,1.15,1.025);
   if(i%8===7)[0,1,2,3,4].forEach((j,k)=>
    pluck(scale[j%scale.length]*2,start+k*.055,.16,4600,.8));
   if(i%16===0){tone(freq/2,start,step*9,{vol:.12,cutoff:1800,
    vibrato:4.6,attack:.28,sustain:true,
    harmonics:[[1,1,'sine'],[2,.18,'sine']]});
    noise(start,step*7,.025,'bandpass',1400,1.4)}}
  else if(profile==='sitar'||profile==='veena'){
   tone(freq,start,.78,{vol:.3,cutoff:3900,bend:profile==='veena'?1.06:1.015,
    echo:true,harmonics:[[1,1,'sawtooth'],[2,.36,'triangle'],
    [3.01,.2,'sine'],[4.16,.1,'sine']]});
   if(beat)tone(root,start,step*3.8,{vol:.16,
    harmonics:[[1,1,'triangle'],[2,.3,'sine']]});
   if(profile==='sitar')drum(start,i%4===2?'tabla':'frame',
    i%2?.07:.14)}
  else if(profile==='accordion'||profile==='harmonium'){
   tone(freq,start,step*1.85,{vol:.24,cutoff:2700,attack:.09,
    sustain:true,tremolo:profile==='accordion'?6.2:0,
    harmonics:[[1,1,'sawtooth'],[1.003,.55,'square'],[2,.22,'sine']]});
   if(beat)[1,1.25,1.5].forEach(m=>tone(root*2*m,start,step*3.7,
    {vol:.09,cutoff:2200,attack:.14,sustain:true,
     harmonics:[[1,1,'sawtooth'],[2,.2,'sine']]}))}
  else if(profile==='guzheng'||profile==='bandura'){
   pluck(freq,start,.3,4800,1.05);
   if(i%8===6)[0,1,2,3,4,5].forEach((j,k)=>
    pluck(scale[j%scale.length]*(profile==='guzheng'?2:1),
     start+k*.045,.14,5000,.75))}
  else if(profile==='oud'||profile==='rubab'||profile==='kaban'){
   pluck(freq,start,profile==='rubab'?.36:.32,
    profile==='oud'?2500:3400,profile==='rubab'?.5:.85);
   if(i%8===4)pluck(freq*1.059,start+step*.45,.16,3000,.45);
   if(beat)drum(start,'frame',.09)}
  else if(profile==='berimbau'){
   tone(freq/2,start,.62,{vol:.34,cutoff:1900,
    bend:i%4===2?1.18:.94,harmonics:[[1,1,'triangle'],
    [2.7,.34,'sine'],[5.1,.1,'sine']]});
   if(beat)drum(start,'surdo',.24);
   if(i%4===2)drum(start,'agogo',.1);
   drum(start,'shaker',off?.07:.04)}
  else if(profile==='balalaika'||profile==='mandolin'){
   [0,.055,.11].forEach(d=>pluck(freq*2,start+d,.2,5200,.42));
   if(beat)strum(root*2,start,.12,4600)}
  else if(profile==='gamelan'||profile==='santur'){
   tone(freq*(profile==='gamelan'?1:2),start,
    profile==='gamelan'?1.5:.72,{vol:.27,cutoff:6800,echo:true,
     tremolo:profile==='santur'?17:0,
     harmonics:[[1,1,'sine'],[2.76,.42,'sine'],
     [5.4,.18,'sine'],[8.9,.06,'sine']]});
   if(i%16===0)tone(root/2,start,2.6,{vol:.28,cutoff:1600,
    harmonics:[[1,1,'sine'],[1.48,.4,'sine'],[2.09,.2,'sine']]})}
  else if(profile==='danbau'){
   tone(freq,start,step*2.4,{vol:.3,cutoff:2400,vibrato:5.2,
    bend:i%4===2?1.12:.97,attack:.06,sustain:true,
    harmonics:[[1,1,'sine'],[2,.22,'triangle'],[3,.07,'sine']]});
   if(beat)pluck(root*2,start,.13,2600,.7)}
  else if(profile==='xylophone'||profile==='ranat'){
   tone(freq,start,profile==='ranat'?.34:.5,{vol:.32,cutoff:5600,
    harmonics:[[1,1,'sine'],[3.9,.34,'sine'],[9.2,.08,'sine']]});
   noise(start,.025,.06,'highpass',7000)}
  else if(profile==='gayageum'){
   pluck(freq,start,.36,3300,1.25,1.035);
   if(beat)pluck(root,start,.18,2600,1.4)}
  else if(profile==='fiddle'){
   tone(freq,start,step*1.9,{vol:.27,cutoff:3300,vibrato:5.6,
    attack:.07,sustain:true,harmonics:[[1,1,'sawtooth'],
    [2,.34,'sawtooth'],[3,.12,'sine']]});
   if(beat)tone(root*2,start,step*3.8,{vol:.1,cutoff:2200,
    harmonics:[[1,1,'sawtooth'],[2,.2,'sine']]})}
  else if(profile==='ektara'){
   pluck(scale[0]*(i%4===2?1.5:1),start,.36,3000,.55);
   drum(start,'shaker',off?.06:.035);
   if(beat)drum(start,'frame',.1)}
  else pluck(freq,start,.32,3600,.8);
 }
 if(label)label.textContent=
  'Now playing: '+spec[0]+' - '+spec[1]+
  ' (original royalty-free instrumental)';
 musicTimer=setTimeout(()=>{stopMusic();
  if(label)label.textContent=''},((seconds||13.2)+.8)*1000);
}

 window.anniePlayMusic=playMusic;
 const musicBtn=document.getElementById('music-shuffle');
 if(musicBtn)musicBtn.onclick=()=>playMusic();
 document.addEventListener('click',e=>{
  if(e.target.id==='mute-btn')setTimeout(()=>{if(window.annieIsMuted?window.annieIsMuted():(typeof annieMuted!=='undefined'&&annieMuted))stopMusic()},80);
  const door=e.target.closest?e.target.closest('.door'):null;if(!door)return;
  const label=door.getAttribute('aria-label')||'';
  const d=(typeof LOBBY_DOORS!=='undefined'?LOBBY_DOORS:[]).find(x=>label.startsWith(x.language+' door'));
  if(!d)return;selectedKey=d.language_key;window.__annieSelectedKey=d.language_key;stopMusic();
  const np=document.getElementById('now-playing');if(np)np.textContent='';
  setTimeout(()=>{
   const reveal=document.getElementById('kira-reveal');if(!reveal)return;
   reveal.classList.add('show');
   const pet=document.getElementById('kira-pet'),art=document.getElementById('kira-reveal-art');
   const outfits103=window.KIRA_OUTFITS||(typeof KIRA_OUTFITS!=='undefined'?KIRA_OUTFITS:[]);const outfit0=outfits103.find(x=>x.language_key===d.language_key);
   const svg103=window.kiraSVG||(typeof kiraSVG==='function'?kiraSVG:null);if(art)art.innerHTML=(outfit0&&svg103)?svg103(outfit0):(pet?pet.innerHTML:'');
   if(pet){pet.style.display='block';pet.style.visibility='visible'}
   reveal.scrollIntoView({behavior:'smooth',block:'nearest'});
   const outfit=outfits103.find(x=>x.language_key===d.language_key);
   document.getElementById('kira-reveal-title').textContent='Kira in '+(outfit?outfit.place:d.example_cities)+'!';
   document.getElementById('kira-reveal-text').textContent=outfit?
    'Look! Kira is wearing clothes from '+outfit.place+' today! She has '+outfit.outfit+'.':
    'Kira is ready to explore with you!';
   if(musicBtn)musicBtn.style.display=MUSIC[selectedKey]?'':'none';
  },180);
 },true);


  window.annieRevealKira=function(d){
   selectedKey=d.language_key;window.__annieSelectedKey=d.language_key;
   const reveal=document.getElementById('kira-reveal');
   const outfits=window.KIRA_OUTFITS||[];
   const outfit=outfits.find(x=>x.language_key===d.language_key);
   const svgFn=window.kiraSVG;
   const art=document.getElementById('kira-reveal-art');
   if(reveal)reveal.classList.add('show');
   if(art&&outfit&&svgFn)art.innerHTML=svgFn(outfit);
   const pet=document.getElementById('kira-pet');
   if(pet){pet.style.display='block';pet.style.visibility='visible';
    pet.classList.remove('kira-run');void pet.offsetWidth;
    pet.classList.add('kira-run')}
   const title=document.getElementById('kira-reveal-title');
   const text=document.getElementById('kira-reveal-text');
   if(title)title.textContent='Kira in '+(outfit?outfit.place:d.example_cities)+'!';
   if(text)text.textContent=outfit?
    'Look! Kira is wearing clothes from '+outfit.place+
    ' today! She has '+outfit.outfit+'.':
    'Kira is ready to explore with you!';
   if(musicBtn)musicBtn.style.display=MUSIC[selectedKey]?'':'none';
   if(window.kiraDress)window.kiraDress(d.language_key,false);
  };
  // Paint Kira in the reveal on first load, never a blank box.
  setTimeout(()=>{
   const outfits=window.KIRA_OUTFITS||[];
   const art=document.getElementById('kira-reveal-art');
   if(art&&outfits.length&&window.kiraSVG&&!art.innerHTML)
    art.innerHTML=window.kiraSVG(outfits.find(
     x=>x.language_key==='english')||outfits[0]);
  },300);
 function isMusicRequest(s){return /^(?:\u266b\s*)?(?:please\s+)?(?:play|shuffle|hear|listen to|start)?\s*(?:some\s+|a\s+|the\s+|country\s+)?(?:music|song|clip)(?:\s+shuffle|\s+please)?[.!?]*$|^\u266b shuffle$|^shuffle$/i.test(String(s||'').trim())}
 document.addEventListener('submit',e=>{
  const inp=e.target.querySelector?e.target.querySelector('#message,#t,input[type="text"],input:not([type])'):null;
  if(inp&&isMusicRequest(inp.value)){e.preventDefault();e.stopImmediatePropagation();
   inp.value='';if(window.annieMarkInteracted)window.annieMarkInteracted();playMusic()}},true);
 document.addEventListener('click',e=>{
  const b=e.target.closest?e.target.closest('button'):null;
  if(b&&b.id!=='music-shuffle'&&isMusicRequest(b.textContent)){
   e.preventDefault();e.stopImmediatePropagation();if(window.annieMarkInteracted)window.annieMarkInteracted();playMusic()}},true);

  /* Annie v1.0.3: For Parents Q&A, legal disclaimer, copyright. */
  const qaStyle=document.createElement('style');
  qaStyle.textContent=
   '#qa-btn{background:#241b4d!important;color:#ffd95e!important}'+
   '#annie-qa{display:none;margin:12px 0;padding:16px;border-radius:20px;'+
   'background:#fff;color:#241b4d;text-align:left}'+
   '#annie-qa.open{display:block}#annie-qa h3{margin:0 0 8px}'+
   '#annie-qa details{border-top:1px solid #ddd5ff;padding:8px 0}'+
   '#annie-qa summary{font-weight:900;cursor:pointer}'+
   '#annie-qa p{margin:6px 0;line-height:1.5}'+
   '.door.opening{transform:perspective(500px) rotateY(-38deg) scale(1.05);'+
   'transition:transform .6s ease;outline:4px solid #ffd95e}'+
   '#annie-copyright{padding:14px 16px;text-align:center;font-weight:800;'+
   'color:#241b4d;background:#fff3bf}'+
   '#chat-toggle button[aria-pressed="true"]{background:#241b4d;color:#ffd95e}';
  document.head.appendChild(qaStyle);
  const QA=[
   ['Is Annie safe to use?',
    'Yes. Annie does not ask for a name or personal information, does not remember students between chats, and works offline. Badges and food stickers stay on this device only and can be cleared in Teacher Mode.'],
   ['Is Annie Indigo 100% offline?',
    'Yes! Annie Indigo works with no internet. All lessons, voices, music, and Kira are inside the app. Perfect for school, travel, or anywhere.'],
   ['Where can I find more courses and activities?',
    'Visit all Indigo Creations courses here: https://beacons.ai/lotusindigo13 For our STEEL WHEEL course: https://shop.beacons.ai/lotusindigo13/73544037-0b72-49f2-acec-46946bb36536'],
   ['What ages is Annie Indigo for?',
    'Annie is designed for K-6 students. Language and STEM lessons are made to be simple, fun, and engaging for young learners.'],
   ['Do you remember my child between chats?',
    "No. For your child's privacy and safety, Annie does not remember students between chats. Badges and stamps live in this chat only."],
   ['How do badges and stamps work?',
    'Kira awards badges and city stamps when your child completes a lesson or door. They are a fun way to track progress and celebrate learning!'],
   ['What is the difference between STEM and STEAM?',
    'STEM = Science, Technology, Engineering, Math. STEAM = STEM + Arts. Annie teaches both!'],
   ["Can I change Annie's voice or language?",
    'Yes! Annie speaks in 27 dual languages. The default voice is a cute, welcoming female voice. You can switch languages anytime with the "Language" button.'],
   ['Is there music in the app?',
    'Yes! Use the "♫ Shuffle" button on each country door to hear 10-15 seconds of original instrumental music from that country. All music is royalty-free and offline.'],
   ['What if I need help or have questions?',
    'Thank you for using Annie Indigo! For support and all courses visit: https://beacons.ai/lotusindigo13']];
  const qaPanel=document.createElement('section');
  qaPanel.id='annie-qa';qaPanel.setAttribute('aria-label','For Parents Q and A');
  qaPanel.innerHTML='<h3>For Parents: Q&amp;A</h3>'+QA.map(q=>
   '<details><summary></summary><p></p></details>').join('')+
   '<p><strong>LEGAL DISCLAIMER:</strong> Annie Indigo is an educational tool created by Indigo Creations Worldwide™. Content is provided for learning purposes only. © 2026-2027 Indigo Creations Worldwide™. All Rights Reserved.</p>';
  [...qaPanel.querySelectorAll('details')].forEach((d,i)=>{
   d.querySelector('summary').textContent=QA[i][0];
   d.querySelector('p').textContent=QA[i][1]});
  const lobbyEl=document.querySelector('.lobby');
  if(lobbyEl)lobbyEl.appendChild(qaPanel);
  const qaBtn=document.createElement('button');
  qaBtn.type='button';qaBtn.id='qa-btn';qaBtn.textContent='For Parents Q&A';
  qaBtn.setAttribute('aria-expanded','false');
  qaBtn.onclick=()=>{const open=qaPanel.classList.toggle('open');
   qaBtn.setAttribute('aria-expanded',open?'true':'false');
   if(open)qaPanel.scrollIntoView({behavior:'smooth',block:'nearest'})};
  const lobbyNav=document.querySelector('.lobby-nav');
  if(lobbyNav)lobbyNav.appendChild(qaBtn);
  else if(lobbyEl)lobbyEl.appendChild(qaBtn);
  const footer=document.createElement('footer');
  footer.id='annie-copyright';
  footer.textContent='© 2026-2027 Indigo Creations Worldwide™. All Rights Reserved.';
  const mainEl=document.querySelector('main')||document.body;
  mainEl.appendChild(footer);
 const marker=document.createElement('span');marker.dataset.version='annie-v103';marker.id='annie-polish';marker.hidden=true;document.body.appendChild(marker);
})();

/* Annie v1.0.4: yes opens the pending door at the top of the
   page. Reveal Kira in that outfit, mark the door visited,
   pulse Shuffle, and scroll to the top. The lesson text itself
   already arrived in chat, so nothing is sent twice. */
(function annieV104(){
 const style=document.createElement('style');
 style.textContent='@keyframes shufflePulse{0%,100%{box-shadow:0 0 0 0 #ffd95e00}50%{box-shadow:0 0 0 8px #ffd95eaa}}'+
  '#music-shuffle.shuffle-pulse{animation:shufflePulse .85s ease-in-out 3;outline:3px solid #ffd95e}';
 if(document.head)document.head.appendChild(style);
 window.annieRevealDoor=function(key){
  const doors=window.LOBBY_DOORS||[];
  const d=doors.find(x=>x.language_key===key||
   x.language_key===String(key||'').replace(/ /g,'-'));
  if(!d)return;
  window.__annieSelectedKey=d.language_key;
  document.querySelectorAll('.door').forEach(el=>{
   el.classList.toggle('opening',
    (el.getAttribute('aria-label')||'').startsWith(d.language+' door'))});
  if(window.annieRevealKira)window.annieRevealKira(d);
  try{
   if(typeof visited!=='undefined'&&!visited.includes(d.id)){
    visited.push(d.id);
    sessionStorage.setItem('annie-doors',JSON.stringify(visited))}
   const kl=document.getElementById('kira-line');
   if(kl)kl.textContent='Kira: STAMP TIME energy! '+d.language+
    ' door, '+d.example_cities+'.';
   if(typeof updateProgress==='function')updateProgress();
   if(typeof renderDoorsKeep==='function')renderDoorsKeep();
  }catch(e){}
  const mb=document.getElementById('music-shuffle');
  if(mb){mb.classList.add('shuffle-pulse');
   setTimeout(()=>mb.classList.remove('shuffle-pulse'),2700)}
  window.scrollTo({top:0,behavior:'smooth'});
 };
 const marker=document.createElement('span');
 marker.dataset.version='annie-v104';marker.id='annie-v104';
 marker.hidden=true;if(document.body&&document.body.appendChild)document.body.appendChild(marker);
})();

/* Annie v1.0.8: ten minute reward, full screen. Gentle,
   never a hard shutoff. Stamp collection stays on device. */
(function annieV108Reward(){
 if(!document.body||document.getElementById('annie-v108'))return;
 const style=document.createElement('style');
 style.textContent=
  '#annie-break-reward{position:fixed;inset:0;z-index:9999;display:none;'+
  'align-items:center;justify-content:center;padding:20px;box-sizing:border-box;'+
  'background:radial-gradient(circle at 50% 20%,#ffe9a8,#7b5cff 55%,#241b4d);color:#fff;text-align:center}'+
  '#annie-break-reward.show{display:flex}'+
  '#annie-break-reward .card{max-width:680px;width:100%}'+
  '#annie-break-reward h2{font-size:clamp(2rem,7vw,4rem);margin:.1em 0}'+
  '#annie-break-reward p{font-size:clamp(1.1rem,3.5vw,1.6rem);line-height:1.45}'+
  '#annie-break-stamps{display:flex;gap:10px;justify-content:center;flex-wrap:wrap;margin:18px 0}'+
  '#annie-break-stamps span{background:#fff;color:#241b4d;border:3px solid #f2b705;'+
  'border-radius:999px;padding:10px 16px;font-weight:900}'+
  '#annie-break-reward .row{display:flex;gap:10px;justify-content:center;flex-wrap:wrap}'+
  '#annie-break-reward button{font:inherit;font-weight:900;border:0;border-radius:999px;'+
  'padding:15px 22px;background:#ffd95e;color:#241b4d;cursor:pointer;min-height:56px}';
 if(document.head)document.head.appendChild(style);
 const box=document.createElement('div');
 box.id='annie-break-reward';box.setAttribute('role','dialog');
 box.setAttribute('aria-label','Break badge reward');
 box.innerHTML='<div class="card"><div style="font-size:4rem">★</div>'+
  '<h2>STAMP TIME!</h2><p>You earned a break badge! 💛</p>'+
  '<p id="annie-break-next">Come back and visit later.</p>'+
  '<p>Kira will be waiting!</p><div id="annie-break-stamps"></div>'+
  '<div class="row"><button type="button">Keep going</button>'+
  '<button type="button">Save and pause</button>'+
  '<button type="button">Wrap up</button></div></div>';
 document.body.appendChild(box);
 const marker=document.createElement('span');
 marker.id='annie-v108';marker.dataset.version='annie-v108';
 marker.hidden=true;document.body.appendChild(marker);
 let shownFor='';
 const pretty=k=>k==='break'?'★ Break Badge':
  '★ '+String(k).replace(/-/g,' ').replace(/\b\w/g,c=>c.toUpperCase());
 const show=text=>{
  const m=String(text||'').match(/Come back and visit (.+?) later/);
  const next=m?m[1]:'another country';
  const key=next+'|'+String(text).length;
  if(shownFor===key&&box.classList.contains('show'))return;
  shownFor=key;
  document.getElementById('annie-break-next').textContent=
   'Come back and visit '+next+' later.';
  let badges=[];try{badges=JSON.parse(
   localStorage.getItem('kira-badges-v1')||'[]')}catch(e){}
  if(!badges.includes('break'))badges.push('break');
  document.getElementById('annie-break-stamps').innerHTML=
   badges.map(k=>'<span>'+pretty(k)+'</span>').join('');
  box.classList.add('show')};
 box.querySelectorAll('button').forEach(b=>{b.onclick=()=>{
  box.classList.remove('show');shownFor='';
  const label=b.textContent.trim();
  if(window.annieSendMessage)window.annieSendMessage(label);
  else if(typeof sendMessage==='function')sendMessage(label);
  else if(typeof send==='function')send(label)}});
 if(window.MutationObserver){
  new MutationObserver(muts=>{muts.forEach(m=>{
   m.addedNodes&&m.addedNodes.forEach(n=>{
    const t=n.textContent||'';
    if(/earned a break badge/i.test(t))show(t)})})})
   .observe(document.body,{childList:true,subtree:true})}
 window.annieBreakReward=show;
})();

/* Annie v1.0.10: Feed Kira, sticker book, stamp cutoff fix,
   door lesson first, Music Shuffle plays, send never sticks. */
(function annieV110(){
 if(!document.body||document.getElementById('annie-v110'))return;
 const FOODS={
 english:['the USA','Chicago deep dish pizza','🍕'],spanish:['Mexico','taco','🌮'],
 japanese:['Japan','onigiri rice ball','🍙'],hindi:['India','samosa','🥟'],
 french:['France','croissant','🥐'],mandarin:['China','rice bowl','🍚'],
 arabic:['Egypt','falafel','🧆'],portuguese:['Brazil','pão de queijo cheese bread','🧀'],
 russian:['Russia','blini pancakes','🥞'],'bahasa-indonesia':['Indonesia','satay skewers','🍢'],
 vietnamese:['Vietnam','phở noodle soup','🍜'],german:['Germany','pretzel','🥨'],
 korean:['Korea','bibimbap rice bowl','🍲'],italian:['Italy','pasta','🍝'],
 tamil:['India','dosa','🫓'],thai:['Thailand','mango sticky rice','🥭'],
 gujarati:['India','dhokla','🍰'],polish:['Poland','pierogi dumplings','🥟'],
 ukrainian:['Ukraine','varenyky dumplings','🥟'],persian:['Iran','pomegranate','🍎'],
 turkish:['Turkey','Turkish delight','🍬'],telugu:['India','biryani','🍛'],
 marathi:['India','vada pav','🍔'],bengali:['Bangladesh','mishti doi sweet yogurt','🍮'],
 urdu:['Pakistan','kebab','🍢'],somali:['Somalia','canjeero pancake','🥞'],
 latin:['Italy','focaccia bread','🍞']};
 const style=document.createElement('style');style.textContent=
 '#annie-break-reward{overflow-y:auto!important;align-items:flex-start!important;padding:max(16px,env(safe-area-inset-top)) 16px max(24px,env(safe-area-inset-bottom))!important}'+
 '#annie-break-reward .card{margin:auto;max-height:calc(100dvh - 40px);overflow-y:auto;padding-bottom:18px}'+
 '#kira-badge-popup{top:max(12px,env(safe-area-inset-top))!important;max-height:calc(100dvh - 32px);overflow-y:auto}'+
 '#log{padding-bottom:190px!important}'+
 '#kira-feed-panel{display:none;margin:12px 0;padding:14px;border-radius:20px;background:#fff;color:#241b4d;border:3px solid #ffd95e}'+
 '#kira-feed-panel.open{display:block}.food-doors{display:flex;gap:10px;flex-wrap:wrap;margin:10px 0}'+
 '.food-door{flex:1;min-width:130px;min-height:118px;border-radius:52px 52px 16px 16px;border:3px solid #f2b705;background:linear-gradient(#7b5cff,#241b4d);color:#fff;font:inherit;font-weight:900;cursor:pointer;box-shadow:0 0 18px #ffd95e,0 8px 18px #0006;padding:12px}'+
 '.food-door .food-emoji{display:block;font-size:2.6rem}.food-door:hover{transform:translateY(-3px)}'+
 '#kira-feed-actions{display:none;gap:10px;flex-wrap:wrap;margin-top:10px}#kira-feed-actions.show{display:flex}'+
 '#kira-feed-actions button,#feed-kira-btn,#dance-kira-btn{font:inherit;font-weight:900;border:0;border-radius:999px;padding:12px 18px;background:#f2b705;color:#241b4d;cursor:pointer;min-height:50px}'+
 '#kira-color{display:none;margin-top:12px}#kira-color.show{display:block}#kira-color canvas{background:#fff;border:3px solid #7b5cff;border-radius:16px;max-width:100%;touch-action:none}'+
 '.kira-palette button{width:42px;height:42px;border-radius:50%;border:3px solid #241b4d;margin:4px;cursor:pointer}'+
 '#kira-sticker-book{font-weight:800;line-height:1.5}.kira-yum{animation:kira-jump .55s ease-in-out 3}';
 document.head.appendChild(style);
 const reveal=document.getElementById('kira-reveal');
 const panel=document.createElement('section');panel.id='kira-feed-panel';
 panel.setAttribute('aria-live','polite');
 panel.innerHTML='<h3>Kira is hungry! Pick a glowing food door.</h3>'+
  '<p id="kira-feed-text">What country food can we feed Kira today?</p>'+
  '<div class="food-doors" id="food-doors"></div>'+
  '<div id="kira-feed-actions"><button type="button" id="hear-food-music">Hear Food Music</button>'+
  '<button type="button" id="color-food">Color the Food</button>'+
  '<button type="button" id="get-sticker">Get Sticker</button></div>'+
  '<div id="kira-color"><p>Color the food plate!</p><canvas id="kira-canvas" width="300" height="200"></canvas>'+
  '<div class="kira-palette"></div></div><p id="kira-sticker-book"></p>';
 if(reveal)reveal.after(panel);else document.body.appendChild(panel);
 let currentFood=null,currentKey='english';
 const stickers=()=>{try{return JSON.parse(localStorage.getItem('kira-food-stickers-v1')||'[]')}catch(e){return[]}};
 const paintBook=()=>{const el=document.getElementById('kira-sticker-book');
  const s=stickers();el.textContent=s.length?
   'Sticker book: '+s.join(' · '):'Sticker book: no food stickers yet. Feed Kira to earn one!'};
 const petJump=()=>{const pet=document.getElementById('kira-pet');
  if(pet){pet.classList.remove('kira-jump','kira-yum');void pet.offsetWidth;
   pet.classList.add('kira-jump','kira-yum')}};
 const playFood=()=>{if(!currentFood)return;
  window.__annieSelectedKey=currentKey;
  if(window.anniePlayMusic)window.anniePlayMusic(5);
  const np=document.getElementById('now-playing');
  if(np)np.textContent='Now playing: '+currentFood[0]+' food music for 5 seconds'};
 const showActions=()=>document.getElementById('kira-feed-actions').classList.add('show');
 const choose=(key)=>{
  currentKey=key;currentFood=FOODS[key];
  document.getElementById('kira-feed-text').textContent=
   'Yum yum yum! Kira ate the '+currentFood[2]+' '+currentFood[1]+
   ' from '+currentFood[0]+'. Her tail is wagging! Listen to the '+
   currentFood[0]+' sound for 5 seconds.';
  petJump();playFood();
  document.getElementById('kira-feed-actions').classList.remove('show');
  setTimeout(showActions,5200)};
 const openFeed=()=>{
  panel.classList.add('open');paintBook();
  const selected=(window.__annieSelectedKey||'english');
  const keys=Object.keys(FOODS).filter(k=>k!==selected);
  const picks=[selected];
  while(picks.length<3)picks.push(keys.splice(Math.floor(Math.random()*keys.length),1)[0]);
  const box=document.getElementById('food-doors');box.innerHTML='';
  picks.forEach(key=>{const f=FOODS[key];const b=document.createElement('button');
   b.type='button';b.className='food-door';
   b.innerHTML='<span class="food-emoji"></span><span></span>';
   b.children[0].textContent=f[2];
   b.children[1].textContent=f[1]+' · '+f[0];
   b.onclick=()=>choose(key);box.appendChild(b)});
  panel.scrollIntoView({behavior:'smooth',block:'nearest'})};
 window.annieFeedKira=openFeed;
 if(reveal&&!document.getElementById('feed-kira-btn')){
  const feed=document.createElement('button');feed.type='button';
  feed.id='feed-kira-btn';feed.textContent='Feed Kira';
  feed.onclick=openFeed;reveal.appendChild(feed);
  const dance=document.createElement('button');dance.type='button';
  dance.id='dance-kira-btn';dance.textContent='Dance with Kira';
  dance.onclick=()=>{petJump();
   const kl=document.getElementById('kira-line');
   if(kl)kl.textContent='Kira: Dance time! Wiggle, clap, spin!';
   if(window.anniePlayMusic)window.anniePlayMusic()};
  reveal.appendChild(dance)}
 document.getElementById('hear-food-music').onclick=playFood;
 document.getElementById('get-sticker').onclick=()=>{
  if(!currentFood)return;
  const label=currentFood[2]+' '+currentFood[0]+' '+currentFood[1]+' sticker';
  const s=stickers();if(!s.includes(label)){s.push(label);
   try{localStorage.setItem('kira-food-stickers-v1',JSON.stringify(s))}catch(e){}}
  document.getElementById('kira-feed-text').textContent=
   'Sticker earned! '+label+' is in your sticker book on this device. Let your Talents Shine!';
  paintBook();petJump()};
 const canvas=document.getElementById('kira-canvas');
 const ctx=canvas.getContext('2d');let paintColor='#ff80ab',drawing=false;
 const drawPlate=()=>{ctx.clearRect(0,0,300,200);ctx.fillStyle='#fff3bf';
  ctx.beginPath();ctx.arc(150,100,78,0,7);ctx.fill();
  ctx.strokeStyle='#7b5cff';ctx.lineWidth=6;ctx.stroke();
  ctx.font='64px serif';ctx.textAlign='center';
  ctx.fillText(currentFood?currentFood[2]:'🍽️',150,122)};
 document.getElementById('color-food').onclick=()=>{
  document.getElementById('kira-color').classList.add('show');drawPlate()};
 const palette=panel.querySelector('.kira-palette');
 ['#ff80ab','#ffd95e','#7ee08a','#64b5f6','#ba68c8','#ff7043'].forEach(c=>{
  const b=document.createElement('button');b.type='button';
  b.style.background=c;b.setAttribute('aria-label','Paint '+c);
  b.onclick=()=>paintColor=c;palette.appendChild(b)});
 const pos=e=>{const r=canvas.getBoundingClientRect();
  return [(e.clientX-r.left)*300/r.width,(e.clientY-r.top)*200/r.height]};
 canvas.addEventListener('pointerdown',e=>{drawing=true;
  const p=pos(e);ctx.fillStyle=paintColor;ctx.beginPath();
  ctx.arc(p[0],p[1],10,0,7);ctx.fill()});
 canvas.addEventListener('pointermove',e=>{if(!drawing)return;
  const p=pos(e);ctx.fillStyle=paintColor;ctx.beginPath();
  ctx.arc(p[0],p[1],10,0,7);ctx.fill()});
 canvas.addEventListener('pointerup',()=>drawing=false);
 const teacher=document.getElementById('teacher-panel');
 if(teacher&&!document.getElementById('clear-stickers')){
  const clear=document.createElement('button');clear.type='button';
  clear.id='clear-stickers';clear.textContent='Clear food stickers';
  clear.onclick=()=>{try{localStorage.removeItem('kira-food-stickers-v1')}catch(e){}
   paintBook()};teacher.appendChild(clear)}
 document.addEventListener('click',e=>{
  const b=e.target.closest?e.target.closest('button'):null;if(!b)return;
  const label=(b.textContent||'').trim();
  if(label.startsWith('Feed Kira')&&b.id!=='feed-kira-btn'){
   e.preventDefault();e.stopImmediatePropagation();openFeed()}
  if(label==='For Parents Q&A'&&b.id!=='qa-btn'){
   e.preventDefault();e.stopImmediatePropagation();
   const qa=document.getElementById('qa-btn');if(qa)qa.click();
   const p=document.getElementById('annie-qa');
   if(p)p.scrollIntoView({behavior:'smooth'})}},true);
 paintBook();
 const marker=document.createElement('span');marker.id='annie-v110';
 marker.dataset.version='annie-v110';marker.textContent='Annie v1.0.10';
 marker.style.cssText='display:block;text-align:center;font-size:12px;opacity:.65;padding:6px';
 document.body.appendChild(marker);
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
                       "stem_language",
                       "stem_menu_options", "stem_saved_path", "stem_saved_stack",
                       "stem_saved_language",
                       "started", "warned", "pending_translation",
                       "last_phrase", "last_phrase_english",
                       "demo_mode", "wrap_pending", "paused",
                       "resume_available", "culture_progress",
                       "culture_badges", "culture_game",
                       "culture_build", "culture_play",
                       "culture_last_game", "culture_last_country",
                       "culture_game_offer", "culture_language", "mystery_door", "kindness_quest", "mystery_stamps", "kindness_badge", "mystery_count",
                       "culture_quirk_offer", "city_progress",
                       "city_badges", "city_pending", "city_last",
                       "kira_stamps", "kira_mission",
                       "kira_mission_count",
                       "pending_door_offer",
                       "pending_city_story",
                       "pending_story_next", "break_badge",
                       "timer_next_country")},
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
            "stem_language": (data.get("stem_language")
                              if data.get("stem_language")
                              in STEEL_LANGUAGES else None),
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
                "language": x.get("language"),
                "stem_language": (x.get("stem_language")
                                  if x.get("stem_language")
                                  in STEEL_LANGUAGES else None)}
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
            "culture_progress": {
                key: max(0, min(3, int(value)))
                for key, value in (
                    data.get("culture_progress") or {}).items()
                if key in CULTURE_COUNTRIES
                and isinstance(value, (int, float))}
            if isinstance(data.get("culture_progress"), dict) else {},
            "culture_badges": [
                key for key in (data.get("culture_badges") or [])
                if key in CULTURE_COUNTRIES][:40]
            if isinstance(data.get("culture_badges"), list) else [],
            "culture_game": (
                {"country": data["culture_game"]["country"],
                 "lie_index": int(data["culture_game"].get(
                     "lie_index", 0))}
                if isinstance(data.get("culture_game"), dict)
                and data["culture_game"].get("country")
                in CULTURE_COUNTRIES else None),
            "culture_build": (
                {"country": data["culture_build"]["country"],
                 "step": max(1, min(2, int(
                     data["culture_build"].get("step", 1))))}
                if isinstance(data.get("culture_build"), dict)
                and data["culture_build"].get("country")
                in CULTURE_COUNTRIES else None),
            "culture_play": (
                {"kind": data["culture_play"]["kind"],
                 "country": data["culture_play"]["country"],
                 "turn": max(1, min(3, int(
                     data["culture_play"].get("turn", 1))))}
                if isinstance(data.get("culture_play"), dict)
                and data["culture_play"].get("country")
                in CULTURE_COUNTRIES
                and data["culture_play"].get("kind") in (
                    "act", "onigiri", "music") else None),
            "culture_last_game": (
                {"kind": data["culture_last_game"]["kind"],
                 "country": data["culture_last_game"]["country"],
                 "turn": 1}
                if isinstance(data.get("culture_last_game"), dict)
                and data["culture_last_game"].get("country")
                in CULTURE_COUNTRIES
                and data["culture_last_game"].get("kind") in (
                    "act", "onigiri", "music", "two_truths")
                else None),
            "culture_last_country": (
                data.get("culture_last_country")
                if data.get("culture_last_country")
                in CULTURE_COUNTRIES else None),
            "culture_game_offer": (
                data.get("culture_game_offer")
                if data.get("culture_game_offer")
                in CULTURE_COUNTRIES
                or data.get("culture_game_offer") == "menu"
                else None),
            "culture_quirk_offer": (
                data.get("culture_quirk_offer")
                if data.get("culture_quirk_offer")
                == "sing_brazil" else None),
            "city_progress": {
                key: {
                    "visit": max(0, min(3, int(value.get("visit", 0))))
                    if isinstance(value.get("visit", 0), (int, float)) else 0,
                    "play": bool(value.get("play")),
                    "create": bool(value.get("create")),
                }
                for key, value in (
                    data.get("city_progress") or {}).items()
                if key in CULTURE_CITIES and isinstance(value, dict)}
            if isinstance(data.get("city_progress"), dict) else {},
            "city_badges": [
                key for key in (data.get("city_badges") or [])
                if key in CULTURE_CITIES][:40]
            if isinstance(data.get("city_badges"), list) else [],
            "city_pending": (
                {"city": data["city_pending"]["city"],
                 "stage": data["city_pending"]["stage"],
                 "turn": max(1, min(2, int(
                     data["city_pending"].get("turn", 1))))}
                if isinstance(data.get("city_pending"), dict)
                and data["city_pending"].get("city") in CULTURE_CITIES
                and data["city_pending"].get("stage") in (
                    "play_offer", "create_offer", "play", "create")
                else None),
            "city_last": (
                data.get("city_last")
                if data.get("city_last") in CULTURE_CITIES else None),
            "culture_language": (
                data.get("culture_language")
                if data.get("culture_language")
                in STEEL_LANGUAGES else None),
            "mystery_door": (
                {"city": data["mystery_door"]["city"],
                 "turn": max(1, min(3, int(
                     data["mystery_door"].get("turn", 1))))}
                if isinstance(data.get("mystery_door"), dict)
                and data["mystery_door"].get("city")
                in CULTURE_CITIES else None),
            "kindness_quest": (
                {"turn": max(1, min(3, int(
                    data["kindness_quest"].get("turn", 1))))}
                if isinstance(data.get("kindness_quest"), dict)
                else None),
            "mystery_stamps": [
                key for key in (data.get("mystery_stamps") or [])
                if key in CULTURE_CITIES][:40]
            if isinstance(data.get("mystery_stamps"), list) else [],
            "kindness_badge": bool(data.get("kindness_badge")),
            "mystery_count": (
                max(0, int(data.get("mystery_count")))
                if isinstance(data.get("mystery_count"),
                              (int, float)) else 0),
            "kira_stamps": [
                code for code in (data.get("kira_stamps") or [])
                if isinstance(code, str)
                and re.match(r"^(?:city|language|build|kindness):"
                             r"[a-z0-9_ -]{1,48}$", code)][:64]
            if isinstance(data.get("kira_stamps"), list) else [],
            "kira_mission": (
                {"city": data["kira_mission"]["city"],
                 "action": max(0, min(11, int(
                     data["kira_mission"].get("action", 0))))}
                if isinstance(data.get("kira_mission"), dict)
                and data["kira_mission"].get("city")
                in CULTURE_CITIES else None),
            "kira_mission_count": (
                max(0, int(data.get("kira_mission_count")))
                if isinstance(data.get("kira_mission_count"),
                              (int, float)) else 0),
            "pending_door_offer": (
                data.get("pending_door_offer")
                if data.get("pending_door_offer")
                in STEEL_LANGUAGES else None),
            "pending_city_story": (
                data.get("pending_city_story")
                if data.get("pending_city_story")
                in CULTURE_CITIES else None),
            "pending_story_next": (
                data.get("pending_story_next")
                if data.get("pending_story_next")
                in DOOR_STORY_CITY else None),
            "break_badge": bool(data.get("break_badge")),
            "timer_next_country": (
                data.get("timer_next_country")
                if data.get("timer_next_country")
                in set(DOOR_MUSIC_COUNTRY.values()) else None),
        }
    except Exception:
        return None


PRICING_ANSWER = (
    "The Indigo Creation Station Founding Lifetime Master Bundle is $997. "
    "STEEL WHEEL is $747 list, $597 founding, A.I. Student Academy Complete is $299, each grade band course is $113, Mega Bundle is $1,597 founding, Family is $297 founding, "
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

# STEM project language switching, Dec 20 2026. English is the
# default. The project itself switches language only when prompted
# in chat ("in japanese", "switch to spanish", "continue in
# french") or when the learner types in that language. Every
# project prompt then gives native script, pronunciation in
# English letters, and English meaning, for all 27 languages.
# Japanese stays pure hiragana. Mandarin keeps English syllables
# plus pinyin. Russian keeps English | Cyrillic | Pronunciation.
_PROJECT_MEANINGS = {
    "build": "Let's build together.",
    "predict": "Predict first: what will happen?",
    "test": "Test it gently. What did you notice?",
    "reflect": "What changed? Tell me.",
}
PROJECT_LANGUAGE_LINES = {
    "english": {
        "build": ("Let's build together.", "lets bild tuh-GETH-er"),
        "predict": ("Predict first: what will happen?", "pree-DIKT furst: wut wil HAP-en"),
        "test": ("Test it gently. What did you notice?", "test it JENT-lee. wut did yoo NOH-tis"),
        "reflect": ("What changed? Tell me.", "wut chaynj'd? tel mee"),
    },
    "spanish": {
        "build": ("Construyamos juntos.", "kohn-stroo-YAH-mohs HOON-tohs"),
        "predict": ("Predice primero: ¿qué pasará?", "preh-DEE-seh pree-MEH-roh: keh pah-sah-RAH"),
        "test": ("Pruébalo con cuidado. ¿Qué notaste?", "proo-EH-bah-loh kohn kwee-DAH-doh. keh noh-TAH-steh"),
        "reflect": ("¿Qué cambió? Cuéntame.", "keh kahm-BEE-oh? KWEN-tah-meh"),
    },
    "japanese": {
        "build": ("いっしょに つくりましょう。", "ees-shoh nee tsoo-koo-ree-mah-shoh."),
        "predict": ("まず よそうしましょう。なにが おこりますか。", "mah-zoo yoh-soh shee-mah-shoh. nah-nee gah oh-koh-ree-mahss kah."),
        "test": ("そっと ためしましょう。なにに きづきましたか。", "soht-toh tah-meh shee-mah-shoh. nah-nee nee kee-zoo-kee-mahsh-tah kah."),
        "reflect": ("なにが かわりましたか。おしえてください。", "nah-nee gah kah-wah-ree-mahsh-tah kah. oh-shee-eh-teh koo-dah-sai."),
    },
    "hindi": {
        "build": ("चलो साथ में बनाते हैं।", "chuh-LOH SAHTH meh buh-NAH-teh hehn"),
        "predict": ("पहले अनुमान लगाओ: क्या होगा?", "peh-LEH uh-noo-MAHN luh-GAH-oh: KYAH HOH-gah"),
        "test": ("धीरे से परखो। तुमने क्या देखा?", "DHEE-reh seh puh-RAH-khoh. TOOM-neh KYAH DEH-khah"),
        "reflect": ("क्या बदला? मुझे बताओ।", "KYAH BUD-lah? MOO-jheh buh-TAH-oh"),
    },
    "french": {
        "build": ("Construisons ensemble.", "kohn-stroo-ee-ZOHN ahn-SAHM-bluh"),
        "predict": ("Prédis d'abord : que va-t-il se passer ?", "preh-DEE dah-BOR: kuh vah-TEEL suh pah-SEH"),
        "test": ("Essaie doucement. Qu'as-tu remarqué ?", "eh-SEH doos-MAHN. kah-TYOO ruh-mar-KEH"),
        "reflect": ("Qu'est-ce qui a changé ? Dis-le-moi.", "kes-kee ah shahn-ZHEH? dee-luh-MWAH"),
    },
    "mandarin": {
        "build": ("我们一起建。", "woh-muhn ee-chee jee-EN (Wǒmen yìqǐ jiàn.)"),
        "predict": ("先猜一猜：会发生什么？", "shee-EN tsai ee tsai: hway fah-shung shuh-muh (Xiān cāi yì cāi: huì fāshēng shénme?)"),
        "test": ("轻轻试一试。你发现了什么？", "cheeng-cheeng shih ee shih. nee fah-shee-EN luh shuh-muh (Qīngqīng shì yí shì. Nǐ fāxiànle shénme?)"),
        "reflect": ("什么变了？告诉我。", "shuh-muh bee-EN luh? gow-soo woh (Shénme biànle? Gàosu wǒ.)"),
    },
    "arabic": {
        "build": ("لنبنِ معا.", "lin-BAH-nee MAH-ahn"),
        "predict": ("توقع أولا: ماذا سيحدث؟", "tah-WAH-kah AH-wah-lahn: MAH-zah sah-YAH-duth"),
        "test": ("جرب بلطف. ماذا لاحظت؟", "JAH-rib bee-LOOTF. MAH-zah LAH-hazt"),
        "reflect": ("ما الذي تغير؟ أخبرني.", "mah ah-LAH-zee tah-GHAH-yar? AKH-bir-nee"),
    },
    "portuguese": {
        "build": ("Vamos construir juntos.", "VAH-moosh kohn-stroo-EER ZHOON-toosh"),
        "predict": ("Preveja primeiro: o que vai acontecer?", "preh-VEH-zhah pree-MAY-roh: oo keh vy ah-kohn-teh-SEHR"),
        "test": ("Teste com cuidado. O que você notou?", "TESH-chee kohn kwee-DAH-doo. oo keh voh-SEH noh-TOH"),
        "reflect": ("O que mudou? Conte para mim.", "oo keh moo-DOH? KOHN-chee PAH-rah meeng"),
    },
    "russian": {
        "build": ("Давайте строить вместе.", "dah-VY-tee STROH-eet VMYES-teh"),
        "predict": ("Сначала предскажи: что произойдёт?", "snah-CHAH-lah pret-skah-ZHEE: shtoh pra-ee-zay-DYOT"),
        "test": ("Проверь осторожно. Что ты заметил?", "pra-VYEHR as-ta-ROZH-na. shtoh tih za-MYEH-teel"),
        "reflect": ("Что изменилось? Расскажи мне.", "shtoh ee-zee-MEE-ee-las? ras-skah-ZHEE mnyeh"),
    },
    "bahasa indonesia": {
        "build": ("Ayo membangun bersama.", "AH-yoh mem-BAH-ngoon ber-SAH-mah"),
        "predict": ("Tebak dulu: apa yang akan terjadi?", "teh-BAHK DOO-loo: AH-pah yahng AH-kahn ter-JAH-dee"),
        "test": ("Coba dengan lembut. Apa yang kamu lihat?", "CHOH-bah DUH-ngahn lem-BOOT. AH-pah yahng KAH-moo LEE-haht"),
        "reflect": ("Apa yang berubah? Ceritakan padaku.", "AH-pah yahng ber-oo-BAH? chuh-ree-TAH-kahn pah-DAH-koo"),
    },
    "vietnamese": {
        "build": ("Cùng xây dựng nhé.", "koong sai YOONG nyeh"),
        "predict": ("Đoán trước: điều gì sẽ xảy ra?", "dwahn tru-UK: dee-oo yee seh sai rah"),
        "test": ("Thử nhẹ nhàng. Bạn nhận thấy gì?", "thuh nyeh NYAHNG. ban nyun thay yee"),
        "reflect": ("Điều gì đã thay đổi? Kể cho tôi nghe.", "dee-oo yee dah thai DOY? keh chaw toy ngeh"),
    },
    "german": {
        "build": ("Bauen wir zusammen.", "BOW-en veer tsoo-ZAH-men"),
        "predict": ("Rate zuerst: Was wird passieren?", "RAH-teh tsoo-EHRST: vahs veert pah-SEE-ren"),
        "test": ("Teste es vorsichtig. Was hast du bemerkt?", "TES-teh es FOR-zikh-tikh. vahs hahst doo beh-MEHRKT"),
        "reflect": ("Was hat sich verändert? Erzähl es mir.", "vahs haht zikh fehr-EN-dert? ehr-TSEHL es meer"),
    },
    "korean": {
        "build": ("함께 만들어요.", "HAHM-kkeh mahn-duh-ruh-yoh"),
        "predict": ("먼저 예상해요: 무슨 일이 일어날까요?", "MUHN-juh yeh-SAHNG-heh-yoh: MOO-sun EE-ree ee-ruh-NAHL-kkah-yoh"),
        "test": ("조심히 시험해요. 무엇을 보았나요?", "JOH-shee-mee shee-HUHM-heh-yoh. MOO-uh-sul boh-AHT-nah-yoh"),
        "reflect": ("무엇이 바뀌었나요? 말해 주세요.", "MOO-uh-shee bah-KKWEE-uh-nah-yoh? mahl-HEH joo-seh-yoh"),
    },
    "italian": {
        "build": ("Costruiamo insieme.", "koh-stroo-YAH-moh een-SYEH-meh"),
        "predict": ("Prevedi prima: cosa succederà?", "preh-VEH-dee PREE-mah: KOH-zah soo-cheh-deh-RAH"),
        "test": ("Provalo piano. Cosa hai notato?", "PROH-vah-loh PYAH-noh. KOH-zah ai noh-TAH-toh"),
        "reflect": ("Cosa è cambiato? Raccontami.", "KOH-zah eh kahm-BYAH-toh? rah-KOHN-tah-mee"),
    },
    "tamil": {
        "build": ("சேர்ந்து கட்டுவோம்.", "SEHRN-dhoo KAHT-too-vohm"),
        "predict": ("முதலில் ஊகிக்கவும்: என்ன நடக்கும்?", "MOO-dhah-lil OO-geek-kah-voom: EN-nah nah-DAHK-koom"),
        "test": ("மெதுவாக சோதிக்கவும். என்ன கவனித்தீர்கள்?", "MEH-dhoo-vah-gah SOH-dheek-kah-voom. EN-nah gah-vah-NEET-theer-gahl"),
        "reflect": ("என்ன மாறியது? என்னிடம் சொல்லுங்கள்.", "EN-nah MAH-ree-yah-dhoo? EN-nee-dahm SOHL-loong-gahl"),
    },
    "thai": {
        "build": ("มาสร้างด้วยกัน.", "mah SAHNG doo-ay gahn"),
        "predict": ("เดาก่อน: จะเกิดอะไรขึ้น?", "dow GOHN: jah GUT ah-ry KUHN"),
        "test": ("ลองอย่างเบา ๆ คุณสังเกตเห็นอะไร?", "lohng yahng bow bow. koon SAHNG-get hen ah-ry"),
        "reflect": ("อะไรเปลี่ยนไป? เล่าให้ฉันฟัง.", "ah-ry PLEE-an py? low hy chahn fahng"),
    },
    "gujarati": {
        "build": ("ચાલો સાથે મળીને બનાવીએ.", "CHAH-loh SAH-theh muh-LEE-neh buh-NAH-vee-eh"),
        "predict": ("પહેલા અનુમાન કરો: શું થશે?", "peh-HEH-lah uh-noo-MAHN kuh-ROH: shoo THAH-sheh"),
        "test": ("હળવેથી ચકાસો. તમે શું જોયું?", "HAHL-veh-thee chuh-KAH-soh. tah-MEH shoo JOY-oo"),
        "reflect": ("શું બદલાયું? મને કહો.", "shoo BUD-lah-yoo? muh-NEH kuh-HOH"),
    },
    "polish": {
        "build": ("Budujmy razem.", "boo-DOOY-mih RAH-zem"),
        "predict": ("Najpierw zgadnij: co się stanie?", "NY-pyehrsh ZGAHD-neey: tsoh sheh STAH-nyeh"),
        "test": ("Sprawdź delikatnie. Co zauważyłeś?", "sprahvch deh-lee-KAHT-nyeh. tsoh zah-oo-vah-ZHIH-wesh"),
        "reflect": ("Co się zmieniło? Opowiedz mi.", "tsoh sheh zmyeh-NEE-woh? oh-POH-vyech mee"),
    },
    "ukrainian": {
        "build": ("Будуймо разом.", "boo-DOOY-moh RAH-zom"),
        "predict": ("Спочатку вгадай: що станеться?", "spo-CHAH-tkoo VHAD-ai: shcho STAH-net-sya"),
        "test": ("Перевір обережно. Що ти помітив?", "peh-reh-VEER oh-beh-REZH-noh. shcho tih poh-MEE-tiv"),
        "reflect": ("Що змінилося? Розкажи мені.", "shcho zmee-NEE-loh-sya? roz-kah-ZHIH meh-NEE"),
    },
    "persian": {
        "build": ("بیا با هم بسازیم.", "bee-YAH bah hahm beh-sah-ZEEM"),
        "predict": ("اول حدس بزن: چه اتفاقی می‌افتد؟", "AH-val hahds beh-ZAHN: cheh et-teh-FAH-ghee mee-ohf-TAHD"),
        "test": ("با ملایمت امتحان کن. چه دیدی؟", "bah moh-lah-YEH-maht em-teh-HAHN kohn. cheh DEE-dee"),
        "reflect": ("چه چیزی تغییر کرد؟ به من بگو.", "cheh CHEE-zee tahg-YEER kahrd? beh mahn beh-GOO"),
    },
    "turkish": {
        "build": ("Birlikte inşa edelim.", "beer-leek-TEH een-SHAH eh-deh-LEEM"),
        "predict": ("Önce tahmin et: ne olacak?", "UN-jeh tah-MEEN et: neh oh-lah-JAHK"),
        "test": ("Nazikçe dene. Ne fark ettin?", "nah-zeek-CHEH deh-NEH. neh fahrk et-TEEN"),
        "reflect": ("Ne değişti? Bana anlat.", "neh deh-YEESH-tee? BAH-nah ahn-LAHT"),
    },
    "telugu": {
        "build": ("కలిసి నిర్మిద్దాం.", "kah-LEE-see neer-MEED-dahm"),
        "predict": ("ముందు ఊహించండి: ఏమి జరుగుతుంది?", "MOON-doo OO-heen-chan-dee: EH-mee jah-ROO-goo-toon-dee"),
        "test": ("నెమ్మదిగా పరీక్షించండి. మీరు ఏమి గమనించారు?", "NEM-mah-dee-gah pah-REEK-sheen-chan-dee. MEE-roo EH-mee gah-mah-NEEN-chah-roo"),
        "reflect": ("ఏమి మారింది? నాకు చెప్పండి.", "EH-mee MAH-reen-dee? NAH-koo CHEP-pan-dee"),
    },
    "marathi": {
        "build": ("चला एकत्र बनवूया.", "chuh-LAH EH-kah-trah buh-nuh-VOO-yah"),
        "predict": ("आधी अंदाज लावा: काय होईल?", "AH-dhee ahn-DAHJ LAH-vah: kai hoh-EEL"),
        "test": ("हळूवारपणे तपासा. तुम्ही काय पाहिले?", "huh-LOO-vahr-puh-neh tuh-PAH-sah. TOOM-hee kai PAH-hee-leh"),
        "reflect": ("काय बदलले? मला सांगा.", "kai BUD-luh-leh? muh-LAH SAHN-gah"),
    },
    "bengali": {
        "build": ("চলো একসাথে বানাই.", "CHOH-loh EK-shah-theh BAH-ny"),
        "predict": ("আগে অনুমান করো: কী হবে?", "AH-geh oh-noo-MAHN KOH-roh: kee HOH-beh"),
        "test": ("আস্তে পরীক্ষা করো. তুমি কী দেখলে?", "AHS-teh poh-REEK-khah KOH-roh. TOO-mee kee DEKH-leh"),
        "reflect": ("কী বদলালো? আমাকে বলো.", "kee BOD-lah-loh? AH-mah-keh BOH-loh"),
    },
    "urdu": {
        "build": ("آؤ مل کر بنائیں۔", "OW mil kahr buh-NAH-en"),
        "predict": ("پہلے اندازہ لگاؤ: کیا ہوگا؟", "PEH-leh ahn-DAH-zah luh-GOW: KYAH HOH-gah"),
        "test": ("آہستہ آزماؤ۔ تم نے کیا دیکھا؟", "AH-his-tah AHZ-mow. tum neh KYAH DEH-khah"),
        "reflect": ("کیا بدلا؟ مجھے بتاؤ۔", "KYAH BUD-lah? MOO-jheh buh-TAH-oh"),
    },
    "somali": {
        "build": ("Aan wada dhisno.", "ahn WAH-dah DHEES-noh"),
        "predict": ("Marka hore qiyaas: maxaa dhici doona?", "MAHR-kah HOH-reh kee-YAHS: mah-HAH DHEE-chee DOH-nah"),
        "test": ("Si tartiib ah u tijaabi. Maxaad aragtay?", "see tahr-TEEB ah oo tee-JAH-bee. mah-HAHD ah-RAHG-tai"),
        "reflect": ("Maxaa isbeddelay? Ii sheeg.", "mah-HAH ees-BED-deh-lai? ee shehg"),
    },
    "latin": {
        "build": ("Una aedificemus.", "OO-nah ai-dee-fee-KEH-moos"),
        "predict": ("Primum conice: quid accidet?", "PREE-moom KOH-nee-keh: kwid AHK-kee-det"),
        "test": ("Leniter experire. Quid animadvertisti?", "LEH-nee-ter eks-peh-REE-reh. kwid ah-nee-mahd-vehr-TEES-tee"),
        "reflect": ("Quid mutatum est? Mihi narra.", "kwid moo-TAH-toom est? MEE-hee NAH-rah"),
    },
}
assert set(PROJECT_LANGUAGE_LINES) == set(STEEL_LANGUAGES)
assert len(PROJECT_LANGUAGE_LINES) == 27

# Exact Japanese Color Rainbow start, pure hiragana.
_COLOR_RAINBOW_JAPANESE = (
    "いろの にじを つくりましょう。こっぷと みずと ぺえぱあたおると "
    "あらえる まあかあか しょくよう しきそが いります。"
    "ぺえぱあたおるの はしに いろを ぬって、りょうはしを みずに "
    "つけてください。どの いろが いちばん とおくまで いくか "
    "よそうしましょう。",
    "ee-roh noh nee-jee oh tsoo-koo-ree-mah-shoh. kohp-poo toh "
    "mee-zoo toh peh-eh-pah-ah-tah-oh-roo toh ah-rah-eh-roo mah-ah-kah-ah kah "
    "shoh-koo-yoh shee-kee-soh gah ee-ree-mahss. peh-eh-pah-ah-tah-oh-roo "
    "noh hah-shee nee ee-roh oh noot-teh, ryoh-hah-shee oh mee-zoo "
    "nee tsoo-keh-teh koo-dah-sai. doh-noh ee-roh gah ee-chee-bahn "
    "toh-oh-koo mah-deh ee-koo kah yoh-soh shee-mah-shoh.")

# Country matching: talk in china means Mandarin, talk in mexico
# means Spanish, talk in argentina means Spanish, and so on for
# every country whose greeting language is a STEEL WHEEL lesson.
# Phrase-only countries such as Greece or Kenya answer common
# phrases in the brain; they never become fake lessons here.
COUNTRY_LANGUAGE_ALIASES = {
    # english
    'america': 'english',
    'usa': 'english',
    'united states': 'english',
    'england': 'english',
    'uk': 'english',
    'united kingdom': 'english',
    'britain': 'english',
    'great britain': 'english',
    'scotland': 'english',
    'wales': 'english',
    'northern ireland': 'english',
    'australia': 'english',
    'canada': 'english',
    'new zealand': 'english',
    'nigeria': 'english',
    'ghana': 'english',
    'liberia': 'english',
    'sierra leone': 'english',
    'gambia': 'english',
    'the gambia': 'english',
    'zambia': 'english',
    'zimbabwe': 'english',
    'malawi': 'english',
    'botswana': 'english',
    'namibia': 'english',
    'lesotho': 'english',
    'eswatini': 'english',
    'swaziland': 'english',
    'south sudan': 'english',
    'guyana': 'english',
    'belize': 'english',
    'jamaica': 'english',
    'bahamas': 'english',
    'the bahamas': 'english',
    'barbados': 'english',
    'trinidad and tobago': 'english',
    'trinidad': 'english',
    'grenada': 'english',
    'saint lucia': 'english',
    'st lucia': 'english',
    'dominica': 'english',
    'antigua and barbuda': 'english',
    'antigua': 'english',
    'saint kitts and nevis': 'english',
    'st kitts': 'english',
    'saint vincent and the grenadines': 'english',
    'st vincent': 'english',
    'papua new guinea': 'english',
    'solomon islands': 'english',
    'kiribati': 'english',
    'tuvalu': 'english',
    'nauru': 'english',
    'marshall islands': 'english',
    'palau': 'english',
    'micronesia': 'english',
    'federated states of micronesia': 'english',
    'singapore': 'english',
    # spanish
    'spain': 'spanish',
    'mexico': 'spanish',
    'argentina': 'spanish',
    'colombia': 'spanish',
    'peru': 'spanish',
    'venezuela': 'spanish',
    'chile': 'spanish',
    'ecuador': 'spanish',
    'bolivia': 'spanish',
    'paraguay': 'spanish',
    'uruguay': 'spanish',
    'guatemala': 'spanish',
    'honduras': 'spanish',
    'el salvador': 'spanish',
    'nicaragua': 'spanish',
    'costa rica': 'spanish',
    'panama': 'spanish',
    'cuba': 'spanish',
    'dominican republic': 'spanish',
    'puerto rico': 'spanish',
    'equatorial guinea': 'spanish',
    # japanese
    'japan': 'japanese',
    # hindi
    'india': 'hindi',
    # french
    'france': 'french',
    'belgium': 'french',
    'monaco': 'french',
    'senegal': 'french',
    'mali': 'french',
    'burkina faso': 'french',
    'niger': 'french',
    'ivory coast': 'french',
    "cote d'ivoire": 'french',
    "côte d'ivoire": 'french',
    'guinea': 'french',
    'benin': 'french',
    'togo': 'french',
    'cameroon': 'french',
    'gabon': 'french',
    'republic of the congo': 'french',
    'congo': 'french',
    'democratic republic of the congo': 'french',
    'dr congo': 'french',
    'central african republic': 'french',
    'comoros': 'french',
    'mauritius': 'french',
    'seychelles': 'french',
    'french guiana': 'french',
    'new caledonia': 'french',
    'french polynesia': 'french',
    'tahiti': 'french',
    'wallis and futuna': 'french',
    'saint martin': 'french',
    'guadeloupe': 'french',
    'martinique': 'french',
    'mayotte': 'french',
    'reunion': 'french',
    # mandarin
    'china': 'mandarin',
    'taiwan': 'mandarin',
    # arabic
    'saudi arabia': 'arabic',
    'saudia arabia': 'arabic',
    'saudi': 'arabic',
    'egypt': 'arabic',
    'uae': 'arabic',
    'united arab emirates': 'arabic',
    'dubai': 'arabic',
    'qatar': 'arabic',
    'jordan': 'arabic',
    'morocco': 'arabic',
    'algeria': 'arabic',
    'tunisia': 'arabic',
    'libya': 'arabic',
    'sudan': 'arabic',
    'mauritania': 'arabic',
    'chad': 'arabic',
    'iraq': 'arabic',
    'syria': 'arabic',
    'lebanon': 'arabic',
    'palestine': 'arabic',
    'yemen': 'arabic',
    'oman': 'arabic',
    'kuwait': 'arabic',
    'bahrain': 'arabic',
    'western sahara': 'arabic',
    # portuguese
    'portugal': 'portuguese',
    'brazil': 'portuguese',
    'angola': 'portuguese',
    'mozambique': 'portuguese',
    'guinea-bissau': 'portuguese',
    'cabo verde': 'portuguese',
    'cape verde': 'portuguese',
    'sao tome and principe': 'portuguese',
    'macau': 'portuguese',
    # russian
    'russia': 'russian',
    # bahasa indonesia
    'indonesia': 'bahasa indonesia',
    # vietnamese
    'vietnam': 'vietnamese',
    # german
    'germany': 'german',
    'austria': 'german',
    'switzerland': 'german',
    'liechtenstein': 'german',
    # korean
    'korea': 'korean',
    'south korea': 'korean',
    'north korea': 'korean',
    # italian
    'italy': 'italian',
    'san marino': 'italian',
    # tamil
    'tamil nadu': 'tamil',
    # thai
    'thailand': 'thai',
    # gujarati
    'gujarat': 'gujarati',
    # polish
    'poland': 'polish',
    # ukrainian
    'ukraine': 'ukrainian',
    # persian
    'iran': 'persian',
    # turkish
    'turkey': 'turkish',
    'turkiye': 'turkish',
    'türkiye': 'turkish',
    # telugu
    'andhra pradesh': 'telugu',
    'telangana': 'telugu',
    # marathi
    'maharashtra': 'marathi',
    # bengali
    'bangladesh': 'bengali',
    'west bengal': 'bengali',
    # urdu
    'pakistan': 'urdu',
    # somali
    'somalia': 'somali',
    'djibouti': 'somali',
    # latin
    'vatican': 'latin',
    'vatican city': 'latin',
    'ancient rome': 'latin',
}
_PROJECT_LANGUAGE_ALIASES = {"chinese": "mandarin",
                             "indonesian": "bahasa indonesia",
                             "farsi": "persian"}
_PROJECT_LANGUAGE_ALIASES.update(COUNTRY_LANGUAGE_ALIASES)


def parse_project_language_prompt(text):
    """Language to switch the STEM project itself into, or None.

    Anchored commands only, so "say cute in japanese" stays a
    translation and "teach me japanese" stays a language lesson.
    "in japanese" during a project continues that project in
    Japanese instead of jumping to the greeting starter.
    """
    low = re.sub(r"\s+", " ", (text or "").strip().lower()).strip(" .,!?")
    langs = "|".join(sorted(
        set(STEEL_LANGUAGES) | set(_PROJECT_LANGUAGE_ALIASES),
        key=len, reverse=True))
    patterns = (
        rf"^(?:please\s+)?(?:now\s+)?in\s+({langs})(?:\s+please)?$",
        rf"^(?:please\s+)?(?:switch|change)(?:\s+(?:the\s+)?(?:project|language|it))?\s+(?:to|into)\s+({langs})(?:\s+please)?$",
        rf"^(?:please\s+)?(?:continue|keep\s+going|do\s+(?:this|it)|build|explain|tell\s+me|say\s+it|speak|talk)\s+(?:in\s+)?({langs})(?:\s+please)?$",
        rf"^(?:please\s+)?(?:project|stem|steam)\s+in\s+({langs})(?:\s+please)?$",
        rf"^(?:let'?s|lets)\s+(?:build|continue|do\s+(?:this|it))\s+in\s+({langs})(?:\s+please)?$",
        rf"^(?:please\s+)?(?:talk|speak)\s+like\s+(?:in\s+)?({langs})(?:\s+please)?$",
        rf"^(?:please\s+)?(?:the\s+)?language\s+of\s+({langs})(?:\s+please)?$",
        rf"^({langs})\s+language(?:\s+please)?$",
    )
    for pattern in patterns:
        match = re.match(pattern, low)
        if match:
            language = match.group(1)
            return _PROJECT_LANGUAGE_ALIASES.get(language, language)
    return None


_TYPED_GREETING_LANGUAGES = {
    "hola": "spanish", "bonjour": "french", "ciao": "italian",
    "hallo": "german", "olá": "portuguese", "ola": "portuguese",
    "halo": "bahasa indonesia", "merhaba": "turkish",
    "salaam": "somali", "salve": "latin", "cześć": "polish",
    "czesc": "polish", "xin chào": "vietnamese",
    "konnichiwa": "japanese", "namaste": "hindi",
    "privet": "russian", "annyeonghaseyo": "korean",
    "sawatdee": "thai", "marhaban": "arabic",
    "vanakkam": "tamil", "namaskaram": "telugu",
    "namaskar": "marathi", "pryvit": "ukrainian",
}


def detect_typed_project_language(text):
    """Language the learner typed in, or None.

    Script first, then a known greeting word. Typing in a
    language during a STEM project switches the project into
    that language. Plain English typing never switches.
    """
    raw = (text or "").strip()
    low = re.sub(r"\s+", " ", raw.lower()).strip(" .,!?")
    if low in _TYPED_GREETING_LANGUAGES:
        return _TYPED_GREETING_LANGUAGES[low]
    if any("\u3040" <= c <= "\u30ff" for c in raw):
        return "japanese"
    if any("\uac00" <= c <= "\ud7af" for c in raw):
        return "korean"
    if any(c in "іїєґІЇЄҐ" for c in raw):
        return "ukrainian"
    if any("\u0400" <= c <= "\u04ff" for c in raw):
        return "russian"
    if any("\u0b80" <= c <= "\u0bff" for c in raw):
        return "tamil"
    if any("\u0c00" <= c <= "\u0c7f" for c in raw):
        return "telugu"
    if any("\u0a80" <= c <= "\u0aff" for c in raw):
        return "gujarati"
    if any("\u0980" <= c <= "\u09ff" for c in raw):
        return "bengali"
    if any("\u0e00" <= c <= "\u0e7f" for c in raw):
        return "thai"
    if any("\u0900" <= c <= "\u097f" for c in raw):
        return "hindi"
    if any(c in "پچژگ" for c in raw):
        return "persian"
    if any(c in "ٹڈڑےھ" for c in raw):
        return "urdu"
    if any("\u0600" <= c <= "\u06ff" for c in raw):
        return "arabic"
    if any("\u4e00" <= c <= "\u9fff" for c in raw):
        return "mandarin"
    return None


def localized_project_text(language, english_text, phase="build"):
    """Project prompt in the chosen language, English meaning kept.

    Native script first, pronunciation in English letters second,
    English meaning third. The exact English project step rides
    as the meaning, so no instruction is lost in any language.
    """
    language = (language or "").lower()
    if language not in PROJECT_LANGUAGE_LINES or language == "english":
        return english_text
    if phase not in _PROJECT_MEANINGS:
        phase = "build"
    keys = ["build"] if phase == "build" else ["build", phase]
    if (language == "japanese"
            and ("Color Rainbow" in english_text
                 or "color will travel" in english_text)):
        native, pronunciation = _COLOR_RAINBOW_JAPANESE
        return (native + "\n" + pronunciation +
                "\nMeaning: " + english_text)
    lines = []
    for key in keys:
        native, pronunciation = PROJECT_LANGUAGE_LINES[language][key]
        if language == "russian":
            lines.append(_PROJECT_MEANINGS[key] + " | " + native +
                         " | " + pronunciation)
        else:
            lines.append(native + "\n" + pronunciation +
                         "\nMeaning: " + _PROJECT_MEANINGS[key])
    lines.append("Project meaning: " + english_text)
    return "\n".join(lines)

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
    intro_text = intro or "Pick one STEM/STEAM build. I shuffled today's choices:"
    if sess.get("stem_language"):
        intro_text = localized_project_text(
            sess["stem_language"], intro_text, "build")
    lines = [intro_text]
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
                 "language": None,
                 "stem_language": sess.get("stem_language")}
        sess["stem_topic"] = sess.get("topic")
        sess["stem_saved_path"] = "STEM"
        sess["stem_saved_language"] = None
    elif sess.get("path") == "Language" and sess.get("language"):
        place = {"path": "Language", "topic": sess.get("topic"),
                 "language": sess.get("language"),
                 "stem_language": None}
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
    sess["path"] = "STEM"; sess["language"] = None
    sess["stem_menu_options"] = []
    if activity_id == "paper_bridge":
        topic = "paper_bridge_predict"
        text = ("Paper Bridge time. You need two books, one sheet of "
                "paper, and a coin.\nStep 1: Put two books a hand "
                "apart. Step 2: Lay the paper across like a bridge.\n"
                "Socratic choice: Will it hold a coin? Tap Yes, No, "
                "or Maybe.")
        buttons = ["Yes", "No", "Maybe", "More choices"]
    else:
        topic = activity_id
        text = stem_activity_intro(STEM_ACTIVITIES[activity_id], activity_id)
        buttons = stem_choices(0) + ["More choices"]
    sess["topic"] = topic
    if sess.get("stem_language"):
        text = localized_project_text(sess["stem_language"], text, "predict")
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
    langs = "|".join(sorted(
        set(LANGUAGE_STARTERS) | set(COUNTRY_LANGUAGE_ALIASES),
        key=len, reverse=True))
    patterns = (
        rf"^(?:please\s+)?(?:switch|change)(?:\s+(?:over|it|the language))?\s+(?:to|into)\s+({langs})(?:\s+please)?$",
        rf"^(?:please\s+)?(?:speak|talk|say it|use)\s+(?:in\s+)?({langs})(?:\s+please)?$",
        rf"^(?:please\s+)?(?:talk|speak)\s+like\s+(?:in\s+)?({langs})(?:\s+please)?$",
        rf"^(?:let'?s|lets)\s+(?:speak|talk|use)\s+(?:in\s+)?({langs})(?:\s+please)?$",
        rf"^(?:in\s+)?({langs})\s+please$",
        rf"^(?:please\s+)?(?:can\s+you\s+)?teach\s+(?:me|us)\s+(?:in\s+)?({langs})(?:\s+please)?$",
        rf"^(?:i\s+want\s+to\s+learn|let'?s\s+learn|learn)\s+(?:in\s+)?({langs})(?:\s+please)?$",
    )
    for pattern in patterns:
        match = re.match(pattern, low)
        if match:
            language = match.group(1)
            return COUNTRY_LANGUAGE_ALIASES.get(language, language)
    return None


def parse_language_answer(message):
    """Language named as an answer, including switch forms, or None."""
    switch = parse_language_switch(message)
    if switch:
        return switch
    low = (message or "").strip().lower().strip(" .,!?")
    low = re.sub(r"^(?:in|to)\s+", "", low)
    low = re.sub(r"\s+please$", "", low)
    aliases = dict({"chinese": "mandarin",
                    "indonesian": "bahasa indonesia",
                    "farsi": "persian"}, **COUNTRY_LANGUAGE_ALIASES)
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
    phase = ("test" if str(topic).endswith(("_test", "_retest")) else
             "reflect" if str(topic).endswith("_reflect") else "predict")
    activity_id = _activity_id_from_topic(topic)
    if activity_id and phase == "predict":
        spec = STEM_ACTIVITIES[activity_id]
        english = (spec[0] + " time. You need " + spec[2] +
                   ". " + spec[3])
    elif topic in prompts:
        english = prompts[topic]
    elif activity_id:
        spec = STEM_ACTIVITIES[activity_id]
        english = spec[4] if phase == "test" else spec[5]
    else:
        english = PATH_REPLIES["STEM"]
    if sess.get("stem_language"):
        return localized_project_text(
            sess["stem_language"], english, phase)
    return english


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


def _language_starter(sess, lang):
    sess["culture_language"] = None if lang == "english" else lang
    sess["pending_city_story"] = door_story_city(lang)
    return (LANGUAGE_STARTERS[lang] + kira_award_stamp(
        sess, "language", lang, language=lang)
        + city_story_prompt(lang))


def _build_stamp(sess, project):
    return kira_award_stamp(
        sess, "build", project or "stem",
        language=sess.get("stem_language"))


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
                return (stem_step_text(spec, 1, activity_id),
                        activity_id + "_test",
                        stem_choices(1) + ["More choices"])
            if topic == activity_id + "_test":
                return (stem_step_text(spec, 2, activity_id),
                        activity_id + "_reflect",
                        stem_choices(2) + ["More choices"])
            if topic == activity_id + "_reflect":
                stamp = _build_stamp(sess, activity_id)
                preserve_stem_place(sess)
                text, buttons = open_stem_menu(
                    sess, intro="You engineered that. How did your feelings change when it worked? Pick another STEM/STEAM build. I shuffled today's choices:")
                return text + stamp, "stem_project_menu", buttons
        if topic == "paper_airplane" and (prediction or len(low.split()) <= 4):
            return ("Good prediction. Throw it gently once, then "
                    "tell me: did it fly far, loop, or dive? What "
                    "did you notice first?", "paper_airplane_test",
                    stem_choices(1) + ["More choices"])
        if topic == "paper_airplane_test":
            stamp = _build_stamp(sess, "paper_airplane")
            preserve_stem_place(sess)
            text, buttons = open_stem_menu(
                sess, intro="Good noticing. What small change made the biggest difference? Pick another STEM/STEAM build. I shuffled today's choices:")
            return text + stamp, "stem_project_menu", buttons
        if topic == "tower" and (prediction or any(ch.isdigit() for ch in low)
                                 or len(low.split()) <= 4):
            return ("Good prediction. Build one layer at a time, "
                    "count as you go, and tell me your number when "
                    "it first wobbles.", "tower_test", stem_choices(1) + ["More choices"])
        if topic == "tower_test":
            stamp = _build_stamp(sess, "tower")
            preserve_stem_place(sess)
            text, buttons = open_stem_menu(
                sess, intro="Good noticing. What small change made the biggest difference? Pick another STEM/STEAM build. I shuffled today's choices:")
            return text + stamp, "stem_project_menu", buttons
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
            stamp = _build_stamp(sess, "paper_bridge")
            preserve_stem_place(sess)
            text, buttons = open_stem_menu(
                sess, intro="You engineered that. Pick another STEM/STEAM build. I shuffled today's choices:")
            return text + stamp, "stem_project_menu", buttons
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
            return starter + shuffle_reminder(sess["language"])
    if sess.get("path") == "STEM":
        english = ("Good building. What did you notice just now, "
                   "and what is one small change we can test next?")
        if sess.get("stem_language"):
            return localized_project_text(
                sess["stem_language"], english, "test")
        return english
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
                        "stem_language": restored.get("stem_language"),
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
                        "culture_progress": restored.get("culture_progress") or {},
                        "culture_badges": restored.get("culture_badges") or [],
                        "culture_game": restored.get("culture_game"),
                        "culture_build": restored.get("culture_build"),
                        "culture_play": restored.get("culture_play"),
                        "culture_last_game": restored.get("culture_last_game"),
                        "culture_last_country": restored.get("culture_last_country"),
                        "culture_game_offer": restored.get("culture_game_offer"),
                        "culture_quirk_offer": restored.get("culture_quirk_offer"),
                        "city_progress": restored.get("city_progress") or {},
                        "city_badges": restored.get("city_badges") or [],
                        "city_pending": restored.get("city_pending"),
                        "city_last": restored.get("city_last"),
                        "culture_language": restored.get("culture_language"),
                        "mystery_door": restored.get("mystery_door"),
                        "kindness_quest": restored.get("kindness_quest"),
                        "mystery_stamps": restored.get("mystery_stamps") or [],
                        "kindness_badge": bool(restored.get("kindness_badge")),
                        "mystery_count": restored.get("mystery_count") or 0,
                        "kira_stamps": restored.get("kira_stamps") or [],
                        "kira_mission": restored.get("kira_mission"),
                        "kira_mission_count": restored.get("kira_mission_count") or 0,
                        "pending_door_offer": restored.get("pending_door_offer"),
                        "pending_city_story": restored.get("pending_city_story"),
                        "pending_story_next": restored.get("pending_story_next"),
                        "last": now}
            if (sess and now - sess.get("last", now) > IDLE_SECONDS
                    and not (sess.get("demo_mode") or sess.get("paused")
                             or sess.get("resume_available"))):
                self.brain.clear(session_id)
                sess = None
            if sess is None:
                sess = {"stage": "awaiting_path", "path": None,
                        "language": None, "topic": None,
                        "stem_language": None,
                        "stem_topic": None, "stem_menu_options": [],
                        "stem_saved_path": None,
                        "stem_saved_language": None, "stem_saved_stack": [],
                        "started": None, "last": now, "warned": False,
                        "pending_translation": None,
                        "last_phrase": None,
                        "last_phrase_english": None,
                        "demo_mode": False,
                        "wrap_pending": False, "paused": False,
                        "resume_available": False,
                        "culture_progress": {}, "culture_badges": [],
                        "culture_game": None, "culture_build": None,
                        "culture_play": None, "culture_last_game": None,
                        "culture_last_country": None,
                        "culture_game_offer": None,
                        "culture_quirk_offer": None, "city_progress": {},
                        "city_badges": [], "city_pending": None,
                        "city_last": None, "culture_language": None, "mystery_door": None, "kindness_quest": None, "mystery_stamps": [], "kindness_badge": False, "mystery_count": 0, "kira_stamps": [], "kira_mission": None, "kira_mission_count": 0, "pending_city_story": None,
                        "pending_story_next": None}
            sess["last"] = now
            self.sessions[session_id] = sess

        just_chose_path = None
        # v1.0.4: pending door offer, answered by yes/no below.
        # Any other reply clears it, so a stale yes never opens a
        # door already moved past, and yes is never a random word.
        pending_door = sess.get("pending_door_offer")
        sess["pending_door_offer"] = None

        def payload(text, buttons=None, remaining=None, closed=False,
                    **extra):
            minutes_left = None
            if sess["started"] and not sess.get("demo_mode"):
                minutes_left = max(
                    0, round((SESSION_SECONDS - (now - sess["started"])) / 60, 1))
            result = {"text": text, "buttons": buttons or [],
                    "lane": lane, "remaining": remaining,
                    "session_state": encode_session_state(sess),
                    "session_minutes_left": minutes_left, "closed": closed,
                    "demo_mode": bool(sess.get("demo_mode")),
                    "wrap_pending": bool(sess.get("wrap_pending")),
                    "paused": bool(sess.get("paused")),
                    "resume_available": bool(sess.get("resume_available"))}
            result.update(extra)
            return result


        if pending_door in LANGUAGE_STARTERS and is_door_yes(message):
            if (sess.get("path") == "STEM"
                    and sess.get("topic") != "stem_project_menu"):
                preserve_stem_place(sess)
            sess["stem_menu_options"] = []
            sess["stem_language"] = None
            sess["stage"] = "active"
            sess["path"] = "Language"
            sess["language"] = _language_label(pending_door)
            sess["topic"] = f"{pending_door}_practice"
            if not sess.get("started"):
                sess["started"] = now
            return 200, payload(
                "Opening the " + _language_label(pending_door)
                + " door at the top of the page!\n"
                + _language_starter(sess, pending_door),
                buttons=city_story_buttons(pending_door),
                open_door=pending_door.replace(" ", "-"),
                scroll_top=True)
        if pending_door in LANGUAGE_STARTERS and is_door_no(message):
            return 200, payload(
                "No problem! Pick any door at the top of the page, "
                "or tap Language or STEM.",
                buttons=["Language", "STEM"], scroll_top=True)
        # v1.0.6: direct story, language or English, then
        # Shuffle, 5 words, or another door. Pending choices
        # ride the signed token, session activity state only.
        pending_story = sess.get("pending_city_story")
        sess["pending_city_story"] = None
        pending_next = sess.get("pending_story_next")
        if pending_story in CULTURE_CITIES:
            story_lang = story_language_for_city(pending_story)
            if is_story_yes(message) or \
                    is_story_english_choice(message) or \
                    is_story_language_choice(message, story_lang):
                mode = ("language" if (
                    is_story_language_choice(message, story_lang)
                    and not is_story_yes(message)) else "english")
                sess["pending_story_next"] = story_lang
                return 200, payload(
                    direct_city_story(pending_story, mode, sess),
                    buttons=story_end_buttons(story_lang),
                    voice_lang=("english" if mode == "english"
                                else story_lang))
            if is_story_no(message):
                display = CULTURE_CITIES[pending_story][0]
                sess["pending_story_next"] = story_lang
                return 200, payload(
                    "Okay, skip the " + display + " story!"
                    + story_next_text(story_lang),
                    buttons=story_next_buttons(story_lang))
        if pending_next in DOOR_STORY_CITY or \
                is_learn_five_words(message) or \
                is_try_another_door(message):
            next_lang = (learn_five_words_language(message)
                         or pending_next)
            if pending_next in DOOR_STORY_CITY and (
                    is_story_english_choice(message) or
                    is_story_language_choice(message, pending_next)):
                mode = ("english"
                        if is_story_english_choice(message)
                        else "language")
                return 200, payload(
                    direct_city_story(
                        door_story_city(pending_next), mode, sess),
                    buttons=story_end_buttons(pending_next),
                    voice_lang=("english" if mode == "english"
                                else pending_next))
            if is_learn_five_words(message) and next_lang:
                sess["pending_story_next"] = next_lang
                return 200, payload(
                    five_words_text(next_lang),
                    buttons=story_next_buttons(next_lang),
                    voice_lang=next_lang)
            if is_try_another_door(message):
                sess["pending_story_next"] = None
                return 200, payload(
                    "Pick a new door at the top!",
                    buttons=["Language", "STEM"], scroll_top=True)
            if is_music_request_text(message) and pending_next:
                return 200, payload(
                    "Tap \u266b Music Shuffle and listen!"
                    + story_next_text(pending_next),
                    buttons=story_next_buttons(pending_next))
            sess["pending_story_next"] = None

        if is_safety_question(message):
            return 200, payload(SAFETY_QA_ANSWER,
                                buttons=["For Parents Q&A", "STEM", "Language"])
        _feed = kira_feed_answer(message, pending_next)
        if _feed:
            return 200, payload(_feed[0],
                                buttons=[kira_feed_button(_feed[1])]
                                + story_next_buttons(_feed[1]))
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
            sess["stem_language"] = None
            sess["pending_translation"] = None
            sess["last_phrase"] = None
            sess["last_phrase_english"] = None
            sess["started"] = None
            sess["warned"] = False
            sess["wrap_pending"] = False
            sess["paused"] = False
            sess["resume_available"] = False
            sess["culture_game"] = None
            sess["culture_build"] = None
            sess["culture_play"] = None
            sess["culture_last_game"] = None
            sess["culture_last_country"] = None
            sess["culture_game_offer"] = None
            sess["culture_quirk_offer"] = None
            sess["city_pending"] = None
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
            sess["stem_language"] = None
            sess["pending_translation"] = None
            sess["last_phrase"] = None
            sess["last_phrase_english"] = None
            sess["started"] = None
            sess["warned"] = False
            sess["wrap_pending"] = False
            sess["paused"] = False
            sess["resume_available"] = False
            sess["culture_game"] = None
            sess["culture_build"] = None
            sess["culture_play"] = None
            sess["culture_last_game"] = None
            sess["culture_last_country"] = None
            sess["culture_game_offer"] = None
            sess["culture_quirk_offer"] = None
            sess["city_pending"] = None
            sess["stage"] = "awaiting_path"
            return 200, payload(CAPABILITIES_ANSWER,
                                buttons=["STEM", "Language"])

        if is_incomplete_translation_request(message):
            return 200, payload(TRANSLATION_PROMPT_ANSWER,
                                buttons=["STEM", "Language"])

        heart_reply = heart_answer(message)
        if heart_reply:
            # Annie heart: kindness first, state preserved, the
            # feeling never stored. Self harm gets a trusted
            # grown-up safety reply with no buttons.
            if "trusted grown-up" in heart_reply:
                return 200, payload(heart_reply, buttons=[])
            if sess.get("path") == "STEM" and sess["stage"] == "active":
                label = ("bridge" if _activity_id_from_topic(
                    sess.get("topic")) == "paper_bridge"
                    else "project")
                return 200, payload(
                    heart_reply + f"\nBack to our {label}: "
                    + self._resume_prompt(sess),
                    buttons=["More choices"])
            if sess["stage"] == "awaiting_path":
                return 200, payload(heart_reply,
                                    buttons=["STEM", "Language"])
            return 200, payload(heart_reply, buttons=[])

        # Annie v1.0.3 deterministic knowledge, English first.
        _thanks103 = romanized_thanks_answer(message)
        if _thanks103:
            sess["pending_door_offer"] = "japanese"
            return 200, payload(
                _thanks103,
                buttons=["Yes, open the Japanese door",
                         "Language", "STEM"])
        if is_music_request_text(message):
            return 200, payload(
                "Tap \u266b Shuffle by Kira and I will play a short "
                "original instrumental clip for this country. Press "
                "it again for a new clip!",
                buttons=["\u266b Shuffle", "Language", "STEM"])
        if is_stem_steam_question(message):
            return 200, payload(STEM_STEAM_ANSWER,
                                buttons=["STEM", "Language"])
        if is_what_language_question(message):
            _active103 = (sess.get("language") or sess.get("stem_language")
                          or sess.get("culture_language"))
            if _active103:
                _name103 = str(_active103).title()
                return 200, payload(
                    "That is " + _name103 + "! I will answer in English "
                    "first. Want to keep practicing " + _name103 +
                    ", or switch to Language or STEM?",
                    buttons=["Language", "STEM"])
            return 200, payload(
                "We have not opened a language door yet. Pick a door, "
                "or tap Language or STEM.",
                buttons=["Language", "STEM"])
        if is_steel_wheel_question(message):
            return 200, payload(
                STEEL_WHEEL_ANSWER,
                buttons=["STEM", "Language"])
        superpower_reply = culture_superpower_answer(message, sess)
        if superpower_reply:
            reply_text, buttons = superpower_reply
            if (sess.get("path") == "STEM"
                    and sess["stage"] == "active"
                    and not (sess.get("culture_game")
                             or sess.get("culture_build")
                             or sess.get("culture_play")
                             or sess.get("city_pending"))):
                label = ("bridge" if _activity_id_from_topic(
                    sess.get("topic")) == "paper_bridge"
                    else "project")
                reply_text += (f"\nBack to our {label}: "
                               + self._resume_prompt(sess))
                buttons = ["More choices"]
            return 200, payload(reply_text, buttons=buttons)

        culture_reply = culture_answer(message, sess)
        if culture_reply and sess["stage"] == "awaiting_path":
            # Culture companion before the path choice: short
            # travel story, four parts, both buttons kept, never
            # the translation fallback for "living in Japan".
            return 200, payload(
                culture_reply,
                buttons=(["Play a game", "STEM", "Language"]
                         if sess.get("culture_game_offer")
                         else ["STEM", "Language"]))

        if (not culture_reply and sess.get("language")
                and is_english_question(message)
                and not parse_translation_request(message)
                and not is_purchase_intent(message)
                and not is_course_pricing_question(message)
                and not any(k in message.lower() for k in
                            ("price", "pricing", "cost", "how much",
                             "course", "courses", "link", "buy"))):
            return 200, payload(ENGLISH_FALLBACK_ANSWER,
                                buttons=["Language", "STEM"])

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
            if sess.get("path") == "STEM" and sess.get("stage") == "active":
                # Typed in that language: the project itself
                # switches and continues at the exact step. A
                # yes/no/maybe or an answer typed in that
                # language advances the step below instead.
                typed = detect_typed_project_language(message)
                topic = str(sess.get("topic") or "")
                answering = bool(prediction_answer(message)) or (
                    (topic.endswith("_test")
                     or topic.endswith("_reflect"))
                    and english not in ("Hello", "Thank you",
                                        "Goodbye", "Cute",
                                        "I love you"))
                if typed and answering:
                    sess["stem_language"] = (
                        None if typed == "english" else typed)
                elif typed:
                    sess["stem_language"] = (
                        None if typed == "english" else typed)
                    reply = stem_return_prompt(sess)
                    if english:
                        reply = (self.brain.direct_script_reply(message)
                                 + "\n" + reply)
                    buttons = (stem_menu_buttons(sess)
                               if topic == "stem_project_menu"
                               else ["More choices"])
                    return 200, payload(reply, buttons=buttons)
                if not answering:
                    return 200, payload(with_stem_return(
                        sess, self.brain.direct_script_reply(message)))
            else:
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
                sess["stem_language"] = None
                sess["stage"] = "active"; sess["path"] = "Language"
                sess["language"] = language
                sess["topic"] = top.get("topic") or sess.get("stem_topic") or f"{language.lower()}_practice"
                sess["stem_menu_options"] = []
                if not sess.get("started"):
                    sess["started"] = now
                starter = LANGUAGE_STARTERS.get(language.lower(), "")
                return 200, payload(
                    "Back to " + language + ":\n" + starter
                    + shuffle_reminder(language))
            saved_topic = top.get("topic") or sess.get("stem_topic")
            if not saved_topic and sess.get("topic") != "stem_project_menu":
                saved_topic = sess.get("topic")
            if saved_topic or sess.get("path") == "STEM":
                sess["stage"] = "active"; sess["path"] = "STEM"
                sess["stem_language"] = top.get("stem_language")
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

        if (not culture_reply and sess.get("path") == "STEM"
                and sess.get("stage") == "active"):
            # "in japanese" during a project continues the same
            # project in Japanese. It never jumps to the greeting
            # starter, and English stays default until prompted
            # here or typed in that language.
            project_target = parse_project_language_prompt(message)
            typed_target = (None if project_target
                            or is_direct_script_input(message)
                            or prediction_answer(message) else
                            detect_typed_project_language(message))
            target_language = project_target or typed_target
            if target_language:
                sess["stem_language"] = (
                    None if target_language == "english"
                    else target_language)
                if sess.get("topic") == "stem_project_menu":
                    return 200, payload(
                        stem_menu_text(sess),
                        buttons=stem_menu_buttons(sess))
                return 200, payload(stem_return_prompt(sess),
                                    buttons=["More choices"])
        pending_phrase = sess.get("pending_translation")
        language_answer = (parse_translation_target_answer(message)
                           if pending_phrase else
                           parse_language_answer(message))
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
            if language_answer in EXTRA_COMMON_PHRASE_TRANSLATIONS:
                # Phrase-only country language. It has no STEEL
                # WHEEL starter, so preserve the current path.
                if sess["stage"] == "awaiting_path":
                    return 200, payload(translated,
                                        buttons=["STEM", "Language"])
                return 200, payload(with_language_return(
                    sess, translated, language_answer))
            sess["stage"] = "active"
            sess["path"] = "Language"
            sess["language"] = _language_label(language_answer)
            sess["topic"] = f"{language_answer}_practice"
            if not sess.get("started"):
                sess["started"] = now
            return 200, payload(translated)

        bare_phrase = (None if culture_reply else
                       parse_bare_translation_request(message))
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

        parsed_translation = (None if culture_reply else
                              parse_translation_request(message))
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

        phrase_only = (None if culture_reply else
                       parse_phrase_only_country_command(message))
        if phrase_only:
            # Bare or talk-in phrase-only country: answer hello
            # in pipe format, never a fake lesson starter.
            translated = known_translation_for_phrase(
                "hello", phrase_only)
            if sess["stage"] == "awaiting_path":
                return 200, payload(translated,
                                    buttons=["STEM", "Language"])
            return 200, payload(with_stem_return(
                sess, with_language_return(
                    sess, translated, phrase_only)))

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

        switch_lang = (None if culture_reply else
                       parse_language_switch(message))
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
            sess["stem_language"] = None
            sess["stage"] = "active"
            sess["path"] = "Language"
            sess["language"] = label
            sess["topic"] = f"{switch_lang}_practice"
            if not sess.get("started"):
                sess["started"] = now
            starter = _language_starter(sess, switch_lang)
            if saved_bridge and re.match(
                    r"(?:please\s+)?(?:can\s+you\s+)?teach\s+(?:me|us)\b"
                    r"|(?:i\s+want\s+to\s+learn|let'?s\s+learn|learn)\b",
                    message.strip().lower()):
                starter += ("\nYour bridge is saved. Say 'back to "
                            "bridge' anytime to return to it.")
            return 200, payload(starter, buttons=city_story_buttons(switch_lang))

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
                and not culture_reply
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
            return 200, payload(_language_starter(sess, lang), buttons=city_story_buttons(lang))
        if sess["stage"] == "awaiting_path":
            low = message.lower().strip(" .,!?")
            if re.match(r"^(?:choose\s+)?stem(?:\s+please)?$", low):
                path = "STEM"
            elif re.match(r"^(?:choose\s+)?language(?:\s+please)?$", low):
                path = "Language"
            else:
                if len(message.split()) == 1 and low not in (
                        "story", "music", "shuffle", "hello", "hi"):
                    return 200, payload(random_word_answer(message),
                                        buttons=["STEM", "Language"])
                if low in ("story", "music", "shuffle"):
                    path = "Language"
                else:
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
            if (repeat_path == "Language" and not sess.get("language")
                    and sess.get("stem_language")):
                # Project was in this language; Language path
                # starts its lesson, project place preserved.
                lang_key = sess["stem_language"]
                preserve_stem_place(sess)
                sess["stem_language"] = None
                sess["stem_menu_options"] = []
                sess["path"] = "Language"
                sess["language"] = _language_label(lang_key)
                sess["topic"] = f"{lang_key}_practice"
                reply = {"text": _language_starter(sess, lang_key),
                         "quick_replies": city_story_buttons(lang_key)}
            elif repeat_path == "Language" and sess.get("language"):
                sess["path"] = repeat_path
                lang_key = sess["language"].lower()
                reply = {"text": _language_starter(sess, lang_key), "quick_replies": city_story_buttons(lang_key)}
            elif repeat_path == "STEM":
                sess["path"] = repeat_path
                preserve_stem_place(sess)
                text, buttons = open_stem_menu(sess)
                reply = {"text": text, "quick_replies": buttons}
            else:
                sess["path"] = repeat_path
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
        elif culture_reply:
            # Culture interrupt: answer, preserve the exact STEM
            # or Language place, never advance a step.
            text_culture = culture_reply
            if sess.get("path") == "STEM":
                label = ("bridge" if _activity_id_from_topic(
                    sess.get("topic")) == "paper_bridge"
                    else "project")
                text_culture += (f"\nBack to our {label}: "
                                 + self._resume_prompt(sess))
                reply = {"text": text_culture,
                         "quick_replies": ["More choices"]}
            else:
                reply = {"text": text_culture, "quick_replies": []}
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
            sess["stem_language"] = None
            sess["path"] = "Language"
            sess["language"] = _language_label(lang)
            sess["topic"] = f"{lang}_practice"
            reply = {"text": _language_starter(sess, lang),
                     "quick_replies": city_story_buttons(lang)}
        elif continuation:
            # Known follow up: deterministic steps, zero LLM spend, so
            # Groq empty or error replies cannot strand the session.
            text_cont, sess["topic"] = continuation[:2]
            if (sess.get("stem_language")
                    and sess.get("path") == "STEM"
                    and sess["topic"] != "stem_project_menu"):
                phase = ("test" if str(sess["topic"]).endswith(("_test", "_retest"))
                         else "reflect"
                         if str(sess["topic"]).endswith("_reflect")
                         else "predict")
                text_cont = localized_project_text(
                    sess["stem_language"], text_cont, phase)
            reply = {"text": text_cont,
                     "quick_replies": list(continuation[2])
                     if len(continuation) > 2 else []}
        elif len(message.split()) == 1 and message.lower().strip(
                " .,!?") not in ("story", "music", "shuffle"):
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
        if sess.get("culture_play"):
            return ["Got it", "Play again", "New country"]
        if sess.get("topic") == "stem_project_menu":
            return stem_menu_buttons(sess)
        if sess.get("path") == "STEM":
            return ["More choices"]
        return []

    def _resume_prompt(self, sess):
        if sess.get("culture_play"):
            return ("Back to our culture game: say got it, "
                    "show me, play again, or new country.")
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
        reply is processed first. At eight minutes Annie offers
        Music or 5 Words. At ten she awards a break badge, names
        the next country, saves the exact place, and offers keep
        going, save and pause, or wrap up. Demo mode removes the
        timer for school demonstrations. Activity state only rides
        the signed token.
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
                        "stem_language": None,
                        "stem_topic": None, "stem_menu_options": [],
                        "stem_saved_path": None,
                        "stem_saved_language": None, "stem_saved_stack": [], "started": None,
                        "warned": False, "pending_translation": None,
                        "last_phrase": None,
                        "last_phrase_english": None,
                        "demo_mode": False, "wrap_pending": False,
                        "paused": False, "resume_available": False,
                        "break_badge": False,
                        "timer_next_country": None}
            for key in ("demo_mode", "wrap_pending", "paused",
                        "resume_available", "break_badge"):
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
                "resume_available": bool(sess.get("resume_available")),
                "break_badge": bool(sess.get("break_badge")),
                "timer_next_country": sess.get("timer_next_country")}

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
            sess["break_badge"] = False
            sess["timer_next_country"] = None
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
                         "stem_saved_language": None, "stem_saved_stack": [], "stem_language": None, "started": None,
                         "warned": False, "pending_translation": None,
                         "last_phrase": None,
                         "last_phrase_english": None,
                         "demo_mode": demo, "wrap_pending": False,
                         "paused": False, "resume_available": False,
                         "break_badge": False,
                         "timer_next_country": None,
                         "culture_progress": {}, "culture_badges": [],
                         "culture_game": None, "culture_build": None,
                         "culture_play": None, "culture_last_game": None,
                         "culture_last_country": None,
                         "culture_game_offer": None,
                         "culture_quirk_offer": None, "city_progress": {},
                        "city_badges": [], "city_pending": None,
                        "city_last": None})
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
                sess["break_badge"] = False
                sess["timer_next_country"] = None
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
            state["break_badge"] = False
            state["timer_next_country"] = None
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
                state["warned"] = True
                state["wrap_pending"] = True
                state["resume_available"] = True
                state["break_badge"] = True
                state["timer_next_country"] = timer_next_country(state)
                payload["text"] = (payload.get("text", "")
                                   + timer_break_text(state))
                payload["buttons"] = list(TIMER_CHOICES)
            elif elapsed >= WARN_SECONDS and not state.get("warned"):
                state["warned"] = True
                state["pending_story_next"] = timer_language(state)
                payload["text"] = (payload.get("text", "")
                                   + timer_warn_text(state))
                payload["buttons"] = list(TIMER_EIGHT_CHOICES)
        payload["session_state"] = encode_session_state(state)
        payload["demo_mode"] = bool(state.get("demo_mode"))
        payload["wrap_pending"] = bool(state.get("wrap_pending"))
        payload["paused"] = bool(state.get("paused"))
        payload["resume_available"] = bool(state.get("resume_available"))
        payload["break_badge"] = bool(state.get("break_badge"))
        payload["timer_next_country"] = state.get("timer_next_country")
        payload["session_minutes_left"] = (
            None if state.get("demo_mode") or not state.get("started")
            else max(0, round(
                (SESSION_SECONDS - (now - state["started"])) / 60, 1)))
        with self.lock:
            self.sessions[session_id] = state
        return status, payload


STAMP_GRID_PAGE = '<!doctype html><html lang="en"><head><meta charset="utf-8">\n<title>Wonderland Passport Kira Stamp Grid</title>\n<style>body{font-family:system-ui;margin:24px;color:#241b4d;text-align:center}h1{color:#3b2a8f;margin-bottom:4px}.grid{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;max-width:680px;margin:20px auto}.cell{aspect-ratio:1;border:3px solid #3b2a8f;border-radius:16px;display:flex;align-items:center;justify-content:center;font-size:56px;color:#d9d2ff;box-shadow:inset 0 0 0 4px #fff,inset 0 0 0 6px #f2b705}.legend{font-weight:700}button{font:inherit;font-weight:800;padding:10px 22px;border:0;border-radius:999px;background:#5b3df5;color:#fff}@media print{button{display:none}}</style></head>\n<body><h1>Wonderland Passport</h1><h2>Kira Stamp Grid</h2>\n<p><strong>STAMP TIME!! Kira has the ink!</strong></p>\n<p>Icons only. No names. Color or stamp each square you earn.</p>\n<p class="legend">&#9733; city &nbsp; &#9679; language &nbsp; &#9650; build &nbsp; &#9829; kindness</p>\n<div class="grid" aria-label="Printable stamp grid, four by four, icons only, no names">\n<div class="cell">&#9733;</div><div class="cell">&#9679;</div><div class="cell">&#9650;</div><div class="cell">&#9829;</div>\n<div class="cell">&#9733;</div><div class="cell">&#9679;</div><div class="cell">&#9650;</div><div class="cell">&#9829;</div>\n<div class="cell">&#9733;</div><div class="cell">&#9679;</div><div class="cell">&#9650;</div><div class="cell">&#9829;</div>\n<div class="cell">&#9733;</div><div class="cell">&#9679;</div><div class="cell">&#9650;</div><div class="cell">&#9829;</div>\n</div>\n<p>After every city, Kira gives a kindness mission. Tell Annie it is done for a Kindness Stamp.</p>\n<button onclick="window.print()">Print stamp grid</button>\n</body></html>\n'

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

    @app.get("/stamp-grid")
    def stamp_grid_page():
        response = Response(STAMP_GRID_PAGE, mimetype="text/html")
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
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

    @app.post("/speak")
    def speak():
        # Online page: no Piper bundle on Render, so the kid device local
        # voice speaks. Offline edition answers here with Piper audio.
        return jsonify(ok=False, voice_fallback="device"), 200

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
