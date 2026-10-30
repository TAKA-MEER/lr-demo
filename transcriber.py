"""
transcriber.py

Wraps faster-whisper for fully offline speech-to-text. The model is
downloaded once (needs internet the very first time) and cached locally
under %USERPROFILE%\\.cache\\huggingface — after that, no internet needed.

Uses a multilingual model (not the .en-only ones) since it needs to
understand Japanese.
"""

import numpy as np
from faster_whisper import WhisperModel
from audio_preprocess import clean_audio, fill_digital_silence
from compute_device import (
    default_cpu_threads, resolve_model_name, gpu_status, GPU_OK,
)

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
# The example-sentence hint (see transcribe) gets the same treatment.
MAX_STYLE_CHARS = 180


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
        self, model_size="medium", language="ja",
        clean_audio_enabled=True, vad_enabled=True,
        use_gpu=False, cpu_threads=None, noise_reduction=False, fill_silence=False,
    ):
        """
        model_size: "tiny", "base", "small", "medium", "large-v3",
                    "large-v3-turbo", etc. (multilingual — do NOT use the
                    ".en" variants, they can't do Japanese). Bigger = more
                    accurate but slower. "medium" is the default:
                    noticeably more accurate than "small" for Japanese
                    technical vocabulary, especially in noisy conditions,
                    at the cost of higher per-clip latency (still fine for
                    push-to-talk on a reasonable CPU). "large-v3" is the
                    most accurate, but is considerably slower on CPU.
                    "large-v3-turbo" is large-v3 with a much smaller
                    decoder: several times faster, slightly less accurate.
        use_gpu: run on an NVIDIA GPU if this PC has one that is ready to
                  use (see compute_device.gpu_status) — the same model,
                  many times faster. Falls back to the CPU, and says why
                  in self.gpu_problem, if it isn't or if starting on it
                  fails.
        cpu_threads: threads to use on the CPU. None = pick for this PC
                  (the engine's own default is only 4, whatever the core
                  count).
        noise_reduction: also run spectral noise reduction when cleaning
                  audio. Off by default: on the noisy field-test recording
                  it roughly tripled the recognition errors (7.1% of
                  characters wrong vs 1.8% — tools/accuracy_test.py); its
                  artifacts hurt Whisper more than the noise itself does.
                  The hum filter and level adjustment still run.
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
        self.language = language
        self.clean_audio_enabled = clean_audio_enabled
        self.vad_enabled = vad_enabled
        self.noise_reduction = noise_reduction
        # Fill gated (exactly silent) gaps with faint noise first — see
        # audio_preprocess.fill_digital_silence.
        self.fill_silence = fill_silence

        model_name = resolve_model_name(model_size)
        self.model = None
        self.device = "cpu"       # what the model actually ended up on
        self.cpu_threads = None   # set when it's on the CPU
        self.gpu_problem = None   # (reason, detail) if the GPU was asked for but not used

        if use_gpu:
            status, missing = gpu_status()
            if status != GPU_OK:
                self.gpu_problem = (status, ", ".join(missing))
            else:
                self._load_on_gpu(model_name)

        if self.model is None:
            self.cpu_threads = cpu_threads or default_cpu_threads()
            # int8 is the fastest way to run on a CPU, with minimal
            # accuracy loss.
            self.model = WhisperModel(
                model_name, device="cpu", compute_type="int8", cpu_threads=self.cpu_threads,
            )

    def _load_on_gpu(self, model_name):
        """Loads the model on the GPU and runs one second of silence
        through it, so that any problem with the GPU or its libraries
        shows up now — where it can be handled by falling back to the CPU
        — rather than in the middle of someone's recording. float16 is
        the GPU's fast path; int8_float16 needs less video memory and is
        tried if that doesn't fit."""
        last_error = None
        for compute_type in ("float16", "int8_float16"):
            try:
                model = WhisperModel(model_name, device="cuda", compute_type=compute_type)
                segments, _info = model.transcribe(
                    np.zeros(16000, dtype=np.float32), language=self.language,
                    beam_size=1, vad_filter=False, condition_on_previous_text=False,
                )
                for _segment in segments:
                    pass
                self.model = model
                self.device = "cuda"
                return
            except Exception as e:
                last_error = e
        self.gpu_problem = ("gpu_failed", str(last_error))

    def transcribe(self, audio_float32, sample_rate=16000, vocabulary_hint=None, style_hint=None):
        """The text of `audio_float32` — see transcribe_segments for the
        arguments. Returns the transcribed text as a string."""
        segments = self.transcribe_segments(audio_float32, sample_rate, vocabulary_hint, style_hint)
        return "".join(text for _start, _end, text in segments).strip()

    def transcribe_segments(self, audio_float32, sample_rate=16000, vocabulary_hint=None, style_hint=None,
                            word_timestamps=False):
        """
        audio_float32: 1D numpy array, mono, float32, values in [-1, 1]
        vocabulary_hint: optional list of words/phrases Whisper should be
                          primed to expect (your column keywords/aliases
                          and voice commands), most important first. Only
                          as much of this as safely fits in the model's
                          context window is actually used.
        style_hint: optional example sentence in the style of what will be
                          said ("本日の日付は…。製造番号はTR-90523です。…").
                          Whisper copies the style of the text before the
                          audio, so this steers formats (TR-90524 with its
                          hyphen, the current year) as well as words.
                          When given it becomes the prompt and the word
                          list goes in as hotwords; on the field-test
                          recording that combination was the best of ten
                          tried (8/8 fields, against 6/8 with the word
                          list alone — tools/accuracy_test.py).
        word_timestamps: also time each word (a little slower), so a
                          sentence holding two speakers can be cut where
                          the speaker changes.
        Returns Whisper's sentences as [(start, end, text)] — with
        word_timestamps, [(start, end, text, [(start, end, word)])] — times
        in seconds from the start of the audio (used to tell who said each
        one — speaker_detector.py).
        """
        if self.fill_silence:
            audio_float32 = fill_digital_silence(audio_float32, sample_rate)
        if self.clean_audio_enabled:
            audio_float32 = clean_audio(audio_float32, sr=sample_rate,
                                        reduce_noise_enabled=self.noise_reduction)

        word_prompt = _build_prompt(vocabulary_hint)
        style = (style_hint or "").strip()[:MAX_STYLE_CHARS] or None
        prompt = style or word_prompt
        hotwords = word_prompt or prompt

        base_kwargs = dict(
            language=self.language,
            beam_size=5,
            word_timestamps=word_timestamps,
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
                    segments, _info = self.model.transcribe(audio_float32, hotwords=hotwords, **kwargs)
                except TypeError:
                    segments, _info = self.model.transcribe(audio_float32, **kwargs)
            else:
                segments, _info = self.model.transcribe(audio_float32, **kwargs)
            out = []
            for seg in segments:
                if not seg.text.strip():
                    continue
                if word_timestamps:
                    words = [(w.start, w.end, w.word) for w in (getattr(seg, "words", None) or [])]
                    out.append((seg.start, seg.end, seg.text.strip(), words))
                else:
                    out.append((seg.start, seg.end, seg.text.strip()))
            return out

        try:
            return _run(use_prompt=True)
        except Exception:
            # Safety net: if anything about the prompt-biased pass fails
            # (this specific context-overflow bug or any other edge case),
            # retry once with a plain, unprimed transcription rather than
            # losing the whole utterance.
            return _run(use_prompt=False)
