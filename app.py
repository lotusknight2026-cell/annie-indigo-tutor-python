"""Annie Indigo — full Python tutor (v.2 content, scripted + pre-recorded voice).

The complete Annie Indigo Tutor v.2, rebuilt in Python from
labs.json — every lab, every language, both AI articles, the courses,
and the core tutor knowledge, ported from agent.js. NO LLM, NO API
key, NO sign-in, NO personal-data collection anywhere (no name field,
no email, no age/location/photos — nothing is asked for, nothing is
stored). Chat history lives only in the browser session.

Teacher mode (Lotus's rules): short replies, Step 1 straight away, one
step at a time, every step ends with an open-ended question. Hard guard
carried from v.2: Annie never sends the same reply twice in a row.

Voice: pre-generated MP3s in audio/ — en-US-AriaNeural (English),
es-ES-ElviraNeural (Spanish), ja-JP-NanamiNeural (Japanese),
hi-IN-SwaraNeural (Hindi), fr-FR-YvetteNeural (French — the brief
named fr-FR-DeniseNeural, which does not exist; YvetteNeural is the
only fr-FR female voice listed), zh-CN-XiaoxiaoNeural (Mandarin),
ru-RU-SvetlanaNeural (Russian). All at rate +0% (normal speech).
Japanese on screen is hiragana/katakana only, with romaji under every
Japanese line. Mandarin keeps its characters, as in v.2.

Audio players are plain HTML <audio> tags via st.html (neither
st.audio nor components.html takes a key, so they cannot be rewound —
the replay counter is baked into the HTML itself, changing it rebuilds
the players from 0:00, which is what 'Hear it again' uses). No
autoplay: browsers block it without a fresh gesture, and st.html does
not run scripts — the child presses play.

Content lives in labs.json, so Lotus's content can be updated without
touching this code. To add a line: add it to labs.json, run
generate_audio.py, and it appears.

Run:  pip install -r requirements.txt
       streamlit run app.py
"""
import base64
import json
import random
import re
import time
import urllib.parse
from pathlib import Path

import streamlit as st

HERE = Path(__file__).parent
AUDIO_DIR = HERE / "audio"

# Unzip the bundled voice files on first run if they are missing (e.g.
# Streamlit Cloud, where the repo ships audio.zip instead of 325 loose
# MP3s). Local runs already have audio/, so this is a no-op there.
_AUDIO_ZIP = HERE / "audio.zip"
if _AUDIO_ZIP.exists() and not (AUDIO_DIR / "lang_ja_count.mp3").exists():
    import zipfile
    with zipfile.ZipFile(_AUDIO_ZIP) as _zf:
        _zf.extractall(HERE)
DATA = json.loads((HERE / "labs.json").read_text(encoding="utf-8"))
LANG = DATA["LANG"]
ACTIVITIES = {a["id"]: a for a in DATA["ACTIVITIES"]}
ACTIVITY_ORDER = [a["id"] for a in DATA["ACTIVITIES"]]
LANG_CODE = {"spanish": "es", "japanese": "ja", "hindi": "hi",
             "french": "fr", "mandarin": "zh", "russian": "ru"}

st.set_page_config(
    page_title="Annie Indigo — Bilingual STEAM Tutor",
    page_icon="💜",
    layout="centered",
)

# ---------------------------------------------------------------- links
COURSE_BUTTONS = [
    ("STEEL WHEEL — $111", "https://lotusindigo.gumroad.com/l/srepcf"),
    ("A.I. Student Academy — $97", "https://lotusindigo.gumroad.com/l/vpgqfh"),
    ("Indigo Creation Station — $113",
     "https://lotusindigo.gumroad.com/l/indigo-creation-station"),
    ("Substack — Lotus Indigo", "https://lotusindigo.substack.com/"),
    ("Linktree — everything Lotus Indigo", "https://linktr.ee/lotusknight2026"),
]
CONTACT_EMAIL = DATA["CONTACT_EMAIL"]
LAB_SUMMARY_EMAIL = DATA["LAB_SUMMARY_EMAIL"]

