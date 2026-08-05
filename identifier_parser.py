"""
identifier_parser.py

Parses the value spoken after an "ID column" keyword (e.g. a serial
number column or a date column) so it can be used to look up an existing
row, rather than just being stored as a plain number.

Returns (kind, value):
  kind = "date"   -> value is a datetime.date
  kind = "number" -> value is a float (serial numbers, IDs that are
                      purely numeric)
  kind = "text"   -> value is a normalized string (alphanumeric serial
                      numbers, or anything that isn't clearly a date or
                      a number)
"""

import re
import datetime
import unicodedata

from number_parser import parse_number, _kanji_int

_KANJI_NUM_CHARS = "0-9一二三四五六七八九〇零十百千"
_JP_DATE_RE = re.compile(
    rf"(?:([{_KANJI_NUM_CHARS}]+)年)?([{_KANJI_NUM_CHARS}]+)月([{_KANJI_NUM_CHARS}]+)日"
)
_ISO_DATE_RE = re.compile(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})")
_SHORT_DATE_RE = re.compile(r"(?<!\d)(\d{1,2})[-/](\d{1,2})(?!\d)")


def _int_from_digits_or_kanji(s):
    s = s.strip()
    if not s:
        return None
    if re.fullmatch(r"\d+", s):
        return int(s)
    return _kanji_int(s)


def find_date_span(text):
    """
    Like parse_date, but also returns the (start, end) character span of
    the match in `text` (after NFKC normalization), so the matched
    substring can be removed before further keyword parsing. This lets a
    date-type ID column be recognized even when its keyword was never
    spoken — e.g. "6月3日、番号1の..." has no literal "日付" in it.

    Returns (date, start, end), or None if no date was found.
    """
    if not text:
        return None
    normalized = unicodedata.normalize("NFKC", text)

    m = _JP_DATE_RE.search(normalized)
    if m:
        year_s, month_s, day_s = m.groups()
        month = _int_from_digits_or_kanji(month_s)
        day = _int_from_digits_or_kanji(day_s)
        year = _int_from_digits_or_kanji(year_s) if year_s else datetime.date.today().year
        if year is not None and year < 100:
            year += 2000
        if month is not None and day is not None and year is not None:
            try:
                return (datetime.date(year, month, day), m.start(), m.end())
            except ValueError:
                return None

    m2 = _ISO_DATE_RE.search(normalized)
    if m2:
        y, mo, d = (int(x) for x in m2.groups())
        try:
            return (datetime.date(y, mo, d), m2.start(), m2.end())
        except ValueError:
            return None

    m3 = _SHORT_DATE_RE.search(normalized)
    if m3:
        mo, d = (int(x) for x in m3.groups())
        try:
            return (datetime.date(datetime.date.today().year, mo, d), m3.start(), m3.end())
        except ValueError:
            return None

    return None


def parse_date(text):
    """
    Try to parse a date out of `text`. Supports:
      - Japanese style: "2026年7月3日", "7月3日" (year defaults to this
        year if omitted), with digits or kanji numerals
      - ISO/slash style: "2026-07-03", "2026/7/3"
      - Short style: "7/3", "7-3" (assumes this year)
    Returns a datetime.date, or None if nothing date-like was found.
    """
    if not text:
        return None
    normalized = unicodedata.normalize("NFKC", text)

    m = _JP_DATE_RE.search(normalized)
    if m:
        year_s, month_s, day_s = m.groups()
        month = _int_from_digits_or_kanji(month_s)
        day = _int_from_digits_or_kanji(day_s)
        year = _int_from_digits_or_kanji(year_s) if year_s else datetime.date.today().year
        if year is not None and year < 100:
            year += 2000
        if month is not None and day is not None and year is not None:
            try:
                return datetime.date(year, month, day)
            except ValueError:
                return None

    m2 = _ISO_DATE_RE.search(normalized)
    if m2:
        y, mo, d = (int(x) for x in m2.groups())
        try:
            return datetime.date(y, mo, d)
        except ValueError:
            return None

    m3 = _SHORT_DATE_RE.search(normalized)
    if m3:
        mo, d = (int(x) for x in m3.groups())
        try:
            return datetime.date(datetime.date.today().year, mo, d)
        except ValueError:
            return None

    return None


def parse_identifier(text):
    """
    Returns (kind, value) — see module docstring.
    Tries date first, then plain number, then falls back to raw text.
    """
    if not text or not text.strip():
        return ("text", "")

    date_val = parse_date(text)
    if date_val is not None:
        return ("date", date_val)

    num_val = parse_number(text)
    if num_val is not None:
        return ("number", num_val)

    normalized = unicodedata.normalize("NFKC", text).strip()
    return ("text", normalized)


if __name__ == "__main__":
    tests = [
        "2026年7月3日",
        "7月3日",
        "2026-07-03",
        "7/3",
        "SN001",
        "エスエヌ〇〇一",
        "42",
        "四十二",
    ]
    for t in tests:
        print(t, "->", parse_identifier(t))
