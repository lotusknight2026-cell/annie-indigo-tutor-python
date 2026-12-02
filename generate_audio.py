#!/usr/bin/env python3
"""Generate ALL pre-recorded voice lines for the full Annie Python tutor.

Voices (free Microsoft Edge read-aloud voices, no API key), all at
rate +0% (normal speech) and pitch +0Hz:
  English  : en-US-AriaNeural    (soft female)
  Spanish  : es-ES-ElviraNeural  (soft female)
  Japanese : ja-JP-NanamiNeural  (soft female)
  Hindi    : hi-IN-SwaraNeural   (soft female)
  French   : fr-FR-YvetteNeural  (soft female — SUBSTITUTION: the brief
              named fr-FR-DeniseNeural, which does not exist in the
              edge-tts voice list; YvetteNeural is the only fr-FR
              female voice listed)
  Mandarin : zh-CN-XiaoxiaoNeural (soft female)
  Russian  : ru-RU-SvetlanaNeural (soft female)

Every line comes from labs.json (the v.2 port) — nothing invented.
Spoken text is cleaned exactly like v.2's cleanForSpeech(): romaji in
parentheses is stripped so a word is never said twice ("ichi (ichi)"
becomes "ichi" on screen text, but the voice says it once). Screen text
is unchanged — only the spoken version is cleaned.

Resumable: files that already exist and are non-empty are skipped.
Run again after a failure and it picks up where it stopped.

Regenerate with:  python generate_audio.py
Requires: pip install -r requirements.txt

Network note: edge-tts talks to speech.platform.bing.com. In sandboxed
environments behind a TLS-intercepting egress proxy, aiohttp's default
certifi bundle does not trust the proxy CA, so we build an SSL context
from the system CA store and pass it in (plus the proxy from the
HTTPS_PROXY env var). On a normal machine / Streamlit Cloud this is
unnecessary — the Communicate call works with no connector and no proxy.
If plain edge-tts fails on a line, we fall back to synthesize_ws.py,
which speaks the same protocol through the lenient `websockets` client.
"""
import asyncio
import json
import os
import re
import ssl
import sys

import aiohttp
import edge_tts
import edge_tts.communicate
import edge_tts.network
import edge_tts.voices

_SYSTEM_CTX = ssl.create_default_context()
edge_tts.network.SSL_CTX = _SYSTEM_CTX
edge_tts.communicate.SSL_CTX = _SYSTEM_CTX
edge_tts.voices.SSL_CTX = _SYSTEM_CTX

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(HERE, "audio")

VOICES = {
    "en": "en-US-AriaNeural",
    "es": "es-ES-ElviraNeural",
    "ja": "ja-JP-NanamiNeural",
    "hi": "hi-IN-SwaraNeural",
    "fr": "fr-FR-YvetteNeural",   # substitution — see header
    "zh": "zh-CN-XiaoxiaoNeural",
    "ru": "ru-RU-SvetlanaNeural",
}
LANG_CODE = {"spanish": "es", "japanese": "ja", "hindi": "hi",
             "french": "fr", "mandarin": "zh", "russian": "ru"}
RATE = "+0%"      # normal speech rate — NOT slowed
PITCH = "+0Hz"

# ---------------------------------------------------------------- clean
# Port of v.2 agent.js cleanForSpeech(): say each word ONCE. The TEXT
# shows a word twice on purpose (script + romaji, e.g. "いち (ichi)"),
# so the voice would read both parts. Strip the romaji before speaking.
_EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F]")
_ROMAJI_PAREN_RE = re.compile(
    r"\s*\([A-Za-z\u0101\u0113\u012b\u014d\u016b\u00e0\u00e1\u00e2\u00e4\u00e8\u00e9"
    r"\u00ea\u00eb\u00ec\u00ed\u00ee\u00ef\u00f2\u00f3\u00f4\u00f6\u00f9\u00fa\u00fb"
    r"\u00fc\u01ce\u011b\u01d0\u01d2\u01d4\u01d6\u01d8\u01da\u01dc\s\-']+\)")
