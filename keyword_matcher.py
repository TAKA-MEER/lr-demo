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

import re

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


# Characters that separate words/clauses but carry no meaning of their own.
_PUNCT_CHARS = " \t\r\n　、。，．,.!！?？「」『』・:：;；()（）"


def _strip_punct(s):
    return "".join(ch for ch in s if ch not in _PUNCT_CHARS)


def _chunk_spans(transcript):
    """[(start, end, reading)] for each pykakasi chunk of transcript, with
    its character position in the original string. [] if positions can't
    be recovered."""
    spans = []
    pos = 0
    for chunk in convert_chunks(transcript):
        orig = chunk["orig"]
        if not orig:
            continue
        idx = transcript.find(orig, pos)
        if idx == -1:
            return []
        spans.append((idx, idx + len(orig), chunk["hira"]))
        pos = idx + len(orig)
    return spans


def _fuzzy_fill_gaps(transcript, alias_map, matches, max_window=4):
    """
    In a longer utterance most keywords are recognized exactly and one or
    two are misheard as a similar-sounding word (励磁電流 -> 麗児電流,
    判定 -> 犯定). The exact matches are in `matches`; this looks through
    the text BETWEEN them for the columns that were not found, comparing
    pronunciations.

    Deliberately much stricter than the single-keyword fallback above,
    because a long sentence has many more words that could collide with a
    keyword by accident (安定 is one sound away from 判定):
      - only columns with no exact match in this utterance are considered
      - the pronunciation must be identical, except that long keywords
        (6+ kana) may differ by one sound and very long ones (12+) by two
      - if the same words fit two different columns, neither is used

    Returns extra (start, end, column) matches, or [].
    """
    if not KAKASI_AVAILABLE or not alias_map:
        return []

    matched_columns = {column for _s, _e, column in matches}
    targets = {}  # alias reading -> set of columns
    # Columns already heard exactly elsewhere in the utterance can come up
    # again (a long entry covering several units), but then only an
    # identical pronunciation of a longer keyword counts (冷磁電流 for
    # 励磁電流), never a near miss.
    identical_only = set()
    written_forms = {}  # column -> its aliases as written
    for alias, column in alias_map.items():
        alias_reading = _strip_punct(reading(alias))
        written_forms.setdefault(column, set()).add(alias)
        if column in matched_columns:
            if len(alias_reading) >= 4:
                targets.setdefault(alias_reading, set()).add(column)
                identical_only.add(alias_reading)
            continue
        if len(alias_reading) >= 3:
            targets.setdefault(alias_reading, set()).add(column)
    targets = {r: next(iter(cols)) for r, cols in targets.items() if len(cols) == 1}
    if not targets:
        return []

    covered = [(s, e) for s, e, _c in matches]
    spans = _chunk_spans(transcript)
    candidates = []  # (distance, length, start, end, column)
    for i in range(len(spans)):
        joined = ""
        for j in range(i, min(i + max_window, len(spans))):
            start, end = spans[i][0], spans[j][1]
            if any(start < ce and cs < end for cs, ce in covered):
                break
            joined += spans[j][2]
            window_reading = _strip_punct(joined)
            if not window_reading:
                continue
            for alias_reading, column in targets.items():
                allowed = 0 if alias_reading in identical_only else len(alias_reading) // 6
                if alias_reading in identical_only and any(
                        form in transcript[start:end].lower() for form in written_forms[column]):
                    # The keyword itself, written normally — an occurrence
                    # the exact matcher deliberately set aside (極性 inside
                    # 加極性), not a homophone.
                    continue
                if abs(len(window_reading) - len(alias_reading)) > allowed:
                    continue
                dist = edit_distance(window_reading, alias_reading)
                if dist <= allowed:
                    candidates.append((dist, end - start, start, end, column))

    candidates.sort()
    accepted = []
    rejected_columns = set()
    for dist, length, start, end, column in candidates:
        overlapping = [a for a in accepted if start < a[3] and a[2] < end]
        if any(a[4] == column for a in overlapping):
            continue  # a worse reading of a match already accepted
        if any(a[0] == dist for a in overlapping):
            # The same words fit two columns equally well: can't tell.
            rejected_columns.update(a[4] for a in overlapping)
            rejected_columns.add(column)
            continue
        if overlapping or any(a[4] == column for a in accepted):
            continue
        accepted.append((dist, length, start, end, column))
    return [(s, e, c) for _d, _l, s, e, c in accepted if c not in rejected_columns]


