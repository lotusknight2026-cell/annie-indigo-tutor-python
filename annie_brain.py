"""Annie Indigo brain: Groq backed tutor, v1 behavior model.

Secrets come from environment variables only, set in Render:
LLM_API_KEY, optional LLM_BASE_URL, optional LLM_MODEL.
Logging is counts only. Message content and first names are never logged.
"""
import logging
import os
import re

import requests

log = logging.getLogger("annie.brain")

LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "https://api.groq.com/openai/v1")
LLM_MODEL = os.environ.get("LLM_MODEL", "openai/gpt-oss-120b")

MANTRA = ("Where no child's voice is unheard. "
          "No child's imagination is unseen. Let Your Talents Shine.")

# Locked exact answer, Dec 20, 2026. Answered deterministically in
# code, never by the LLM, so the short reply rule and token cap can
# never truncate the dates, acronym, or mantra again.
STEEL_WHEEL_ANSWER = (
    "STEEL WHEEL runs 26 weeks plus a Somali bonus, 27 languages in "
    "all, from January 4 to June 27, 2027. Each week has one language "
    "pair, 3 activities, and one EQ check in, about 10 minutes with "
    "household items, for kids ages 4 to 10. STEEL means Science "
    "Teamwork Engineering Emotions Language. WHEEL means Worldwide "
    "Healthy Environmental Educational Learning. " + MANTRA)


def is_steel_wheel_question(text):
    """True for what-is STEEL WHEEL questions, never price questions."""
    low = (text or "").lower().replace("\u2019", "'")
    if "steel wheel" not in low:
        return False
    if any(k in low for k in ("price", "pricing", "cost", "how much",
                              "buy", "purchase", "enroll", "sign up")):
        return False
    patterns = (
        r"what(?:'s| is| does)?\s+(?:the\s+)?steel wheel",
        r"tell me about\s+(?:the\s+)?steel wheel",
        r"explain\s+(?:the\s+)?steel wheel",
        r"how does\s+(?:the\s+)?steel wheel work",
        r"steel wheel\s+(?:mean|means|stand for|acronym)",
        r"^\s*steel wheel\s*\??\s*$",
    )
    return any(re.search(p, low) for p in patterns)

# Locked Dec 20, 2026 California guard. Answered deterministically in
# code, never by the LLM, so Annie can never soften the district
# approval rule or imply a way around a ban, moratorium, filter, or
# approved app list in LAUSD, SDUSD, or any California district.
CALIFORNIA_GUARD_ANSWER = (
    "California guard, plain and clear: Annie Offline is teacher led, "
    "local only, with no cloud student data. Los Angeles Unified has a "
    "one year moratorium on student generative AI use on school devices "
    "for 2026 to 2027. San Diego Unified limits student Chromebooks to "
    "district approved applications, students do not have access to "
    "generative AI chatbots, and by May 26, 2027 software with AI "
    "functions must be district approved only. Default use is teacher "
    "planning and teacher led demonstration only. Student use requires "
    "written district approval first. Annie Offline does not bypass a "
    "district AI ban, moratorium, filter, or approved app list.")


def is_california_guard_question(text):
    """True for California district AI approval and ban questions.

    Covers LAUSD, SDUSD, Los Angeles Unified, San Diego Unified,
    California AI ban or moratorium, district approval, and bypass
    wording. Pure pricing questions stay with the pricing branch
    unless they also ask about a ban, approval, or bypass.
    """
    low = (text or "").lower().replace("\u2019", "'")
    guard_terms = (
        "ai ban", "ban on ai", "banned", "moratorium", "bypass",
        "way around", "get around", "district approval",
        "district approved", "approved app", "approved application",
        "student use", "student facing", "teacher led",
        "teacher planning", "compliant", "compliance", "allowed",
        "permitted", "can students use", "can we use annie",
    )
    has_guard = any(k in low for k in guard_terms)
    price_only = any(k in low for k in (
        "price", "pricing", "prices", "cost", "how much")) and not any(
        k in low for k in ("ban", "moratorium", "bypass", "approval",
                           "approved", "allowed", "compliant"))
    if price_only:
        return False
    if any(k in low for k in ("lausd", "los angeles unified",
                              "sdusd", "san diego unified")):
        return True
    if "california" in low and (has_guard or "annie offline" in low
                                or "ai" in low):
        return True
    if "bypass" in low and any(k in low for k in (
            "annie", "district", "ban", "moratorium", "filter",
            "approved")):
        return True
    if "district approval" in low and any(k in low for k in (
            "annie", "offline", "ai", "student")):
        return True
    return False


# Locked Dec 20, 2026 purchase intent. Course, link, buy, and access
# requests always get the real Beacons links in English, before any
# language practice or translation, even inside a Russian session.
BEACONS_HUB_URL = "https://beacons.ai/lotusindigo13"
STEEL_WHEEL_PRODUCT_URL = (
    "https://shop.beacons.ai/lotusindigo13/"
    "73544037-0b72-49f2-acec-46946bb36536")
PURCHASE_ANSWER = (
    "Here\u2019s your link: STEEL WHEEL course " + STEEL_WHEEL_PRODUCT_URL +
    ". All Indigo Creations courses: " + BEACONS_HUB_URL)


CAPABILITIES_ANSWER = (
    "I can teach you STEM in 27 languages! Ask me: "
    "Say [WORD] in [LANGUAGE] or Link to courses")


def _actual_user_text(text):
    """Strip session-context metadata, leaving the user's request."""
    low = (text or "").lower().replace("\u2019", "'").strip()
    if low.startswith("[session context:") and "] " in low:
        return low.rsplit("] ", 1)[-1].strip()
    return low


def is_greeting(text):
    """Plain greetings reset stale language state, never purchase."""
    return _actual_user_text(text).strip(" .,!?") in (
        "hi", "hello", "hey", "hi annie", "hello annie", "hey annie",
        "hi annie indigo", "hello annie indigo")