LAB_GROUPS = [
    ("STEEL WHEEL Week 1 — Español", ["bridge", "tower", "float"]),
    ("STEEL WHEEL Week 2 — Japanese", ["ramen", "origami"]),
    ("STEEL WHEEL Week 4 — French", ["crepes"]),
    ("Free LAB — 5 STEM + EQ Projects", ["rainbow", "snowflake", "boardgame",
                                          "calmlab", "aigame"]),
    ("The Indigo Creation Station", ["squish", "ornament", "snowday",
                                     "thanksgiving"]),
    ("Alternative labs — STEEL WHEEL", ["applebalance", "marblemaze",
                                         "bridgegap", "numberdart",
                                         "softcatapult", "asteroid", "rocket"]),
]

# ---------------------------------------------------------------- audio
def _b64(path: str) -> str:
    """Base64-encode one pre-recorded MP3 so it can ride inside the page."""
    return base64.b64encode((AUDIO_DIR / path).read_bytes()).decode("ascii")


def _players(items, replay: int) -> None:
    """Read-aloud players for one stage, rendered as plain HTML.

    items: list of (label, filename). A missing file is skipped with a
    note instead of crashing the page — the text is always on screen.
    """
    parts = [f"<!-- annie-players replay={replay} -->"]
    for label, fname in items:
        full = AUDIO_DIR / fname
        if not full.exists():
            parts.append(f"<div>🔊 {label} — audio not ready yet</div>")
            continue
        parts.append(f"<div>🔊 {label}</div>")
        parts.append(
            f'<audio controls style="width:100%" preload="auto" '
            f'src="data:audio/mp3;base64,{_b64(fname)}"></audio>')
    st.html("\n".join(parts))


def _audio(path: str) -> None:
    """Play one pre-recorded line (no rewind needed)."""
    full = AUDIO_DIR / path
    if full.exists():
        st.audio(str(full), format="audio/mp3")
    else:
        st.caption(f"Audio not ready yet: {path}")


# ---------------------------------------------------------------- replies
HAPPY_WORDS = {"happy", "great", "good", "fun", "excited", "awesome",
               "feliz", "うれしい", "ureshii", "खुश", "khush",
               "heureux", "heureuse", "开心", "kaixin", "счастливый"}
FRUSTRATED_WORDS = {"frustrated", "sad", "mad", "angry", "hard", "difficult",
                    "frustrado", "frustrada", "くやしい", "kuyashii",
                    "निराश", "niraash", "frustré", "frustrée",
                    "沮丧", "jǔsàng", "расстроенный"}
NERVOUS_WORDS = {"nervous", "scared", "worried", "dokidoki", "どきどき",
                 "excited"}
YES_WORDS = {"yes", "yeah", "yep", "ok", "okay", "sí", "si", "oui",
             "はい", "hai", "हाँ", "haan", "da", "да"}
DEFAULT_REPLIES = [
    "Great thinking! Let's keep going.",
    "Good — let's keep building!",
    "Nice noticing! What happens next?",
]


def scripted_reply(answer: str) -> str:
    """Short scripted encouragement for the child's answer.

    Deliberately simple: a couple of keyword matches, then a warm
    default that rotates so Annie never sends the same reply twice in
    a row (the v.2 hard guard). No free-text parsing, no memory of the
    answer, no personal-data handling — the answer is never stored
    anywhere beyond this browser session.
    """
    text = answer.strip().lower()
    if any(w in text for w in HAPPY_WORDS):
        cand = "That happy feeling is the best part of building. Nice work!"
    elif any(w in text for w in FRUSTRATED_WORDS):
        cand = ("That frustrated feeling means your brain was working hard. "
                "Builders feel that too — and then they try again.")
    elif any(w in text for w in NERVOUS_WORDS):
        cand = "Excited and a little nervous is exactly how scientists feel!"
    elif any(w in text for w in ("tape", "テープ", "teepu")):
        cand = "Tape is a great fix — real builders use it all the time."
    elif any(w in text for w in YES_WORDS):
        cand = "Yes! Let's keep going."
    elif any(w in text for w in ("いち", "に", "さん", "ichi", "ni", "san",
                                "uno", "dos", "tres", "un", "deux", "trois",
                                "एक", "ek", "一", "yī", "один", "adin")):
        cand = "Great counting! Say each number out loud every time."
    else:
        cand = None
    if cand is None or cand == st.session_state.get("last_reply"):
        # Rotate the defaults so the reply is never the same twice.
        idx = st.session_state.get("default_idx", 0)
        cand = DEFAULT_REPLIES[idx % len(DEFAULT_REPLIES)]
        st.session_state.default_idx = idx + 1
        if cand == st.session_state.get("last_reply"):
            cand = DEFAULT_REPLIES[(idx + 1) % len(DEFAULT_REPLIES)]
            st.session_state.default_idx = idx + 2
    st.session_state.last_reply = cand
    return cand

    # LLM SWAP-IN POINT — full rebuild only.
    # When this tutor grows a real model, replace the scripted_reply()
    # call below with a model call, e.g.:
    #   reply = llm_chat(messages=[SYSTEM_PROMPT, *history, user_answer])
    # The model then answers the child's open question in their language,
    # stays in teacher mode (short replies, one step at a time, ends with
    # an open question), and never asks for personal details. The step
    # text, audio files, and course links above stay exactly as they are.


