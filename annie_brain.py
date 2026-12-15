"""Annie Indigo brain for Messenger.

Socratic multi language STEAM tutor logic, carried from Annie v1 rules
and the v3 content direction. Session state is in memory per user;
nothing personal is stored beyond the first name the user offers, and
sessions close after one activity, about 10 minutes.

Languages at launch: English, Spanish, Japanese, Mandarin, Hindi,
French, Russian, matching the v3 voice set. The STEEL WHEEL path adds
the remaining languages week by week.
"""
import re

GREETINGS = {
    "en": "Hi, I'm Annie Indigo! What's your first name?",
    "es": "¡Hola! Soy Annie Indigo. ¿Cómo te llamas?",
    "ja": "こんにちは、アニー・インディゴです。おなまえは？",
    "zh": "你好，我是 Annie Indigo。你叫什么名字？",
    "hi": "नमस्ते, मैं Annie Indigo हूँ। आपका नाम क्या है?",
    "fr": "Bonjour, je suis Annie Indigo ! Comment tu t'appelles ?",
    "ru": "Привет! Я Энни Индиго. Как тебя зовут?",
}

CHOOSE = {
    "en": "Nice to meet you, {name}! Choose one: STEM or Language?",
    "es": "¡Encantada, {name}! Elige una: ¿STEM o Idioma?",
    "ja": "{name}さん、よろしくね！えらんでね。STEM？ことば？",
    "zh": "很高兴认识你，{name}！选一个：STEM 还是语言？",
    "hi": "{name}, आपसे मिलकर खुशी हुई! एक चुनिए: STEM या भाषा?",
    "fr": "Enchantée, {name} ! Choisis : STEM ou Langue ?",
    "ru": "Приятно познакомиться, {name}! Выбери: STEM или Язык?",
}

STEM_START = {
    "en": "Let's build, {name}. Paper Bridge: fold one sheet of paper like a fan, lay it across two books, and test how many coins it holds. What do you think will happen first, it bends or it holds?",
    "es": "¡A construir, {name}! Puente de papel: dobla una hoja como abanico, ponla sobre dos libros y prueba cuántas monedas aguanta. ¿Qué crees que pasará primero?",
    "ja": "{name}さん、つくろう！かみの はし: かみを おって、ほんの あいだに わたして、コインを のせてみて。どう なると おもう？",
    "zh": "{name}，我们来动手！纸桥：把一张纸折成扇子，架在两本书上，试试能放多少硬币。你觉得会先弯还是能撑住？",
    "hi": "{name}, चलिए बनाते हैं! कागज़ का पुल: एक कागज़ को पंखे जैसा मोड़िए, दो किताबों पर रखिए, और देखिए कितने सिक्के टिकते हैं। आपको क्या लगता है?",
    "fr": "On construit, {name} ! Pont en papier : plie une feuille en éventail, pose-la sur deux livres, teste combien de pièces elle tient. Que va-t-il se passer, à ton avis ?",
    "ru": "{name}, давай строить! Бумажный мост: сложи лист гармошкой, положи на две книги и проверь, сколько монет он выдержит. Что, по-твоему, случится?",
}

LANGUAGE_START = {
    "en": "Language time, {name}. Tell me a word you want to learn, or say hello in any language you love, and we practice together. Which language shall we play in?",
    "es": "Hora de idioma, {name}. Dime una palabra que quieras aprender y practicamos juntos. ¿En qué idioma jugamos?",
    "ja": "{name}さん、ことばの じかん。おぼえたい ことばを おしえてね。いっしょに れんしゅうしよう。",
    "zh": "{name}，语言时间。告诉我一个你想学的词，我们一起练习。我们用哪种语言玩？",
    "hi": "{name}, भाषा का समय। कोई शब्द बताइए जो आप सीखना चाहते हैं, हम साथ अभ्यास करेंगे।",
    "fr": "Le moment langue, {name}. Dis-moi un mot que tu veux apprendre et on pratique ensemble. On joue en quelle langue ?",
    "ru": "{name}, время языка. Назови слово, которое хочешь выучить, и мы потренируемся вместе. На каком языке играем?",
}