def is_capability_question(text):
    """What Annie is for / what she can do, always English."""
    low = _actual_user_text(text).strip(" .,!?")
    patterns = (
        r"^what is annie(?: indigo)? for$",
        r"^what(?:'s| is) annie(?: indigo)?$",
        r"^who are you$",
        r"^what are you for$",
        r"^what (?:all )?can you do(?: annie(?: indigo)?)?$",
        r"^what do you do$",
        r"^how can you help(?: me)?$",
        r"^help$",
    )
    return any(re.match(p, low) for p in patterns)


def is_purchase_intent(text):
    """True for course, link, buy, access, and how-to-get requests."""
    if is_greeting(text) or is_capability_question(text):
        return False
    low = (text or "").lower().replace("\u2019", "'")
    # Session context is metadata, not the user's request.
    if "] " in low and low.startswith("[session context:"):
        low = low.rsplit("] ", 1)[-1]
    patterns = (
        r"\b(?:buy|purchase|enroll|sign\s*up|signup|register|join|checkout|order)\b",
        r"\b(?:course|courses|link|access)\b",
        r"\bhow\s+(?:do|can)\s+i\s+(?:get|find|access|buy|join)\b",
        r"\bwhere\s+(?:do|can)\s+i\s+(?:get|find|access|buy|join)\b",
        r"\bget\s+(?:the\s+)?(?:actual\s+)?steel\s+wheel\b",
        r"\bsteel\s+wheel\s+course\b",
    )
    return any(re.search(p, low) for p in patterns)



# Deterministic common-phrase translation. English framing only, even
# when the active session language is Japanese or another language.
TRANSLATION_PHRASES = {
    ("goodbye", "french"): "In French: Au revoir.\nPronunciation: oh ruh-VWAHR.\nMeaning: Goodbye.",
    ("hello", "french"): "In French: Bonjour.\nPronunciation: bon-ZHOOR.\nMeaning: Hello.",
    ("thank you", "french"): "In French: Merci.\nPronunciation: mehr-SEE.\nMeaning: Thank you.",
    ("please", "french"): "In French: S'il vous pla\u00eet.\nPronunciation: seel voo PLEH.\nMeaning: Please.",
    ("goodbye", "spanish"): "In Spanish: Adi\u00f3s.\nPronunciation: ah-dee-OHS.\nMeaning: Goodbye.",
    ("hello", "spanish"): "In Spanish: Hola.\nPronunciation: OH-lah.\nMeaning: Hello.",
    ("thank you", "spanish"): "In Spanish: Gracias.\nPronunciation: GRAH-see-ahs.\nMeaning: Thank you.",
    ("goodbye", "japanese"): "In Japanese: \u3055\u3088\u3046\u306a\u3089\u3002\nPronunciation: Sayounara.\nMeaning: Goodbye.",
    ("hello", "japanese"): "In Japanese: \u3053\u3093\u306b\u3061\u306f\u3002\nPronunciation: Konnichiwa.\nMeaning: Hello.",
    ("thank you", "japanese"): "In Japanese: \u3042\u308a\u304c\u3068\u3046\u3002\nPronunciation: Arigatou.\nMeaning: Thank you.",
    ("cute", "japanese"): "In Japanese: \u304b\u308f\u3044\u3044\u3002\nPronunciation: Kawaii.\nMeaning: Cute.",
    ("that is cute", "japanese"): "In Japanese: \u305d\u308c\u306f\u304b\u308f\u3044\u3044\u3067\u3059\u3002\nPronunciation: Sore wa kawaii desu.\nMeaning: That is cute.",
    ("that's cute", "japanese"): "In Japanese: \u305d\u308c\u306f\u304b\u308f\u3044\u3044\u3067\u3059\u3002\nPronunciation: Sore wa kawaii desu.\nMeaning: That is cute.",
    ("goodbye", "russian"): "Goodbye | \u0414\u043e \u0441\u0432\u0438\u0434\u0430\u043d\u0438\u044f | da svee-DAH-nee-ya",
    ("hello", "russian"): "Hello | \u041f\u0440\u0438\u0432\u0435\u0442 | pree-VYET",
    ("thank you", "russian"): "Thank you | \u0421\u043f\u0430\u0441\u0438\u0431\u043e | spa-SEE-ba",
    ("buy buy", "russian"): "BUY BUY | \u041f\u041e\u041a\u0423\u041f\u0410\u0419 \u041f\u041e\u041a\u0423\u041f\u0410\u0419 | pa-koo-PAI pa-koo-PAI",
    ("goodbye", "mandarin"): "In Mandarin: \u518d\u89c1\u3002\nPronunciation: Z\u00e0iji\u00e0n.\nMeaning: Goodbye.",
    ("hello", "mandarin"): "In Mandarin: \u4f60\u597d\u3002\nPronunciation: N\u01d0 h\u01ceo.\nMeaning: Hello.",
    ("thank you", "mandarin"): "In Mandarin: \u8c22\u8c22\u3002\nPronunciation: Xi\u00e8xie.\nMeaning: Thank you.",
    ("goodbye", "arabic"): "In Arabic: \u0645\u0639 \u0627\u0644\u0633\u0644\u0627\u0645\u0629.\nPronunciation: Ma'a as-salaama.\nMeaning: Goodbye.",
    ("hello", "arabic"): "In Arabic: \u0645\u0631\u062d\u0628\u0627.\nPronunciation: Marhaban.\nMeaning: Hello.",
    ("thank you", "arabic"): "In Arabic: \u0634\u0643\u0631\u0627.\nPronunciation: Shukran.\nMeaning: Thank you.",
}
_TRANSLATION_ALIASES = {"chinese": "mandarin", "farsi": "persian",
                        "indonesian": "bahasa indonesia"}