# "記録を開始します" / "記録を終了します" open and close a spoken record.
# They're not data, so a value never runs past one of them.
_SESSION_MARKER_RE = re.compile(
    r"(?:記録|録音|きろく)\s*を?\s*(?:開始|終了)\s*(?:いたします|致します|します|する)?"
)
# The same sign-off with its first word misheard ("広告を終了します"),
# accepted only as the very last thing in the utterance.
_TRAILING_SIGNOFF_RE = re.compile(
    r"[^\s、。]{1,4}を(?:終了|開始)(?:いたします|致します|します)[\s、。]*$"
)


def is_session_marker_only(transcript):
    """True if the utterance is nothing but a start/end-of-record phrase."""
    remainder = _SESSION_MARKER_RE.sub("", transcript)
    return bool(_SESSION_MARKER_RE.search(transcript)) and not _strip_punct(remainder)


def strip_session_markers(value_text, is_last=False):
    """Cuts a value off where a start/end-of-record phrase begins."""
    m = _SESSION_MARKER_RE.search(value_text)
    if m:
        value_text = value_text[:m.start()]
    elif is_last:
        m = _TRAILING_SIGNOFF_RE.search(value_text)
        if m and (m.start() == 0 or value_text[m.start() - 1] in _PUNCT_CHARS):
            value_text = value_text[:m.start()]
    return value_text


# The lenient single-keyword fallback is meant for a short push-to-talk
# clip ("対中は72.5です"). In anything longer, some word or other will sound
# roughly like a keyword by pure chance, so only the strict rules apply.
LENIENT_FUZZY_MAX_CHARS = 30


def find_keyword_matches(transcript, alias_map, allow_fuzzy=True):
    """
    All keyword matches in transcript as (start, end, column, was_fuzzy),
    in order: exact matches first, then — if there were none at all and
    the utterance is short — the lenient single-keyword phonetic fallback,
    otherwise the strict gap-filling one for whichever columns are still
    missing.
    """
    exact = find_matches(transcript, alias_map)
    matches = [(s, e, c, False) for s, e, c in exact]
    if allow_fuzzy:
        if not exact and len(_strip_punct(transcript)) <= LENIENT_FUZZY_MAX_CHARS:
            fuzzy_match = _fuzzy_find_in_transcript(transcript, alias_map)
            if fuzzy_match:
                matches = [fuzzy_match + (True,)]
        if not matches or exact:
            matches += [(s, e, c, True) for s, e, c in _fuzzy_fill_gaps(transcript, alias_map, exact)]
            matches.sort(key=lambda m: m[0])
    return matches


# Shortest leftover worth reporting as "said but not stored anywhere".
_UNASSIGNED_MIN_CHARS = 8


def unassigned_tail(value_text):
    """
    For the LAST keyword of an utterance whose value is a single short
    thing (a number, an ID, one of a fixed set of words): any further
    full sentences after the one holding the value belong to no column.
    Typically that's a field whose keyword was misheard beyond recovery
    (「…判定は合格とします。最後に利口として、外装に…」 — 備考 heard as
    利口), and without a notice it would vanish silently. Returns that
    leftover text, or "" if there is none worth mentioning.
    """
    first_stop = value_text.find("。")
    if first_stop == -1:
        return ""
    tail = value_text[first_stop + 1:].strip(_PUNCT_CHARS)
    return tail if len(_strip_punct(tail)) >= _UNASSIGNED_MIN_CHARS else ""


def split_into_segments(transcript, alias_map, allow_fuzzy=True, with_spans=False):
    """
    Returns a list of (column_name, value_text, was_fuzzy) tuples, where
    value_text is the chunk of transcript between this keyword and the
    next one (or end of string, or a start/end-of-record phrase), and
    was_fuzzy indicates the match came from a phonetic fallback rather
    than an exact substring match.

    With with_spans=True each tuple also carries the keyword's own
    (start, end) position in the transcript and whether it is the last
    segment: (column, value_text, was_fuzzy, start, end, is_last).
    """
    matches = find_keyword_matches(transcript, alias_map, allow_fuzzy)

    segments = []
    for i, (start, end, column, was_fuzzy) in enumerate(matches):
        is_last = i + 1 == len(matches)
        next_start = len(transcript) if is_last else matches[i + 1][0]
        value_text = strip_session_markers(transcript[end:next_start], is_last=is_last)
        if with_spans:
            segments.append((column, value_text, was_fuzzy, start, end, is_last))
        else:
            segments.append((column, value_text, was_fuzzy))
    return segments


