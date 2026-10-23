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

An alphanumeric code such as "TR-90524" is kept whole as text ("TR-90524")
rather than being reduced to its digits — and never read as the negative
number -90524 because of its hyphen. canonical_id() / id_digits() are the
helpers excel_manager uses to compare such codes against the sheet.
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


# ---------------- alphanumeric codes (serial numbers) ----------------

# Hyphen look-alikes Whisper may write between the letters and digits.
_HYPHEN_CHARS = "‐‑‒–—―−ｰ"
# A run of letters/digits (inner hyphens allowed, or one space between
# the parts) — only counts as a code if it has both a letter and a digit.
_CODE_TOKEN_RE = re.compile(r"[A-Za-z0-9]+(?:[- ]?[A-Za-z0-9]+)*")

# Letter names as Whisper writes them when it spells a prefix out in
# katakana ("ティーアール" for "TR"). Longest names first so that
# "ダブリュー" isn't read as "ダ" + ...
_KATAKANA_LETTERS = sorted([
    ("エー", "A"), ("エイ", "A"), ("ビー", "B"), ("シー", "C"), ("ディー", "D"),
    ("デー", "D"), ("イー", "E"), ("エフ", "F"), ("ジー", "G"), ("エイチ", "H"),
    ("エッチ", "H"), ("アイ", "I"), ("ジェー", "J"), ("ジェイ", "J"), ("ケー", "K"),
    ("ケイ", "K"), ("エル", "L"), ("エム", "M"), ("エヌ", "N"), ("オー", "O"),
    ("ピー", "P"), ("キュー", "Q"), ("アール", "R"), ("エス", "S"), ("ティー", "T"),
    ("テー", "T"), ("ユー", "U"), ("ブイ", "V"), ("ヴィー", "V"), ("ダブリュー", "W"),
    ("エックス", "X"), ("ワイ", "Y"), ("ゼット", "Z"),
], key=lambda pair: -len(pair[0]))
_KANJI_DIGITS = {"〇": "0", "零": "0", "一": "1", "二": "2", "三": "3", "四": "4",
                 "五": "5", "六": "6", "七": "7", "八": "8", "九": "9"}
_KATAKANA_CODE_RE = re.compile(
    r"([ァ-ヴー]+)[\s\-のノ]*([0-9〇零一二三四五六七八九]+(?:-?[0-9A-Za-z]+)*)"
)


def _katakana_to_letters(run):
    """"ティーアール" -> "TR". None unless the WHOLE run is letter names."""
    letters = []
    pos = 0
    while pos < len(run):
        for name, letter in _KATAKANA_LETTERS:
            if run.startswith(name, pos):
                letters.append(letter)
                pos += len(name)
                break
        else:
            return None
    return "".join(letters) or None


_FILLER_AFTER_CODE_RE = re.compile(r"(\d)\s*[Aa][ー-]?と(?=$|[、,。\s])")


def parse_code(text):
    """
    Finds an alphanumeric code (letters + digits, e.g. a serial number) in
    `text` and returns it tidied up — upper-cased, spaces removed, the
    hyphen kept if one was there: "tr-90524" -> "TR-90524",
    "DR 90524" -> "DR90524", "ティーアール90524" -> "TR90524",
    "エスエヌ〇〇一" -> "SN001". Returns None if there is no such code
    (a plain number is not a code — parse_number handles those).
    """
    if not text:
        return None
    normalized = unicodedata.normalize("NFKC", text)
    for ch in _HYPHEN_CHARS:
        normalized = normalized.replace(ch, "-")
    # 「えーと」 straight after the number is often written 「Aと」 —
    # 「DR90527Aと、巻線抵抗は…」 is DR90527, not DR90527A.
    normalized = _FILLER_AFTER_CODE_RE.sub(r"\1", normalized)

    for m in _CODE_TOKEN_RE.finditer(normalized):
        token = m.group(0)
        if re.search(r"[A-Za-z]", token) and re.search(r"\d", token):
            return token.replace(" ", "").upper()

    m = _KATAKANA_CODE_RE.search(normalized)
    if m:
        letters = _katakana_to_letters(m.group(1))
        if letters:
            digits = "".join(_KANJI_DIGITS.get(ch, ch) for ch in m.group(2))
            return (letters + digits).upper()
    return None