# ---------------------------------------------------------------- state
for _key, _default in [
    ("screen", "home"), ("lang", None), ("lab", None), ("stage", 0),
    ("replay", 0), ("chat", []), ("last_reply", None), ("default_idx", 0),
    ("quiz", None), ("sat", False), ("closed", False),
    ("lab_started_at", None), ("explore", None), ("sat_result", None),
]:
    if _key not in st.session_state:
        st.session_state[_key] = _default


def go(screen: str, **kw) -> None:
    """Navigate: reset the per-screen chat, then rerun."""
    st.session_state.screen = screen
    st.session_state.chat = []
    st.session_state.closed = False
    st.session_state.sat_result = None
    for k, v in kw.items():
        st.session_state[k] = v
    st.rerun()


def show_chat() -> None:
    """Render the in-memory chat history, then the answer box."""
    for who, text in st.session_state.chat:
        with st.chat_message(who):
            st.write(text)
    answer = st.chat_input("Answer Annie — in your language, or in English…")
    if answer:
        st.session_state.chat.append(("user", answer))
        # LLM SWAP-IN POINT: replace scripted_reply(answer) with a model
        # call here when the real tutor is built. See scripted_reply().
        reply = scripted_reply(answer)
        st.session_state.chat.append(("assistant", reply))
        st.rerun()


def nav_buttons(*buttons) -> None:
    """A row of navigation buttons: (label, screen, kwargs)."""
    cols = st.columns(len(buttons))
    for col, (label, screen, kw) in zip(cols, buttons):
        with col:
            if st.button(label, use_container_width=True):
                go(screen, **kw)


def lab_summary_text() -> str:
    """Plain-text summary of the current lab (for download / email)."""
    lab = ACTIVITIES.get(st.session_state.lab or "")
    lines = ["Annie Indigo — Lab summary"]
    lines.append("Activity: " + (lab["name"] + " (" + lab["week"] + ")"
                                  if lab else "No activity yet"))
    lines.append("Steps done: " + (str(st.session_state.stage)
                                    if lab else "0"))
    lines.append("Language: " + (LANG[st.session_state.lang]["label"]
                                 if st.session_state.lang else "English"))
    lines.append("Date: " + time.strftime("%Y-%m-%d %H:%M"))
    lines.append("")
    lines.append("Chat:")
    for who, text in st.session_state.chat:
        lines.append(("Annie: " if who == "assistant" else "Child: ") + text)
    lines.append("")
    lines.append("The Kitchen Table is yours. Let Your Talents Shine. "
                 "- Lotus Indigo")
    return "\n".join(lines)