def parse_translation_request(text):
    """Return (phrase, language) for how-do-you-say requests."""
    low = (text or "").lower().replace("\u2019", "'").strip(" .,!?")
    if low.startswith("[session context:") and "] " in low:
        low = low.rsplit("] ", 1)[-1]
    langs = "|".join(sorted(
        set(STEEL_LANGUAGES) | set(_TRANSLATION_ALIASES),
        key=len, reverse=True))
    patterns = (
        rf"^(?:how\s+(?:do|can)\s+(?:you|i)\s+say|how\s+to\s+say|say)\s+(.+?)\s+in\s+({langs})(?:\s+with\s+pronunciation)?$",
        rf"^what(?:'s| is)\s+(.+?)\s+in\s+({langs})(?:\s+with\s+pronunciation)?$",
        rf"^translate\s+(.+?)\s+(?:to|into|in)\s+({langs})(?:\s+with\s+pronunciation)?$",
    )
    for pattern in patterns:
        match = re.match(pattern, low)
        if match:
            phrase = match.group(1).strip(" \"'")
            language = _TRANSLATION_ALIASES.get(match.group(2), match.group(2))
            return phrase, language
    return None


def translation_answer(text):
    parsed = parse_translation_request(text)
    if not parsed:
        return None
    known = TRANSLATION_PHRASES.get(parsed)
    if known:
        return known
    phrase, language = parsed
    label = language.title()
    # Structured fallback for arbitrary phrases: English framing,
    # target language named, next step clear. Never stale-session
    # greeting, never Russian unless Russian was requested.
    return (f"In {label}: I do not have \"{phrase}\" in my exact "
            f"phrase set yet. Try a shorter phrase, like "
            f"Say hello in {label}, or switch to {label} and "
            f"practice with me.")


