"""
transcriber.py

Wraps faster-whisper for fully offline speech-to-text. The model is
downloaded once (needs internet the very first time) and cached locally
under %USERPROFILE%\\.cache\\huggingface — after that, no internet needed.

Uses a multilingual model (not the .en-only ones) since it needs to
understand Japanese.
"""

from faster_whisper import WhisperModel
from audio_preprocess import clean_audio

# Whisper's decoder has a fixed 448-token context window shared between the
# prompt and the actual transcription output. A long vocabulary-hint prompt
# (many keywords/aliases joined together) can silently overflow this and
# crash with "No position encodings are defined for positions >= 448" —
# so the prompt text is capped well below that budget. This is a character
# cap, not a token cap, so it's deliberately conservative (Japanese text
# can tokenize to more than one token per character). Raised from the
# original 100 to 140 now that the crash's root cause (an unbounded
# ~500+ character prompt) is well understood and this still leaves a wide
# safety margin.
MAX_PROMPT_CHARS = 140


def _build_prompt(vocabulary_hint, max_chars=MAX_PROMPT_CHARS):
    """Joins vocabulary_hint words with '、', keeping as many as fit under
    max_chars (earliest words first — callers should put the most
    important words at the front of the list)."""
    if not vocabulary_hint:
        return None
    seen = set()
    parts = []
    total = 0
    for word in vocabulary_hint:
        w = word.strip()
        if not w or w in seen:
            continue
        extra = len(w) + (1 if parts else 0)  # +1 for the '、' separator
        if total + extra > max_chars:
            continue  # skip this one, but a later shorter word might still fit
        parts.append(w)
        seen.add(w)
        total += extra
    return "、".join(parts) if parts else None


class Transcriber:
    def __init__(
        self, model_size="medium", device="cpu", compute_type="int8", language="ja",
        clean_audio_enabled=True, vad_enabled=True,
    ):
        """
        model_size: "tiny", "base", "small", "medium", "large-v3", etc.
                    (multilingual — do NOT use the ".en" variants, they
                    can't do Japanese). Bigger = more accurate but slower.
                    "medium" is the default: noticeably more accurate than
                    "small" for Japanese technical vocabulary, especially
                    in noisy conditions, at the cost of higher per-clip
                    latency (still fine for push-to-talk on a reasonable
                    CPU). "large-v3" is the most accurate if your machine
                    can handle it, but is considerably slower on CPU.
        device: "cpu" or "cuda" (if you have an NVIDIA GPU + CUDA installed)
        compute_type: "int8" is fastest on CPU with minimal accuracy loss
        language: ISO code Whisper should assume, e.g. "ja" for Japanese.
                  Pinning this (instead of auto-detect) improves accuracy
                  and speed for short push-to-talk clips.
        clean_audio_enabled: apply a safe band-pass filter + normalization
                  pass before transcription (see audio_preprocess.py) —
                  helps with electrical hum / low-frequency rumble at
                  noisy sites. Deterministic and low-risk; toggleable in
                  case a particular mic/setup doesn't benefit from it.
        vad_enabled: use Whisper's built-in voice-activity detection to
                  trim silence. Generally helpful, but since push-to-talk
                  already bounds the clip to when the hotkey was held,
                  it's optional — worth trying OFF if you suspect VAD is
                  misclassifying noisy speech as silence and trimming
                  real words at a noisy site.
        """
        self.model = WhisperModel(model_size, device=device, compute_type=compute_type)
        self.language = language
        self.clean_audio_enabled = clean_audio_enabled
        self.vad_enabled = vad_enabled

    def transcribe(self, audio_float32, sample_rate=16000, vocabulary_hint=None):
        """
        audio_float32: 1D numpy array, mono, float32, values in [-1, 1]
        vocabulary_hint: optional list of words/phrases Whisper should be
                          primed to expect (your column keywords/aliases
                          and voice commands), most important first. Only
                          as much of this as safely fits in the model's
                          context window is actually used.
        Returns the transcribed text as a string.
        """
        if self.clean_audio_enabled:
            audio_float32 = clean_audio(audio_float32, sr=sample_rate)

        prompt = _build_prompt(vocabulary_hint)

        base_kwargs = dict(
            language=self.language,
            beam_size=5,
            vad_filter=self.vad_enabled,
            # Each push-to-talk clip is independent; don't let leftover
            # context from a previous (possibly wrong) guess bias this one.
            condition_on_previous_text=False,
        )

        def _run(use_prompt):
            kwargs = dict(base_kwargs)
            if use_prompt and prompt:
                kwargs["initial_prompt"] = prompt
                try:
                    # `hotwords` (newer faster-whisper) biases decoding
                    # toward these words without it leaking into the
                    # output text. Fall back gracefully if the installed
                    # version doesn't support it.
                    segments, _info = self.model.transcribe(audio_float32, hotwords=prompt, **kwargs)
                except TypeError:
                    segments, _info = self.model.transcribe(audio_float32, **kwargs)
            else:
                segments, _info = self.model.transcribe(audio_float32, **kwargs)
            return "".join(seg.text.strip() for seg in segments).strip()

        try:
            return _run(use_prompt=True)
        except Exception:
            # Safety net: if anything about the prompt-biased pass fails
            # (this specific context-overflow bug or any other edge case),
            # retry once with a plain, unprimed transcription rather than
            # losing the whole utterance.
            return _run(use_prompt=False)
