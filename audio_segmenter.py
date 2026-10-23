"""
audio_segmenter.py

Splits a long recording (e.g. a full inspection session recorded on a
phone, with many entries said back-to-back) into individual
utterance-sized clips, so each one can be run through the same
transcribe -> match keyword -> parse -> apply pipeline used for a single
live push-to-talk press.

Reuses the voice-activity detector already bundled with faster-whisper
(the same one used for vad_filter on live clips) rather than adding
another dependency.
"""

from faster_whisper.vad import get_speech_timestamps, VadOptions

SAMPLE_RATE = 16000


# Longest stretch handed to Whisper in one go. Whisper hears 30 s at a
# time; a longer stretch is decoded window by window, and at the joins it
# can silently skip a sentence or two (in the second field recording,
# read without any pause long enough to split on, the whole 114 s was one
# stretch and 「励磁電流…損失…温度上昇…判定は」 vanished at a join).
MAX_SEGMENT_S = 28
# Where to look for a place to cut an over-long stretch: the longest dip
# in speech within its last CUT_SEARCH_S seconds before MAX_SEGMENT_S,
# at least MIN_CUT_FRAMES frames (~0.13 s) long — a pause between
# sentences, not the tiny gaps inside a number (same rule as a live
# session uses, see session_recorder.EntrySplitter).
CUT_SEARCH_S = 20
MIN_CUT_FRAMES = 4
FRAME = 512


def segment_recording(audio, min_silence_ms=1200, min_speech_ms=300,
                      max_segment_s=MAX_SEGMENT_S, speech_prob=None):
    """
    Returns a list of (start_sample, end_sample, audio_chunk) tuples, one
    per detected utterance, in chronological order. Empty list if no
    speech is detected at all.

    min_silence_ms: how long a pause must be to count as a break between
      two separate entries. Shorter = more sensitive to brief pauses
      (risk of splitting one utterance into two); longer = more forgiving
      of natural pauses within a single entry (risk of merging two
      distinct entries said close together). 1200ms is a reasonable
      default for someone deliberately pausing briefly between entries.
    min_speech_ms: chunks shorter than this are discarded as noise
      (a cough, a mic bump, etc.) rather than treated as an utterance.
    max_segment_s: a stretch longer than this (someone reading on without
      pausing) is cut at its pauses between sentences — see MAX_SEGMENT_S.
    speech_prob: per-frame speech probability function for those cuts
      (default: the Silero detector; replaceable for tests).
    """
    if audio.size == 0:
        return []

    options = VadOptions(
        min_silence_duration_ms=min_silence_ms,
        min_speech_duration_ms=min_speech_ms,
        speech_pad_ms=200,
    )
    timestamps = get_speech_timestamps(audio, options)

    segments = []
    for ts in timestamps:
        start, end = ts["start"], ts["end"]
        for part_start, part_end in split_long_stretch(audio, start, end, max_segment_s, speech_prob):
            segments.append((part_start, part_end, audio[part_start:part_end]))
    return segments


def split_long_stretch(audio, start, end, max_segment_s=MAX_SEGMENT_S, speech_prob=None):
    """(start, end) sample ranges covering audio[start:end], each at most
    max_segment_s long, cut in the middle of the longest pause available."""
    max_frames = int(max_segment_s * SAMPLE_RATE / FRAME)
    if end - start <= max_frames * FRAME:
        return [(start, end)]
    if speech_prob is None:
        speech_prob = _silero_prob()
    probs = [speech_prob(audio[i:i + FRAME]) if i + FRAME <= end
             else speech_prob(_padded(audio[i:end]))
             for i in range(start, end, FRAME)]

    parts, pos = [], 0                       # pos: frame index into probs
    while len(probs) - pos > max_frames:
        search_from = pos + max(1, max_frames - int(CUT_SEARCH_S * SAMPLE_RATE / FRAME))
        best_start, best_length, run_start = None, 0, None
        for index in range(search_from, pos + max_frames):
            if probs[index] < 0.5:
                if run_start is None:
                    run_start = index
                if index - run_start + 1 > best_length:
                    best_start, best_length = run_start, index - run_start + 1
            else:
                run_start = None
        if best_length >= MIN_CUT_FRAMES:
            cut = best_start + best_length // 2
        else:
            frames = [audio[start + i * FRAME:start + (i + 1) * FRAME] for i in range(search_from, pos + max_frames)]
            quiet = quietest_point(frames)
            cut = search_from + quiet if quiet is not None else pos + max_frames
        parts.append((start + pos * FRAME, start + cut * FRAME))
        pos = cut
    parts.append((start + pos * FRAME, end))
    return parts