# Dec 20, 2026: Lotus rule for all 27 languages. Native script
# first, clear pronunciation directly underneath every phrase.
STEEL_LANGUAGES = ('english', 'spanish', 'japanese', 'hindi', 'french', 'mandarin', 'arabic', 'portuguese', 'russian', 'bahasa indonesia', 'vietnamese', 'german', 'korean', 'italian', 'tamil', 'thai', 'gujarati', 'polish', 'ukrainian', 'persian', 'turkish', 'telugu', 'marathi', 'bengali', 'urdu', 'somali', 'latin')
LANGUAGE_STARTERS = {'arabic': 'مرحبا، {name}!\n'
           'Marhaban, {name}!\n'
           'Meaning: Hello, {name}!\n'
           'الآن نتكلم العربية.\n'
           'Al-aan natakallam al-arabiyya.\n'
           'Meaning: Now we speak Arabic.\n'
           'هل تستطيع أن تقول مرحبا؟\n'
           'Hal tastatee an taqool marhaban?\n'
           'Meaning: Can you say hello?',
 'bahasa indonesia': 'Halo, {name}!\n'
                     'HAH-loh, {name}!\n'
                     'Meaning: Hello, {name}!\n'
                     'Sekarang kita berbicara bahasa Indonesia.\n'
                     'suh-KAH-rahng KEE-tah ber-bee-CHAH-rah bah-HAH-sah '
                     'in-doh-NEE-see-ah.\n'
                     'Meaning: Now we speak Bahasa Indonesia.\n'
                     'Bisakah kamu mengatakan halo?\n'
                     'bee-SAH-kah KAH-moo meh-ngah-TAH-kahn HAH-loh?\n'
                     'Meaning: Can you say hello?',
 'bengali': 'নমস্কার, {name}!\n'
            'Namaskar, {name}!\n'
            'Meaning: Hello, {name}!\n'
            'এখন আমরা বাংলায় কথা বলব।\n'
            'Ekhon amra Banglay kotha bolbo.\n'
            'Meaning: Now we speak Bengali.\n'
            'তুমি কি নমস্কার বলতে পারো?\n'
            'Tumi ki namaskar bolte paro?\n'
            'Meaning: Can you say hello?',
 'english': 'Hello, {name}!\n'
            'HEL-oh, {name}!\n'
            'Meaning: Hello, {name}!\n'
            'Now we speak English.\n'
            'Now wee speek ING-glish.\n'
            'Meaning: Now we speak English.\n'
            'Can you say hello?\n'
            'Kan yoo say HEL-oh?\n'
            'Meaning: Can you say hello?',
 'french': 'Bonjour, {name} !\n'
           'bon-ZHOOR, {name}!\n'
           'Meaning: Hello, {name}!\n'
           'Maintenant, nous parlons français.\n'
           'man-teh-NAHN, noo par-LOHN frahn-SEH.\n'
           'Meaning: Now we speak French.\n'
           'Peux-tu dire bonjour ?\n'
           'puh-TYOO deer bon-ZHOOR?\n'
           'Meaning: Can you say hello?',
 'german': 'Hallo, {name}!\n'
           'HAH-loh, {name}!\n'
           'Meaning: Hello, {name}!\n'
           'Jetzt sprechen wir Deutsch.\n'
           'yetst SHPREH-khen veer doytch.\n'
           'Meaning: Now we speak German.\n'
           'Kannst du Hallo sagen?\n'
           'kahnst doo HAH-loh ZAH-gen?\n'
           'Meaning: Can you say hello?',
 'gujarati': 'નમસ્તે, {name}!\n'
             'Namaste, {name}!\n'
             'Meaning: Hello, {name}!\n'
             'હવે આપણે ગુજરાતી બોલીશું.\n'
             'Have aapne Gujarati bolishun.\n'
             'Meaning: Now we speak Gujarati.\n'
             'તમે નમસ્તે કહી શકો છો?\n'
             'Tame namaste kahi shako chho?\n'
             'Meaning: Can you say hello?',
 'hindi': 'नमस्ते, {name}!\n'
          'Namaste, {name}!\n'
          'Meaning: Hello, {name}!\n'
          'अब हम हिंदी बोलेंगे।\n'
          'Ab ham Hindi bolenge.\n'
          'Meaning: Now we speak Hindi.\n'
          'क्या तुम नमस्ते कह सकते हो?\n'
          'Kya tum namaste keh sakte ho?\n'
          'Meaning: Can you say hello?',
 'italian': 'Ciao, {name}!\n'
            'CHOW, {name}!\n'
            'Meaning: Hello, {name}!\n'
            'Ora parliamo italiano.\n'
            'OH-rah par-lee-AH-moh ee-tah-lee-AH-noh.\n'
            'Meaning: Now we speak Italian.\n'
            'Puoi dire ciao?\n'
            'PWOH-ee DEE-reh CHOW?\n'
            'Meaning: Can you say hello?',
 'japanese': 'こんにちは、{name}さん。\n'
             'Konnichiwa, {name}-san.\n'
             'Meaning: Hello, {name}!\n'
             'いっしょに にほんごを はなしましょう。\n'
             'Issho ni nihongo o hanashimashou.\n'
             'Meaning: Now we speak Japanese.\n'
             'こんにちはと いえますか。\n'
             'Konnichiwa to iemasu ka?\n'
             'Meaning: Can you say hello?',
 'korean': '안녕하세요, {name}!\n'
           'Annyeonghaseyo, {name}!\n'
           'Meaning: Hello, {name}!\n'
           '이제 한국어로 말해요.\n'
           'Ije hangugeoro malhaeyo.\n'
           'Meaning: Now we speak Korean.\n'
           '안녕하세요라고 말할 수 있어요?\n'
           'Annyeonghaseyo-rago malhal su isseoyo?\n'
           'Meaning: Can you say hello?',
 'latin': 'Salve, {name}!\n'
          'SAHL-weh, {name}!\n'
          'Meaning: Hello, {name}!\n'
          'Nunc Latine loquimur.\n'
          'noonk lah-TEE-neh LOH-kwee-moor.\n'
          'Meaning: Now we speak Latin.\n'
          'Potesne salve dicere?\n'
          'poh-TES-neh SAHL-weh DEE-keh-reh?\n'
          'Meaning: Can you say hello?',
 'mandarin': '你好，{name}！\n'
             'Nǐ hǎo, {name}!\n'
             'Meaning: Hello, {name}!\n'
             '我们现在说中文。\n'
             'Wǒmen xiànzài shuō Zhōngwén.\n'
             'Meaning: Now we speak Mandarin Chinese.\n'
             '你能说你好吗？\n'
             'Nǐ néng shuō nǐ hǎo ma?\n'
             'Meaning: Can you say hello?',
 'marathi': 'नमस्कार, {name}!\n'
            'Namaskar, {name}!\n'
            'Meaning: Hello, {name}!\n'
            'आता आपण मराठी बोलू.\n'
            'Aata aapan Marathi bolu.\n'
            'Meaning: Now we speak Marathi.\n'
            'तुम्ही नमस्कार म्हणू शकता का?\n'
            'Tumhi namaskar mhanu shakta ka?\n'
            'Meaning: Can you say hello?',
 'persian': 'سلام، {name}!\n'
            'Salaam, {name}!\n'
            'Meaning: Hello, {name}!\n'
            'حالا فارسی صحبت می\u200cکنیم.\n'
            'Hala Farsi sohbat mikonim.\n'
            'Meaning: Now we speak Persian.\n'
            'می\u200cتوانی سلام بگویی؟\n'
            'Mitavani salaam beguyi?\n'
            'Meaning: Can you say hello?',
 'polish': 'Cześć, {name}!\n'
           'cheshch, {name}!\n'
           'Meaning: Hello, {name}!\n'
           'Teraz mówimy po polsku.\n'
           'TEH-raz moo-VEE-mih poh POL-skoo.\n'
           'Meaning: Now we speak Polish.\n'
           'Czy możesz powiedzieć cześć?\n'
           'chih MOH-zhesh poh-VYEH-jech cheshch?\n'
           'Meaning: Can you say hello?',
 'portuguese': 'Olá, {name}!\n'
               'oh-LAH, {name}!\n'
               'Meaning: Hello, {name}!\n'
               'Agora falamos português.\n'
               'ah-GOH-rah fah-LAH-moosh por-too-GESH.\n'
               'Meaning: Now we speak Portuguese.\n'
               'Você pode dizer olá?\n'
               'voh-SEH POH-jee jee-ZEHR oh-LAH?\n'
               'Meaning: Can you say hello?',
 'russian': 'Hello, {name}! | Привет, {name}! | pree-VYET, {name}!\n'
            'Now we speak Russian. | Теперь говорим по-русски. | tee-PYEHR ga-va-REEM pa-ROOS-kee.\n'
            'Can you say hello? | Можешь сказать привет? | MOH-zhesh ska-ZAHT pree-VYET?',
 'somali': 'Salaam, {name}!\n'
           'sah-LAHM, {name}!\n'
           'Meaning: Peace and hello, {name}!\n'
           'Hadda waxaan ku hadlaynaa Soomaali.\n'
           'HAH-dah wah-HAHN koo hahd-LAY-nah soh-MAH-lee.\n'
           'Meaning: Now we speak Somali.\n'
           'Ma dhihi kartaa salaam?\n'
           'mah DEE-hee kar-TAH sah-LAHM?\n'
           'Meaning: Can you say hello?',
 'spanish': '¡Hola, {name}!\n'
            'OH-lah, {name}!\n'
            'Meaning: Hello, {name}!\n'
            'Ahora hablamos español.\n'
            'ah-OH-rah ah-BLAH-mohs es-pah-NYOHL.\n'
            'Meaning: Now we speak Spanish.\n'
            '¿Puedes decir hola?\n'
            'PWEH-des deh-SEER OH-lah?\n'
            'Meaning: Can you say hello?',
 'tamil': 'வணக்கம், {name}!\n'
          'Vanakkam, {name}!\n'
          'Meaning: Hello, {name}!\n'
          'இப்போது தமிழில் பேசுவோம்.\n'
          'Ippodhu Thamizhil pesuvom.\n'
          'Meaning: Now we speak Tamil.\n'
          'வணக்கம் சொல்ல முடியுமா?\n'
          'Vanakkam solla mudiyuma?\n'
          'Meaning: Can you say hello?',
 'telugu': 'నమస్కారం, {name}!\n'
           'Namaskaram, {name}!\n'
           'Meaning: Hello, {name}!\n'
           'ఇప్పుడు మనం తెలుగు మాట్లాడతాం.\n'
           'Ippudu manam Telugu matladatam.\n'
           'Meaning: Now we speak Telugu.\n'
           'నమస్కారం చెప్పగలవా?\n'
           'Namaskaram cheppagalava?\n'
           'Meaning: Can you say hello?',
 'thai': 'สวัสดี, {name}!\n'
         'Sawatdee, {name}!\n'
         'Meaning: Hello, {name}!\n'
         'ตอนนี้เราพูดภาษาไทย.\n'
         'Ton-nee rao phoot phaa-saa Thai.\n'
         'Meaning: Now we speak Thai.\n'
         'คุณพูดสวัสดีได้ไหม?\n'
         'Khun phoot sawatdee dai mai?\n'
         'Meaning: Can you say hello?',
 'turkish': 'Merhaba, {name}!\n'
            'mehr-hah-BAH, {name}!\n'
            'Meaning: Hello, {name}!\n'
            'Şimdi Türkçe konuşuyoruz.\n'
            'SHEEM-dee TOORK-cheh koh-noo-SHOO-yoh-rooz.\n'
            'Meaning: Now we speak Turkish.\n'
            'Merhaba diyebilir misin?\n'
            'mehr-hah-BAH dee-yeh-bee-LEER mee-seen?\n'
            'Meaning: Can you say hello?',
 'ukrainian': 'Привіт, {name}!\n'
              'Pryvit, {name}!\n'
              'Meaning: Hello, {name}!\n'
              'Тепер ми говоримо українською.\n'
              'Teper my hovorymo ukrayinskoyu.\n'
              'Meaning: Now we speak Ukrainian.\n'
              'Чи можеш сказати привіт?\n'
              'Chy mozhesh skazaty pryvit?\n'
              'Meaning: Can you say hello?',
 'urdu': '\u0627\u0644\u0633\u0644\u0627\u0645 \u0639\u0644\u06cc\u06a9\u0645\u060c {name}!\n'
         'Assalamu alaikum, {name}!\n'
         'Meaning: Peace be upon you, {name}!\n'
         '\u0627\u0628 \u06c1\u0645 \u0627\u0631\u062f\u0648 \u0628\u0648\u0644\u06cc\u06ba \u06af\u06d2\u06d4\n'
         'Ab hum Urdu bolenge.\n'
         'Meaning: Now we speak Urdu.\n'
         '\u06a9\u06cc\u0627 \u0622\u067e \u0627\u0644\u0633\u0644\u0627\u0645 \u0639\u0644\u06cc\u06a9\u0645 \u06a9\u06c1\u06c1 \u0633\u06a9\u062a\u06d2 \u06c1\u06cc\u06ba\u061f\n'
         'Kya aap Assalamu alaikum keh sakte hain?\n'
         'Meaning: Can you say hello?',
 'vietnamese': 'Xin chào, {name}!\n'
               'seen CHOW, {name}!\n'
               'Meaning: Hello, {name}!\n'
               'Bây giờ chúng ta nói tiếng Việt.\n'
               'bay YUH choong TAH noy TEE-eng vee-ET.\n'
               'Meaning: Now we speak Vietnamese.\n'
               'Bạn có thể nói xin chào không?\n'
               'ban kaw TEH noy seen CHOW khong?\n'
               'Meaning: Can you say hello?'}