# ---------------------------------------------------------------- home
def screen_home() -> None:
    st.title("Annie Indigo 💜")
    st.caption("Bilingual STEAM Tutor · STEEL WHEEL™ · Ages 4–10 · "
               "10 minutes, household items only")
    st.info("Hi, I'm Annie Indigo! What shall we do first — build "
            "something, or practise a language?")
    _audio("greet_en.mp3")
    col1, col2 = st.columns(2)
    with col1:
        if st.button("🔬 Build a lab (STEM)", use_container_width=True):
            go("stem")
        if st.button("📰 AI in schools article", use_container_width=True):
            go("explore", explore="articles_schools")
        if st.button("💬 How do I feel?", use_container_width=True):
            go("feelings")
        if st.button("📖 Explore & learn", use_container_width=True):
            go("explore", explore="index")
    with col2:
        if st.button("🗣️ Practise a language", use_container_width=True):
            go("language")
        if st.button("📚 Courses & prices", use_container_width=True):
            go("explore", explore="courses")
        if st.button("🧮 SAT challenge", use_container_width=True):
            go("explore", explore="sat")
        if st.button("📰 Who Is Teaching the Teacher?",
                     use_container_width=True):
            go("explore", explore="articles_teacher")
    st.divider()
    st.caption("No name needed, no email, no sign-in — nothing about you "
               "is asked for or saved. Everything here is free to use, "
               "24 hours a day, 365 days a year.")
    st.caption("Questions for a grown-up: " + CONTACT_EMAIL)


def screen_stem() -> None:
    st.title("🔬 Build a lab")
    st.caption("Every lab takes about 10 minutes and uses things you "
               "already have at home. Pick one — Annie teaches Step 1 "
               "straight away.")
    for title, ids in LAB_GROUPS:
        st.subheader(title)
        for lid in ids:
            lab = ACTIVITIES[lid]
            if st.button(f"{lab['name']} — {lab['time']}",
                         key=f"lab-{lid}", use_container_width=True):
                st.session_state.lab = lid
                st.session_state.stage = 0
                st.session_state.lab_started_at = time.time()
                go("lab")
    st.info("Week 3 Hindi activities aren't built yet — but Hindi counting, "
            "words, and quiz are ready under Practise a language.")
    nav_buttons(("🏠 Home", "home", {}), ("🗣️ Languages", "language", {}))


def screen_language() -> None:
    st.title("🗣️ Practise a language")
    st.caption("Pick a language — count, learn the build words and the "
               "feeling words, and take the quiz. STEEL WHEEL weeks 1–6 "
               "start in Spanish, Japanese, Hindi, French, Mandarin, "
               "and Russian.")
    for key, L in LANG.items():
        if st.button(f"{L['flag']} {L['label']} — {L['week']}",
                     key=f"lang-{key}", use_container_width=True):
            go("lang", lang=key)
    nav_buttons(("🏠 Home", "home", {}), ("🔬 Build a lab", "stem", {}))


