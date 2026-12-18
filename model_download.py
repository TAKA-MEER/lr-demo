"""
model_download.py

Downloads a speech model the first time it is used, and reports how far
along the download is, so the app can show it (faster-whisper itself
downloads silently: it turns Hugging Face's progress bars off).

How the progress is measured: the files being downloaded are written
into the Hugging Face cache folder as they arrive, so the size of the
model's folder there, against the total size the Hub lists for the
model's files, is how far along it is. This works whatever downloads
the files, and needs nothing from inside the downloader.

Hugging Face's newer "Xet" transfer is turned off (HF_HUB_DISABLE_XET,
set in transcriber.py before the libraries load): with it, a file is
assembled in a separate chunk store and only appears in the cache at the
end, so its folder wouldn't grow while it downloads. The plain download
writes the file as it goes.
"""

import fnmatch
import os
import threading
import time

# The files faster-whisper downloads for a model (faster_whisper.utils.download_model).
MODEL_FILE_PATTERNS = ("config.json", "preprocessor_config.json", "model.bin",
                       "tokenizer.json", "vocabulary.*")


def repo_for(model_name):
    """The Hugging Face repository a model name is downloaded from, e.g.
    "large-v3" -> "Systran/faster-whisper-large-v3"; a name that already
    is a repository ("org/name") is returned as it is."""
    if "/" in model_name:
        return model_name
    try:
        from faster_whisper.utils import _MODELS
    except Exception:
        _MODELS = {}
    return _MODELS.get(model_name)


def is_downloaded(model_name):
    """True if the model is already in the cache (no network needed)."""
    try:
        from faster_whisper.utils import download_model
        download_model(model_name, local_files_only=True)
        return True
    except Exception:
        return False


def cache_folder(repo_id):
    """Where the Hugging Face cache keeps this repository's files."""
    from huggingface_hub import constants
    return os.path.join(constants.HF_HUB_CACHE, "models--" + repo_id.replace("/", "--"))


def folder_bytes(folder):
    """Bytes in the real files under `folder` (the cache's file names are
    links to the same data, so they aren't counted twice)."""
    total = 0
    for dirpath, _dirnames, filenames in os.walk(folder):
        for name in filenames:
            path = os.path.join(dirpath, name)
            try:
                if not os.path.islink(path):
                    total += os.path.getsize(path)
            except OSError:
                pass
    return total


def total_bytes(repo_id):
    """The size of the model's files as the Hub lists them, or None if it
    can't be asked (the download itself then still goes ahead)."""
    try:
        from huggingface_hub import HfApi
        info = HfApi().model_info(repo_id, files_metadata=True)
    except Exception:
        return None
    size = 0
    for sibling in info.siblings or []:
        name = getattr(sibling, "rfilename", "")
        if any(fnmatch.fnmatch(name, pattern) for pattern in MODEL_FILE_PATTERNS):
            size += getattr(sibling, "size", None) or 0
    return size or None


def download(model_name, on_progress, interval=0.5, _download=None, _total=None, _folder=None):
    """
    Downloads `model_name` into the cache, calling on_progress(done_bytes,
    total_bytes) about every `interval` seconds while it runs, and once
    more at the end (total_bytes is None if it isn't known). Raises
    whatever the download raises. The _ arguments are for tests.
    """
    repo_id = repo_for(model_name) or model_name
    if _download is None:
        from faster_whisper.utils import download_model
        _download = download_model
    folder = _folder or cache_folder(repo_id)
    total = _total if _total is not None else total_bytes(repo_id)
    # Bytes already there (an earlier download cut off part-way) count as done.
    done_event = threading.Event()

    def watch():
        while not done_event.wait(interval):
            try:
                on_progress(folder_bytes(folder), total)
            except Exception:
                pass

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    try:
        on_progress(folder_bytes(folder), total)
        path = _download(model_name)
    finally:
        done_event.set()
        watcher.join(timeout=2)
    on_progress(total or folder_bytes(folder), total)
    return path


def format_size(n):
    """1536000000 -> "1.5 GB", 52428800 -> "50 MB"."""
    if n >= 1000 ** 3:
        return f"{n / 1000 ** 3:.1f} GB"
    return f"{max(n, 0) / 1000 ** 2:.0f} MB"


if __name__ == "__main__":
    import tempfile

    def check(label, got, expected):
        print(f"[{'OK' if got == expected else 'CHECK'}] {label}: {got!r}"
              + ("" if got == expected else f" (expected {expected!r})"))

    check("size names: repository of large-v3", repo_for("large-v3"), "Systran/faster-whisper-large-v3")
    check("a repository id stays as it is", repo_for("org/model"), "org/model")
    check("sizes", (format_size(1_536_000_000), format_size(52_428_800)), ("1.5 GB", "52 MB"))

    with tempfile.TemporaryDirectory() as tmp:
        blobs = os.path.join(tmp, "blobs")
        os.makedirs(blobs)

        def fake_download(name):
            # writes 4 MB in 8 steps, like a download in progress
            with open(os.path.join(blobs, "abc.incomplete"), "wb") as f:
                for _ in range(8):
                    f.write(b"\0" * 512 * 1024)
                    f.flush()
                    time.sleep(0.05)
            os.replace(os.path.join(blobs, "abc.incomplete"), os.path.join(blobs, "abc"))
            snap = os.path.join(tmp, "snapshots", "x")
            os.makedirs(snap)
            os.symlink(os.path.join(blobs, "abc"), os.path.join(snap, "model.bin"))
            return snap

        seen = []
        download("large-v3", lambda d, t: seen.append((d, t)), interval=0.04,
                 _download=fake_download, _total=4 * 1024 * 1024, _folder=tmp)
        growing = [d for d, _ in seen]
        check("progress starts at 0 and ends at the total", (growing[0], growing[-1]), (0, 4 * 1024 * 1024))
        check("progress was reported while it ran", len(set(growing)) >= 4, True)
        check("progress never goes backwards", growing == sorted(growing), True)
        check("the link to the file isn't counted twice", folder_bytes(tmp), 4 * 1024 * 1024)
