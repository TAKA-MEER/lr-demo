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
     similar-sounding word.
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


def _find_fuzzy_match(text, expected_values, max_distance_ratio=0.34):
    """Compares word-like chunks of text (via pykakasi) against the
    pronunciation of each expected value. Returns the best match under
    the distance threshold, or None."""
    if not KAKASI_AVAILABLE:
        return None

    chunks = convert_chunks(text)
    best = None  # (ratio, value)
    for chunk in chunks:
        chunk_reading = chunk["hira"]
        if not chunk_reading:
            continue
        for value in expected_values:
            if not value:
                continue
            value_reading = reading(value)
            if not value_reading:
                continue
            dist = edit_distance(chunk_reading, value_reading)
            ratio = dist / max(len(value_reading), len(chunk_reading), 1)
            if ratio <= max_distance_ratio:
                if best is None or ratio < best[0]:
                    best = (ratio, value)

    # Also try the whole text as one chunk (covers short single-word
    # values where pykakasi's own chunking might split unhelpfully).
    whole_reading = reading(unicodedata.normalize("NFKC", text))
    for value in expected_values:
        if not value:
            continue
        value_reading = reading(value)
        if not value_reading:
            continue
        dist = edit_distance(whole_reading, value_reading)
        ratio = dist / max(len(value_reading), len(whole_reading), 1)
        if ratio <= max_distance_ratio:
            if best is None or ratio < best[0]:
                best = (ratio, value)

    return best[1] if best else None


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


if __name__ == "__main__":
    tests = [
        # (text, expected_values, expected_result)
        ("としては非常に良好です", ["良好", "不良"], "良好"),
        ("合格でした", ["合格", "不合格"], "合格"),
        ("不合格ですね", ["合格", "不合格"], "不合格"),  # longest-match guard
        ("ごうかくです", ["合格", "不合格"], "合格"),  # phonetic-only match (hiragana spoken form)
        ("減局性です", ["減極性", "加極性"], "減極性"),  # mis-transcribed kanji, same reading
        ("よくわからない発言です", ["合格", "不合格"], None),
    ]
    for text, values, expected in tests:
        result = match_expected_value(text, values)
        status = "OK" if result == expected else "CHECK"
        print(f"[{status}] match_expected_value({text!r}, {values}) = {result!r} (expected {expected!r})")