# ---------------------------------------------------------------- language
def screen_lang() -> None:
    key = st.session_state.lang
    L = LANG[key]
    code = LANG_CODE[key]
    st.title(f"{L['flag']} {L['label']}")
    st.caption(f"{L['week']} · STEEL WHEEL™")
    if key == "hindi":
        st.info("Week 3 Hindi activities aren't built yet — but we can "
                "count, learn words, and quiz in Hindi right now.")
    st.info(L["hello"])
    _audio(f"lang_{code}_hello.mp3")

    # Count 1–10
    st.subheader("Count 1–10")
    for num, word in L["numbers"]:
        st.write(f"**{num}** — {word}")
    _audio(f"lang_{code}_count.mp3")
    if st.button("🧮 Quiz me — numbers", use_container_width=True):
        st.session_state.quiz = {
            "lang": key,
            "qs": random.sample(L["numbers"], 5),
            "idx": 0, "score": 0,
        }
        go("lang", lang=key)

    # Build words
    st.subheader("Build words")
    for eng, foreign in L["build"]:
        st.write(f"**{eng}** — {foreign}")
    _audio(f"lang_{code}_words.mp3")

    # Feeling words
    st.subheader("Feeling words")
    for eng, foreign in L["feelings"]:
        st.write(f"**{eng}** — {foreign}")
    _audio(f"lang_{code}_feelings.mp3")

    # French recipe (Week 4)
    if key == "french" and L.get("recipe"):
        st.subheader("🍳 French Crêpes — the recipe")
        for item in L["recipe"]:
            st.write(f"• {item}")
        st.caption("A grown-up handles the hot pan.")

    # Japanese everyday words
    if key == "japanese":
        st.subheader("Everyday words — the ones people actually use")
        for eng, foreign in DATA["CORE_KNOWLEDGE"]["japaneseCommon"]:
            st.write(f"**{eng}** — {foreign}")
        _audio("lang_ja_common.mp3")

    # One open question, then the child answers
    st.subheader("Annie asks")
    st.info(L["ask"][0])
    _audio(f"lang_{code}_ask.mp3")
    show_chat()

    # ---- quiz -------------------------------------------------------
    # The feedback for the last answer is stored in the quiz dict so it
    # survives the rerun — a message shown only in the run where the
    # button was clicked would vanish before the child can read it.
    quiz = st.session_state.get("quiz")
    if quiz and quiz["lang"] == key:
        st.divider()
        last = quiz.get("last")
        if last:
            if last["ok"]:
                st.success(L["wellDone"])
                _audio(f"lang_{code}_welldone.mp3")
            else:
                st.info(f"The answer is **{last['correct']}**.")
                _audio(f"lang_{code}_num_{last['num']}.mp3")
        if quiz["idx"] < len(quiz["qs"]):
            num, correct = quiz["qs"][quiz["idx"]]
            st.subheader(f"Quiz — question {quiz['idx'] + 1} of 5")
            st.write(f"How do you say **{num}** in {L['label']}?")
            _audio(f"lang_{code}_quiz_q{num}.mp3")
            # A plain text box (not a second chat input — Streamlit only
            # allows one chat input per page). The key includes the
            # question index, so each new question starts with an empty
            # box (setting a widget's session-state value after it is
            # created in the same run is not allowed).
            qidx = quiz["idx"]
            answer = st.text_input("Type your answer in " + L["label"] + "…",
                                   key=f"quiz-answer-{qidx}")
            if st.button("Check my answer", key=f"quiz-check-{qidx}") and answer:
                a = answer.strip().lower()
                c = correct.strip().lower()
                ok = (a == c or a == c.split(" ")[0]
                      or (c in a and len(a) > 2))
                if ok:
                    st.session_state.quiz["score"] += 1
                st.session_state.quiz["last"] = {
                    "ok": ok, "num": num, "correct": correct,
                }
                st.session_state.quiz["idx"] += 1
                st.rerun()
        else:
            st.success(f"Quiz done! You got {quiz['score']} out of 5. "
                       f"{L['wellDone']}")
            if st.button("🔁 Play again", use_container_width=True):
                st.session_state.quiz = {
                    "lang": key,
                    "qs": random.sample(L["numbers"], 5),
                    "idx": 0, "score": 0,
                }
                st.rerun()

    nav_buttons(("🏠 Home", "home", {}),
                ("🗣️ All languages", "language", {}),
                ("🔬 Build a lab", "stem", {}))


