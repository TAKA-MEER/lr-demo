# -*- coding: utf-8 -*-
"""
tools/word_timing_check.py

Does asking Whisper for word times change what it writes? A session is
re-processed with word times (to tell speakers apart sentence by
sentence); in the two-person test, the re-processed transcript lacked a
stretch the live one had (「絶縁抵抗は2100…」 and the client's 「1000メガ
オーム以上…」). This transcribes each entry of a session recording twice —
without and with word times, everything else the same as the app (the
model and settings in app_settings.json, the hints of the sample sheet)
— and shows where the two differ.

Run it from the app's folder with the app closed:

    venv\\Scripts\\python tools\\word_timing_check.py voice_sessions\\voice1_20261030_144251.wav

Nothing in the app, its settings or any spreadsheet is changed.
"""

import json
import os
import shutil
import sys
import tempfile

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_DIR)
sys.dont_write_bytecode = True
try:
    sys.stdout.reconfigure(errors="backslashreplace")
except Exception:
    pass

import types  # noqa: E402


class _Stub(types.ModuleType):
    def __getattr__(self, attr):
        if attr.startswith("__"):
            raise AttributeError(attr)
        return type(attr, (), {})


for _name in ("tkinter", "tkinter.ttk", "tkinter.filedialog", "tkinter.messagebox",
              "tkinter.simpledialog", "tkinter.font", "sv_ttk", "sounddevice", "keyboard"):
    try:
        __import__(_name)
    except Exception:
        sys.modules[_name] = _Stub(_name)


def sample_sheet_app():
    """main.App (no window) on a blank copy of the sample sheet — for the
    hints the app would give Whisper."""
    import main
    tmp = tempfile.mkdtemp(prefix="word_timing_check_")
    src = os.path.join(APP_DIR, "samples", "sample_transformer_inspection.xlsx")
    path = os.path.join(tmp, "sheet.xlsx")
    shutil.copy(src, path)
    shutil.copy(src + ".voice_config.json", path + ".voice_config.json")
    app = main.App.__new__(main.App)
    app.excel = main.ExcelManager(path)
    app.aliases, app.hotkey, keys, texts, app.expected_values, app.expected_ranges, _found = \
        main.load_config(path, app.excel.headers.keys())
    app.excel.key_columns, app.excel.text_columns = keys, texts
    app.alias_map = main.build_alias_map(app.aliases)
    return app


def main_():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    path = sys.argv[1]
    with open(os.path.join(APP_DIR, "app_settings.json"), encoding="utf-8") as f:
        settings = json.load(f)
    from audio_file_loader import load_audio_file
    from session_recorder import EntrySplitter, silero_speech_prob, FRAME
    from transcriber import Transcriber

    audio = load_audio_file(path)
    splitter = EntrySplitter(silero_speech_prob())
    entries = []
    for i in range(0, len(audio) - FRAME + 1, FRAME):
        entry = splitter.feed(audio[i:i + FRAME])
        if entry is not None:
            entries.append((splitter.last_start, entry))
    entry = splitter.flush()
    if entry is not None:
        entries.append((splitter.last_start, entry))

    model_size = settings.get("model_size", "large-v3")
    print(f"Loading {model_size}...")
    tr = Transcriber(model_size=model_size, language="ja", use_gpu=bool(settings.get("use_gpu")),
                     clean_audio_enabled=bool(settings.get("clean_audio", True)),
                     vad_enabled=bool(settings.get("vad_enabled", True)))
    hints = sample_sheet_app()._hints()
    print(f"Model: {model_size} on {tr.device};  {len(entries)} entries\n")

    differ = 0
    for start, clip in entries:
        plain = "".join(s[2] for s in tr.transcribe_segments(clip, **hints))
        timed = tr.transcribe_segments(clip, word_timestamps=True, **hints)
        timed_text = "".join(s[2] for s in timed)
        length = len(clip) / 16000
        mark = "SAME" if plain == timed_text else "DIFFERENT"
        differ += plain != timed_text
        print(f"[{int(start) // 60}:{int(start) % 60:02d}, {length:.1f} s] {mark}")
        print(f"  without word times: {plain}")
        if plain != timed_text:
            print(f"  with word times:    {timed_text}")
            print(f"  (with word times, Whisper's pieces start at: "
                  f"{', '.join(f'{s[0]:.1f}' for s in timed)} s)")
        print()
    print(f"{differ} of {len(entries)} entries differ.")


if __name__ == "__main__":
    main_()
