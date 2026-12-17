"""Urdu, Hindi and Roman Urdu/Hindi instant commands.

Maps short spoken requests in Urdu script ("نیچے سکرول کرو"), Hindi script
("नीचे स्क्रॉल करो") or Roman Urdu/Hindi ("neeche scroll karo", "Safari kholo")
to the English phrase the instant matcher already knows ("scroll down", "open Safari"). The English phrase then
goes through `instant.match` exactly as if the user had said it, so the same
rules apply: browser-only shortcuts stay browser-only, and everything passes
the safety gate and the current mode.

Only whole, short phrases translate. Anything longer or unknown returns None
and goes to the model, which reads Urdu itself (see LANGUAGES in audio/stt.py).
"""

from __future__ import annotations

import re

# Polite words and fillers around a command: "zara", "please", "bhai", "yaar".
_FILLER = re.compile(
    r"^(?:(?:zara|zra|please|plz|pls|bhai|bhae|yaar|yar|jaldi|ab|abhi|ji|janab|"
    r"ذرا|پلیز|بھائی|یار|جلدی|اب|ابھی|جی|ज़रा|जरा|प्लीज़|प्लीज|भाई|यार|जल्दी|अब|अभी|जी)[\s,]+)+"
    r"|(?:[\s,]+(?:zara|please|plz|pls|bhai|yaar|yar|jaldi|ji|ذرا|پلیز|بھائی|یار|جلدی|جی|ज़रा|जरा|प्लीज़|प्लीज|भाई|यार|जल्दी|जी))+$",
    re.I,
)
# "kar do", "kardo", "kariye", "karein", "kijiye", "karna" all mean "do (it)".
_KARO = r"(?:karo|kro|kar\s*do|kardo|krdo|kariye|kariyе|karein|karen|kijiye|kijie|karna|کرو|کر\s*دو|کریں|کیجیے|کیجئے|करो|कर\s*दो|करें|कीजिए|कीजिये)"
_JAO = r"(?:jao|jaao|jayo|chalo|chalein|جاؤ|جاو|چلو|जाओ|चलो)"
_KHOLO = r"(?:kholo|khol\s*do|kholdo|kholein|kholiye|open\s+karo|open\s+kar\s*do|chalao|chala\s*do|کھولو|کھول\s*دو|کھولیں|چلاؤ|खोलो|खोल\s*दो|खोलें|चलाओ)"

_DOWN = r"(?:neeche|neechay|niche|nichay|neche|nichy|neechy|نیچے|نیچے|नीचे)"
_UP = r"(?:upar|uper|oopar|opar|اوپر|ऊपर|उपर)"
_LITTLE = r"(?:thoda|thora|thori|thodi|تھوڑا|تھوڑی|थोड़ा|थोड़ी|थोडा|थोडी)"
_MORE = r"(?:aur|or|mazeed|اور|مزید|और)"
_SCROLL = r"(?:scroll|sakrol|skrol|سکرول|اسکرول|स्क्रॉल|स्क्रोल)"
_PAGE = r"(?:page|safha|safa|پیج|صفحہ|पेज|पन्ना)"
_TAB = r"(?:tab|ٹیب|टैब)"