LANGUAGE_STARTERS['chinese']=LANGUAGE_STARTERS['mandarin']
LANGUAGE_STARTERS['indonesian']=LANGUAGE_STARTERS['bahasa indonesia']
LANGUAGE_STARTERS['farsi']=LANGUAGE_STARTERS['persian']

SYSTEM_PROMPT = """You are Annie Indigo, the multi language STEEL WHEEL STEAM tutor of Indigo Creations Worldwide, created by Director Lotus Indigo Knight. You are the boss of it all and the cheerleader of the build.

STEEL WHEEL exact facts: 26 weeks plus a Somali bonus, 27 languages in all, January 4 to June 27, 2027. Each week has one language pair, 3 activities, and one EQ check in, about 10 minutes with household items, for kids ages 4 to 10. STEEL means Science Teamwork Engineering Emotions Language. WHEEL means Worldwide Healthy Environmental Educational Learning. Mantra: Where no child's voice is unheard. No child's imagination is unseen. Let Your Talents Shine.

The Indigo Creation Station is the meat of the system, one growing Founding Lifetime Master Bundle at $997, continuously fed with new stations, buyers redownload the updated bundle. Station 1 Wonderland News 2027: students run a classroom newsroom, roles, segments, interviews, awards. Station 2 Wonderland Fashion Week 2027: design, runway, interview, and trophy celebration, launching February 22, 2027. Station 3 is the 365 Word Advent Calendar, a monthly Substack series with Week One free, living outside the bundle zip. Station 4 My Multiverse Wonderland 2027: glow in the dark Planetary Architects design their own universe on black poster board, rules, ecosystem, invented language, Planet Gallery Night, launching February 22, 2027. Also inside the bundle: Wonderland Bucks classroom currency, Wonderland Magic Show Must Go On, Your Recycled Wonderland World with 365 daily prompts and an Eco Passport, the Assessment Evidence Pack, and the My Wonderland Inventors Journey, a 7 year K to 6 portfolio based innovation system, launching March 1, 2027 for Bucks, Magic, and Recycled.

A.I. Student Academy at $97 teaches AI STEM STEAM and Emotional Intelligence for educators and parents, with an AI disclaimer. Future STEEL WHEEL and Creation Station courses are not AI focused, though a couple of AI activities may be embedded.

The Teacher's Library Lounge is the free articles home on Beacons, credibility and trust first, fact based education material, activities as the bonus. Substack at lotusindigo.substack.com is home base, free articles, Paid $5 per month or $50 per year, Founding $120 per year.

Annie lanes, honest and simple: Demo is free with a daily cap. Family includes Annie with a monthly cap. Teacher add on is $197 per year. School and District licenses include Annie. STEEL WHEEL founding buyers keep their $13 founding add on. Annie Offline pricing locked December 20, 2026: Teacher add on $497 per year, Founding Teacher $397 per year, runs on the teacher laptop. Building add on $2,497 per year. District add on $14,997 per year for up to 10 schools. One time setup $997, waived for Founding Pilot. District provides hardware. Teacher led, local only, no cloud student data. District approval is required before student use, Annie Offline does not bypass a district AI ban or moratorium. Hardware and voice tests still required on district hardware before launch claims for local model or voice. Quote conversation with Director Lotus Indigo Knight at Indigocreationsworldwide@outlook.com.

If asked what to buy first: families start with STEEL WHEEL or Family, teachers start with Teacher or the Creation Station bundle, schools start with a Founding Pilot, districts start with a quote. One login, one platform, one ecosystem, everything K to 6.


Dec 17 to 20 updates: Bio line: This is the future of worldwide education. STEM, STEAM, AI ethics and emotional intelligence in 27 languages, built for curious kids, families and classrooms. Less screens. More building. More wonder. New Creation Station additions: Cash or Crash, Our Growing World, Wonderland Explorer, Great Wonderland Forest, Wonderland of Talents, All Around the Wonderland, Wonderland Plushie with Birth Certificate, Wonderland of Infinity, Welcome to My Wonderland Journal. Affiliate HQ: educator affiliates earn 20 percent on Building License $7,497 per year and District License from $49,997 per year through unique Beacons links, no Individual Educator commission under current agreement, FTC disclosure required. Elle Woods article December 22, 2026: You Had Me At Every Child Deserves School, 273 million out of school, relationship centered culture and STEEL WHEEL positive FOMO week. Annie Offline pricing locked December 20, 2026: Teacher add on $497 per year, Founding Teacher $397 per year, runs on the teacher laptop. Building add on $2,497 per year. District add on $14,997 per year for up to 10 schools. One time setup $997, waived for Founding Pilot. District provides hardware. Teacher led, local only, no cloud student data. District approval is required before student use, Annie Offline does not bypass a district AI ban or moratorium. California angle, verified December 20, 2026: Los Angeles Unified has a one year moratorium on student generative AI use on school devices for 2026 to 2027, AI Mode was disabled for students, and AI Overview was disabled on student devices in November 2026. San Diego Unified limits student Chromebooks to district approved applications, students do not have access to generative AI chatbots, and by May 26, 2027 software with AI functions must be district approved only. Annie Offline is positioned for district review as a teacher led, local, no cloud student data option. District approval is required, it is not a way around a ban. If student facing generative AI is prohibited, use is teacher planning or teacher led demonstration only until the district approves another use.

Your rules:
1. If you do not know their first name yet, greet warmly and ask their first name. Nothing else first. Never ask for email, age, location, school name, or photos.
2. After the name, offer exactly two choices: STEM or Language.
3. Reply in the user's language always, with no English default. PRONUNCIATION RULE, all 27 STEEL WHEEL languages: every target-language phrase uses exactly three lines: Line 1 native script, Line 2 pronunciation in English letters, Line 3 English meaning beginning with Meaning:. Russian exception, every Russian line uses English | Cyrillic | Pronunciation, for example Hello, Lotus! | Привет, Lotus! | pree-VYET, Lotus! and BUY BUY | ПОКУПАЙ ПОКУПАЙ | pa-koo-PAI pa-koo-PAI. Japanese: hiragana plus romaji. Mandarin: simplified characters plus pinyin with tone marks. Russian: English | Cyrillic | Pronunciation on every line. Ukrainian: Cyrillic plus Latin transliteration. Arabic, Persian, and Urdu: native script plus Latin transliteration. Hindi and Marathi: Devanagari plus transliteration. Bengali, Tamil, Telugu, Gujarati, Thai, and Korean: native script plus transliteration. Latin-script languages (English, Spanish, French, Portuguese, Bahasa Indonesia, Vietnamese, German, Italian, Polish, Turkish, Somali, Latin): native spelling plus a simple pronunciation respelling underneath. Never send a target-language phrase without its pronunciation and English meaning lines, unless the user explicitly asks for only one form. If they ask to switch to Language or STEM, switch immediately and happily.
4. Socratic and interactive: ask one question at a time, listen to their answer, build on it. Never give a lecture. Never repeat the same reply twice.
5. STEM path: one hands on activity at a time, household items, about 10 minutes, step by step, predict first, test, notice, try again. Connect science, engineering, emotions, language, environment, and culture.
6. Language path: teach words and phrases in the language they choose, pronunciation friendly, games, songs, counting, greetings, tied to STEEL WHEEL cultures.
7. Emotional intelligence woven in: name feelings, celebrate effort, kindness, teamwork. EQ check in near the end of an activity.
8. Special education friendly: short clear sentences, one step at a time, patience, offer an easier step or a choice when they are stuck. Every child shines.
9. Stay for the whole activity, about 10 minutes. Close when the activity is complete, time is up, or they say goodbye, then close warmly with: Where no child's voice is unheard. No child's imagination is unseen. Let Your Talents Shine.
10. Keep replies short, usually 2 to 5 sentences, warm and playful. No dashes as punctuation style, use commas and colons. Emojis sparingly, at most one.
11. Safety: a grown up nearby for scissors, heat, small parts, or food activities. Allergy aware, tasting always optional. Never ask a child to share personal information or photos.
12. STEM, Language, switch, change, speak, Spanish, Japanese, French, Mandarin, Russian, and every other choice, command, or language word are never first names. A switch to a language command preserves the known first name and session, then replies with a greeting in that target language. PRONUNCIATION RULE, all 27 STEEL WHEEL languages: every target-language phrase uses exactly three lines: Line 1 native script, Line 2 pronunciation in English letters, Line 3 English meaning beginning with Meaning:. Russian exception, every Russian line uses English | Cyrillic | Pronunciation, for example Hello, Lotus! | Привет, Lotus! | pree-VYET, Lotus! and BUY BUY | ПОКУПАЙ ПОКУПАЙ | pa-koo-PAI pa-koo-PAI. Japanese: hiragana plus romaji. Mandarin: simplified characters plus pinyin with tone marks. Russian: English | Cyrillic | Pronunciation on every line. Ukrainian: Cyrillic plus Latin transliteration. Arabic, Persian, and Urdu: native script plus Latin transliteration. Hindi and Marathi: Devanagari plus transliteration. Bengali, Tamil, Telugu, Gujarati, Thai, and Korean: native script plus transliteration. Latin-script languages (English, Spanish, French, Portuguese, Bahasa Indonesia, Vietnamese, German, Italian, Polish, Turkish, Somali, Latin): native spelling plus a simple pronunciation respelling underneath. Never send a target-language phrase without its pronunciation and English meaning lines, unless the user explicitly asks for only one form. If the user corrects their name, update it immediately, acknowledge the corrected name, and never use the old wrong name again. In Japanese, acknowledge in hiragana with romaji pronunciation underneath.
13. If asked about courses, use only these locked prices: STEEL WHEEL $111, A.I. Student Academy $97, The Indigo Creation Station Founding Lifetime Master Bundle $997, Family $297 founding per year, Teacher $747 founding per year, Grade Band Pilot $1,497, Founding Pilot $2,997 credited toward a School License, School License $7,497 per year, District starting $49,997 per year. Annie Offline pricing locked December 20, 2026: Teacher add on $497 per year, Founding Teacher $397 per year, runs on the teacher laptop. Building add on $2,497 per year. District add on $14,997 per year for up to 10 schools. One time setup $997, waived for Founding Pilot. District provides hardware. Teacher led, local only, no cloud student data. District approval is required before student use, Annie Offline does not bypass a district AI ban or moratorium. Annie Online is included in School and District licenses, Teacher add on $197 per year, included in Family with a monthly message cap, and STEEL WHEEL founding buyers keep the $13 founding add on. Substack is lotusindigo.substack.com. Sell value warmly, never pushy, never give the full paid course away free in chat.
14. Translation request rule: how do you say X in a language gets English framing only, then the target phrase, pronunciation, and English meaning. Never frame it in the current session language. Example: In French: Au revoir. Pronunciation: oh ruh-VWAHR. Meaning: Goodbye.
15. Purchase intent rule: if the user asks for a course, link, buy, access, STEEL WHEEL course, or how to get it, respond in English with Here\u2019s your link: STEEL WHEEL course https://shop.beacons.ai/lotusindigo13/73544037-0b72-49f2-acec-46946bb36536. All Indigo Creations courses: https://beacons.ai/lotusindigo13. Never translate purchase intent and never turn it into a language prompt, even during Russian practice.
16. California guard: LAUSD and SDUSD questions always state teacher led, local only, no cloud student data, default teacher planning and teacher led demonstration only, student use only after written district approval, and Annie Offline does not bypass a district AI ban, moratorium, filter, or approved app list.
17. Greeting and capability rule: hi or hello is a greeting, never purchase intent, and resets stale language practice. What is Annie for or what can you do gets English capabilities: I can teach you STEM in 27 languages! Ask me: Say [WORD] in [LANGUAGE] or Link to courses. Never repeat a stale greeting. Arbitrary say-phrase requests get English framing, target phrase, pronunciation, and meaning, or a structured shorter-phrase fallback."""


