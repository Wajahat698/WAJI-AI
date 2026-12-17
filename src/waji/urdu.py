"""Urdu and Roman Urdu instant commands.

Maps short spoken requests in Urdu script ("نیچے سکرول کرو") or Roman Urdu
("neeche scroll karo", "Safari kholo") to the English phrase the instant
matcher already knows ("scroll down", "open Safari"). The English phrase then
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
    r"ذرا|پلیز|بھائی|یار|جلدی|اب|ابھی|جی)[\s,]+)+"
    r"|(?:[\s,]+(?:zara|please|plz|pls|bhai|yaar|yar|jaldi|ji|ذرا|پلیز|بھائی|یار|جلدی|جی))+$",
    re.I,
)
# "kar do", "kardo", "kariye", "karein", "kijiye", "karna" all mean "do (it)".
_KARO = r"(?:karo|kro|kar\s*do|kardo|krdo|kariye|kariyе|karein|karen|kijiye|kijie|karna|کرو|کر\s*دو|کریں|کیجیے|کیجئے)"
_JAO = r"(?:jao|jaao|jayo|chalo|chalein|جاؤ|جاو|چلو)"
_KHOLO = r"(?:kholo|khol\s*do|kholdo|kholein|kholiye|open\s+karo|open\s+kar\s*do|chalao|chala\s*do|کھولو|کھول\s*دو|کھولیں|چلاؤ)"

_DOWN = r"(?:neeche|neechay|niche|nichay|neche|nichy|neechy|نیچے|نیچے)"
_UP = r"(?:upar|uper|oopar|opar|اوپر)"
_LITTLE = r"(?:thoda|thora|thori|thodi|تھوڑا|تھوڑی)"
_MORE = r"(?:aur|or|mazeed|اور|مزید)"
_SCROLL = r"(?:scroll|sakrol|skrol|سکرول|اسکرول)"
_PAGE = r"(?:page|safha|safa|پیج|صفحہ)"
_TAB = r"(?:tab|ٹیب)"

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
    rf"(?:agla|aglay|agle|اگلا|اگلے)\s+{_PAGE}(?:\s+{_JAO})?",
    "next page",
    # Tabs
    rf"(?:naya|nayi|nai|new|نیا|نئی|نئ)\s+{_TAB}(?:\s+(?:{_KHOLO}|{_KARO}))?",
    "new tab",
    rf"(?:agla|agli|agle|اگلا|اگلی)\s+{_TAB}(?:\s+(?:pe|par|پر)\s+{_JAO}|\s+{_JAO})?",
    "next tab",
    rf"(?:pichla|pichli|pichle|peechla|پچھلا|پچھلی)\s+{_TAB}(?:\s+(?:pe|par|پر)\s+{_JAO}|\s+{_JAO})?",
    "previous tab",
    # Back, forward, reload, find, undo
    rf"(?:wapas|wapis|waapas|peeche|pichay|واپس|پیچھے)(?:\s+{_JAO})?",
    "back",
    rf"(?:aage|agay|aagay|آگے)\s+{_JAO}",
    "go forward",
    rf"(?:(?:{_PAGE}\s+)?(?:refresh|reload|ریفریش|ری\s*لوڈ)|dobara\s+load)(?:\s+{_KARO})?",
    "reload",
    rf"(?:is\s+{_PAGE}\s+(?:pe|par|mein|main)\s+)?(?:dhoondo|dhoondho|dhundo|talash\s+{_KARO}|ڈھونڈو|تلاش\s+کرو)",
    "find",
    rf"(?:undo|ان\s*ڈو|آنڈو)(?:\s+{_KARO})?",
    "undo",
    # Zoom
    rf"(?:zoom\s+in|bara|bada|barha|بڑا|زوم\s+ان)(?:\s+{_KARO})?",
    "zoom in",
    rf"(?:zoom\s+out|chota|chhota|چھوٹا|زوم\s+آؤٹ)(?:\s+{_KARO})?",
    "zoom out",
    # Clicks
    rf"(?:yahan|yahaan|idhar|یہاں|ادھر)?\s*double\s+click(?:\s+{_KARO})?|ڈبل\s+کلک(?:\s+{_KARO})?",
    "double click",
    rf"(?:yahan|yahaan|idhar|یہاں|ادھر)?\s*right\s+click(?:\s+{_KARO})?|رائٹ\s+کلک(?:\s+{_KARO})?",
    "right click",
    rf"(?:(?:yahan|yahaan|idhar|یہاں|ادھر)\s+)?(?:click|کلک)(?:\s+{_KARO})",
    "click",
]
_COMPILED = [(re.compile(rf"^(?:{rx})$", re.I), english) for rx, english in zip(_RULES[0::2], _RULES[1::2])]

# "Safari kholo", "WhatsApp open karo", "Notes چلاؤ": open an app by its own name.
_OPEN = re.compile(rf"^(?P<app>[A-Za-z][\w .'&+-]{{0,40}}?)\s+(?:ko\s+|کو\s+)?{_KHOLO}$", re.I)
# Quoted text then "likho"/"type karo": type it ("hello" likho, "سلام" لکھو).
_TYPE = re.compile(rf"^(?P<q>[\"“'«].+[\"”'»])\s+(?:likho|likh\s*do|type\s+{_KARO}|لکھو|لکھ\s*دو)$", re.I)


# Words that make "X kholo" a task rather than an app name.
_NOT_APP = frozenset(
    "page tab ye yeh is isko usko us wo woh ka ki ke ko se mein main mai par pe wala wali wale "
    "mera meri mere apna apni email mail message msg file folder link".split()
)


def to_english(text: str) -> str | None:
    """The English instant phrase for an Urdu or Roman Urdu command, or None."""
    if not isinstance(text, str):
        return None
    s = re.sub(r"\s+", " ", text.strip().rstrip(" .!۔؟?")).strip()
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
