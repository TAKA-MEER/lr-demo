"""
speaker_detector.py

Who is speaking: our side (the inspector wearing the Bluetooth earphone)
or the client. Ported from the LR-system witness-test minutes project
(TAKA-MEER/lr-system, app/stt/speaker.py, "adaptive" method), used with
its author's permission.

How it works: the earphone's microphone is right at the wearer's mouth,
so it is much louder while the wearer speaks than while anyone else
does. Its sound is cut into 50 ms frames and each frame's level (dB) is
kept. For a stretch of time (one sentence Whisper heard on the main
microphone), the share of frames louder than a threshold decides: above
SEGMENT_ACTIVE_RATIO, the wearer was speaking -> our_side, otherwise
client. The threshold is set from the last HISTORY_SECONDS of the
earphone's own sound — a little above its noise floor and no more than
MARGIN_DB below the wearer's speech — so no manual adjustment is needed,
whatever the wearer's voice, the earphone's sensitivity or the room.

Differences from the original: times are seconds into the session (both
microphones are recorded by this program, so their sample counts are
the clock), audio comes in as float32 in [-1, 1], and access is
thread-safe (frames arrive from the recording thread while sentences are
labelled from the recognition thread). The original's "legacy" method
(one RMS threshold per 5 s chunk) is not included.
"""

import collections
import threading

import numpy as np

SAMPLE_RATE = 16000
FRAME_SEC = 0.05

OUR_SIDE = "our_side"
CLIENT = "client"


class _Levels:
    """One microphone's sound as 50 ms frame levels (dB, int16 scale as
    in the original) with their session times. Fed from one thread."""

    def __init__(self, keep_seconds):
        self.keep_seconds = keep_seconds
        self.t = collections.deque()
        self.db = collections.deque()
        self.pending = np.zeros(0, dtype=np.float32)   # samples short of a whole frame
        self.pending_end = 0.0

    def add(self, audio, start_time, lock):
        frame_len = int(SAMPLE_RATE * FRAME_SEC)
        audio = np.asarray(audio, dtype=np.float32)
        if len(self.pending) and abs(self.pending_end - start_time) < 0.05:
            start_time -= len(self.pending) / SAMPLE_RATE
            audio = np.concatenate([self.pending, audio])
        n = len(audio) // frame_len
        self.pending = audio[n * frame_len:]
        self.pending_end = start_time + len(audio) / SAMPLE_RATE
        if n == 0:
            return None
        x = audio[: n * frame_len].reshape(n, frame_len) * 32768.0
        db = 10 * np.log10((x ** 2).mean(axis=1) + 1.0)
        with lock:
            for i in range(n):
                self.t.append(start_time + i * FRAME_SEC)
                self.db.append(float(db[i]))
            cutoff = start_time + n * FRAME_SEC - self.keep_seconds
            while self.t and self.t[0] < cutoff:
                self.t.popleft()
                self.db.popleft()
        return db

    def arrays(self):
        return np.fromiter(self.t, dtype=np.float64), np.fromiter(self.db, dtype=np.float64)