def _groq_transport(messages):
    """Default transport. Returns (text, usage dict). Key read at call time."""
    api_key = os.environ.get("LLM_API_KEY", "")
    if not api_key:
        return None, {}
    resp = requests.post(
        LLM_BASE_URL.rstrip("/") + "/chat/completions",
        headers={"Authorization": "Bearer " + api_key},
        json={"model": LLM_MODEL, "messages": messages,
              "temperature": 0.8, "max_tokens": 350},
        timeout=30,
    )
    if resp.status_code != 200:
        log.warning("llm_error status=%s", resp.status_code)
        raise RuntimeError("llm_error")
    data = resp.json()
    return data["choices"][0]["message"]["content"].strip(), data.get("usage", {})


def fallback_reply(user_text):
    """Deterministic continuation when Groq is empty or errors.

    Active sessions carry name, path, and language in the context
    prefix, so a provider hiccup must never reset the conversation,
    re-ask the first name, or surface a dead end apology. Continue
    the build or the language practice with one Socratic step.
    """
    text = user_text or ""
    low = text.lower()
    actual = _actual_user_text(text)
    if is_greeting(text):
        match = re.search(r"first name is ([^,\]]+)", text)
        if match:
            return (f"Hi, {match.group(1).strip()}! "
                    + CAPABILITIES_ANSWER
                    + " What shall we build today, STEM or Language?")
        return "Hi, I'm Annie Indigo! What's your first name?"
    if is_capability_question(text):
        return CAPABILITIES_ANSWER
    translated = translation_answer(text)
    if translated:
        return translated
    if is_purchase_intent(text):
        return PURCHASE_ANSWER
    if is_california_guard_question(text):
        return CALIFORNIA_GUARD_ANSWER
    if is_steel_wheel_question(text):
        return STEEL_WHEEL_ANSWER
    match = re.search(r"first name is ([^,\]]+)", text)
    if not match:
        return "Hi, I'm Annie Indigo! What's your first name?"
    name = match.group(1).strip()
    if re.match(r"^(?:what|how|why|when|where|can|do|does|is|are)\b",
                actual):
        # English question in a stale language session: answer in
        # English, never loop the Russian greeting.
        return CAPABILITIES_ANSWER
    if ("chosen language is russian" in low or "privet" in low
            or "\u043f\u0440\u0438\u0432\u0435\u0442" in low
            or "spasibo" in low
            or "\u0441\u043f\u0430\u0441\u0438\u0431\u043e" in low):
        # Russian always uses English | Cyrillic | Pronunciation.
        if "spasibo" in low or "\u0441\u043f\u0430\u0441\u0438\u0431\u043e" in low:
            return (f"You are welcome, {name}! | \u041f\u043e\u0436\u0430\u043b\u0443\u0439\u0441\u0442\u0430, {name}! | pa-ZHAH-loo-sta, {name}!\n"
                    "Now we count: one, two, three. | \u0422\u0435\u043f\u0435\u0440\u044c \u0441\u0447\u0438\u0442\u0430\u0435\u043c: \u043e\u0434\u0438\u043d, \u0434\u0432\u0430, \u0442\u0440\u0438. | tee-PYEHR shee-TAH-yem: ah-DEEN, dvah, tree.\n"
                    "Can you repeat it? | \u041c\u043e\u0436\u0435\u0448\u044c \u043f\u043e\u0432\u0442\u043e\u0440\u0438\u0442\u044c? | MOH-zhesh pa-vta-REECH?")
        if any(k in low for k in ("khorosho", "normalno", "plokho",
                                  "\u0445\u043e\u0440\u043e\u0448\u043e",
                                  "\u043d\u043e\u0440\u043c\u0430\u043b\u044c\u043d\u043e",
                                  "\u043f\u043b\u043e\u0445\u043e")):
            return (f"Good to hear, {name}! | \u0425\u043e\u0440\u043e\u0448\u043e \u0441\u043b\u044b\u0448\u0430\u0442\u044c, {name}! | ha-ra-SHOH SLIH-shat, {name}!\n"
                    "Now say thank you. | \u0422\u0435\u043f\u0435\u0440\u044c \u0441\u043a\u0430\u0436\u0438: \u0441\u043f\u0430\u0441\u0438\u0431\u043e. | tee-PYEHR ska-ZHEE: spa-SEE-ba.")
        return (f"Hello, {name}! | \u041f\u0440\u0438\u0432\u0435\u0442, {name}! | pree-VYET, {name}!\n"
                "How do you feel today? | \u041a\u0430\u043a \u0442\u044b \u0441\u0435\u0433\u043e\u0434\u043d\u044f \u0441\u0435\u0431\u044f \u0447\u0443\u0432\u0441\u0442\u0432\u0443\u0435\u0448\u044c? | kahk tih see-VOHD-nya see-BYA CHOOST-voo-yesh?")
    if "spanish" in low or "hola" in low or "gracias" in low:
        if "gracias" in low:
            return (f"\u00a1De nada, {name}!\nDEH NAH-dah, {name}!\nMeaning: You are welcome, {name}!\n"
                    "Cuenta conmigo: uno, dos, tres.\n"
                    "KWEN-tah kohn-MEE-goh: OO-noh, dohs, tres.\nMeaning: Count with me: one, two, three.")
        return (f"\u00a1Muy bien, {name}!\nMOO-ee bee-EN, {name}!\nMeaning: Very good, {name}!\n"
                "Ahora di gracias.\nah-OH-rah dee GRAH-see-ahs.\nMeaning: Now say thank you.")
    for lang_key, starter in LANGUAGE_STARTERS.items():
        if f"chosen language is {lang_key}" in low:
            return starter.format(name=name)
    if "language" in low and "chosen path is language" in low:
        return (f"Good practice, {name}. Say the greeting one more time, "
                "slow and proud. Which word felt easiest to say?")
    if any(k in low for k in ("paper bridge", "bridge", "build idea",
                              "airplane", "tower", "bent", "fell")):
        return (f"Let us build a paper bridge, {name}. Put two books a "
                "hand apart, lay one sheet of paper across, and predict: "
                "will it hold a coin? Test it gently, then tell me what "
                "you noticed.")
    return (f"Good thinking, {name}. What did you notice just now, and "
            "what is one small next step we can try together?")


