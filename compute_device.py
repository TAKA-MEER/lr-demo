"""
compute_device.py

Decides what the speech model runs on, and how hard it may work the
machine — the things that determine how long a clip takes to recognize
without changing what is recognized.

  - CPU threads. The speech engine (CTranslate2) uses only 4 threads
    unless told otherwise, however many cores the PC has.
  - NVIDIA GPU. The same model runs many times faster on a graphics card,
    but only if the card, its driver and two NVIDIA libraries (cuBLAS and
    cuDNN) are all present. On Windows a missing cuDNN library doesn't
    raise an error — it kills the whole program — so everything is
    checked here BEFORE the GPU is touched. On Linux the same libraries
    (.so files) are used; pip puts them where Linux doesn't look either,
    so they are loaded here by full path first.
  - Model names the installed faster-whisper doesn't know yet
    (large-v3-turbo), mapped to where they are published.

Nothing in here imports the speech engine at module level, so it can be
used (and checked) without it.
"""

import os
import sys

# Beyond about 8 threads the gain flattens out, and on recent Intel
# laptop CPUs the extra threads land on the slower efficiency cores and
# hold the fast ones back.
MAX_AUTO_CPU_THREADS = 8
ENGINE_DEFAULT_CPU_THREADS = 4


def default_cpu_threads(logical_cpus=None):
    """
    How many threads to give the speech engine on this PC: roughly one
    per physical core (half the logical processors), never fewer than
    the engine's own default of 4 and never more than 8.
    """
    logical = logical_cpus or os.cpu_count() or ENGINE_DEFAULT_CPU_THREADS
    return max(ENGINE_DEFAULT_CPU_THREADS, min(MAX_AUTO_CPU_THREADS, logical // 2))


# Models published after the installed faster-whisper was released. The
# turbo model is large-v3 with its decoder cut from 32 layers to 4.
EXTRA_MODELS = {
    "large-v3-turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
}


def resolve_model_name(name, known_models=None):
    """
    Returns what to hand to faster-whisper for `name`: the name itself if
    the installed version knows it, otherwise the Hugging Face repository
    it is published under. `known_models` defaults to the installed
    faster-whisper's own list.
    """
    if known_models is None:
        try:
            from faster_whisper.utils import _MODELS as known_models
        except Exception:
            known_models = {}
    if name in known_models:
        return name
    return EXTRA_MODELS.get(name, name)


# What the engine loads the moment it runs a model on the GPU. cuBLAS
# comes from the nvidia-cublas-cu12 package, the cuDNN parts from
# nvidia-cudnn-cu12 (version 9).
if os.name == "nt":
    GPU_LIBRARIES = ("cublas64_12.dll", "cudnn_ops64_9.dll", "cudnn_cnn64_9.dll")
else:
    GPU_LIBRARIES = ("libcublas.so.12", "libcudnn_ops.so.9", "libcudnn_cnn.so.9")
GPU_PACKAGES = 'nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"'


def gpu_install_command(python=None):
    """The command that installs the GPU libraries for THIS Python — the
    one running the app — by its full path, so it works from any folder
    and can't end up in a different Python installation."""
    return f'"{python or sys.executable}" -m pip install {GPU_PACKAGES}'

# gpu_status() results
GPU_OK = "ok"
GPU_NONE = "gpu_none"                    # no NVIDIA card (or no driver)
GPU_LIBS_MISSING = "gpu_libs_missing"    # card found, NVIDIA libraries not installed


def nvidia_library_dirs(search_paths=None, subdir=None):
    """
    Folders where pip puts NVIDIA's libraries:
    <site-packages>/nvidia/<library>/bin on Windows, .../lib on Linux.
    Neither looks there on its own.
    """
    subdir = subdir or ("bin" if os.name == "nt" else "lib")
    found = []
    for base in (search_paths if search_paths is not None else sys.path):
        nvidia_dir = os.path.join(base, "nvidia") if base else ""
        if not nvidia_dir or not os.path.isdir(nvidia_dir):
            continue
        for name in sorted(os.listdir(nvidia_dir)):
            bin_dir = os.path.join(nvidia_dir, name, subdir)
            if os.path.isdir(bin_dir) and bin_dir not in found:
                found.append(bin_dir)
    return found


def _make_nvidia_libraries_findable():
    """Puts those folders on Windows' DLL search path (both mechanisms:
    cuDNN loads its own parts by plain name, which goes through PATH).
    On Linux, loads the libraries there by full path instead: the search
    path (LD_LIBRARY_PATH) is read only when a program starts, but a
    library already loaded is found by its name afterwards."""
    if os.name != "nt":
        _preload_linux_libraries(nvidia_library_dirs())
        return
    current = os.environ.get("PATH", "")
    for bin_dir in nvidia_library_dirs():
        if bin_dir not in current.split(os.pathsep):
            current = bin_dir + os.pathsep + current
        try:
            os.add_dll_directory(bin_dir)
        except (AttributeError, OSError):
            pass
    os.environ["PATH"] = current


def _preload_linux_libraries(lib_dirs):
    """Loads every libcublas*/libcudnn* .so in `lib_dirs`, globally, a few
    rounds over so ones that need another one load after it."""
    import ctypes
    pending = []
    for lib_dir in lib_dirs:
        for name in sorted(os.listdir(lib_dir)):
            if name.startswith(("libcublas", "libcudnn")) and ".so" in name:
                pending.append(os.path.join(lib_dir, name))
    for _ in range(4):
        failed = []
        for path in pending:
            try:
                ctypes.CDLL(path, mode=ctypes.RTLD_GLOBAL)
            except OSError:
                failed.append(path)
        if not failed or len(failed) == len(pending):
            break
        pending = failed


def _can_load(library):
    import ctypes
    try:
        if os.name == "nt":
            ctypes.WinDLL(library)
        else:
            ctypes.CDLL(library)
        return True
    except OSError:
        return False


def nvidia_gpu_count():
    """Number of NVIDIA GPUs the speech engine can see (0 if none, if the
    driver is missing, or if the engine isn't installed)."""
    try:
        import ctranslate2
        return int(ctranslate2.get_cuda_device_count())
    except Exception:
        return 0


def gpu_status():
    """
    Whether the speech model can safely be run on an NVIDIA GPU right
    now. Returns (status, missing_libraries):
      (GPU_OK, [])                 go ahead
      (GPU_NONE, [])               no NVIDIA GPU / driver
      (GPU_LIBS_MISSING, [names])  GPU present, these DLLs can't be loaded
    Never raises, and never touches the GPU itself.
    """
    if nvidia_gpu_count() < 1:
        return GPU_NONE, []
    _make_nvidia_libraries_findable()
    missing = [library for library in GPU_LIBRARIES if not _can_load(library)]
    if missing:
        return GPU_LIBS_MISSING, missing
    return GPU_OK, []


if __name__ == "__main__":
    import tempfile

    def check(label, got, expected):
        print(f"[{'OK' if got == expected else 'CHECK'}] {label}: {got!r}"
              + ("" if got == expected else f" (expected {expected!r})"))

    for logical, expected in [(2, 4), (4, 4), (8, 4), (12, 6), (16, 8), (20, 8), (32, 8), (None, default_cpu_threads())]:
        check(f"default_cpu_threads({logical})", default_cpu_threads(logical), expected)

    old = {"large-v3": "Systran/faster-whisper-large-v3"}
    new = dict(old, **{"large-v3-turbo": "someone/else"})
    check("known name is passed through", resolve_model_name("large-v3", old), "large-v3")
    check("turbo on an older faster-whisper", resolve_model_name("large-v3-turbo", old),
          "mobiuslabsgmbh/faster-whisper-large-v3-turbo")
    check("turbo once faster-whisper knows it", resolve_model_name("large-v3-turbo", new), "large-v3-turbo")
    check("a repository id is left alone", resolve_model_name("org/some-model", old), "org/some-model")

    with tempfile.TemporaryDirectory() as site:
        for library in ("cublas", "cudnn"):
            os.makedirs(os.path.join(site, "nvidia", library, "bin"))
        os.makedirs(os.path.join(site, "nvidia", "no_bin_here"))
        check("NVIDIA DLL folders are found",
              [os.path.relpath(p, site).replace(os.sep, "/") for p in nvidia_library_dirs([site, "", site], "bin")],
              ["nvidia/cublas/bin", "nvidia/cudnn/bin"])
    check("no nvidia folder, no DLL folders", nvidia_library_dirs([os.path.dirname(os.path.abspath(__file__))]), [])

    check("install command targets the given Python by full path",
          gpu_install_command(r"C:\Users\me\app\venv\Scripts\python.exe"),
          '"C:\\Users\\me\\app\\venv\\Scripts\\python.exe" -m pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"')

    status, missing = gpu_status()
    print(f"[OK] gpu_status() on this machine: {status} {missing} ({nvidia_gpu_count()} NVIDIA GPU(s) visible)")
