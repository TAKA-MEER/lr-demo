# -*- coding: utf-8 -*-
"""
tools/accuracy_test.py

Measures which speech-recognition settings work best on YOUR recordings
— your microphone, your site noise, your way of speaking — instead of
guessing. Runs a recording through several setting combinations with
the model chosen in Speech Settings (on the GPU if that's switched on)
and scores each one against what was actually said:

  - characters wrong: how far the text is from the reference script
    (lower is better; punctuation and spaces don't count)
  - fields right: of the 8 values in the reference record (date,
    serial, three numbers, polarity, verdict, remark), how many the
    app's own parsing would write correctly

Run it from the app's folder with the app closed:

    venv\\Scripts\\python tools\\accuracy_test.py

By default it uses the field-test recording in the app folder and the
script from that test. For another recording, give its file and a text
file with exactly what was said:

    venv\\Scripts\\python tools\\accuracy_test.py my_recording.m4a --reference my_script.txt

(field scores only make sense for the field-test record; with another
script, read the "characters wrong" column.)

Every transcription is also written to tools/accuracy_results.txt.
Nothing in the app, its settings or any spreadsheet is changed.
"""

import argparse
import datetime
import glob
import json
import os
import re
import sys
import tempfile
import time
import unicodedata

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_DIR)
sys.dont_write_bytecode = True
try:
    sys.stdout.reconfigure(errors="backslashreplace")
except Exception:
    pass


def _stand_in_if_missing(*names):
    """main.py is imported only for its parsing code; on a machine without
    a GUI toolkit or sound library, empty stand-ins let it load."""
    import types

    class _Stub(types.ModuleType):
        def __getattr__(self, attr):
            if attr.startswith("__"):
                raise AttributeError(attr)
            return type(attr, (), {})

    for name in names:
        try:
            __import__(name)
        except Exception:
            sys.modules[name] = _Stub(name)


_stand_in_if_missing("tkinter", "tkinter.ttk", "tkinter.filedialog", "tkinter.messagebox",
                     "tkinter.simpledialog", "tkinter.font", "sv_ttk", "sounddevice", "keyboard")

FIELD_TEST_SCRIPT = (
    "記録を開始します。本日の日付は、2026年10月5日。対象の製造番号は、TR-90524です。"
    "測定結果を報告します。まず、巻線抵抗は100です。続いて、絶縁抵抗も100です。"
    "変圧比は5000で、極性は減極性であることを確認しました。耐電圧試験を問題なくクリアし、"
    "励磁電流も安定しています。損失は基準値以下に収まっており、定格負荷時の温度上昇も"
    "許容範囲内でした。したがって、最終的な判定は『合格』とします。最後に備考として、"
    "外装に微小なかすり傷がありますが、性能には全く影響ありません。記録を終了します。"
)
COLUMNS = ["日付", "製造番号", "巻線抵抗(Ω)", "絶縁抵抗(MΩ)", "変圧比", "極性",
           "耐電圧試験", "励磁電流(A)", "損失(W)", "温度上昇(℃)", "判定", "備考"]
ID_COLUMNS = ["日付", "製造番号"]
TEXT_COLUMNS = ["極性", "判定", "備考"]
EXPECTED_VALUES = {"極性": ["減極性", "加極性"], "判定": ["合格", "不合格", "要再検査"]}
TRUTH = {"日付": datetime.date(2026, 10, 5), "製造番号": "TR-90524", "巻線抵抗(Ω)": 100,
         "絶縁抵抗(MΩ)": 100, "変圧比": 5000, "極性": "減極性", "判定": "合格",
         "備考": "外装に微小なかすり傷がありますが、性能には全く影響ありません"}