CLOSE = {
    "en": "That's our 10 minutes for today, {name}! You built, you thought, you shined. Come back tomorrow for the next adventure. Let Your Talents Shine.",
    "es": "¡Esos fueron nuestros 10 minutos de hoy, {name}! Construiste, pensaste, brillaste. Vuelve mañana. Let Your Talents Shine.",
    "ja": "{name}さん、きょうの 10ぷんは おわり！よく がんばったね。あしたも あそぼうね。",
    "zh": "{name}，今天的10分钟到啦！你动手了，思考了，闪闪发光。明天再来。Let Your Talents Shine.",
    "hi": "{name}, आज के 10 मिनट पूरे! आपने बनाया, सोचा, चमके। कल फिर आइए। Let Your Talents Shine.",
    "fr": "Voilà nos 10 minutes, {name} ! Tu as construit, réfléchi, brillé. Reviens demain. Let Your Talents Shine.",
    "ru": "{name}, наши 10 минут на сегодня закончились! Ты строил, думал, сиял. Приходи завтра. Let Your Talents Shine.",
}

STEM_WORDS = {"stem", "science", "build", "experiment"}
LANGUAGE_WORDS = {"language", "idioma", "ことば", "语言", "भाषा", "langue", "язык"}


def detect_language(text: str) -> str:
    if re.search(r"[\u3040-\u30ff]", text):
        return "ja"
    if re.search(r"[\u4e00-\u9fff]", text):
        return "zh"
    if re.search(r"[\u0900-\u097f]", text):
        return "hi"
    if re.search(r"[\u0400-\u04ff]", text):
        return "ru"
    lowered = text.lower()
    if any(w in lowered for w in ["hola", "gracias", "quiero", "idioma", "me llamo"]):
        return "es"
    if any(w in lowered for w in ["bonjour", "merci", "je m'appelle", "langue"]):
        return "fr"
    return "en"


def extract_name(text: str) -> str:
    patterns = [
        r"my name is\s+([A-Za-zÀ-ÿ']+)",
        r"me llamo\s+([A-Za-zÀ-ÿ']+)",
        r"je m'appelle\s+([A-Za-zÀ-ÿ']+)",
        r"меня зовут\s+(\S+)",
        r"([\u3040-\u30ff]+)です",
        r"我叫\s*(\S+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return match.group(1).strip().title()
    words = text.strip().split()
    greetings = {"hello", "hi", "hey", "hola", "bonjour", "こんにちは", "你好", "नमस्ते", "привет", "stem", "language"}
    if len(words) == 1 and words[0].isalpha() and words[0].lower() not in greetings:
        return words[0].title()
    return ""


class AnnieBrain:
    def __init__(self):
        self.sessions = {}

    def respond(self, psid: str, text: str) -> dict:
        session = self.sessions.setdefault(
            psid, {"stage": "greet", "name": "", "lang": "en", "turns": 0, "last": ""}
        )
        detected = detect_language(text)
        if detected != "en" or session["stage"] == "greet":
            session["lang"] = detected
        lang = session["lang"]
        session["turns"] += 1

        if session["stage"] == "greet":
            name = extract_name(text)
            if name:
                session["name"] = name
                session["stage"] = "choose"
                return {
                    "text": CHOOSE[lang].format(name=name),
                    "quick_replies": ["STEM", "Language"],
                }
            return {"text": GREETINGS[lang]}

        if session["stage"] == "choose":
            lowered = text.strip().lower()
            if lowered in STEM_WORDS or "stem" in lowered:
                session["stage"] = "activity"
                return {"text": STEM_START[lang].format(name=session["name"])}
            if lowered in LANGUAGE_WORDS or "language" in lowered:
                session["stage"] = "activity"
                return {"text": LANGUAGE_START[lang].format(name=session["name"])}
            return {
                "text": CHOOSE[lang].format(name=session["name"]),
                "quick_replies": ["STEM", "Language"],
            }

        # Activity stage: Socratic follow ups, then Annie closes herself.
        if session["turns"] >= 8:
            name = session["name"]
            self.sessions.pop(psid, None)
            return {"text": CLOSE[lang].format(name=name)}

        follow_ups = {
            "en": "Interesting. What did you notice? What will you try next?",
            "es": "Interesante. ¿Qué notaste? ¿Qué probarás ahora?",
            "ja": "おもしろいね。なにに きづいた？つぎは どうする？",
            "zh": "有意思。你注意到了什么？接下来想试什么？",
            "hi": "दिलचस्प। आपने क्या देखा? आगे क्या आज़माएँगे?",
            "fr": "Intéressant. Qu'as-tu remarqué ? Que vas-tu essayer ensuite ?",
            "ru": "Интересно. Что ты заметил? Что попробуешь дальше?",
        }
        reply = follow_ups[lang]
        if reply == session["last"]:
            reply = CLOSE[lang].format(name=session["name"])
            self.sessions.pop(psid, None)
        else:
            session["last"] = reply
        return {"text": reply}
