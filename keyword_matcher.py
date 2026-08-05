"""
keyword_matcher.py

Given a transcript and a mapping of {alias: column_name}, finds every
alias mentioned in the transcript (in order) and splits the transcript
into segments, one per matched alias, so each segment's trailing text
can be handed to number_parser.

Also includes a phonetic fuzzy-matching fallback: if no exact keyword is
found in the transcript, it compares the *pronunciation* of each word-like
chunk (via pykakasi's hiragana readings) against the configured keywords.
This catches cases where Whisper mishears a keyword as a similar-sounding
word (a common failure mode for domain-specific vocabulary).
"""

from phonetics import reading, edit_distance, KAKASI_AVAILABLE, convert_chunks


def _fuzzy_find_in_transcript(transcript, alias_map, max_distance_ratio=0.34):
    """
    Looks for a word-like chunk in the transcript whose *pronunciation*
    closely matches one of the alias pronunciations, even if the written
    form doesn't match at all (e.g. Whisper wrote a different but
    similar-sounding word). Returns (start, end, column) for the best
    match found, or None.
    """
    if not KAKASI_AVAILABLE or not alias_map:
        return None

    chunks = convert_chunks(transcript)
    best = None  # (ratio, start, end, column)
    cursor = 0
    for chunk in chunks:
        orig = chunk["orig"]
        if not orig.strip():
            continue
        idx = transcript.find(orig, cursor)
        if idx == -1:
            idx = transcript.find(orig)
        if idx == -1:
            continue
        start, end = idx, idx + len(orig)
        cursor = end

        chunk_reading = chunk["hira"]
        if not chunk_reading:
            continue

        for alias, column in alias_map.items():
            alias_reading = reading(alias)
            if not alias_reading:
                continue
            dist = edit_distance(chunk_reading, alias_reading)
            ratio = dist / max(len(alias_reading), len(chunk_reading), 1)
            if ratio <= max_distance_ratio:
                if best is None or ratio < best[0]:
                    best = (ratio, start, end, column)

    if best:
        _, start, end, column = best
        return (start, end, column)
    return None


def build_alias_map(column_aliases):
    """
    column_aliases: {column_name: [alias1, alias2, ...]}
    Returns a flat {alias_lower: column_name} dict, sorted implicitly by
    the caller when searching (longest alias first to avoid partial
    matches, e.g. "heart rate" should win over "rate").
    """
    flat = {}
    for column, aliases in column_aliases.items():
        for alias in aliases:
            flat[alias.strip().lower()] = column
    return flat


def find_matches(transcript, alias_map):
    """
    Returns a list of (start, end, column_name) tuples for every alias
    found in transcript, sorted by position, with overlapping/nested
    matches removed (longest match wins at a given position).

    Note: no word-boundary (\\b) checks here. Japanese text has no spaces
    between words, so boundary matching doesn't work — plain substring
    search is used instead. This works fine for English too, at the minor
    cost of occasionally matching an alias inside a longer unrelated word.
    """
    text = transcript.lower()
    candidates = []
    for alias, column in alias_map.items():
        start = 0
        while True:
            idx = text.find(alias, start)
            if idx == -1:
                break
            candidates.append((idx, idx + len(alias), column, alias))
            start = idx + 1  # allow overlapping search starts

    # Sort by start position, then by longest alias first (prefer specific
    # matches like "heart rate" over generic ones like "rate")
    candidates.sort(key=lambda c: (c[0], -(c[1] - c[0])))

    matches = []
    last_end = -1
    for start, end, column, alias in candidates:
        if start < last_end:
            continue  # overlaps a previous, higher-priority match
        matches.append((start, end, column))
        last_end = end

    # Collapse consecutive matches of the SAME column with nothing else in
    # between. This handles a common Japanese pattern where a column's own
    # keyword is a substring of its own expected value — e.g. "極性"
    # (polarity) appears again inside "減極性"/"加極性" (its two possible
    # values), and "耐電圧" contains "電圧". Without this, that second
    # occurrence would be mistaken for a fresh trigger and split what
    # should be one value into two garbled fragments.
    collapsed = []
    for start, end, column in matches:
        if collapsed and collapsed[-1][2] == column:
            continue  # extend the previous match's span instead of starting a new one
        collapsed.append([start, end, column])
    return [(s, e, c) for s, e, c in collapsed]


def split_into_segments(transcript, alias_map, allow_fuzzy=True):
    """
    Returns a list of (column_name, value_text, was_fuzzy) tuples, where
    value_text is the chunk of transcript between this keyword and the
    next one (or end of string), and was_fuzzy indicates the match came
    from the phonetic fallback rather than an exact substring match.
    """
    matches = find_matches(transcript, alias_map)
    used_fuzzy = False
    if not matches and allow_fuzzy:
        fuzzy_match = _fuzzy_find_in_transcript(transcript, alias_map)
        if fuzzy_match:
            matches = [fuzzy_match]
            used_fuzzy = True

    segments = []
    for i, (start, end, column) in enumerate(matches):
        next_start = matches[i + 1][0] if i + 1 < len(matches) else len(transcript)
        value_text = transcript[end:next_start]
        segments.append((column, value_text, used_fuzzy))
    return segments


# Voice commands that aren't column keywords
COMMAND_NEXT_ROW = {
    "next row", "new row", "new entry", "next entry",
    "次の行", "次の行へ", "次へ", "次の項目", "つぎのぎょう", "つぎへ",
}
COMMAND_UNDO = {
    "undo", "clear that", "clear last", "undo that",
    "取り消し", "取り消して", "元に戻す", "元に戻して", "とりけし", "もとにもどして",
}


def detect_command(transcript):
    text = transcript.lower().strip()
    for phrase in COMMAND_NEXT_ROW:
        if phrase in text:
            return "next_row"
    for phrase in COMMAND_UNDO:
        if phrase in text:
            return "undo"
    return None


if __name__ == "__main__":
    aliases = build_alias_map({
        "Weight (kg)": ["weight"],
        "Temperature": ["temp", "temperature"],
        "Heart Rate": ["heart rate", "rate", "pulse"],
    })

    transcript = "weight seventy two point five temperature thirty seven heart rate eighty eight"
    segs = split_into_segments(transcript, aliases)
    for col, val, fuzzy in segs:
        print(f"{col!r} -> {val!r} (fuzzy={fuzzy})")

    print(detect_command("okay next row please"))
    print(detect_command("undo that"))

    print("--- Japanese ---")
    jp_aliases = build_alias_map({
        "体重": ["体重", "たいじゅう"],
        "体温": ["体温", "たいおん"],
        "心拍数": ["心拍数", "脈拍"],
    })
    jp_transcript = "体重七十二点五体温三十七心拍数八十八"
    for col, val, fuzzy in split_into_segments(jp_transcript, jp_aliases):
        print(f"{col!r} -> {val!r} (fuzzy={fuzzy})")
    print(detect_command("次の行へ"))
    print(detect_command("取り消して"))

    print("--- Japanese fuzzy (mis-transcribed keyword) ---")
    weight_aliases = build_alias_map({"体重": ["体重"]})
    # Whisper mis-heard "体重" (taijuu) as "対中" (taichuu) -- different
    # kanji/meaning, near-identical pronunciation. Exact match fails;
    # fuzzy should still catch it via the reading comparison.
    misheard = "対中は72.5です"
    print("exact:", split_into_segments(misheard, weight_aliases, allow_fuzzy=False))
    print("fuzzy:", split_into_segments(misheard, weight_aliases, allow_fuzzy=True))
