"""Urdu and Roman Urdu instant commands map to the same intents as English."""

from __future__ import annotations

import pytest

from waji.instant import match
from waji.urdu import to_english


@pytest.mark.parametrize(
    ("urdu", "english"),
    [
        ("neeche scroll karo", "scroll down"),
        ("Neechay scroll kar do", "scroll down"),
        ("نیچے سکرول کرو", "scroll down"),
        ("upar jao", "scroll up"),
        ("اوپر", "scroll up"),
        ("thoda neeche", "scroll down a little"),
        ("aur upar", "scroll up more"),
        ("agla page", "next page"),
        ("naya tab kholo", "new tab"),
        ("نیا ٹیب کھولو", "new tab"),
        ("agla tab", "next tab"),
        ("pichla tab", "previous tab"),
        ("wapas jao", "back"),
        ("واپس جاؤ", "back"),
        ("aage jao", "go forward"),
        ("page refresh karo", "reload"),
        ("dhoondo", "find"),
        ("undo karo", "undo"),
        ("zoom in karo", "zoom in"),
        ("chota karo", "zoom out"),
        ("yahan click karo", "click"),
        ("کلک کرو", "click"),
        ("double click karo", "double click"),
        ("Safari kholo", "open Safari"),
        ("zara WhatsApp open karo please", "open WhatsApp"),
        ("Safari کھولو", "open Safari"),
        ('"salam" likho', 'type "salam"'),
    ],
)
def test_phrase_maps_to_english(urdu, english):
    assert to_english(urdu) == english


@pytest.mark.parametrize(
    "task",
    [
        "bhai email bhejo Ali ko",
        "Ali ka message kholo",
        "meri file kholo",
        "page kholo",
        "kal ki meeting schedule karo",
        "",
    ],
)
def test_tasks_go_to_the_model(task):
    assert to_english(task) is None


@pytest.mark.parametrize(
    ("urdu", "english"),
    [
        ("neeche scroll karo", "scroll down"),
        ("naya tab kholo", "new tab"),
        ("Safari kholo", "open Safari"),
        ("wapas jao", "back"),
        ("یہاں کلک کرو", "click"),
    ],
)
def test_same_intent_as_english(urdu, english):
    kw = {"platform": "macos", "app": "Safari"}
    assert match(urdu, **kw) == match(english, **kw)
    assert match(urdu, **kw) is not None


def test_browser_only_rules_still_apply():
    # "wapas jao" is cmd+[ in a browser only, like "go back".
    assert match("wapas jao", platform="macos", app="Xcode") is None
    assert match("go back", platform="macos", app="Xcode") is None


@pytest.mark.parametrize(
    ("hindi", "english"),
    [
        ("नीचे स्क्रॉल करो", "scroll down"),
        ("थोड़ा ऊपर", "scroll up a little"),
        ("नया टैब खोलो", "new tab"),
        ("अगला टैब", "next tab"),
        ("वापस जाओ", "back"),
        ("आगे जाओ", "go forward"),
        ("पेज रिफ्रेश करो", "reload"),
        ("ढूंढो", "find"),
        ("यहाँ क्लिक करो", "click"),
        ("डबल क्लिक करो", "double click"),
        ("ज़रा नीचे स्क्रॉल करो।", "scroll down"),
        ("Safari खोलो", "open Safari"),
        ('"namaste" लिखो', 'type "namaste"'),
    ],
)
def test_hindi_script_maps_to_english(hindi, english):
    assert to_english(hindi) == english


def test_hindi_tasks_go_to_the_model():
    assert to_english("अली को ईमेल भेजो") is None
    assert to_english("मेरी फ़ाइल खोलो") is None
