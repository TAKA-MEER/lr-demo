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

    # A short value loses its copula (「正常です」 -> 正常); a whole sentence
    # — a remark — keeps it (「…再測定が必要です」), only its full stop goes.
    core = cleaned.rstrip("。、,， \u3000")
    if "、" in core or len(core) > 15:
        cleaned = core
    else:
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
    if cut != -1:
        return text[:cut + 1]
    # 「1190W、定格負荷時の」+ 温度上昇: a short phrase ending in の after the
    # last comma describes the NEXT keyword, not this value.
    body = text.rstrip(" 、,，\u3000")
    comma = max(body.rfind("、"), body.rfind(","), body.rfind("，"))
    if comma != -1:
        tail = body[comma + 1:].strip(" 、,\u3000")
        if (tail.endswith("の") and 0 < len(tail) <= 10) or tail in _TRANSITIONS:
            return body[:comma]
    return text


# Words that open the next part of a report rather than end this value.
_TRANSITIONS = {"続いて", "次に", "まず", "最後に", "したがって", "従って", "それから", "では", "えーと", "えっと"}


if __name__ == "__main__":
    for text, expected in [
        ("は傷あり。再塗装が必要です。最後に", "は傷あり。再塗装が必要です。"),
        ("は田中さん ", "は田中さん "),
        ("は基準値以下に収まっており、定格負荷時の", "は基準値以下に収まっており"),
        ("は1190W、定格負荷時の", "は1190W"),
        ("は外装に傷あり、塗装の", "は外装に傷あり"),
        ("は傷あり、要観察", "は傷あり、要観察"),
        ("、特になし、続いて", "、特になし"),
        ("、特になし、続いて、", "、特になし"),
    ]:
        result = trim_lead_in(text)
        status = "OK" if result == expected else "CHECK"
        print(f"[{status}] trim_lead_in({text!r}) = {result!r} (expected {expected!r})")

    tests = [
        ("として、外装に微小なかすり傷がありますが、性能には全く影響ありません。",
         "外装に微小なかすり傷がありますが、性能には全く影響ありません"),
        ("については特になしです", "特になし"),
        ("ですが、再塗装が必要です", "再塗装が必要"),
        # A whole sentence keeps its ending; only trailing punctuation goes.
        ("として、励磁電流と温度上昇が基準値を超えているため、再測定が必要です。",
         "励磁電流と温度上昇が基準値を超えているため、再測定が必要です"),
        ("、特になし、", "特になし"),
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
