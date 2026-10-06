"""
expected_values.py

For a text column with a known, limited set of expected values (e.g. a
判定 column that's always 合格/不合格/要再検査), matching against that
list directly is far more robust than trying to strip filler words from
the raw transcript — natural speech has far more filler patterns
(というか、としては、みたいな、...) than any fixed regex can enumerate,
but the set of valid *outputs* for a status-style column is usually
small and known in advance.

Matching strategy, in order:
  1. Exact substring — if any expected value appears verbatim in the
     spoken text, use it (longest match wins if more than one appears).
  2. Phonetic fuzzy match — compare the *pronunciation* of word-like
     chunks in the spoken text against each expected value's
     pronunciation, for cases where Whisper wrote a different but
     similar-sounding word. Only accepted when one value is clearly
     the closest: if a garbled transcript sounds about equally like two
     different values (原極性 vs 減極性/加極性), that counts as no match
     rather than a coin-flip written to the sheet.
  3. No match — return None so the caller can fall back to generic text
     cleanup (parse_text_value) and flag it for the user to review,
     rather than silently discarding potentially-useful text.
"""

import unicodedata

from phonetics import reading, edit_distance, KAKASI_AVAILABLE, convert_chunks


def _find_exact_match(text, expected_values):
    """Returns the longest expected value that appears verbatim in text,
    or None. Both sides are NFKC-normalized so full-width/half-width
    variants and stray whitespace in the configured values don't block a
    match."""
    normalized = unicodedata.normalize("NFKC", text)
    found = []
    for v in expected_values:
        if not v:
            continue
        v_norm = unicodedata.normalize("NFKC", v).strip()
        if v_norm and v_norm in normalized:
            found.append(v)
    if not found:
        return None
    return max(found, key=len)


# How much closer (as a distance ratio) the best-sounding value has to be
# than the runner-up before the fuzzy match is trusted. If two different
# expected values are within this margin of each other, the transcript
# doesn't actually tell us which one was said, and guessing would write a
# confident-looking but possibly wrong value into the sheet with no
# warning — so we return "no match" instead and let the caller flag it.
# 0.1 means: for typical short values (up to ~9 kana), being one sound
# closer is enough; an equal-distance tie never is.
AMBIGUITY_MARGIN = 0.1


def _is_noise(reading_text):
    """True for a chunk that's only whitespace/punctuation."""
    return all(unicodedata.category(ch)[0] in ("P", "Z", "C") for ch in reading_text)


def _candidate_spans(text):
    """Readings of every contiguous run of word-like chunks in text.

    Runs of several chunks matter because pykakasi often splits a
    mis-transcribed value into pieces (減局性 -> げん / きょく / せい), and
    because a trailing です/でした shouldn't count against the match the
    way it does when only the whole utterance is compared."""
    normalized = unicodedata.normalize("NFKC", text)
    chunks = []
    for chunk in convert_chunks(normalized):
        hira = "".join(chunk["hira"].split())
        if hira and not _is_noise(hira):
            chunks.append(hira)
    spans = set()
    for start in range(len(chunks)):
        joined = ""
        for end in range(start, len(chunks)):
            joined += chunks[end]
            spans.add(joined)
    return spans


def _find_fuzzy_match(text, expected_values, max_distance_ratio=0.34,
                      ambiguity_margin=AMBIGUITY_MARGIN):
    """Compares the pronunciation of word-like spans of text (via
    pykakasi) against the pronunciation of each expected value.

    Tracks the best (lowest) distance ratio reached by EACH expected
    value, then returns the closest one only if it is both under the
    distance threshold and clearly closer than every other value.
    Returns None when nothing is close enough, or when two values are
    too close to call (see AMBIGUITY_MARGIN)."""
    if not KAKASI_AVAILABLE:
        return None

    readings = {}  # value -> hiragana reading
    for value in expected_values:
        if not value or value in readings:
            continue
        value_reading = reading(unicodedata.normalize("NFKC", value).strip())
        if value_reading:
            readings[value] = value_reading
    if not readings:
        return None
    all_readings = list(readings.values())

    best = {}  # value -> lowest ratio seen across all spans
    for span in _candidate_spans(text):
        # A fragment shared by several values (きょくせい is inside both
        # げんきょくせい and かきょくせい) says nothing about WHICH value
        # was spoken — and it always looks closest to the shortest one.
        # Ignore it unless it is itself a complete value (合格 inside
        # 不合格 is still a legitimate match for 合格).
        if span not in all_readings:
            if sum(1 for r in all_readings if span in r) >= 2:
                continue
        for value, value_reading in readings.items():
            dist = edit_distance(span, value_reading)
            ratio = dist / max(len(value_reading), len(span), 1)
            if ratio < best.get(value, float("inf")):
                best[value] = ratio

    if not best:
        return None
    ranked = sorted(best.items(), key=lambda item: item[1])
    top_value, top_ratio = ranked[0]
    if top_ratio > max_distance_ratio:
        return None

    if top_ratio == 0:
        # Pronounced exactly like one or more expected values. Longest
        # wins, same as the exact-substring stage (ふごうかく is 不合格,
        # not the 合格 inside it) — unless two different values share
        # that same pronunciation, which can't be told apart by sound.
        perfect = [value for value, ratio in ranked if ratio == 0]
        longest = max(perfect, key=lambda value: len(readings[value]))
        same_sound = [v for v in perfect if readings[v] == readings[longest]]
        return longest if len(same_sound) == 1 else None

    if len(ranked) > 1 and ranked[1][1] - top_ratio < ambiguity_margin:
        return None  # too close to call — don't guess

    return top_value