# Width of the window whose loudness is compared when looking for the
# quietest point to cut at (~0.3 s: a breath between sentences, not the
# gap of a っ inside a word).
QUIET_WINDOW_FRAMES = 10
# How much quieter than the loudest moment it must be to count (dB).
QUIET_MIN_DB = 6


def quietest_point(frames):
    """Index of the middle of the quietest QUIET_WINDOW_FRAMES-frame
    window among `frames`. Used when the speech detector sees no pause at
    all: once someone has been reading for a while it can stay "in speech"
    straight through the short breaths between sentences (in the fifth
    field test's recording it did for 23 s), so cutting at the length
    limit itself split 「支障を|ありません」.
    None if the sound is just as loud throughout (no quieter moment to
    prefer — the caller then cuts at the limit)."""
    import numpy as np
    if len(frames) <= QUIET_WINDOW_FRAMES:
        return None
    loudness = np.array([float(np.sqrt(np.mean(np.square(f)))) if len(f) else 0.0 for f in frames])
    level = 20 * np.log10(loudness + 1e-6)
    smoothed = np.convolve(level, np.ones(QUIET_WINDOW_FRAMES) / QUIET_WINDOW_FRAMES, mode="valid")
    if smoothed.max() - smoothed.min() < QUIET_MIN_DB:
        return None
    return int(np.argmin(smoothed)) + QUIET_WINDOW_FRAMES // 2


def _padded(frame):
    import numpy as np
    return np.pad(frame, (0, FRAME - len(frame)))


def _silero_prob():
    from session_recorder import silero_speech_prob
    return silero_speech_prob()


if __name__ == "__main__":
    import numpy as np

    def fake_prob(levels):
        # speech probability = the frame's level (1.0 speech, 0.0 pause)
        return lambda frame: float(frame[0])

    def stretch(pattern_s):
        """Audio from [(seconds, is_speech), ...]: speech frames hold 1.0."""
        parts = [np.full(int(sec * SAMPLE_RATE), 1.0 if speech else 0.0, dtype=np.float32)
                 for sec, speech in pattern_s]
        return np.concatenate(parts)

    def _quiet_cut_ok():
        # 40 s the detector calls speech throughout; the audio is quiet
        # around 15 s.
        sound = np.full(40 * SAMPLE_RATE, 0.3, dtype=np.float32)
        sound[int(14.9 * SAMPLE_RATE):int(15.3 * SAMPLE_RATE)] = 0.001
        parts = split_long_stretch(sound, 0, len(sound), speech_prob=lambda frame: 1.0)
        return abs(parts[0][1] / SAMPLE_RATE - 15.1) < 0.3

    # 70 s read without a 1.2 s pause, short (0.5 s) pauses every ~10 s.
    pattern = []
    for _ in range(7):
        pattern += [(9.5, True), (0.5, False)]
    audio = stretch(pattern)
    parts = split_long_stretch(audio, 0, len(audio), speech_prob=fake_prob(None))
    lengths = [(e - s) / SAMPLE_RATE for s, e in parts]
    cuts_in_pauses = all(audio[s] == 0.0 for s, _e in parts[1:])
    for name, ok in [
        ("70 s without a long pause is cut into pieces of at most 28 s", max(lengths) <= MAX_SEGMENT_S),
        ("the pieces cover the whole stretch, in order", parts[0][0] == 0 and parts[-1][1] == len(audio)
         and all(a[1] == b[0] for a, b in zip(parts, parts[1:]))),
        ("every cut is inside a pause, not inside speech", cuts_in_pauses),
        ("with no pause the detector can see, the cut goes to the quietest moment, not the 28 s mark",
         _quiet_cut_ok()),
        ("a stretch under 28 s is left whole", split_long_stretch(audio, 0, 20 * SAMPLE_RATE,
                                                                  speech_prob=fake_prob(None)) == [(0, 20 * SAMPLE_RATE)]),
    ]:
        print(f"[{'OK' if ok else 'CHECK'}] {name}")