class SpeakerDetector:
    # Values as tuned in LR-system's second evaluation (testing/CHANGELOG.md
    # there): speaker accuracy 0.88-0.99 against 0.80-0.92 for its old method.
    HISTORY_SECONDS = 60.0       # sound used to set the thresholds
    MARGIN_DB = 16.0             # how far below the wearer's speech still counts as speech
    FLOOR_MARGIN_DB = 6.0        # ...and how far above the earphone's noise floor it must be
    MIN_DYNAMIC_DB = 10.0        # no speech louder than the floor by this much -> nobody wearing it spoke
    SEGMENT_ACTIVE_RATIO = 0.3   # share of the speech the wearer must account for
    # Added here: the main microphone, to count only the time someone is
    # actually speaking. Without it, pauses — and Whisper's sentence times,
    # which often run on into the silence after a sentence — counted as
    # "the wearer is not speaking": in the two-person test our side scored
    # only 18-58 % and one of its sentences was taken for the client's.
    # Speech on the main microphone: this much above its noise floor.
    MAIN_SPEECH_DB = 10.0

    def __init__(self):
        self._lock = threading.Lock()
        self._bt = _Levels(self.HISTORY_SECONDS * 2)
        self._main = _Levels(self.HISTORY_SECONDS * 2)
        self.frames_total = 0
        self.peak_db = None

    def add_audio(self, audio, start_time):
        """Earphone sound: float32 samples in [-1, 1] starting at
        `start_time` seconds into the session, in blocks of any size."""
        db = self._bt.add(audio, start_time, self._lock)
        if db is not None:
            self.frames_total += len(db)
            top = float(db.max())
            self.peak_db = top if self.peak_db is None else max(self.peak_db, top)

    def add_main_audio(self, audio, start_time):
        """The main microphone's sound, the same way (optional: without it,
        silence counts as the wearer not speaking, as in the original)."""
        self._main.add(audio, start_time, self._lock)

    @property
    def covered_until(self):
        """Up to when (s into the session) earphone sound has arrived."""
        with self._lock:
            return self._bt.t[-1] + FRAME_SEC if self._bt.t else 0.0

    def active_ratio(self, a, b):
        """How much of the speech in [a, b) was the wearer's (0-1); None if
        there is no earphone sound for it, or nobody spoke."""
        with self._lock:
            if not self._bt.t:
                return None
            t, db = self._bt.arrays()
            mt, mdb = self._main.arrays()
        hist = db[(t >= b - self.HISTORY_SECONDS) & (t < b)]
        in_window = (t >= a) & (t < b)
        if not in_window.any() or len(hist) < 20:
            return None
        floor, peak = np.percentile(hist, 20), np.percentile(hist, 98)
        if peak - floor < self.MIN_DYNAMIC_DB:   # the wearer hasn't spoken lately
            return 0.0
        threshold = max(floor + self.FLOOR_MARGIN_DB, peak - self.MARGIN_DB)
        active = db[in_window] > threshold
        main_hist = mdb[(mt >= b - self.HISTORY_SECONDS) & (mt < b)]
        main_in = (mt >= a) & (mt < b)
        if len(main_hist) < 20 or not main_in.any():
            return float(active.mean())          # earphone only, as in LR-system
        # Count 50 ms slots in which someone spoke: the wearer (earphone)
        # or anyone (main microphone). The wearer's share of those.
        slots = int(np.ceil((b - a) / FRAME_SEC)) + 1
        wearer = np.zeros(slots, dtype=bool)
        anyone = np.zeros(slots, dtype=bool)
        wearer[((t[in_window] - a) / FRAME_SEC).astype(int).clip(0, slots - 1)[active]] = True
        speech = mdb[main_in] > np.percentile(main_hist, 20) + self.MAIN_SPEECH_DB
        anyone[((mt[main_in] - a) / FRAME_SEC).astype(int).clip(0, slots - 1)[speech]] = True
        anyone |= wearer
        if not anyone.any():
            return None
        return float(wearer.sum() / anyone.sum())

    def label(self, a, b):
        """our_side or client for the time [a, b) (s into the session).
        Without earphone sound for it: client."""
        ratio = self.active_ratio(a, b)
        return OUR_SIDE if ratio is not None and ratio > self.SEGMENT_ACTIVE_RATIO else CLIENT

    def level_range_db(self):
        """(noise floor, speech level) of the earphone over the last
        HISTORY_SECONDS, or None before any sound has arrived — to tell
        the user when the earphone microphone hears nothing useful."""
        with self._lock:
            if len(self._bt.db) < 20:
                return None
            t, db = self._bt.arrays()
        recent = db[t >= t[-1] - self.HISTORY_SECONDS]
        return float(np.percentile(recent, 20)), float(np.percentile(recent, 98))


