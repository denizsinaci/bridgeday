"""Translations: every key in every language, localized formats and holiday names."""

import ctypes
import re
import string
import subprocess
import sys
from datetime import date, datetime
from html.parser import HTMLParser
from importlib.resources import files
from types import SimpleNamespace

import pytest

from bridgeday.calendar import holiday_names
from bridgeday.i18n import LANGS, Translator, bundle, flat_keys, normalize_lang, system_lang


def lookup(data, key):
    for part in key.split("."):
        data = data[part]
    return data


def test_every_key_exists_in_all_three_languages():
    keys = {lang: flat_keys(bundle(lang)) for lang in LANGS}
    for lang in LANGS:
        assert keys[lang] - keys["en"] == set(), f"{lang} has keys English lacks"
        assert keys["en"] - keys[lang] == set(), f"{lang} lacks keys"


def test_translations_use_the_same_placeholders():
    def fields(text):
        return {f for _, f, _, _ in string.Formatter().parse(str(text)) if f}

    for key in flat_keys(bundle("en")):
        english = lookup(bundle("en"), key)
        if isinstance(english, list):
            for lang in LANGS:
                assert len(lookup(bundle(lang), key)) == len(english), (lang, key)
            continue
        for lang in LANGS:
            assert fields(lookup(bundle(lang), key)) == fields(english), (lang, key)


def test_no_translation_is_empty():
    for lang in LANGS:
        for key in flat_keys(bundle(lang)):
            value = lookup(bundle(lang), key)
            assert value not in ("", []), (lang, key)


@pytest.mark.parametrize(
    ("lang", "day", "money", "cents", "big"),
    [
        ("en", "Fri 15 Jan", "€60", "€17.94", "€1,234"),
        ("de", "Fr., 15. Jan.", "60 €", "17,94 €", "1.234 €"),
        ("tr", "15 Oca Cum", "60 €", "17,94 €", "1.234 €"),
    ],
)
def test_dates_and_money_per_language(lang, day, money, cents, big):
    t = Translator(lang)
    assert t.day(date(2027, 1, 15)) == day
    assert t.money(60, "EUR") == money
    assert t.money(17.94, "EUR") == cents
    assert t.money(1234, "EUR") == big


def test_ranges_durations_and_plurals():
    en, de, tr = (Translator(x) for x in ("en", "de", "tr"))
    assert en.day_range(date(2027, 3, 26), date(2027, 3, 29)) == "26–29 Mar"
    assert de.day_range(date(2027, 3, 26), date(2027, 3, 29)) == "26.–29. März"
    assert en.day_range(date(2027, 3, 28), date(2027, 4, 2)) == "28 Mar – 2 Apr"
    assert en.duration(195) == "3h15" and en.duration(20) == "20 min"
    assert de.duration(195) == "3:15 Std." and tr.duration(195) == "3 sa 15 dk"
    assert en.hours(38.4) == "38 h" and de.hours(38) == "38 Std." and tr.hours(38) == "38 sa"
    assert en.count("leave_days", 1) == "1 leave day"
    assert en.count("leave_days", 2) == "2 leave days"
    assert de.count("leave_days", 2) == "2 Urlaubstage"
    assert tr.count("leave_days", 2) == "2 izin günü"
    assert en.money(55, "PLN") == "55 PLN" and de.money(80, "CHF") == "80 CHF"
    assert de.timestamp(datetime(2026, 12, 12, 9, 5)) == "12. Dez. 2026, 09:05 Uhr"


def test_unknown_language_falls_back_to_english():
    assert normalize_lang("de-AT") == "de"
    assert normalize_lang("fr") == "en"
    assert normalize_lang(None) == "en"
    assert Translator("xx").t("report.from") == "From"


@pytest.mark.parametrize(
    ("langid", "expected"),
    [(0x041F, "tr"), (0x0407, "de"), (0x0C07, "de"), (0x0409, "en"), (0x040C, "en"), (0, "en")],
)
def test_system_language_on_windows(monkeypatch, langid, expected):
    kernel32 = SimpleNamespace(GetUserDefaultUILanguage=lambda: langid)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(kernel32=kernel32), raising=False)
    assert system_lang() == expected


@pytest.mark.parametrize(
    ("listed", "expected"),
    [
        ('(\n    "tr-DE",\n    "de-DE"\n)\n', "tr"),
        ("(\n    de\n)\n", "de"),
        ('(\n    "fr-FR",\n    "tr-FR"\n)\n', "en"),  # only the first one counts
    ],
)
def test_system_language_on_a_mac(monkeypatch, listed, expected):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=listed))
    assert system_lang() == expected


def test_system_language_from_the_environment(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    for name in ("LC_ALL", "LC_MESSAGES", "LANG"):
        monkeypatch.delenv(name, raising=False)
    assert system_lang() == "en"
    monkeypatch.setenv("LANG", "de_DE.UTF-8")
    assert system_lang() == "de"
    monkeypatch.setenv("LC_ALL", "tr_TR.UTF-8")
    assert system_lang() == "tr"


def test_system_language_of_this_computer_is_supported():
    assert system_lang() in LANGS


def test_holiday_names_in_each_language_with_english_fallback():
    epiphany = date(2027, 1, 6)
    names = holiday_names("DE-BY", [epiphany], LANGS)[epiphany]
    assert names["de"] == "Heilige Drei Könige"
    assert names["en"] == "Epiphany"
    assert names["tr"] == "Epiphany"  # no Turkish names for German holidays
    children = date(2027, 4, 23)
    names = holiday_names("TR", [children], LANGS)[children]
    assert names["tr"] == "Ulusal Egemenlik ve Çocuk Bayramı"
    assert names["en"] == "National Sovereignty and Children's Day"
    assert names["de"] == names["en"]  # no German names for Turkish holidays
    assert holiday_names(None, [epiphany], LANGS) == {}


class TextNodes(HTMLParser):
    """Collects visible text that is not inside script or style."""

    def __init__(self):
        super().__init__()
        self.skip = 0
        self.texts: list[str] = []
        self.keys: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        for name, value in attrs:
            if name.startswith("data-i18n") and value:
                self.keys.append(value)

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip and data.strip():
            self.texts.append(data.strip())


def test_ui_template_has_no_hard_coded_text():
    html = (files("bridgeday") / "data" / "ui.html").read_text(encoding="utf-8")
    parser = TextNodes()
    parser.feed(html)
    # Brand, language codes and digits are not words to translate.
    allowed = {"bridgeday", "EN", "TR", "DE", "0", "1", "2", "$title"}
    assert [t for t in parser.texts if t not in allowed] == []
    english = flat_keys(bundle("en"))
    assert parser.keys and all(key in english for key in parser.keys)


def test_ui_script_only_uses_existing_keys():
    script = (files("bridgeday") / "data" / "ui.js").read_text(encoding="utf-8")
    used = set(re.findall(r'\bt\("([a-z_]+\.[a-z_.]+)"', script))
    used |= {f"count.{k}" for k in re.findall(r'\bcount\("([a-z_]+)"', script)}
    assert used
    missing = {key for key in used if not any(k.startswith(key) for k in flat_keys(bundle("en")))}
    assert missing == set()