_SCRIPT = r"\u3040-\u30ff\u4e00-\u9fff\u0900-\u097f"


def clean_for_speech(text: str) -> str:
    t = _EMOJI_RE.sub("", text)
    t = t.replace("**", "")
    t = _ROMAJI_PAREN_RE.sub("", t)
    # "ながい nagai =" -> "ながい ="
    t = re.sub(r"([" + _SCRIPT + r"]+)\s+[a-z\u0101\u0113\u012b\u014d\u016b"
               r"\u00e0\u00e1\u00e2\u00e4\u00e8\u00e9\u00ea\u00eb\u00ec\u00ed"
               r"\u00ee\u00ef\u00f2\u00f3\u00f4\u00f6\u00f9\u00fa\u00fb\u00fc"
               r"\u01ce\u011b\u01d0\u01d2\u01d4\u01d6\u01d8\u01da\u01dc]+(?=\s*=)",
               r"\1", t)
    # attached romaji: "せーの！Seeno!" -> "せーの！"
    t = re.sub(r"([" + _SCRIPT + r"]+)([!！?？]?)[A-Za-z]+[!！?？]?(?=[,\s]|$)",
               r"\1\2", t)
    # spaced lowercase romaji: "ぐ gu" -> "ぐ"
    t = re.sub(r"([" + _SCRIPT + r"]+)([!！?？]?)\s+[a-z]+(?=[,\.\)\n!$?]|$)",
               r"\1\2", t)
    t = re.sub(r"\n+", " ", t)
    t = re.sub(r"\s+", " ", t)
    return t.strip()


def words_of(pairs):
    """Foreign-side words from a LANG word list, cleaned for speech."""
    return [clean_for_speech(w[1]) for w in pairs]


