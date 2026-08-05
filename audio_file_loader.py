"""
audio_file_loader.py

Loads a recorded audio file (WAV/MP3/M4A, or most other common formats)
and decodes it to the mono float32 16kHz format the rest of the app
expects, for importing a session recorded elsewhere (e.g. on a phone
during an inspection) instead of recording live through the app.

Uses faster-whisper's own decode_audio (backed by PyAV, which bundles
its own FFmpeg libraries) — this is already an installed dependency of
faster-whisper, so no separate ffmpeg install or extra package is
needed on the user's machine.
"""

import numpy as np
from faster_whisper.audio import decode_audio

SUPPORTED_EXTENSIONS = (".wav", ".mp3", ".m4a")


def load_audio_file(path, target_sr=16000):
    """
    Decodes an audio file into a 1D mono float32 numpy array at target_sr.
    Raises RuntimeError with a short, readable message on failure (corrupt
    file, unsupported codec, missing file, etc.) rather than letting a raw
    traceback surface.
    """
    try:
        audio = decode_audio(str(path), sampling_rate=target_sr)
    except FileNotFoundError as e:
        raise RuntimeError(f"File not found: {e}")
    except Exception as e:
        # PyAV raises its own error types (av.error.*) for corrupt files,
        # unsupported codecs, etc. — surface a short message either way.
        raise RuntimeError(f"Couldn't decode audio file: {e}")

    return np.asarray(audio, dtype="float32")