# The "example sentence" style of hint: what the app would build from a
# sheet whose previous record is TR-90523. Deliberately NOT the values in
# the test recording (other than the year), so the hint can't simply
# hand the model the answers.
TODAY = datetime.date.today()
STYLE_PROMPT = (
    f"本日の日付は{TODAY.year}年{TODAY.month}月{TODAY.day}日。製造番号はTR-90523です。"
    "巻線抵抗は120です。絶縁抵抗は150です。変圧比は4800です。極性は減極性か加極性、"
    "判定は合格、不合格、要再検査のいずれかです。耐電圧試験、励磁電流、損失、温度上昇、備考。"
)

# name, audio cleanup ("full" = app default: hum filter + noise reduction +
# level; "light" = hum filter + level only; "off"), hint style, beam size
CONFIGS = [
    ("A  previous default: full cleanup, word-list hint, beam 5", "full", "list", 5),
    ("B  light cleanup (no noise reduction), word-list hint", "light", "list", 5),
    ("C  no cleanup, word-list hint", "off", "list", 5),
    ("D  full cleanup, no hint", "full", "none", 5),
    ("E  no cleanup, no hint", "off", "none", 5),
    ("F  full cleanup, sentence hint", "full", "style", 5),
    ("G  light cleanup, sentence hint", "light", "style", 5),
    ("H  no cleanup, sentence hint", "off", "style", 5),
    ("I  current default: light cleanup, sentence hint + word hotwords", "light", "style+hotwords", 5),
    ("J  light cleanup, sentence hint, beam 10", "light", "style", 10),
    # The app's own code path: Transcriber.transcribe() with the hints the
    # app builds (sentence hint from a sheet whose previous record is
    # TR-90523), using the cleanup settings in app_settings.json.
    ("K  the app as it is now (its own code and hints)", "app", "app", 5),
    # As K, with gated (exactly silent) gaps filled with faint noise first
    # — for microphones whose driver cuts the signal to zero between words.
    ("L  as K + faint noise in gated silent gaps", "app+fill", "app", 5),
]


def app_style_hint():
    """The sentence hint main.App builds for a sheet whose latest record
    is a different unit (TR-90523) from the one in the recording."""
    import queue
    import openpyxl
    import main
    tmpdir = tempfile.mkdtemp(prefix="accuracy_test_")
    path = os.path.join(tmpdir, "sheet.xlsx")
    wb = openpyxl.Workbook()
    ws = wb.active
    previous = {"日付": datetime.date(2026, 10, 1), "製造番号": "TR-90523", "巻線抵抗(Ω)": 120,
                "絶縁抵抗(MΩ)": 150, "変圧比": 4800, "極性": "減極性", "判定": "合格"}
    for col, name in enumerate(COLUMNS, start=1):
        ws.cell(row=1, column=col, value=name)
        if name in previous:
            ws.cell(row=2, column=col, value=previous[name])
    wb.save(path)
    app = main.App.__new__(main.App)
    app.excel = main.ExcelManager(path)
    app.aliases, *_ = main.load_config(path, app.excel.headers.keys())
    app.excel.key_columns, app.excel.text_columns = list(ID_COLUMNS), list(TEXT_COLUMNS)
    app.expected_values = dict(EXPECTED_VALUES)
    return app._style_hint()


def normalize(text):
    text = unicodedata.normalize("NFKC", text).upper()
    return "".join(ch for ch in text if unicodedata.category(ch)[0] in ("L", "N"))


def char_errors(reference, hypothesis):
    """Character error rate (edit distance / reference length)."""
    from phonetics import edit_distance
    ref, hyp = normalize(reference), normalize(hypothesis)
    return edit_distance(ref, hyp) / max(len(ref), 1)


def vocabulary_hint():
    """The word list the app sends today (same order and content)."""
    import presets
    from keyword_matcher import COMMAND_NEXT_ROW, COMMAND_UNDO
    import main
    words = [main._default_alias(c) for c in COLUMNS]
    for values in EXPECTED_VALUES.values():
        words.extend(values)
    words.extend(COMMAND_NEXT_ROW)
    words.extend(COMMAND_UNDO)
    words.extend(presets.EE_VOCABULARY)
    return words