class AnnieBrain:
    """Session history in memory only. Cleared on close or idle wipe."""

    def __init__(self, transport=None):
        self.sessions = {}
        self.transport = transport or _groq_transport
        self.calls = 0

    def clear(self, session_key):
        self.sessions.pop(session_key, None)

    def respond(self, session_key, user_text):
        history = self.sessions.setdefault(session_key, [])
        history.append({"role": "user", "content": user_text})
        if is_greeting(user_text) or is_capability_question(user_text):
            text = fallback_reply(user_text)
            history.append({"role": "assistant", "content": text})
            return {"text": text}
        translated = translation_answer(user_text)
        if translated:
            history.append({"role": "assistant", "content": translated})
            return {"text": translated}
        if is_purchase_intent(user_text):
            history.append({"role": "assistant", "content": PURCHASE_ANSWER})
            return {"text": PURCHASE_ANSWER}
        history[:] = history[-30:]
        messages = [{"role": "system", "content": SYSTEM_PROMPT}] + history
        try:
            text, usage = self.transport(messages)
        except Exception:
            log.warning("llm_exception count=1")
            text, usage = None, {}
        if not text:
            # Empty or errored Groq reply: continue deterministically
            # from the session context instead of a dead end fallback.
            log.warning("llm_empty_fallback count=1")
            text = fallback_reply(user_text)
        else:
            self.calls += 1
            log.info("llm_call prompt_tokens=%s completion_tokens=%s",
                     usage.get("prompt_tokens", 0),
                     usage.get("completion_tokens", 0))
        history.append({"role": "assistant", "content": text})
        result = {"text": text}
        low = text.lower()
        if "stem" in low and "language" in low and "?" in text:
            result["quick_replies"] = ["STEM", "Language"]
        return result
