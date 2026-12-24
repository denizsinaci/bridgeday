"""Translations (English, Turkish, German) and locale-aware formatting.

The strings live in ``en.json``, ``tr.json`` and ``de.json`` next to this
file, nested by area (``report.heading``). Counted phrases have ``one`` and
``other`` forms under ``count``. English is the default and the fallback for
any key a language lacks.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import date, datetime
from functools import cache
from importlib.resources import files
from typing import Any

LANGS = ("en", "tr", "de")
DEFAULT_LANG = "en"

_SYMBOLS = {"EUR": "€", "USD": "$", "GBP": "£", "JPY": "¥"}


@cache
def bundle(lang: str) -> dict[str, Any]:
    """The raw translation file for ``lang``."""
    text = (files("bridgeday") / "i18n" / f"{lang}.json").read_text(encoding="utf-8")
    data: dict[str, Any] = json.loads(text)
    return data


def normalize_lang(lang: str | None) -> str:
    """``"de-DE"`` → ``"de"``; anything unknown → English."""
    code = (lang or "").lower().replace("_", "-").split("-")[0]
    return code if code in LANGS else DEFAULT_LANG


def system_lang() -> str:
    """The computer's display language if bridgeday has it, otherwise English."""
    return normalize_lang(_system_locale())


def _system_locale() -> str | None:
    if sys.platform == "win32":
        import ctypes
        import locale

        return locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage())
    if sys.platform == "darwin":
        # The language list from System Settings. LANG follows the region and is often unset.
        command = ["/usr/bin/defaults", "read", "-g", "AppleLanguages"]
        try:
            listed = subprocess.run(command, capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            listed = ""
        first = re.search(r"[A-Za-z]{2,}", listed)
        if first:
            return first[0]
    return next(filter(None, map(os.environ.get, ("LC_ALL", "LC_MESSAGES", "LANG"))), None)


def flat_keys(data: dict[str, Any], prefix: str = "") -> set[str]:
    """Every leaf key, dotted: ``{"report.heading", "count.trips.one", ...}``."""
    keys: set[str] = set()
    for key, value in data.items():
        path = f"{prefix}{key}"
        if isinstance(value, dict):
            keys |= flat_keys(value, f"{path}.")
        else:
            keys.add(path)
    return keys


class Translator:
    """Strings and formats for one language."""

    def __init__(self, lang: str | None = DEFAULT_LANG):
        self.lang = normalize_lang(lang)
        self._data = bundle(self.lang)
        self._fallback = bundle(DEFAULT_LANG)

    def _lookup(self, key: str) -> Any:
        for data in (self._data, self._fallback):
            node: Any = data
            for part in key.split("."):
                if not isinstance(node, dict) or part not in node:
                    node = None
                    break
                node = node[part]
            if node is not None:
                return node
        raise KeyError(f"No translation for {key!r}")

    def raw(self, key: str) -> str:
        """The string for ``key`` with its ``{placeholders}`` unfilled."""
        return str(self._lookup(key))

    def t(self, key: str, **params: Any) -> str:
        """The string for ``key`` with ``{placeholders}`` filled in."""
        text = self._lookup(key)
        return str(text).format(**params) if params else str(text)

    def count(self, key: str, n: int, **params: Any) -> str:
        """``count.<key>`` in the singular or plural form: ``2 leave days``."""
        forms = self._lookup(f"count.{key}")
        form = forms["one"] if n == 1 else forms["other"]
        return str(form).format(n=self.number(n), **params)

    # -- numbers -----------------------------------------------------------------

    def number(self, value: float, decimals: int = 0) -> str:
        """``1,234.5`` in English, ``1.234,5`` in German and Turkish."""
        text = f"{value:,.{decimals}f}"
        fmt = self._lookup("format")
        return text.replace(",", "\0").replace(".", fmt["decimal"]).replace("\0", fmt["group"])

    def money(self, amount: float, currency: str) -> str:
        """``€60`` / ``€17.94`` in English, ``60 €`` / ``17,94 €`` in German and Turkish."""
        decimals = 0 if amount >= 100 or float(amount).is_integer() else 2
        value = self.number(amount, decimals)
        code = currency.upper()
        symbol = _SYMBOLS.get(code)
        if symbol:
            return self.t("format.money", symbol=symbol, value=value)
        if code == "CHF" and self.lang == "en":
            return f"CHF {value}"
        return self.t("format.money_code", code=code, value=value)

    def hours(self, hours: float) -> str:
        """``38 h``, ``38 Std.``, ``38 sa``."""
        return self.t("format.hours", n=self.number(round(hours)))

    def duration(self, minutes: int) -> str:
        """``20 min`` / ``3h15`` in English; ``3:15 Std.``; ``3 sa 15 dk``."""
        if minutes < 60:
            return self.t("format.duration_m", m=minutes)
        hours, rest = divmod(minutes, 60)
        if rest == 0 and self.lang == "tr":
            return self.t("format.hours", n=hours)
        return str(self._lookup("format.duration_hm")).format(h=hours, m=rest)

    def km(self, value: float) -> str:
        return self.t("format.km", n=self.number(value))

    # -- dates -------------------------------------------------------------------

    def weekday(self, day: date, long: bool = False) -> str:
        names = self._lookup("weekdays_long" if long else "weekdays_short")
        return str(names[day.weekday()])

    def month(self, day: date) -> str:
        return str(self._lookup("months_short")[day.month - 1])

    def day(self, day: date) -> str:
        """``Fri 15 Jan``, ``Fr., 15. Jan.``, ``15 Oca Cum``."""
        return self.t("format.day", wd=self.weekday(day), d=day.day, mon=self.month(day))

    def day_year(self, day: date) -> str:
        return self.t(
            "format.day_year", wd=self.weekday(day), d=day.day, mon=self.month(day), year=day.year
        )

    def date_short(self, day: date) -> str:
        """``15 Jan``, ``15. Jan.``, ``15 Oca``."""
        return self.t("format.date_short", d=day.day, mon=self.month(day))

    def day_range(self, first: date, last: date) -> str:
        """``26–29 Mar`` (``26.–29. März``), or ``28 Mar – 2 Apr`` across months."""
        if first == last:
            return self.date_short(first)
        if (first.year, first.month) == (last.year, last.month):
            return self.t(
                "format.range_same_month", d1=first.day, d2=last.day, mon=self.month(last)
            )
        return self.t("format.range", first=self.date_short(first), last=self.date_short(last))

    def timestamp(self, moment: datetime) -> str:
        return self.t(
            "format.generated",
            d=moment.day,
            mon=self.month(moment.date()),
            year=moment.year,
            time=f"{moment:%H:%M}",
        )

    def join(self, items: list[str]) -> str:
        return str(self._lookup("format.list_sep")).join(items)