# ---------------------------------------------------------------- lab
def screen_lab() -> None:
    lab = ACTIVITIES[st.session_state.lab]
    steps = lab["steps"]
    n = len(steps)
    stage = st.session_state.stage
    code = LANG_CODE.get(lab.get("lang") or "")
    started = st.session_state.lab_started_at
    elapsed = ""
    if started:
        mins = int((time.time() - started) / 60)
        elapsed = f" · started {time.strftime('%H:%M', time.localtime(started))} · about {mins} min in"
    st.title(lab["name"])
    st.caption(f"{lab['week']} · {lab['time']}{elapsed}")

    if stage == 0:
        # Intro
        st.info("You need: " + lab["need"])
        st.write("Annie teaches Step 1 straight away — one step at a time. "
                 "Answer her open question after each step, and tell her "
                 "what you notice.")
        items = [("Hear Annie — English", f"lab_{lab['id']}_intro_en.mp3")]
        if code:
            items.append((f"Hear Annie — {LANG[lab['lang']]['label']}",
                          f"lab_{lab['id']}_intro_{code}.mp3"))
        _players(items, st.session_state.replay)
        if st.button("▶️ Start Step 1", use_container_width=True):
            st.session_state.stage = 1
            st.rerun()
    elif 1 <= stage <= n:
        # One step at a time
        st.subheader(f"Step {stage} of {n}")
        step = steps[stage - 1]
        last = (stage == n)
        st.write(step["text"])
        if step.get("lang_line") and code:
            st.write("**" + LANG[lab["lang"]]["label"] + ":** "
                     + step["lang_line"])
        items = [(f"Hear Annie — Step {stage}",
                  f"lab_{lab['id']}_step{stage}_en.mp3")]
        if step.get("lang_line") and code:
            items.append((f"Hear it — {LANG[lab['lang']]['label']}",
                          f"lab_{lab['id']}_step{stage}_{code}.mp3"))
        _players(items, st.session_state.replay)
        if last:
            st.info("**Feelings check-in:** " + lab["eq"])
            if lab.get("ai"):
                st.info("**Quick check:** " + lab["ai"])
            st.write("What did you learn from this build?")
        else:
            st.write("What do you notice when you try it?"
                     if stage == 1 else "What do you notice?")
        show_chat()
        col1, col2, col3 = st.columns(3)
        with col1:
            if last:
                if st.button("🎉 Finish the lab", use_container_width=True):
                    st.session_state.stage = n + 1
                    st.rerun()
            else:
                if st.button("Next step ➡️", use_container_width=True):
                    st.session_state.stage = stage + 1
                    st.rerun()
        with col2:
            if st.button("🔊 Hear it again", use_container_width=True):
                st.session_state.replay += 1
                st.rerun()
        with col3:
            if st.button("⏱️ Done for today", use_container_width=True):
                st.session_state.stage = n + 1
                st.session_state.closed = True
                st.rerun()
    else:
        # Done — keep building
        if st.session_state.closed:
            st.success("That's our 10 minutes for today! Come back "
                       "tomorrow — I'll be here, 24/7.")
            _audio("close_en.mp3")
        else:
            st.success(f"You finished {lab['name']}! {lab['eq']} "
                       "What was your favourite part?")
            _audio(f"lab_{lab['id']}_done_en.mp3")
        show_chat()
        st.subheader("Keep building")
        for label, url in COURSE_BUTTONS:
            st.link_button(label, url, use_container_width=True)
        st.divider()
        st.download_button(
            "⬇️ Download lab summary",
            data=lab_summary_text(),
            file_name=f"annie-lab-{lab['id']}.txt",
            mime="text/plain",
            use_container_width=True,
        )
        body = urllib.parse.quote(
            f"My child finished {lab['name']} with Annie Indigo "
            f"({lab['week']}, {lab['time']}). Steps done: "
            f"{st.session_state.stage}.")
        st.link_button(
            "📧 Email my lab to Lotus",
            f"mailto:{LAB_SUMMARY_EMAIL}?subject="
            f"{urllib.parse.quote('Lab summary — ' + lab['name'])}"
            f"&body={body}",
            use_container_width=True,
        )
        st.caption("The email opens in your own mail app — nothing is sent "
                   "until a grown-up taps Send.")
        col1, col2 = st.columns(2)
        with col1:
            if st.button("🔬 Build another lab", use_container_width=True):
                go("stem")
        with col2:
            if st.button("🏠 Home", use_container_width=True):
                go("home")

    if stage <= n:
        nav_buttons(("🔬 All labs", "stem", {}), ("🏠 Home", "home", {}))