def match_expected_value(text, expected_values):
    """
    Tries to match `text` (the raw spoken segment after a text-column
    keyword) against `expected_values` (a list of canonical strings
    configured for that column). Returns the matched canonical value, or
    None if nothing matched well enough — callers should fall back to
    generic text cleanup in that case.
    """
    if not text or not expected_values:
        return None

    exact = _find_exact_match(text, expected_values)
    if exact is not None:
        return exact

    return _find_fuzzy_match(text, expected_values)


def match_expected_value_at_keyword(transcript, keyword_start, keyword_end, expected_values):
    """
    Handles a keyword that is literally part of its own value — 極性 is
    inside both 減極性 and 加極性. If the keyword itself was misheard
    ("特定は減極性である…"), the only 極性 left in the sentence is the one
    inside the value, so the text AFTER it holds no value at all. This
    looks for an expected value written across that keyword position
    instead. Exact matches only; returns the longest, or None.
    """
    if not transcript or not expected_values:
        return None
    found = []
    for value in expected_values:
        v = (value or "").strip()
        if not v:
            continue
        search_from = max(0, keyword_start - len(v))
        while True:
            idx = transcript.find(v, search_from)
            if idx == -1 or idx >= keyword_end:
                break
            if idx + len(v) > keyword_start:  # overlaps the keyword
                found.append(value)
                break
            search_from = idx + 1
    return max(found, key=len) if found else None


if __name__ == "__main__":
    text = "変圧比は5000で、特定は減極性であることを確認します。"
    kw = text.index("極性")
    for args, expected in [
        ((text, kw, kw + 2, ["減極性", "加極性"]), "減極性"),
        ((text, kw, kw + 2, ["合格", "不合格"]), None),
        (("極性は原極性です", 0, 2, ["減極性", "加極性"]), None),
    ]:
        result = match_expected_value_at_keyword(*args)
        status = "OK" if result == expected else "CHECK"
        print(f"[{status}] match_expected_value_at_keyword(...{args[3]}) = {result!r} (expected {expected!r})")

    tests = [
        # (text, expected_values, expected_result)
        ("としては非常に良好です", ["良好", "不良"], "良好"),
        ("合格でした", ["合格", "不合格"], "合格"),
        ("不合格ですね", ["合格", "不合格"], "不合格"),  # longest-match guard
        ("ごうかくです", ["合格", "不合格"], "合格"),  # phonetic-only match (hiragana spoken form)
        ("減局性です", ["減極性", "加極性"], "減極性"),  # mis-transcribed kanji, same reading
        ("よくわからない発言です", ["合格", "不合格"], None),
        # Ambiguity guard: equally close to two values -> refuse to guess.
        ("原極性", ["減極性", "加極性"], None),
        ("原極性です", ["減極性", "加極性"], None),
        ("下極性", ["減極性", "加極性"], None),
        ("げきょくせい", ["減極性", "加極性"], None),
        # A fragment common to every value carries no information.
        ("極性です", ["減極性", "加極性"], None),
        ("りょう", ["良好", "不良"], None),
        # Clearly closer to one value -> still matched.
        ("県極性", ["減極性", "加極性"], "減極性"),
        ("県極性です", ["減極性", "加極性"], "減極性"),
        ("が極性", ["減極性", "加極性"], "加極性"),
        ("ふごかく", ["合格", "不合格", "要再検査"], "不合格"),
        ("ごかく", ["合格", "不合格", "要再検査"], "合格"),
        # Exact pronunciation: longest wins, a near neighbour doesn't block it.
        ("ふごうかく", ["合格", "不合格"], "不合格"),
        ("いじょう", ["正常", "異常"], "異常"),
        ("せいじょうです", ["正常", "異常"], "正常"),
        # Two different values that sound identical can't be told apart.
        ("こうか", ["効果", "硬化"], None),
    ]
    for text, values, expected in tests:
        result = match_expected_value(text, values)
        status = "OK" if result == expected else "CHECK"
        print(f"[{status}] match_expected_value({text!r}, {values}) = {result!r} (expected {expected!r})")