def score_fields(segment_texts):
    """Runs the transcription through the app's real parsing and row
    logic on a temporary sheet; returns (right, wrong_fields)."""
    import queue
    import openpyxl
    import main
    tmpdir = tempfile.mkdtemp(prefix="accuracy_test_")
    path = os.path.join(tmpdir, "sheet.xlsx")
    wb = openpyxl.Workbook()
    for col, name in enumerate(COLUMNS, start=1):
        wb.active.cell(row=1, column=col, value=name)
    wb.save(path)
    app = main.App.__new__(main.App)
    app.excel = main.ExcelManager(path)
    app.aliases, *_ = main.load_config(path, app.excel.headers.keys())
    app.excel.key_columns, app.excel.text_columns = list(ID_COLUMNS), list(TEXT_COLUMNS)
    app.alias_map = main.build_alias_map(app.aliases)
    app.expected_values, app.expected_ranges = dict(EXPECTED_VALUES), {}
    app.event_queue = queue.Queue()
    app._voice_created_row, app._pending_ids = None, []
    app._log = lambda text: None
    app._refresh_grid = lambda: None
    for text in segment_texts:
        for kind, payload in app._handle_transcript(text, log_transcript=False) or []:
            if kind == "fields":
                app._apply_fields(payload, auto_confirm_new_row=True)
            elif payload == "next_row":
                app.excel.next_row()
    headers, grid = app.excel.get_grid()
    row = next(({h: v for h, v in zip(headers, vals)} for _n, vals in grid
                if any(v not in (None, "") for v in vals)), {})
    wrong = []
    for column, want in TRUTH.items():
        got = row.get(column)
        if isinstance(got, datetime.datetime):
            got = got.date()
        if isinstance(got, float) and got.is_integer():
            got = int(got)
        if got != want:
            wrong.append(f"{column.split('(')[0]}={got!r}")
    return len(TRUTH) - len(wrong), wrong