# Where a speaker may change: at the end of a sentence (Whisper's 。？！),
# or at a pause between words at least this long. Word by word, the
# timing is too rough: in the re-processed two-person test, single words
# landed on the wrong side of a turn (「損失は｜1516度…判定｜は要再検査…」,
# 「再検｜査が必要です」).
SENTENCE_ENDS = ("。", "？", "！", "?", "!")
TURN_PAUSE_SECONDS = 0.4


def label_segments(detector, segments, offset):
    """
    Whisper's sentences of one entry, labelled and merged: `segments` are
    (start, end, text) or (start, end, text, words) in seconds from the
    start of the entry, which begins `offset` seconds into the session;
    words are (start, end, word) when Whisper gave word times. With word
    times, a Whisper segment holding both speakers (Whisper put the
    client's remark into the wearer's sentence in the first two-person
    test) is cut into sentences, and each sentence gets its own speaker.
    Consecutive parts of the same speaker are joined. Returns
    [(speaker, start, end, text, share)] with session times; share is how
    much of that part's speech was the wearer's (0-1, None without
    earphone sound) — how clear the call was.
    """
    sentences = []   # (start, end, text)
    for segment in segments:
        start, end, text = segment[:3]
        words = segment[3] if len(segment) > 3 else None
        if not words:
            if text.strip():
                sentences.append((offset + start, offset + max(end, start + 0.1), text.strip()))
            continue
        current = None
        for ws, we, word in words:
            if not word:
                continue
            ws, we = offset + ws, offset + max(we, ws + 0.05)
            if current is not None and ws - current[1] >= TURN_PAUSE_SECONDS:
                sentences.append(tuple(current))
                current = None
            if current is None:
                current = [ws, we, word]
            else:
                current[1], current[2] = we, current[2] + word
            if word.strip().endswith(SENTENCE_ENDS):
                sentences.append(tuple(current))
                current = None
        if current is not None:
            sentences.append(tuple(current))
    sentences = [(a, b, t.strip()) for a, b, t in sentences if t.strip()]
    if not sentences:
        return []

    speakers = []
    for a, b, _text in sentences:
        ratio = detector.active_ratio(a - 0.1, b + 0.1)
        speakers.append(None if ratio is None else
                        OUR_SIDE if ratio > detector.SEGMENT_ACTIVE_RATIO else CLIENT)
    # Sentences nobody could be heard in take their neighbour's speaker.
    for i in range(len(speakers)):
        if speakers[i] is None:
            speakers[i] = speakers[i - 1] if i else next((x for x in speakers if x), CLIENT)

    groups = []
    for (a, b, text), speaker in zip(sentences, speakers):
        if groups and groups[-1][0] == speaker:
            sp, ga, _gb, gt = groups[-1]
            groups[-1] = (sp, ga, b, gt + text)
        else:
            groups.append((speaker, a, b, text))
    return [(speaker, a, b, text, detector.active_ratio(a, b)) for speaker, a, b, text in groups]


