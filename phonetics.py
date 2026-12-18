"""
phonetics.py

Shared helpers for comparing Japanese text by *pronunciation* rather than
by exact spelling — used wherever Whisper might write a different but
similar-sounding word than what was actually said (mishearing a keyword,
or a filler-riddled transcription of a value that should match one of a
known set of expected words).

Falls back gracefully (reading() returns the raw text unchanged) if
pykakasi isn't installed, so callers degrade to exact-match-only rather
than failing outright.
"""

import warnings

KAKASI_ERROR = None   # why pykakasi couldn't be loaded, if it couldn't
try:
    with warnings.catch_warnings():
        # pykakasi 2.2.1 imports pkg_resources, which warns that it is deprecated.
        warnings.simplefilter("ignore")
        from pykakasi import kakasi
    _kks = kakasi()
    KAKASI_AVAILABLE = True
except ImportError as e:
    # Typically "No module named 'pkg_resources'": setuptools 81 or later
    # is installed (requirements.txt pins an older one).
    KAKASI_AVAILABLE = False
    KAKASI_ERROR = str(e)

_reading_cache = {}


def reading(text):
    """Hiragana reading of `text`, cached."""
    if text in _reading_cache:
        return _reading_cache[text]
    if not KAKASI_AVAILABLE:
        result = text
    else:
        result = "".join(chunk["hira"] for chunk in _kks.convert(text))
    _reading_cache[text] = result
    return result


def convert_chunks(text):
    """Word-like chunks with readings, via pykakasi.convert(). Returns
    [] if pykakasi isn't available."""
    if not KAKASI_AVAILABLE:
        return []
    return _kks.convert(text)


def edit_distance(a, b):
    """Standard Levenshtein distance. Strings here are always short
    (single words/keywords/values), so the plain O(n*m) DP is plenty
    fast."""
    if a == b:
        return 0
    la, lb = len(a), len(b)
    if la == 0:
        return lb
    if lb == 0:
        return la
    prev = list(range(lb + 1))
    for i, ca in enumerate(a, 1):
        curr = [i] + [0] * lb
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            curr[j] = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
        prev = curr
    return prev[lb]
