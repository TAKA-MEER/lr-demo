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


def segment_recording(audio, min_silence_ms=1200, min_speech_ms=300):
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
        segments.append((start, end, audio[start:end]))
    return segments