# Voice commands that aren't column keywords
COMMAND_NEXT_ROW = {
    "next row", "new row", "new entry", "next entry",
    "次へ", "次の項目", "つぎへ",
} | {
    # 次の行(へ) in every spelling Whisper uses: kanji or kana for each
    # part, and 行 also read くだり (「次の下りへ」「次のくだりへ」「つぎのくだりへ」
    # all came up in the field tests, and 「次の下へ」 with the り lost).
    # Only as a clause of its own, so 「次の下限値」 is not a command.
    first + "の" + row
    for first in ("次", "つぎ")
    for row in ("行", "ぎょう", "下り", "くだり", "下")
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


# How much else a clip may contain and still count as "just the command"
# ("えーと、次の行へお願いします").
_COMMAND_ONLY_SLACK_CHARS = 6
# Polite/directional words that may trail a command phrase.
_COMMAND_TAIL_RE = re.compile(
    r"(?:へ|に)?(?:移動|進んで|進みます|進む|行って|いって)?(?:して)?"
    r"(?:お願いします|おねがいします|ください|下さい| please)?"
)
# Endings after which a new clause starts even with no punctuation —
# Whisper often drops the 。 between sentences.
_CLAUSE_ENDINGS = ("です", "ます", "でした", "ました", "ません", "ない", "した")


def _command_occurrences(text):
    """Non-overlapping (start, end, command, phrase), longest phrase first."""
    found = []
    for command, phrases in (("next_row", COMMAND_NEXT_ROW), ("undo", COMMAND_UNDO)):
        for phrase in phrases:
            start = 0
            while True:
                idx = text.find(phrase, start)
                if idx == -1:
                    break
                found.append((idx, idx + len(phrase), command, phrase))
                start = idx + 1
    found.sort(key=lambda f: (f[0], -(f[1] - f[0])))
    result = []
    last_end = -1
    for occurrence in found:
        if occurrence[0] >= last_end:
            result.append(occurrence)
            last_end = occurrence[1]
    return result


def split_on_commands(transcript):
    """
    Splits an utterance into the parts to act on, in spoken order:
    [("text", "..."), ("command", "next_row"), ("text", "..."), ...].
    Also returns the command phrases that were heard but NOT acted on.

    A command phrase counts when
      - the clip is essentially nothing but the command, or
      - it stands as its own clause inside a longer utterance (after a
        pause/punctuation or the end of a sentence, and followed by one),
        in which case the values spoken before it are applied first and
        the ones after it afterwards.
    The same words buried inside other text ("次の行程", or a garbled
    transcription that happens to contain 次の行) are not a command.
    """
    text = transcript.lower()
    occurrences = _command_occurrences(text)
    if not occurrences:
        return [("text", transcript)], []

    def ends_clause(end, tail_end):
        # Followed by a pause or the end — or said with へ (「次の行へ製造番号…」,
        # the 、 dropped): 「次の行程」「次の下限値」 are words, not commands.
        return (tail_end == len(text) or text[tail_end] in _PUNCT_CHARS
                or (tail_end > end and text[end] == "へ"))

    first_start, first_end, first_command, _phrase = occurrences[0]
    first_tail_end = _COMMAND_TAIL_RE.match(text, first_end).end()
    leftover = _strip_punct(text[:first_start]) + _strip_punct(text[first_tail_end:])
    if len(leftover) <= _COMMAND_ONLY_SLACK_CHARS and (
            first_tail_end == len(text) or text[first_tail_end] in _PUNCT_CHARS):
        return [("command", first_command)], []

    parts = []
    ignored = []
    cursor = 0
    for start, end, command, phrase in occurrences:
        before = text[:start].rstrip(_PUNCT_CHARS)
        starts_clause = (
            start == 0 or text[start - 1] in _PUNCT_CHARS or before.endswith(_CLAUSE_ENDINGS)
        )
        tail_end = _COMMAND_TAIL_RE.match(text, end).end()
        if not (starts_clause and ends_clause(end, tail_end)):
            ignored.append(phrase)
            continue
        if transcript[cursor:start].strip(_PUNCT_CHARS):
            parts.append(("text", transcript[cursor:start].lstrip(_PUNCT_CHARS)))
        parts.append(("command", command))
        cursor = tail_end
    if transcript[cursor:].strip(_PUNCT_CHARS):
        parts.append(("text", transcript[cursor:].lstrip(_PUNCT_CHARS)))
    return parts, ignored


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

    print("--- checks ---")

    def check(label, got, expected):
        print(f"[{'OK' if got == expected else 'CHECK'}] {label}: {got!r}" + ("" if got == expected else f" (expected {expected!r})"))

    tr = build_alias_map({
        "巻線抵抗": ["巻線抵抗"], "絶縁抵抗": ["絶縁抵抗"], "励磁電流": ["励磁電流"],
        "判定": ["判定"], "備考": ["備考"], "耐電圧試験": ["耐電圧試験"],
    })
    # One keyword misheard in the middle of a long utterance, the rest exact.
    check("misheard keyword between exact ones",
          split_into_segments("耐電圧試験を問題なくクリアし、麗児電流も安定しています。判定は合格", tr),
          [("耐電圧試験", "を問題なくクリアし、", False), ("励磁電流", "も安定しています。", True), ("判定", "は合格", False)])
    check("homophone of a short keyword",
          split_into_segments("巻線抵抗は100です。最終的な犯定は合格をします。", tr),
          [("巻線抵抗", "は100です。最終的な", False), ("判定", "は合格をします。", True)])
    # 安定 is one sound away from 判定 — must NOT be taken for it.
    check("near-miss of a short keyword is ignored",
          split_into_segments("巻線抵抗は100です。励磁電流も安定しています。", tr),
          [("巻線抵抗", "は100です。", False), ("励磁電流", "も安定しています。", False)])
    check("end-of-record phrase is not part of the value",
          split_into_segments("備考として、傷あり。記録を終了します。", tr),
          [("備考", "として、傷あり。", False)])
    check("end-of-record phrase without punctuation",
          split_into_segments("備考は傷あり記録を終了します", tr),
          [("備考", "は傷あり", False)])
    check("misheard sign-off at the very end",
          split_into_segments("備考は傷あり、広告を終了します。", tr),
          [("備考", "は傷あり、", False)])

    check("split-up homophone in a short clip",
          split_into_segments("下がって、最終的な犯定は合格をします。", tr),
          [("判定", "は合格をします。", True)])
    check("start-of-record phrase alone", is_session_marker_only("記録を開始します。"), True)
    check("not just a start-of-record phrase", is_session_marker_only("記録を開始します。判定は合格"), False)
    check("leftover sentence after the last value",
          unassigned_tail("は合格とします。最後に利口として、外装に擦り傷があります。"),
          "最後に利口として、外装に擦り傷があります")
    check("no leftover", unassigned_tail("は合格です。"), "")
    garbled = "経済、次の行長も、両判にないですが、スタガって、最終的な反県は、大学を押します。最後にに行として、色更終了し、"
    check("long garbled text matches no keyword", split_into_segments(garbled, tr), [])

    check("plain text", split_on_commands("巻線抵抗は100です"), ([("text", "巻線抵抗は100です")], []))
    check("command on its own", split_on_commands("次の行へ"), ([("command", "next_row")], []))
    check("command with filler", split_on_commands("えーと、次の行へお願いします。"), ([("command", "next_row")], []))
    check("undo on its own", split_on_commands("取り消して"), ([("command", "undo")], []))
    check("values, then command, then values",
          split_on_commands("巻線抵抗は100です。次の行へ。巻線抵抗は200です。"),
          ([("text", "巻線抵抗は100です。"), ("command", "next_row"), ("text", "巻線抵抗は200です。")], []))
    check("command after a sentence with no punctuation",
          split_on_commands("絶縁抵抗は100です次の行へ"),
          ([("text", "絶縁抵抗は100です"), ("command", "next_row")], []))
    check("phrase inside another word is not a command",
          split_on_commands("備考は次の行程に進む前に再確認が必要です"),
          ([("text", "備考は次の行程に進む前に再確認が必要です")], ["次の行"]))
    check("a short clip starting with a word that contains the phrase is not a command either",
          split_on_commands("次の下限値は5です"), ([("text", "次の下限値は5です")], ["次の下"]))
    check("「次の行へ」 with the 、 after it dropped is still a command",
          split_on_commands("次の行へ製造番号はTR1"), ([("command", "next_row"), ("text", "製造番号はTR1")], []))
    check("garbled text containing the phrase is not a command",
          split_on_commands("経済、次の行長も、両判にないですが、スタガって、最終的な反県は、大学を押します。"),
          ([("text", "経済、次の行長も、両判にないですが、スタガって、最終的な反県は、大学を押します。")], ["次の行"]))
