# Annie Indigo — Full Python Tutor

The complete Annie Indigo Tutor v.2, rebuilt in Python. Every lab, every
language, both AI articles, the courses, and the core tutor knowledge —
ported from `annie-indigo-tutor-v2/agent.js` into `labs.json`, with
pre-recorded voice for every spoken line.

**No LLM. No API key. No sign-in. No data collection.** The app is
scripted teacher-mode steps plus MP3s. Nothing is asked for, nothing is
stored — there is no name field, no email, no age/location/photos. Chat
history lives only in the browser session.

## Run it locally

```bash
pip install -r requirements.txt
streamlit run app.py
```

Open the local URL Streamlit prints (usually http://localhost:8501).

## Files

| File | What it is |
| --- | --- |
| `app.py` | The Streamlit app — screens, lab flow, quiz, SAT challenge, course buttons. Content comes from `labs.json`, so it can be updated without touching code. |
| `labs.json` | All content, ported from v.2's `agent.js`: 22 labs, 6 languages, 2 articles, 7 courses, core knowledge, feelings replies, SAT challenge. |
| `generate_audio.py` | Regenerates every MP3 in `audio/` from `labs.json`. Resumable — existing files are skipped, so re-run it after any failure and it picks up where it stopped. |
| `synthesize_ws.py` | Fallback audio generator (same voices, via the `websockets` client) — only used when plain edge-tts fails. Copied from the prototype. |
| `audio/` | Pre-generated MP3s, one per spoken line (325 files — see below). |
| `audio.zip` | The same 325 MP3s zipped — this is what ships in the repo; the app unzips it on first run if `audio/` is missing (e.g. Streamlit Cloud). |
| `requirements.txt` | Pinned: streamlit==1.68.0, edge-tts>=7.0, websockets==17.4. |

## Coverage — labs × languages

**22 labs, 87 steps** (identical to v.2):

| Group | Labs |
| --- | --- |
| STEEL WHEEL Week 1 — Español | Paper Bridge, Paper Tower, Float or Sink |
| STEEL WHEEL Week 2 — Japanese | Ramen Pool Noodle Science, Origami Lotus |
| STEEL WHEEL Week 4 — French | French Crêpes |
| Free LAB — 5 STEM + EQ Projects | Rainbow in a Roll, Snowflake Engineering + Ice Melt Race, Build Your Own Family Board Game, Calm Lab, Ask AI to Help Design a Game — Kindly |
| The Indigo Creation Station | Indigo Squish Snowball, Xmas Popping Ornament, Winter Snow Day Project, Thanksgiving Activities |
| Alternative labs | Apple Balance Challenge, Marble Maze Lab, Bridge the Gap Lab, Number Dartboards, Soft Launch Catapult, Asteroid Maths, Model Rocket Design Lab |

**6 languages** (Spanish, Japanese, Hindi, French, Mandarin, Russian) —
each with hello, count 1–10, build words, feeling words, 4 open
questions, a 5-question number quiz, and a well-done line. French also
carries the crêpe recipe; Japanese also carries the 18 most-common
everyday words.

**Honest lines kept from v.2 (nothing invented):**
- Week 3 Hindi activities aren't built yet — Hindi counting, words and
  quiz work, and the app says so plainly.
- Thanksgiving Activities: the steps are not in Annie's files yet — the
  lab says so and asks what the child would build.
- The teacher article link is the real published URL
  (https://lotusindigo.substack.com/p/who-is-teaching-the-teacher) —
  v.2 held a "publishes Nov 30" placeholder.

**Also ported:** both AI articles (schools + teacher) with their stats,
pain points and solutions; all 7 courses with real prices (STEEL WHEEL
$111, A.I. Student Academy $97, Indigo Creation Station $113, Free LAB
$0, Substack Free / $5 / $50 / $120 Founding, Etsy Starter $27, Annie
v.2 $9.99/mo / $99.99/yr listed for reference — the paywall is OFF);
core knowledge (STEEL WHEEL 26 weeks, homework, AI ethics, SEL 5 CASEL
competencies, homeschooling, STEM ideas, academy K-6 list, 18 Japanese
common words, Python beginner steps — Annie states she is NOT a Python
coach); the feelings replies; the SAT challenge (x² − 5x + 6 = 0,
x = 2 and 3); engagement tips; the "That's our 10 minutes" close.

**Not ported (by design — the build brief):** name capture, live mic
listening, the live 10-minute countdown timer, the paywall screen (it
is OFF in v.2; prices are listed only), free-text language detection /
in-language free chat (no LLM). The lab summary is a download + a
mailto link, exactly as honest as v.2: nothing leaves the browser
unless a grown-up taps Send.

## Voices

Free Microsoft Edge read-aloud voices via `edge-tts` — no API key.
**All at rate +0% (normal speech) and pitch +0Hz**, per the brief.

| Language | Voice |
| --- | --- |
| English | en-US-AriaNeural (soft female) |
| Spanish | es-ES-ElviraNeural (soft female) |
| Japanese | ja-JP-NanamiNeural (soft female) |
| Hindi | hi-IN-SwaraNeural (soft female) |
| French | **fr-FR-YvetteNeural** (soft female) — SUBSTITUTION: the brief named fr-FR-DeniseNeural, which does not exist in the edge-tts voice list; YvetteNeural is the only fr-FR female voice listed. |
| Mandarin | zh-CN-XiaoxiaoNeural (soft female) |
| Russian | ru-RU-SvetlanaNeural (soft female) |

**Audio inventory: 325 MP3s** — 22 lab intros (EN) + 6 lab intros
(lab language) + 87 step lines (EN) + 8 step language lines + 22 done
lines + 26 per language × 6 (hello, count-along, build words, feeling
words, 10 single-number words, well-done, ask question, 10 quiz
questions) + 1 Japanese everyday-words line + 2 article lines + 1
courses line + 10 knowledge intros + 5 feelings replies + 3 SAT lines
+ greeting + close. One file is reused from the approved prototype
(`lang_ja_count.mp3` is the prototype's `count_ja.mp3` — the spoken
line is byte-identical).

**Spoken text is cleaned like v.2's `cleanForSpeech()`:** romaji in
parentheses is stripped before speaking so a word is never said twice
("いち (ichi)" shows both on screen, the voice says it once). Screen
text is unchanged. Japanese on screen is hiragana/katakana only, zero
kanji, romaji under every Japanese line. Mandarin keeps its characters.

One known limit: in the English step audio, a Japanese word inside the
English sentence (e.g. "ながい = long") is read by the English voice —
the separate language-line audio (Nanami) carries the correct
pronunciation right after it.

## Teacher mode

Lotus's rules, carried from v.2: short replies (1–3 sentences), teach
Step 1 straight away, one step at a time, every answer ends with an
open-ended question. Hard guard: Annie never sends the same reply
twice in a row — the scripted encouragement rotates its defaults.

## What it deliberately does NOT include

- No LLM, no API key, no model calls — the chat answers are short
  scripted encouragements from keyword matches. A child can type
  anything and Annie answers warmly, but she does not understand
  free text. The `# LLM SWAP-IN POINT` comment in `app.py` marks where
  a real model call plugs in later.
- No sign-in, no account, no database, no tracking.
- No live voice listening — read-aloud only. The child presses play;
  browsers block autoplay without a fresh gesture.
- No paywall, no payment links, no Stripe.

## Deploy path (for later — NOT done yet)

1. Push this folder to a GitHub repo.
2. Streamlit Community Cloud → New app → pick the repo, `app.py`.
   Free tier: public apps are free. **It sleeps after 12 hours with no
   visitors, and the next visitor waits 30–60 seconds for it to wake
   up — there is no 24/7 promise on the free tier.**
3. Share the Streamlit link the same way the v.2 GitHub Pages link is
   shared. No API key is needed at any step.

## Sandbox-only notes (from the prototype build)

- `edge-tts --list-voices` fails in this sandbox with
  `SSL CERTIFICATE_VERIFY_FAILED` — the egress proxy's CA is not in
  edge-tts's pinned certifi bundle. `generate_audio.py` builds an SSL
  context from the system CA store and passes it in, and falls back to
  `synthesize_ws.py` (which speaks the same protocol through the
  lenient `websockets` client) when plain edge-tts fails. On a normal
  machine or Streamlit Cloud, plain edge-tts works unchanged.
- The prototype's `count_ja.mp3` was reused verbatim (see above).
