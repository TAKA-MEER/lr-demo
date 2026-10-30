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
— and shows where the two differ, and what the app's second look at
speech Whisper left out (Transcriber.fill_skipped_speech) adds.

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

    vocabulary, style = hints["vocabulary_hint"], hints["style_hint"]
    differ = refilled = 0
    for start, clip in entries:
        length = len(clip) / 16000
        once = tr._transcribe_once(clip, 16000, vocabulary, style, False)
        plain = "".join(s[2] for s in once)
        timed = tr._transcribe_once(clip, 16000, vocabulary, style, True)
        timed_text = "".join(s[2] for s in timed)
        final = tr.transcribe_segments(clip, word_timestamps=True, **hints)
        final_text = "".join(s[2] for s in final)
        mark = "SAME" if plain == timed_text else "DIFFERENT"
        differ += plain != timed_text
        print(f"[{int(start) // 60}:{int(start) % 60:02d}, {length:.1f} s] {mark}")
        print(f"  without word times: {plain}")
        print(f"  Whisper's pieces:   {', '.join(f'{s[0]:.1f}-{s[1]:.1f}' for s in once)} s")
        if plain != timed_text:
            print(f"  with word times:    {timed_text}")
        if final_text != timed_text:
            refilled += 1
            print(f"  + skipped speech transcribed again: {final_text}")
        print()
    print(f"{differ} of {len(entries)} entries differ with word times; "
          f"{refilled} had skipped speech filled in.")


if __name__ == "__main__":
    main_()