def main_():
    parser = argparse.ArgumentParser()
    parser.add_argument("audio", nargs="?")
    parser.add_argument("--reference")
    parser.add_argument("--model")
    parser.add_argument("--only", help="comma-separated config letters, e.g. A,G,J")
    parser.add_argument("--fake-model", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()

    audio_path = args.audio
    if not audio_path:
        found = sorted(glob.glob(os.path.join(APP_DIR, "*.m4a")) + glob.glob(os.path.join(APP_DIR, "*.wav"))
                       + glob.glob(os.path.join(APP_DIR, "*.mp3")))
        if not found:
            sys.exit("No recording found in the app folder; give its path as the first argument.")
        audio_path = found[0]
    reference = FIELD_TEST_SCRIPT
    if args.reference:
        with open(args.reference, encoding="utf-8") as f:
            reference = f.read()

    with open(os.path.join(APP_DIR, "app_settings.json"), encoding="utf-8") as f:
        settings = json.load(f)
    model_size = args.model or settings.get("model_size", "large-v3")
    use_gpu = bool(settings.get("use_gpu", False))

    from audio_file_loader import load_audio_file
    from audio_segmenter import segment_recording
    from audio_preprocess import clean_audio
    from transcriber import _build_prompt

    audio = load_audio_file(audio_path)
    segments = [chunk for _s, _e, chunk in segment_recording(audio)]
    print(f"Recording: {os.path.basename(audio_path)} — {len(audio) / 16000:.1f} s, {len(segments)} entr{'y' if len(segments) == 1 else 'ies'}")

    if args.fake_model:
        class _Seg:
            def __init__(self, text): self.text = text
        class _Fake:
            def transcribe(self, audio, **kwargs):
                return iter([_Seg(reference)]), None
        model, device = _Fake(), "fake"
    else:
        from transcriber import Transcriber
        print(f"Loading {model_size} ({'GPU requested' if use_gpu else 'CPU'})...")
        tr = Transcriber(model_size=model_size, language="ja", use_gpu=use_gpu)
        model, device = tr.model, tr.device
        tr.clean_audio_enabled = bool(settings.get("clean_audio", True))
        tr.vad_enabled = bool(settings.get("vad_enabled", True))
        if use_gpu and device != "cuda":
            print(f"  note: running on the CPU ({tr.gpu_problem}) — this will be slow")
    print(f"Model: {model_size} on {device}\n")

    word_prompt = _build_prompt(vocabulary_hint())
    cleaned = {"off": segments,
               "light": [clean_audio(s, sr=16000, reduce_noise_enabled=False) for s in segments],
               "full": [clean_audio(s, sr=16000) for s in segments]}

    configs = [c for c in CONFIGS if not (args.fake_model and c[2] == "app")]
    from audio_preprocess import fill_digital_silence
    zero_share = float((abs(audio) < 1e-5).mean())
    if zero_share > 0.02:
        print(f"Note: {zero_share * 100:.0f}% of this recording is exact digital silence — the microphone "
              "or Windows is gating the signal between words (see config L).\n")
    if args.only:
        wanted = {x.strip().upper() for x in args.only.split(",")}
        configs = [c for c in configs if c[0].split()[0] in wanted]

    results, report = [], []
    for name, cleanup, hint, beam in configs:
        kwargs = dict(language="ja", beam_size=beam, vad_filter=bool(settings.get("vad_enabled", True)),
                      condition_on_previous_text=False)
        if hint == "list":
            kwargs.update(initial_prompt=word_prompt, hotwords=word_prompt)
        elif hint == "style":
            kwargs.update(initial_prompt=STYLE_PROMPT)
        elif hint == "style+hotwords":
            kwargs.update(initial_prompt=STYLE_PROMPT, hotwords=word_prompt)
        started = time.perf_counter()
        texts = []
        if hint == "app":
            app_hint = app_style_hint()
            tr.fill_silence = cleanup == "app+fill"
            for chunk in segments:
                texts.append(tr.transcribe(chunk, vocabulary_hint=vocabulary_hint(), style_hint=app_hint))
            tr.fill_silence = False
        else:
            for chunk in cleaned[cleanup]:
                segs, _info = model.transcribe(chunk, **kwargs)
                texts.append("".join(s.text.strip() for s in segs).strip())
        seconds = time.perf_counter() - started
        cer = char_errors(reference, "".join(texts))
        if args.reference:
            # Field scores belong to the field-test record only.
            right, wrong = None, []
            fields_text = ""
        else:
            right, wrong = score_fields(texts)
            fields_text = f"   fields right {right}/8"
        results.append((name, cer, right, seconds, wrong))
        print(f"{name}\n    characters wrong {cer * 100:5.1f}%{fields_text}   {seconds:4.1f} s"
              + (f"   wrong: {', '.join(wrong)}" if wrong else ""))
        report.append(f"== {name}\ncharacters wrong {cer * 100:.1f}%{fields_text}  {seconds:.1f}s  "
                      f"wrong: {', '.join(wrong) or '-'}\n" + "\n".join(texts) + "\n")

    best = min(results, key=lambda r: (-(r[2] or 0), r[1]))
    print(f"\nBest: {best[0]}")
    print("Summary (copy these lines back):")
    for name, cer, right, seconds, wrong in results:
        fields = f"  fields={right}/8" if right is not None else ""
        print(f"  {name.split()[0]}  cer={cer * 100:.1f}%{fields}  time={seconds:.1f}s")

    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "accuracy_results.txt")
    with open(out, "w", encoding="utf-8") as f:
        f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M}  {os.path.basename(audio_path)}  {model_size} on {device}\n")
        f.write(f"sentence hint used: {STYLE_PROMPT}\nword hint used: {word_prompt}\n")
        if not args.fake_model:
            f.write(f"app's own sentence hint (K): {app_style_hint()}\n")
        f.write("\n")
        f.write("\n".join(report))
    print(f"\nAll transcriptions: {out}")


if __name__ == "__main__":
    main_()
