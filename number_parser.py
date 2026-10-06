"""
number_parser.py

Converts a chunk of transcribed speech into a float. Handles:
  - Literal digits, half-width or full-width ("72.5" / "７２.５")
  - English spoken numbers ("seventy two point five")
  - Japanese spoken/written numbers ("七十二点五", kanji numerals)

Whisper sometimes outputs digits directly and sometimes spells numbers
out (in either language), so we try multiple strategies.
"""

import re
import unicodedata

_ONES = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19,
}
_TENS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_SCALES = {
    "hundred": 100, "thousand": 1000, "million": 1000000,
}
_NEGATIVE_WORDS = {"negative", "minus"}
_POINT_WORDS = {"point", "decimal"}
_IGNORE_WORDS = {"and", "a", "an"}

_NUMBER_WORDS = set(_ONES) | set(_TENS) | set(_SCALES) | _NEGATIVE_WORDS | _POINT_WORDS | _IGNORE_WORDS

# ---------------- Japanese numerals ----------------

_JP_DIGITS = {
    "〇": 0, "零": 0, "一": 1, "二": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
_JP_UNITS = {"十": 10, "百": 100, "千": 1000}
_JP_BIG_UNIT = "万"  # 10,000 — one level is enough for typical data-entry values
_JP_BIG_UNIT_VALUE = 10000
_JP_DECIMAL_MARKERS = ("点",)
_JP_NEGATIVE_MARKERS = ("マイナス", "まいなす", "負の", "ネガティブ")

_JP_NUMERAL_CHARS = set(_JP_DIGITS) | set(_JP_UNITS) | {_JP_BIG_UNIT} | set("".join(_JP_DECIMAL_MARKERS))
_JP_NUMERAL_RUN_RE = re.compile("[" + "".join(sorted(_JP_NUMERAL_CHARS)) + "]+")

# A literal number: optional minus sign, digits with optional thousands
# separators ("5,000"), optional decimals. The minus sign only counts when
# it isn't glued to a preceding letter or digit — in "TR-90524" or "10-5"
# the hyphen is a separator, not a sign.
_DIGITS_RE = re.compile(r"(?:(?<![0-9A-Za-z])-)?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")

# Digits immediately followed by a kanji magnitude, the way Whisper often
# writes large round numbers: "1万", "1万2千", "3.5万", "5千".
_MIXED_MAGNITUDE_RE = re.compile(
    r"(?:(\d+(?:\.\d+)?)万)?(?:(\d+(?:\.\d+)?)千)?(?:(\d+)百)?(\d+(?:\.\d+)?)?"
)


def _mixed_magnitude(text, start):
    """If the digits at text[start:] are written with kanji magnitudes
    (1万2千), returns their combined value; otherwise None."""
    m = _MIXED_MAGNITUDE_RE.match(text, start)
    if not m or not (m.group(1) or m.group(2) or m.group(3)):
        return None
    man, sen, hyaku, rest = m.groups()
    return (float(man or 0) * 10000 + float(sen or 0) * 1000
            + float(hyaku or 0) * 100 + float(rest or 0))


def _kanji_int(s):
    """Parse a run of kanji numeral characters (no decimal point) to an int."""
    if not s:
        return None
    total = 0
    section = 0
    num = 0
    found = False
    for ch in s:
        if ch in _JP_DIGITS:
            num = _JP_DIGITS[ch]
            found = True
        elif ch in _JP_UNITS:
            unit = _JP_UNITS[ch]
            if num == 0:
                num = 1
            section += num * unit
            num = 0
            found = True
        elif ch == _JP_BIG_UNIT:
            section += num
            total += section * _JP_BIG_UNIT_VALUE
            section = 0
            num = 0
            found = True
        # unknown characters are ignored
    section += num
    total += section
    return total if found else None


def _parse_japanese(text):
    negative = False
    for marker in _JP_NEGATIVE_MARKERS:
        if marker in text:
            negative = True
            text = text.replace(marker, "")
            break

    # Take the first unbroken run of numeral characters (ignoring spaces
    # inside it). Collecting numeral characters from across the whole
    # text would turn ordinary words into numbers — "問題ない点" has a 点
    # in it, "一部" a 一 — so a run only counts if it contains an actual
    # digit or unit, not just a decimal marker on its own.
    kept = None
    for run in _JP_NUMERAL_RUN_RE.findall("".join(text.split())):
        if any(ch in _JP_DIGITS or ch in _JP_UNITS or ch == _JP_BIG_UNIT for ch in run):
            kept = run
            break
    if not kept:
        return None

    if "点" in kept:
        int_part, _, frac_part = kept.partition("点")
    else:
        int_part, frac_part = kept, ""

    int_value = _kanji_int(int_part) if int_part else 0
    if int_value is None:
        int_value = 0

    result = float(int_value)

    if frac_part:
        digits = []
        for ch in frac_part:
            if ch in _JP_DIGITS:
                digits.append(str(_JP_DIGITS[ch]))
            else:
                digits = None
                break
        if digits:
            result += float("0." + "".join(digits))

    if negative:
        result = -result

    return result


# ---------------- English spoken numbers ----------------

def _words_to_number(words):
    if not words:
        return None

    negative = False
    if words and words[0] in _NEGATIVE_WORDS:
        negative = True
        words = words[1:]

    if not words:
        return None

    int_words = words
    frac_words = []
    for i, w in enumerate(words):
        if w in _POINT_WORDS:
            int_words = words[:i]
            frac_words = words[i + 1:]
            break

    int_value = _integer_words_to_number(int_words)
    if int_value is None:
        int_value = 0

    result = float(int_value)

    if frac_words:
        digits = []
        for w in frac_words:
            if w in _ONES and _ONES[w] <= 9:
                digits.append(str(_ONES[w]))
            else:
                digits = None
                break
        if digits:
            result += float("0." + "".join(digits))

    if negative:
        result = -result

    return result


def _integer_words_to_number(words):
    if not words:
        return None

    total = 0
    current = 0
    found_any = False

    for w in words:
        if w in _IGNORE_WORDS:
            continue
        if w in _ONES:
            current += _ONES[w]
            found_any = True
        elif w in _TENS:
            current += _TENS[w]
            found_any = True
        elif w in _SCALES:
            scale = _SCALES[w]
            if current == 0:
                current = 1
            current *= scale
            found_any = True
            if scale >= 1000:
                total += current
                current = 0
        else:
            continue

    total += current
    return total if found_any else None


# ---------------- main entry point ----------------

def parse_number(text):
    """
    Try to find a number in `text`. Returns a float, or None.

    Strategy:
      1. Normalize full-width digits/punctuation to half-width (handles
         Japanese input like "７２.５").
      2. Look for a literal digit pattern.
      3. Try Japanese kanji numerals.
      4. Try English spoken number-words.
    """
    if not text:
        return None

    raw = text.strip()
    normalized = unicodedata.normalize("NFKC", raw)  # full-width -> half-width

    # Check for a Japanese negative marker up front, since it can appear
    # alongside plain digits (e.g. "マイナス10度") rather than only with
    # kanji numerals — the digit-match path below wouldn't otherwise see it.
    negative_prefix = False
    for marker in _JP_NEGATIVE_MARKERS:
        if marker in normalized:
            negative_prefix = True
            normalized = normalized.replace(marker, "")
            break

    # 1. Literal digits (after normalization this also catches full-width)
    digit_match = _DIGITS_RE.search(normalized)
    if digit_match:
        try:
            val = float(digit_match.group(0).replace(",", ""))
            digits_start = digit_match.start() + (1 if digit_match.group(0).startswith("-") else 0)
            mixed = _mixed_magnitude(normalized, digits_start)
            if mixed is not None:
                val = -mixed if val < 0 else mixed
            if negative_prefix:
                val = -abs(val)
            return val
        except ValueError:
            pass

    # 2. Japanese kanji numerals
    jp_result = _parse_japanese(normalized)
    if jp_result is not None:
        if negative_prefix and jp_result > 0:
            jp_result = -jp_result
        return jp_result

    # 3. English spoken words
    lower = normalized.lower()
    cleaned = re.sub(r"[^a-z\s]", " ", lower)
    tokens = cleaned.split()

    number_tokens = []
    started = False
    for tok in tokens:
        if tok in _NUMBER_WORDS:
            number_tokens.append(tok)
            started = True
        elif started:
            break

    return _words_to_number(number_tokens)


if __name__ == "__main__":
    tests = [
        ("72.5", 72.5),
        ("seventy two point five", 72.5),
        ("negative three", -3.0),
        ("minus twelve point two five", -12.25),
        ("twenty three", 23.0),
        ("one hundred and forty two", 142.0),
        ("nothing here", None),
        ("point five", 0.5),
        ("five", 5.0),
        ("kg 88", 88.0),
        ("eighty eight kilograms", 88.0),
        # Japanese
        ("七十二点五", 72.5),
        ("七十二", 72.0),
        ("マイナス三", -3.0),
        ("マイナス十二点二五", -12.25),
        ("二十三", 23.0),
        ("百四十二", 142.0),
        ("五", 5.0),
        ("キログラム８８", 88.0),
        ("八十八キログラム", 88.0),
        ("３７．２度", 37.2),
        ("九十九", 99.0),
        ("千二百三十四", 1234.0),
        # Hyphen glued to a code is a separator, not a minus sign
        ("TR-90524", 90524.0),
        ("-5", -5.0),
        ("は-3.5度", -3.5),
        # Thousands separators and digit+kanji magnitudes
        ("5,000", 5000.0),
        ("１２，５００", 12500.0),
        ("1万", 10000.0),
        ("1万2千", 12000.0),
        ("3.5万", 35000.0),
        ("5千", 5000.0),
        ("マイナス1万", -10000.0),
        # Ordinary words that merely contain a numeral-ish character
        ("は問題ない点を確認", None),
        ("七十二 点 五", 72.5),
        ("は百四十二でした。点検済み", 142.0),
        ("点五", 0.5),
    ]
    for text, expected in tests:
        result = parse_number(text)
        status = "OK" if result == expected else "FAIL"
        print(f"[{status}] parse_number({text!r}) = {result} (expected {expected})")