_PREFIX_ONLY_RE = re.compile(r"^(?:は|も|:)?\s*([A-Za-z]{1,4}|[ァ-ヴー]+)\s*(?:-|の)?\s*(?:です)?[。、,.\s]*$")


def parse_code_prefix(text):
    """The letters of a serial number said without its number — 「はTR。」
    when the digits went into the next entry, or were not heard at all.
    "TR", or None if `text` is anything else."""
    if not text:
        return None
    m = _PREFIX_ONLY_RE.match(unicodedata.normalize("NFKC", text).strip())
    if not m:
        return None
    letters = m.group(1)
    if not letters.isascii():
        letters = _katakana_to_letters(letters)
    return letters.upper() if letters else None


def canonical_id(value):
    """Form used to compare two IDs: case, spaces, hyphens and other
    punctuation don't count, so "TR-90524", "tr90524" and "TR 90524" are
    all the same ID."""
    if value is None:
        return ""
    s = unicodedata.normalize("NFKC", str(value)).upper()
    return "".join(ch for ch in s if ch.isalnum())


def id_digits(value):
    """Just the digits of an ID ("TR-90524" -> "90524", 90524.0 ->
    "90524"). Empty string if it has none, or for a non-whole number."""
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        return str(int(value)) if float(value).is_integer() else ""
    return "".join(re.findall(r"\d", unicodedata.normalize("NFKC", str(value))))


def id_prefix(value):
    """The leading letters of an ID ("TR-90524" -> "TR"), or ""."""
    m = re.match(r"[A-Z]+", canonical_id(value)) if not isinstance(value, (int, float)) else None
    return m.group(0) if m else ""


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
    Tries date first, then an alphanumeric code, then plain number,
    then falls back to raw text.
    """
    if not text or not text.strip():
        return ("text", "")

    date_val = parse_date(text)
    if date_val is not None:
        return ("date", date_val)

    code = parse_code(text)
    if code is not None:
        return ("text", code)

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

    print("--- codes ---")
    code_tests = [
        ("は、TR-90524です。測定結果を報告します。まず、", ("text", "TR-90524")),
        ("は、DR90524です。", ("text", "DR90524")),
        ("はER90524です", ("text", "ER90524")),
        ("はＴＲ－９０５２４です", ("text", "TR-90524")),
        ("tr 90524", ("text", "TR90524")),
        ("はティーアールの90524です", ("text", "TR90524")),
        ("エスエヌ〇〇一", ("text", "SN001")),
        ("は90524です", ("number", 90524.0)),
        ("は、ir、10.524で、", ("number", 10.524)),
        ("ナンバー5", ("number", 5.0)),
        ("2026年10月5日", ("date", datetime.date(2026, 10, 5))),
        ("はDR90527Aと、", ("text", "DR90527")),
        ("はTR-90527Aです", ("text", "TR-90527A")),
    ]
    for text, expected in code_tests:
        result = parse_identifier(text)
        status = "OK" if result == expected else "CHECK"
        print(f"[{status}] parse_identifier({text!r}) = {result!r} (expected {expected!r})")
    for text, expected in [("はTR。", "TR"), ("はティーアール、", "TR"), ("はTR-", "TR"), ("はTR90525", None),
                           ("は特になし", None), ("", None)]:
        got = parse_code_prefix(text)
        print(f"[{'OK' if got == expected else 'CHECK'}] parse_code_prefix({text!r}) = {got!r} (expected {expected!r})")
    for a, b, same in [("TR-90524", "tr90524", True), ("TR-90524", "DR90524", False)]:
        got = canonical_id(a) == canonical_id(b)
        print(f"[{'OK' if got == same else 'CHECK'}] canonical_id({a!r}) == canonical_id({b!r}) -> {got}")
    for value, expected in [("TR-90524", "90524"), (90524.0, "90524"), (10.524, ""), ("DR90524", "90524")]:
        got = id_digits(value)
        print(f"[{'OK' if got == expected else 'CHECK'}] id_digits({value!r}) = {got!r}")