if __name__ == "__main__":
    def check(name, got, expected):
        print(f"[{'OK' if got == expected else 'CHECK'}] {name}: {got!r}"
              + ("" if got == expected else f" (expected {expected!r})"))

    rng = np.random.default_rng(0)

    def earphone(pattern):
        """[(seconds, level)] -> samples: noise at `level` (0.002 quiet room,
        0.01 the client heard faintly, 0.2 the wearer's own voice)."""
        return np.concatenate([rng.normal(0, level, int(sec * SAMPLE_RATE)).astype(np.float32)
                               for sec, level in pattern])

    det = SpeakerDetector()
    # 0-5 s quiet, 5-10 s the wearer speaks, 10-15 s the client (faint in
    # the earphone), 15-20 s the wearer again. Fed in 32 ms blocks, as recorded.
    audio = earphone([(5, 0.002), (5, 0.2), (5, 0.01), (5, 0.2)])
    for i in range(0, len(audio), 512):
        det.add_audio(audio[i:i + 512], i / SAMPLE_RATE)
    check("the wearer speaking -> our_side", det.label(5.5, 9.5), OUR_SIDE)
    check("the client (faint in the earphone) -> client", det.label(10.5, 14.5), CLIENT)
    check("silence -> client", det.label(0.5, 4.5), CLIENT)
    check("no earphone sound for that time -> client", det.label(30, 35), CLIENT)
    check("earphone sound has arrived up to the end", round(det.covered_until, 1), 20.0)
    check("one entry with both speakers is split in two, in order",
          [(s, round(a), round(b), t) for s, a, b, t, _share in
           label_segments(det, [(0.0, 2.0, "巻線抵抗は"), (2.0, 4.0, "0.452です。"), (5.5, 9.0, "規格内ですね。")], 5.0)],
          [(OUR_SIDE, 5, 9, "巻線抵抗は0.452です。"), (CLIENT, 10, 14, "規格内ですね。")])
    shares = [share for *_rest, share in label_segments(det, [(0.5, 4.0, "巻線抵抗は0.452です。"), (5.5, 9.0, "規格内ですね。")], 5.0)]
    check("each part says how much of it the wearer was speaking", (shares[0] > 0.8, shares[1] < 0.1), (True, True))
    # With the main microphone too: pauses and Whisper's loose sentence
    # ends no longer count against the wearer.
    both = SpeakerDetector()
    room = earphone([(5, 0.002), (5, 0.05), (5, 0.1), (5, 0.05), (5, 0.002)])   # main mic: everyone
    bt = earphone([(5, 0.002), (5, 0.2), (5, 0.006), (5, 0.2), (5, 0.002)])     # earphone: the wearer
    for i in range(0, len(bt), 512):
        both.add_audio(bt[i:i + 512], i / SAMPLE_RATE)
        both.add_main_audio(room[i:i + 512], i / SAMPLE_RATE)
    check("a sentence of the wearer's whose time runs on into 3 s of silence is still our side",
          (both.label(15.5, 23.5), round(both.active_ratio(15.5, 23.5), 1)), (OUR_SIDE, 1.0))
    check("...the client still client", (both.label(10.5, 14.5), both.active_ratio(10.5, 14.5) < 0.1), (CLIENT, True))
    words = [(0.0 + 0.4 * k, 0.4 * k + 0.35, w) for k, w in enumerate("巻線抵抗は0.452です。")]
    words += [(5.5 + 0.4 * k, 5.5 + 0.4 * k + 0.35, w) for k, w in enumerate("前回より低いですね。")]
    check("one Whisper sentence holding both speakers is cut where the speaker changes (word times)",
          [(sp, t) for sp, _a, _b, t, _s in label_segments(both, [(0.0, 9.5, "…", words)], 5.0)],
          [(OUR_SIDE, "巻線抵抗は0.452です。"), (CLIENT, "前回より低いですね。")])
    # 「再検｜査が必要です」: the last words of the wearer's sentence timed
    # into the client's turn (no pause) — the sentence stays whole, and
    # the wearer's; the client's own sentence after it stays the client's.
    ours = "基準を超えているので再検査が必要です。"
    tail = [(6.0 + 0.25 * k, 6.0 + 0.25 * k + 0.22, w) for k, w in enumerate(ours[:14])]
    tail += [(9.6 + 0.3 * k, 9.6 + 0.3 * k + 0.28, w) for k, w in enumerate(ours[14:])]
    theirs = [(12.0 + 0.3 * k, 12.0 + 0.3 * k + 0.28, w) for k, w in enumerate("わかりました。")]
    check("a sentence is not cut where its last words were timed into the other speaker's turn",
          [(sp, t) for sp, _a, _b, t, _s in label_segments(both, [(0.0, 15.0, "…", tail + theirs)], 0.0)],
          [(OUR_SIDE, ours), (CLIENT, "わかりました。")])
    quiet = SpeakerDetector()
    quiet.add_audio(earphone([(10, 0.002)]), 0.0)
    check("an earphone that only ever hears quiet: everything is client", quiet.label(2, 8), CLIENT)
    floor, peak = quiet.level_range_db()
    check("...and its level range shows nobody spoke into it", peak - floor < SpeakerDetector.MIN_DYNAMIC_DB, True)