# ---------------------------------------------------------------- explore
def screen_explore() -> None:
    key = st.session_state.explore
    ck = DATA["CORE_KNOWLEDGE"]
    articles = DATA["ARTICLES"]

    if key in ("articles_schools", "articles_teacher"):
        A = articles["schools" if key == "articles_schools" else "teacher"]
        st.title(A["title"])
        st.info(A["bigIdea"])
        _audio(f"article_{'schools' if key == 'articles_schools' else 'teacher'}.mp3")
        st.subheader("The research")
        for s in A["stats"]:
            st.write(f"• {s}")
        st.subheader("The pain points")
        for p in A["pain"]:
            st.write(f"• {p}")
        st.subheader("What to do")
        for s in A["solutions"]:
            st.write(f"• {s}")
        if A.get("cert"):
            st.info(A["cert"])
        st.link_button("📖 Read the full article",
                       A["url"], use_container_width=True)
        st.write("What do you think — should AI teach, or assist?")
        show_chat()
        other = ("articles_teacher" if key == "articles_schools"
                 else "articles_schools")
        other_label = ("📰 Who Is Teaching the Teacher?" if key == "articles_schools"
                       else "📰 AI in schools article")
        nav_buttons(("🏠 Home", "home", {}),
                    (other_label, "explore", {"explore": other}),
                    ("📚 Courses & prices", "explore", {"explore": "courses"}))

    elif key == "courses":
        st.title("📚 Courses & prices")
        st.caption("Real prices — no surprises. Which one fits your family?")
        _audio("courses_en.mp3")
        for title, price, desc in DATA["COURSES"]:
            st.subheader(f"{title} — {price}")
            st.write(desc)
        st.info("Annie Indigo is the $13 add-on to STEEL WHEEL only — "
                "not to the other courses.")
        st.link_button("Free LAB guide — $0",
                       "https://lotusindigo.gumroad.com/l/bcfloq",
                       use_container_width=True)
        st.caption("Questions for a grown-up: " + CONTACT_EMAIL)
        nav_buttons(("🏠 Home", "home", {}), ("🔬 Build a lab", "stem", {}))

    elif key == "sat":
        st.title("🧮 SAT challenge")
        st.info(DATA["SAT"]["question"])
        _audio("sat_q.mp3")
        answer = st.chat_input("Type your answer — what is x?")
        if answer:
            a = answer.strip().lower()
            if re.search(r"x\s*=\s*2", a) and "3" in a:
                st.session_state.sat_result = "correct"
            else:
                st.session_state.sat_result = "hint"
            st.session_state.chat.append(("user", answer))
            st.rerun()
        # The result is stored in session state so the feedback survives
        # the rerun (a message shown only in the answer's own run would
        # vanish before the child can read it).
        if st.session_state.get("sat_result") == "correct":
            st.success(DATA["SAT"]["correct"])
            _audio("sat_yes.mp3")
        elif st.session_state.get("sat_result") == "hint":
            st.info(DATA["SAT"]["hint"])
            _audio("sat_hint.mp3")
        st.caption("Hint: find two numbers that multiply to 6 and add to 5.")
        nav_buttons(("🏠 Home", "home", {}), ("🔬 Build a lab", "stem", {}))

    elif key == "steelwheel":
        st.title(ck["steelWheel"]["title"])
        st.write(ck["steelWheel"]["text"])
        _audio("know_steelwheel.mp3")
        st.link_button("STEEL WHEEL™ — $111",
                       "https://lotusindigo.gumroad.com/l/srepcf",
                       use_container_width=True)
        nav_buttons(("🏠 Home", "home", {}), ("🔬 Build a lab", "stem", {}))

    elif key == "homework":
        st.title("Homework — how to motivate without a fight")
        for tip in ck["homework"]["tips"]:
            st.write(f"• {tip}")
        st.caption("Source: " + ck["homework"]["source"])
        _audio("know_homework.mp3")
        nav_buttons(("🏠 Home", "home", {}), ("🔬 Build a lab", "stem", {}))

    elif key == "aiethics":
        st.title("AI ethics — Human, AI, Human")
        st.caption("The Kitchen Table Rule: AI Helps, Humans Decide.")
        for rule in ck["aiEthics"]["rules"]:
            st.write(f"• {rule}")
        st.caption("Source: " + ck["aiEthics"]["source"])
        _audio("know_aiethics.mp3")
        nav_buttons(("🏠 Home", "home", {}),
                    ("📰 AI in schools article", "explore",
                     {"explore": "articles_schools"}))

    elif key == "sel":
        st.title("SEL — the 5 CASEL competencies")
        for skill in ck["sel"]["skills"]:
            st.write(f"• {skill}")
        st.write(ck["sel"]["note"])
        st.caption("Source: " + ck["sel"]["source"])
        _audio("know_sel.mp3")
        nav_buttons(("🏠 Home", "home", {}),
                    ("💬 How do I feel?", "feelings", {}))

    elif key == "homeschool":
        st.title("Homeschooling — what works at the kitchen table")
        for tip in ck["homeschool"]["tips"]:
            st.write(f"• {tip}")
        st.caption("Sources: " + ck["homeschool"]["source"])
        st.subheader("A.I. Student Academy — K-6 courses")
        for item in ck["academyK6"]:
            st.write(f"• {item}")
        _audio("know_homeschool.mp3")
        nav_buttons(("🏠 Home", "home", {}),
                    ("📚 Courses & prices", "explore", {"explore": "courses"}))

    elif key == "stemideas":
        st.title("More STEM ideas — household items, ages 4–10")
        for idea in ck["stemIdeas"]:
            st.write(f"**{idea['name']}:** {idea['what']}")
            st.write(f"Annie asks: {idea['ask']}")
        _audio("know_stemideas.mp3")
        nav_buttons(("🏠 Home", "home", {}), ("🔬 Build a lab", "stem", {}))

    elif key == "academy":
        st.title("A.I. Student Academy — K-6 courses")
        for item in ck["academyK6"]:
            st.write(f"• {item}")
        st.write("Complete K-6 Bundle is $97.")
        _audio("know_academy.mp3")
        st.link_button("A.I. Student Academy — $97",
                       "https://lotusindigo.gumroad.com/l/vpgqfh",
                       use_container_width=True)
        nav_buttons(("🏠 Home", "home", {}), ("🔬 Build a lab", "stem", {}))

    elif key == "japanese":
        st.title("The most common Japanese words")
        st.caption("The ones people actually use every day.")
        for eng, foreign in ck["japaneseCommon"]:
            st.write(f"**{eng}** — {foreign}")
        _audio("know_japanese.mp3")
        nav_buttons(("🏠 Home", "home", {}),
                    ("🗣️ Practise Japanese", "lang", {"lang": "japanese"}))

    elif key == "python":
        st.title("Python for beginners — K-6 basics only")
        st.caption(ck["pythonBeginner"]["note"])
        for step in ck["pythonBeginner"]["steps"]:
            st.write(f"**{step['name']}**")
            st.code(step["code"])
            st.write(step["what"])
        _audio("know_python.mp3")
        nav_buttons(("🏠 Home", "home", {}), ("🔬 Build a lab", "stem", {}))

    elif key == "engagement":
        st.title("How to get kids excited about STEM")
        for tip in DATA["ENGAGEMENT_TIPS"]["tips"]:
            st.write(f"• {tip}")
        _audio("know_engagement.mp3")
        nav_buttons(("🏠 Home", "home", {}), ("🔬 Build a lab", "stem", {}))

    else:
        st.title("Explore")
        st.caption("What do you want to know?")
        for label, dest in [
            ("📰 AI in schools article", "articles_schools"),
            ("📰 Who Is Teaching the Teacher?", "articles_teacher"),
            ("STEEL WHEEL — 26 weeks, 26 languages", "steelwheel"),
            ("Homework — how to motivate", "homework"),
            ("AI ethics — Human, AI, Human", "aiethics"),
            ("SEL — feelings are data", "sel"),
            ("Homeschooling — kitchen table tips", "homeschool"),
            ("More STEM ideas", "stemideas"),
            ("A.I. Student Academy — K-6 courses", "academy"),
            ("Most common Japanese words", "japanese"),
            ("Python — the very first step only", "python"),
            ("How to get kids excited about STEM", "engagement"),
        ]:
            if st.button(label, key=f"explore-{dest}", use_container_width=True):
                go("explore", explore=dest)
        nav_buttons(("🏠 Home", "home", {}), ("🔬 Build a lab", "stem", {}))