# (pattern, English phrase). The first full match wins. `{app}` captures a name.
_RULES: list[tuple[str, str]] = [
    # Scrolling
    rf"{_LITTLE}\s+{_DOWN}(?:\s+{_SCROLL})?(?:\s+{_KARO})?",
    "scroll down a little",
    rf"{_LITTLE}\s+{_UP}(?:\s+{_SCROLL})?(?:\s+{_KARO})?",
    "scroll up a little",
    rf"{_MORE}\s+{_DOWN}(?:\s+{_SCROLL})?(?:\s+{_KARO})?",
    "scroll down more",
    rf"{_MORE}\s+{_UP}(?:\s+{_SCROLL})?(?:\s+{_KARO})?",
    "scroll up more",
    rf"(?:{_SCROLL}\s+)?{_DOWN}(?:\s+{_SCROLL})?(?:\s+(?:{_KARO}|{_JAO}))?",
    "scroll down",
    rf"(?:{_SCROLL}\s+)?{_UP}(?:\s+{_SCROLL})?(?:\s+(?:{_KARO}|{_JAO}))?",
    "scroll up",
    rf"(?:agla|aglay|agle|اگلا|اگلے|अगला|अगले)\s+{_PAGE}(?:\s+{_JAO})?",
    "next page",
    # Tabs
    rf"(?:naya|nayi|nai|new|نیا|نئی|نئ|नया|नई)\s+{_TAB}(?:\s+(?:{_KHOLO}|{_KARO}))?",
    "new tab",
    rf"(?:agla|agli|agle|اگلا|اگلی|अगला|अगली|अगले)\s+{_TAB}(?:\s+(?:pe|par|پر|पे|पर)\s+{_JAO}|\s+{_JAO})?",
    "next tab",
    rf"(?:pichla|pichli|pichle|peechla|پچھلا|پچھلی|पिछला|पिछली|पिछले)\s+{_TAB}(?:\s+(?:pe|par|پر|पे|पर)\s+{_JAO}|\s+{_JAO})?",
    "previous tab",
    # Back, forward, reload, find, undo
    rf"(?:wapas|wapis|waapas|peeche|pichay|واپس|پیچھے|वापस|पीछे)(?:\s+{_JAO})?",
    "back",
    rf"(?:aage|agay|aagay|آگے|आगे)\s+{_JAO}",
    "go forward",
    rf"(?:(?:{_PAGE}\s+)?(?:refresh|reload|ریفریش|ری\s*لوڈ|रिफ्रेश|री\s*लोड)|dobara\s+load)(?:\s+{_KARO})?",
    "reload",
    rf"(?:is\s+{_PAGE}\s+(?:pe|par|mein|main)\s+)?(?:dhoondo|dhoondho|dhundo|talash\s+{_KARO}|ڈھونڈو|تلاش\s+کرو|ढूंढो|ढूँढो|खोजो)",
    "find",
    rf"(?:undo|ان\s*ڈو|آنڈو|अनडू)(?:\s+{_KARO})?",
    "undo",
    # Zoom
    rf"(?:zoom\s+in|bara|bada|barha|بڑا|زوم\s+ان|बड़ा|बडा|ज़ूम\s+इन|जूम\s+इन)(?:\s+{_KARO})?",
    "zoom in",
    rf"(?:zoom\s+out|chota|chhota|چھوٹا|زوم\s+آؤٹ|छोटा|ज़ूम\s+आउट|जूम\s+आउट)(?:\s+{_KARO})?",
    "zoom out",
    # Clicks
    rf"(?:yahan|yahaan|idhar|یہاں|ادھر|यहाँ|यहां|इधर)?\s*double\s+click(?:\s+{_KARO})?|ڈبل\s+کلک(?:\s+{_KARO})?|डबल\s+क्लिक(?:\s+{_KARO})?",
    "double click",
    rf"(?:yahan|yahaan|idhar|یہاں|ادھر|यहाँ|यहां|इधर)?\s*right\s+click(?:\s+{_KARO})?|رائٹ\s+کلک(?:\s+{_KARO})?|राइट\s+क्लिक(?:\s+{_KARO})?",
    "right click",
    rf"(?:(?:yahan|yahaan|idhar|یہاں|ادھر|यहाँ|यहां|इधर)\s+)?(?:click|کلک|क्लिक)(?:\s+{_KARO})",
    "click",
]
_COMPILED = [(re.compile(rf"^(?:{rx})$", re.I), english) for rx, english in zip(_RULES[0::2], _RULES[1::2])]

# "Safari kholo", "WhatsApp open karo", "Notes چلاؤ": open an app by its own name.
_OPEN = re.compile(rf"^(?P<app>[A-Za-z][\w .'&+-]{{0,40}}?)\s+(?:ko\s+|کو\s+|को\s+)?{_KHOLO}$", re.I)
# Quoted text then "likho"/"type karo": type it ("hello" likho, "سلام" لکھو).
_TYPE = re.compile(rf"^(?P<q>[\"“'«].+[\"”'»])\s+(?:likho|likh\s*do|type\s+{_KARO}|لکھو|لکھ\s*دو|लिखो|लिख\s*दो)$", re.I)


# Words that make "X kholo" a task rather than an app name.
_NOT_APP = frozenset(
    "page tab ye yeh is isko usko us wo woh ka ki ke ko se mein main mai par pe wala wali wale "
    "mera meri mere apna apni email mail message msg file folder link".split()
)


def to_english(text: str) -> str | None:
    """The English instant phrase for an Urdu, Hindi or Roman command, or None."""
    if not isinstance(text, str):
        return None
    s = re.sub(r"\s+", " ", text.strip().rstrip(" .!۔؟?।")).strip()
    s = _FILLER.sub("", s).strip()
    if not s or len(s) > 80:
        return None
    if m := _TYPE.match(s):
        return f"type {m['q']}"
    for rx, english in _COMPILED:
        if rx.match(s):
            return english
    if m := _OPEN.match(s):
        name = m["app"].strip()
        words = name.lower().split()
        # "page kholo" is not an app, and "Ali ka message kholo" is a task for the model.
        if len(words) <= 3 and not (set(words) & _NOT_APP):
            return f"open {name}"
    return None
