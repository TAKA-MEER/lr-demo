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
# Longer lead-ins that sit between a keyword and its content in natural
# speech: 「備考として、...」「備考については...」「備考ですが...」
_LEADING_PHRASES = ("としましては", "としては", "として", "につきましては", "については",
                    "に関しては", "ですが", "ですけど")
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

    for phrase in _LEADING_PHRASES:
        if cleaned.startswith(phrase):
            cleaned = cleaned[len(phrase):]
            break
    else:
        if cleaned and cleaned[0] in _LEADING_PARTICLES:
            cleaned = cleaned[1:]
    cleaned = _LEADING_PUNCT_RE.sub("", cleaned)

    prev = None
    while prev != cleaned:
        prev = cleaned
        cleaned = _TRAILING_FILLER_RE.sub("", cleaned)

    cleaned = cleaned.strip()
    return cleaned if cleaned else None


def trim_lead_in(text):
    """
    For a value that is followed by ANOTHER keyword in the same utterance:
    everything after its last 。 is the start of the next sentence — the
    one the next keyword sits in (「…が必要です。最後に」+ 備考) — not part
    of this value, so it's cut. Text with no 。 in it is left alone.
    """
    if not text:
        return text
    cut = text.rfind("。")
    return text if cut == -1 else text[:cut + 1]


if __name__ == "__main__":
    for text, expected in [
        ("は傷あり。再塗装が必要です。最後に", "は傷あり。再塗装が必要です。"),
        ("は田中さん ", "は田中さん "),
        ("は基準値以下に収まっており、定格負荷時の", "は基準値以下に収まっており、定格負荷時の"),
    ]:
        result = trim_lead_in(text)
        status = "OK" if result == expected else "CHECK"
        print(f"[{status}] trim_lead_in({text!r}) = {result!r} (expected {expected!r})")

    tests = [
        ("として、外装に微小なかすり傷がありますが、性能には全く影響ありません。",
         "外装に微小なかすり傷がありますが、性能には全く影響ありません"),
        ("については特になしです", "特になし"),
        ("ですが、再塗装が必要です", "再塗装が必要"),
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
