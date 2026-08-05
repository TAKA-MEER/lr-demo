"""
text_parser.py

For columns flagged as "Text" (as opposed to "Number" or "ID"), the
words spoken after the keyword should be stored as-is rather than parsed
as a number. Since the keyword is usually followed directly by a
particle like は before the actual content, and often ends with a
copula like です before the next keyword starts, this strips that
grammatical filler so what gets stored is just the meaningful text.
"""

import re
import unicodedata

_LEADING_PARTICLES = ("は", "が", "を", "に", "で", "も")
_LEADING_PUNCT_RE = re.compile(r"^[\s、。,.:：]+")
_TRAILING_FILLER_RE = re.compile(r"(でしたね|ですね|でした|だったよ|だよね|だね|である|です|だよ|だ|よ|ね|。|、|\s)+$")


def parse_text_value(text):
    """
    Cleans up a spoken text segment for storage:
      - normalizes full-width punctuation/spacing
      - strips a leading particle (は, が, を, に, で, も) directly after
        the keyword
      - strips trailing copula/filler (です, でした, だ, よ, ね, ...)
        that often precedes the next keyword
    Returns the cleaned string, or None if nothing meaningful is left.
    """
    if not text:
        return None

    cleaned = unicodedata.normalize("NFKC", text)
    cleaned = _LEADING_PUNCT_RE.sub("", cleaned)

    if cleaned and cleaned[0] in _LEADING_PARTICLES:
        cleaned = cleaned[1:]
    cleaned = _LEADING_PUNCT_RE.sub("", cleaned)

    prev = None
    while prev != cleaned:
        prev = cleaned
        cleaned = _TRAILING_FILLER_RE.sub("", cleaned)

    cleaned = cleaned.strip()
    return cleaned if cleaned else None


if __name__ == "__main__":
    tests = [
        ("は会議延期です", "会議延期"),
        (" 田中さんです。", "田中さん"),
        ("は正常です", "正常"),
        ("が良好だ", "良好"),
        ("OKです。", "OK"),
        ("", None),
        ("は", None),
        ("はOKです", "OK"),
        ("は十分です", "十分"),
    ]
    for text, expected in tests:
        result = parse_text_value(text)
        status = "OK" if result == expected else "CHECK"
        print(f"[{status}] parse_text_value({text!r}) = {result!r} (expected {expected!r})")
