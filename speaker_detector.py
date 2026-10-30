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


class SpeakerDetector:
    # Values as tuned in LR-system's second evaluation (testing/CHANGELOG.md
    # there): speaker accuracy 0.88-0.99 against 0.80-0.92 for its old method.
    HISTORY_SECONDS = 60.0       # earphone sound used to set the threshold
    MARGIN_DB = 16.0             # how far below the wearer's speech still counts as speech
    FLOOR_MARGIN_DB = 6.0        # ...and how far above the noise floor it must be
    MIN_DYNAMIC_DB = 10.0        # no speech louder than the floor by this much -> nobody wearing it spoke
    SEGMENT_ACTIVE_RATIO = 0.3   # share of a sentence's frames the wearer must be speaking in

    def __init__(self):
        self._lock = threading.Lock()
        self._t = collections.deque()    # frame start times (s)
        self._db = collections.deque()   # frame levels (dB, int16 scale as in the original)
        self.frames_total = 0
        self.peak_db = None
        self._pending = np.zeros(0, dtype=np.float32)   # samples short of a whole frame
        self._pending_end = 0.0

    def add_audio(self, audio, start_time):
        """Earphone sound: float32 samples in [-1, 1] starting at
        `start_time` seconds into the session. Blocks of any size; what
        doesn't fill a whole 50 ms frame is kept for the next block."""
        frame_len = int(SAMPLE_RATE * FRAME_SEC)
        audio = np.asarray(audio, dtype=np.float32)
        if len(self._pending) and abs(self._pending_end - start_time) < 0.05:
            start_time -= len(self._pending) / SAMPLE_RATE
            audio = np.concatenate([self._pending, audio])
        n = len(audio) // frame_len
        self._pending = audio[n * frame_len:]
        self._pending_end = start_time + len(audio) / SAMPLE_RATE
        if n == 0:
            return
        x = audio[: n * frame_len].reshape(n, frame_len) * 32768.0
        db = 10 * np.log10((x ** 2).mean(axis=1) + 1.0)
        with self._lock:
            for i in range(n):
                self._t.append(start_time + i * FRAME_SEC)
                self._db.append(float(db[i]))
            self.frames_total += n
            top = float(db.max())
            self.peak_db = top if self.peak_db is None else max(self.peak_db, top)
            cutoff = start_time + n * FRAME_SEC - self.HISTORY_SECONDS * 2
            while self._t and self._t[0] < cutoff:
                self._t.popleft()
                self._db.popleft()

    @property
    def covered_until(self):
        """Up to when (s into the session) earphone sound has arrived."""
        with self._lock:
            return self._t[-1] + FRAME_SEC if self._t else 0.0

    def active_ratio(self, a, b):
        """Share of [a, b) in which the wearer was speaking; None if there
        is no earphone sound for it."""
        with self._lock:
            if not self._t:
                return None
            t = np.fromiter(self._t, dtype=np.float64)
            db = np.fromiter(self._db, dtype=np.float64)
        hist = db[(t >= b - self.HISTORY_SECONDS) & (t < b)]
        sel = db[(t >= a) & (t < b)]
        if len(sel) == 0 or len(hist) < 20:
            return None
        floor, peak = np.percentile(hist, 20), np.percentile(hist, 98)
        if peak - floor < self.MIN_DYNAMIC_DB:   # the wearer hasn't spoken lately
            return 0.0
        threshold = max(floor + self.FLOOR_MARGIN_DB, peak - self.MARGIN_DB)
        return float((sel > threshold).mean())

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
            if len(self._db) < 20:
                return None
            db = np.fromiter(self._db, dtype=np.float64)
            t = np.fromiter(self._t, dtype=np.float64)
        recent = db[t >= t[-1] - self.HISTORY_SECONDS]
        return float(np.percentile(recent, 20)), float(np.percentile(recent, 98))


def label_segments(detector, segments, offset):
    """
    Whisper's sentences of one entry, labelled and merged: `segments` are
    (start, end, text) in seconds from the start of the entry, which
    begins `offset` seconds into the session. Consecutive sentences of the
    same speaker are joined. Returns [(speaker, start, end, text, share)]
    with session times; share is how much of that time the wearer was
    speaking (0-1, None without earphone sound) — how clear the call was.
    """
    groups = []
    for start, end, text in segments:
        text = text.strip()
        if not text:
            continue
        a = offset + start
        b = offset + max(end, start + 0.1)
        speaker = detector.label(a, b)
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
    quiet = SpeakerDetector()
    quiet.add_audio(earphone([(10, 0.002)]), 0.0)
    check("an earphone that only ever hears quiet: everything is client", quiet.label(2, 8), CLIENT)
    floor, peak = quiet.level_range_db()
    check("...and its level range shows nobody spoke into it", peak - floor < SpeakerDetector.MIN_DYNAMIC_DB, True)
