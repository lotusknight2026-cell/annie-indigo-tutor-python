# Annie Standalone Groq Build

Local build only. Nothing deployed, nothing pushed. Deploy needs Lotus yes.

Annie home is the January website chat on Render with Groq brain.
Messenger is the porch, same brain, same caps. Paid Jotform v1 is
skipped, v1 stays the behavior model: first name first, email never
asked, exactly STEM and Language, Socratic 10 minute household
activities, hiragana default Japanese, Mandarin simplified plus
pinyin, mantra close.

## Files

- webhook_server.py: Flask app. GET / mobile friendly test chat page,
  GET /health, POST /chat, POST /voice, GET and POST /webhook for
  Messenger. The test page asks first name, shows STEM and Language
  buttons, accepts an optional demo or lane code, and offers voice
  when the browser supports recording.
- annie_brain.py: Groq brain, locked Dec 16 pricing, $997 master
  bundle, no old price anywhere, counts only logging.
- counters.py: access lanes and counters. Postgres when DATABASE_URL
  is set, memory fallback otherwise.
- voice.py: Groq Whisper in, edge-tts out, emojis stripped from
  spoken text, language matched voices.
- tests/test_annie.py: mocked offline tests, zero live calls.
- privacy-policy.md: carried from the Messenger build.

## Lanes and caps, checked before any Groq call

- Demo, no code: 20 messages per visitor per day.
- Family code: 300 messages per month, 40 per day per first name.
- Teacher code: 1,000 per month, 60 per day per first name.
- School code: 5,000 pooled per month, 120 per day per first name.
- District code: custom monthly pool on the access code.
- Messenger: 60 per day per person.
- Session: 10 minutes, warning at 8, mantra close at 10, idle wipe
  at 15 minutes. Input capped 500 characters. Rate limit per IP,
  default 20 requests per minute.
- Over cap returns a warm message with an upgrade path and makes
  zero Groq calls, so over cap means zero API spend.
- Counters store counts only. Message content and first names are
  never stored or logged. Session history lives in memory and clears
  on close or idle wipe.

## Access codes

Set ANNIE_ACCESS_CODES in Render. Two formats:

Simple: FAMILYCODE1:family,TEACHERCODE1:teacher,SCHOOLCODE1:school
District custom pool: DISTRICTCODE1:district:20000
JSON: {"FAMILYCODE1": {"lane": "family"}}

Issue one code per purchase, classroom, or school. Rotate school
codes per term. STEEL WHEEL founding buyers get a Family lane code,
honoring the $13 founding add on.

## Run tests locally

python3 -m pip install flask requests
python3 -m unittest discover -s tests -v

Tests mock the Groq transport, Whisper, and text to speech. No live
message is burned.

## Deploy steps, Render, only on Lotus yes

1. Push build files to repo lotusknight2026-cell/annie-indigo-tutor-python
   main, replacing webhook_server.py, annie_brain.py, requirements.txt
   and adding counters.py and voice.py. Keep the old Streamlit service
   annie-indigo-tutor-python untouched. The Messenger service is
   annie-indigo-tutor.
2. Render service annie-indigo-tutor settings: build command
   pip install -r requirements.txt, start command
   gunicorn webhook_server:app --bind 0.0.0.0:$PORT
3. Environment variables in Render only, never chat or files:
   LLM_API_KEY (Groq), LLM_MODEL openai/gpt-oss-120b,
   PAGE_ACCESS_TOKEN, VERIFY_TOKEN, APP_SECRET,
   ANNIE_ACCESS_CODES, ANNIE_CORS_ORIGINS set to the January website
   origin only, ANNIE_RATE_LIMIT_PER_MINUTE 20.
4. Add a small Render Postgres, set DATABASE_URL from its internal
   connection string. The annie_counters table creates itself.
   Without DATABASE_URL counters live in memory and reset on restart,
   fine for demo, not for paid lanes.
5. Upgrade the web service to Starter $7 per month before launch
   week so Annie does not cold start in front of a school.
6. Deploy in a quiet window. Check GET /health returns awake.
7. One live smoke session by Lotus only: demo greeting, name, STEM,
   one voice note, one test Family code with a tiny cap to see the
   over cap message. No mass testing, Messenger test mode in Meta
   Business Suite for Facebook checks.
8. Website widget posts to /chat with a browser generated session_id,
   shows STEM and Language buttons, remaining messages, and minutes
   left. Voice button posts multipart audio to /voice and plays the
   returned audio_base64 mp3.
9. Update the privacy policy to name website chat and Groq as
   processor before the January embed. Link the parent letter.
10. Soft launch to STEEL founding buyers and Teacher lane. Watch
    counters daily the first week. Jotform v1 stops being promoted,
    no Gold upgrade.

## Cost reminder

About $13.50 per month all in at 10,000 messages, Render plus Groq,
versus Jotform Gold $99 per month with no per student cap. One
Teacher add on at $197 per year covers the base at pilot scale.

Where no child's voice is unheard. No child's imagination is unseen.
Let Your Talents Shine.
