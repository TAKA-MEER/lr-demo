"""
audio_preprocess.py

Cleans up a recorded audio clip before it's handed to Whisper. Aimed at
noisy industrial/inspection sites (machinery, electrical hum, background
chatter) where raw mic input can badly hurt transcription accuracy.

Pipeline:
  1. High-pass filter - removes low-frequency rumble and electrical mains
     hum (50/60Hz and its harmonics), which is often strong near
     transformers and heavy machinery and can otherwise dominate the
     signal energy.
  2. Spectral noise reduction (via `noisereduce`) - estimates a noise
     profile from the clip itself and subtracts it, reducing steady
     background noise (fans, motors, hum) while leaving speech mostly
     intact.
  3. Peak normalization - brings quiet speech (common when talking over
     background noise without shouting) up to a consistent level, since
     Whisper performs better on well-normalized audio.

Each step is wrapped so a failure (e.g. a clip too short to filter,
or a missing optional dependency) falls back to passing the audio
through unchanged rather than losing the recording entirely.
"""

import numpy as np

try:
    from scipy.signal import butter, sosfiltfilt
    _SCIPY_AVAILABLE = True
except ImportError:
    _SCIPY_AVAILABLE = False

try:
    import noisereduce as nr
    _NOISEREDUCE_AVAILABLE = True
except ImportError:
    _NOISEREDUCE_AVAILABLE = False


def highpass_filter(audio, sample_rate=16000, cutoff_hz=90):
    """Removes rumble and electrical hum below cutoff_hz. Safe no-op if
    scipy isn't available or the clip is too short to filter."""
    if not _SCIPY_AVAILABLE or len(audio) < 256:
        return audio
    try:
        sos = butter(4, cutoff_hz, btype="highpass", fs=sample_rate, output="sos")
        return sosfiltfilt(sos, audio).astype(np.float32)
    except ValueError:
        return audio


def reduce_noise(audio, sample_rate=16000):
    """Spectral-gating noise reduction. Safe no-op if noisereduce isn't
    available or the clip is too short for it to work with."""
    if not _NOISEREDUCE_AVAILABLE or len(audio) < sample_rate * 0.3:
        return audio
    try:
        return nr.reduce_noise(y=audio, sr=sample_rate, stationary=False).astype(np.float32)
    except Exception:
        return audio


def normalize_peak(audio, target_peak=0.9):
    """Scales audio so its peak amplitude hits target_peak, boosting quiet
    speech recorded over background noise. No-op on silence."""
    peak = np.max(np.abs(audio)) if len(audio) else 0.0
    if peak < 1e-6:
        return audio
    return (audio * (target_peak / peak)).astype(np.float32)


def fill_digital_silence(audio, sample_rate=16000, min_ms=10, level=0.002, seed=0):
    """
    Some laptop microphones (or Windows "audio enhancements") gate the
    signal between words down to exact digital zero. Whisper was trained
    on natural recordings, which always have a faint background, and the
    hard on/off edges of gated audio can throw it off. This puts a faint
    steady noise (about -54 dBFS) into stretches of exact silence longer
    than min_ms; everything else is untouched.
    """
    audio = np.asarray(audio, dtype=np.float32)
    silent = np.abs(audio) < 1e-5
    if not silent.any():
        return audio
    min_len = int(sample_rate * min_ms / 1000)
    edges = np.flatnonzero(np.diff(np.concatenate(([0], silent.astype(np.int8), [0]))))
    out = audio.copy()
    rng = np.random.default_rng(seed)
    for start, end in zip(edges[::2], edges[1::2]):
        if end - start >= min_len:
            out[start:end] = rng.normal(0.0, level, end - start).astype(np.float32)
    return out


def preprocess(audio, sample_rate=16000, enable_noise_reduction=True):
    """Runs the full cleanup pipeline. `enable_noise_reduction` can be
    turned off (e.g. for quiet environments, or if it's over-smoothing
    speech) while keeping the hum filter and normalization."""
    cleaned = highpass_filter(audio, sample_rate)
    if enable_noise_reduction:
        cleaned = reduce_noise(cleaned, sample_rate)
    cleaned = normalize_peak(cleaned)
    return cleaned


def clean_audio(audio, sr=16000, reduce_noise_enabled=True):
    """Alias for preprocess() with the parameter names Transcriber calls
    it with (sr instead of sample_rate)."""
    return preprocess(audio, sample_rate=sr, enable_noise_reduction=reduce_noise_enabled)


if __name__ == "__main__":
    sr = 16000
    duration = 1.5
    t = np.linspace(0, duration, int(sr * duration), dtype=np.float32)

    speech = 0.3 * np.sin(2 * np.pi * 300 * t) + 0.15 * np.sin(2 * np.pi * 900 * t)
    hum = 0.4 * np.sin(2 * np.pi * 60 * t) + 0.2 * np.sin(2 * np.pi * 120 * t)
    noise = 0.05 * np.random.randn(len(t)).astype(np.float32)
    noisy_audio = (speech + hum + noise).astype(np.float32)

    print("scipy available:", _SCIPY_AVAILABLE)
    print("noisereduce available:", _NOISEREDUCE_AVAILABLE)
    print("input peak:", np.max(np.abs(noisy_audio)))

    hp = highpass_filter(noisy_audio, sr)
    print("after highpass, peak:", np.max(np.abs(hp)))

    def band_energy(sig, sr, f_lo, f_hi):
        spec = np.abs(np.fft.rfft(sig))
        freqs = np.fft.rfftfreq(len(sig), 1 / sr)
        mask = (freqs >= f_lo) & (freqs <= f_hi)
        return np.sum(spec[mask])

    before_hum = band_energy(noisy_audio, sr, 55, 65)
    after_hum = band_energy(hp, sr, 55, 65)
    print(f"60Hz band energy: before={before_hum:.1f} after={after_hum:.1f} "
          f"(reduced={after_hum < before_hum * 0.3})")

    before_speech = band_energy(noisy_audio, sr, 280, 320)
    after_speech = band_energy(hp, sr, 280, 320)
    print(f"300Hz (speech-ish) band energy: before={before_speech:.1f} after={after_speech:.1f} "
          f"(preserved={after_speech > before_speech * 0.7})")

    full = preprocess(noisy_audio, sr)
    print("after full pipeline, peak:", np.max(np.abs(full)), "(should be ~0.9)")

    print("empty audio ok:", preprocess(np.zeros(0, dtype=np.float32), sr) is not None)
    print("silence ok:", preprocess(np.zeros(1000, dtype=np.float32), sr) is not None)
    print("very short clip ok:", preprocess(np.random.randn(50).astype(np.float32), sr) is not None)