# ---------------------------------------------------------------- feelings
def screen_feelings() -> None:
    st.title("💬 How do I feel?")
    st.caption("Feelings are data, not drama. Pick one — Annie answers.")
    cols = st.columns(5)
    keys = ["happy", "calm", "stormy", "frustrated", "proud"]
    for col, f in zip(cols, keys):
        with col:
            if st.button(f.capitalize(), key=f"feel-{f}",
                         use_container_width=True):
                st.session_state.chat.append(("user", f))
                st.session_state.chat.append(
                    ("assistant", DATA["FEELINGS"][f]))
                st.session_state.last_reply = DATA["FEELINGS"][f]
                st.rerun()
    show_chat()
    if st.session_state.chat:
        st.divider()
        st.write("That's our 10 minutes for today — or keep talking, "
                 "I'm here. What do you want to do next?")
        _audio("close_en.mp3")
    nav_buttons(("🏠 Home", "home", {}), ("🔬 Build a lab", "stem", {}))


# ---------------------------------------------------------------- router
_screen = st.session_state.screen
if _screen == "home":
    screen_home()
elif _screen == "stem":
    screen_stem()
elif _screen == "language":
    screen_language()
elif _screen == "lang":
    screen_lang()
elif _screen == "lab":
    screen_lab()
elif _screen == "explore":
    screen_explore()
elif _screen == "feelings":
    screen_feelings()
else:
    screen_home()