def build_lines(data):
    """Return the full (filename, voice, spoken-text) inventory."""
    lines = []
    lang = data["LANG"]
    acts = data["ACTIVITIES"]

    # ---- greeting + close -------------------------------------------
    lines.append(("greet_en.mp3", VOICES["en"],
                  "Hi, I'm Annie Indigo! What shall we do first — "
                  "build something, or practise a language?"))
    lines.append(("close_en.mp3", VOICES["en"],
                  "That's our 10 minutes for today! Come back tomorrow — "
                  "I'll be here, 24/7. The Kitchen Table is yours. "
                  "Let Your Talents Shine."))

    # ---- labs --------------------------------------------------------
    for act in acts:
        lid = act["id"]
        lcode = LANG_CODE.get(act.get("lang") or "")
        steps = act["steps"]
        n = len(steps)
        # intro
        lines.append((f"lab_{lid}_intro_en.mp3", VOICES["en"],
                      f"Let's build the {act['name']}! {act['week']}. "
                      f"About {act['time']}."))
        if lcode:
            lines.append((f"lab_{lid}_intro_{lcode}.mp3", VOICES[lcode],
                          clean_for_speech(lang[act["lang"]]["hello"])))
        # steps
        for i, st in enumerate(steps):
            k = i + 1
            last = (k == n)
            if k == 1:
                q = " What do you notice when you try it?"
            elif last:
                q = (" You did it! " + act["eq"]
                     + " What did you learn from this build?"
                     + ((" Quick check: " + act["ai"]) if act.get("ai") else ""))
            else:
                q = " What do you notice?"
            lines.append((f"lab_{lid}_step{k}_en.mp3", VOICES["en"],
                          clean_for_speech(f"Step {k} of {n}: {st['text']}") + q))
            if st.get("lang_line") and lcode:
                lines.append((f"lab_{lid}_step{k}_{lcode}.mp3", VOICES[lcode],
                              clean_for_speech(st["lang_line"])))
        # done
        lines.append((f"lab_{lid}_done_en.mp3", VOICES["en"],
                      f"You finished {act['name']}! {act['eq']} "
                      "What was your favourite part?"))

    # ---- languages ---------------------------------------------------
    for key, L in lang.items():
        code = LANG_CODE[key]
        voice = VOICES[code]
        joiner = "、 " if code == "ja" else ", "
        lines.append((f"lang_{code}_hello.mp3", voice,
                      clean_for_speech(L["hello"])))
        nums = [clean_for_speech(w[1]) for w in L["numbers"]]
        lines.append((f"lang_{code}_count.mp3", voice,
                      joiner.join(nums) + ("。" if code == "ja" else ".")))
        lines.append((f"lang_{code}_words.mp3", voice,
                      ", ".join(words_of(L["build"])) + "."))
        lines.append((f"lang_{code}_feelings.mp3", voice,
                      ", ".join(words_of(L["feelings"])) + "."))
        lines.append((f"lang_{code}_ask.mp3", voice,
                      clean_for_speech(L["ask"][0])))
        lines.append((f"lang_{code}_welldone.mp3", voice,
                      clean_for_speech(L["wellDone"])))
        for num, word in L["numbers"]:
            lines.append((f"lang_{code}_num_{num}.mp3", voice,
                          clean_for_speech(word)))
            lines.append((f"lang_{code}_quiz_q{num}.mp3", VOICES["en"],
                          f"How do you say {num} in {L['label']}?"))

    # Japanese everyday words (CORE_KNOWLEDGE.japaneseCommon)
    jc = [clean_for_speech(w[1])
          for w in data["CORE_KNOWLEDGE"]["japaneseCommon"]]
    lines.append(("lang_ja_common.mp3", VOICES["ja"], ", ".join(jc) + "."))

    # ---- articles / courses -----------------------------------------
    for key, A in data["ARTICLES"].items():
        lines.append((f"article_{key}.mp3", VOICES["en"],
                      clean_for_speech(A["bigIdea"])))
    lines.append(("courses_en.mp3", VOICES["en"],
                  "Here are the courses, with the real prices — "
                  "no surprises."))

    # ---- core knowledge intros ---------------------------------------
    ck = data["CORE_KNOWLEDGE"]
    lines.append(("know_steelwheel.mp3", VOICES["en"],
                  "STEEL WHEEL — 26 weeks, 26 languages. Want to try "
                  "Week 1? Build the Paper Bridge, the Paper Tower, or "
                  "Float or Sink — in Spanish."))
    lines.append(("know_homework.mp3", VOICES["en"],
                  "Homework — how to motivate without a fight. Which one "
                  "will you try tonight — the same spot, the small steps, "
                  "or the encouraging words?"))
    lines.append(("know_aiethics.mp3", VOICES["en"],
                  "AI ethics — Human, AI, Human. That is the Kitchen "
                  "Table Rule: AI Helps, Humans Decide. Want the full "
                  "story? You can read the AI in schools article from "
                  "the menu."))
    lines.append(("know_sel.mp3", VOICES["en"],
                  "SEL — the 5 CASEL competencies. Which one do you want "
                  "to practise today — naming a feeling, calming down, or "
                  "seeing someone else's side?"))
    lines.append(("know_homeschool.mp3", VOICES["en"],
                  "Homeschooling — what works at the kitchen table. Keep "
                  "it short and interest-led: a 10-minute build your "
                  "child chose beats an hour they did not."))
    lines.append(("know_stemideas.mp3", VOICES["en"],
                  "More STEM ideas from the classroom guides — all "
                  "household items, all ages 4 to 10. Pick one and I "
                  "will teach it to you step by step — try it, then tell "
                  "me what happened."))
    lines.append(("know_academy.mp3", VOICES["en"],
                  "A.I. Student Academy — K-6 courses. The complete K-6 "
                  "bundle is $97."))
    lines.append(("know_japanese.mp3", VOICES["en"],
                  "The most common Japanese words — the ones people "
                  "actually use every day. Try one: say ohayou in the "
                  "morning, arigatou when someone helps you."))
    lines.append(("know_python.mp3", VOICES["en"],
                  "Python for beginners — K-6 basics only. Annie is NOT "
                  "a Python coach. This is the very first step only."))
    lines.append(("know_engagement.mp3", VOICES["en"],
                  "How to get kids excited about STEM. Which one will "
                  "you try first, a daily build time, a real-world trip, "
                  "or a family STEM night?"))

    # ---- feelings replies + SAT challenge ----------------------------
    for f, text in data["FEELINGS"].items():
        lines.append((f"feel_{f}.mp3", VOICES["en"], clean_for_speech(text)))
    lines.append(("sat_q.mp3", VOICES["en"],
                  clean_for_speech(data["SAT"]["question"])))
    lines.append(("sat_yes.mp3", VOICES["en"],
                  clean_for_speech(data["SAT"]["correct"])))
    lines.append(("sat_hint.mp3", VOICES["en"],
                  clean_for_speech(data["SAT"]["hint"])))

    return lines


async def main() -> None:
    with open(os.path.join(HERE, "labs.json"), encoding="utf-8") as f:
        data = json.load(f)
    lines = build_lines(data)
    os.makedirs(OUT_DIR, exist_ok=True)

    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    connector = aiohttp.TCPConnector(ssl=ssl.create_default_context())

    # Reuse the prototype's Japanese count audio: the spoken text is
    # byte-identical ("いち、 に、 さん、 よん、 ご、 ろく、 なな、 はち、
    # きゅう、 じゅう。"), so copy it instead of regenerating.
    proto_count = os.path.join(
        HERE, "..", "annie-python-prototype", "audio", "count_ja.mp3")
    dest_count = os.path.join(OUT_DIR, "lang_ja_count.mp3")
    if os.path.exists(proto_count) and not os.path.exists(dest_count):
        import shutil
        shutil.copyfile(proto_count, dest_count)
        print("lang_ja_count.mp3: copied from prototype (identical line)")

    done = skipped = failed = 0
    failures = []
    for idx, (filename, voice, text) in enumerate(lines, 1):
        path = os.path.join(OUT_DIR, filename)
        if os.path.exists(path) and os.path.getsize(path) > 0:
            skipped += 1
            continue
        size = 0
        last_error = None
        try:
            communicate = edge_tts.Communicate(
                text, voice, rate=RATE, pitch=PITCH,
                proxy=proxy, connector=connector,
                connect_timeout=30, receive_timeout=120,
            )
            await communicate.save(path)
            size = os.path.getsize(path)
        except Exception as exc:  # noqa: BLE001 - fallback below
            last_error = exc
        if size == 0:
            try:
                from synthesize_ws import synthesize as ws_synthesize
                size = await ws_synthesize(text, voice, path,
                                           rate=RATE, pitch=PITCH)
            except Exception as exc:  # noqa: BLE001 - recorded, not fatal
                failures.append((filename, repr(last_error), repr(exc)))
                failed += 1
                print(f"[{idx}/{len(lines)}] FAILED {filename}: "
                      f"edge-tts {last_error!r} / ws {exc!r}")
                continue
        done += 1
        if idx % 25 == 0 or idx == len(lines):
            print(f"[{idx}/{len(lines)}] {filename}: {size} bytes "
                  f"({voice}) — done {done}, skipped {skipped}, "
                  f"failed {failed}")

    print(f"\nDone — {done} generated, {skipped} already there, "
          f"{failed} failed, {len(lines)} total in {OUT_DIR}")
    if failures:
        print("Failures (re-run to retry — existing files are skipped):")
        for name, e1, e2 in failures:
            print(f"  {name}: {e1} / {e2}")
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
