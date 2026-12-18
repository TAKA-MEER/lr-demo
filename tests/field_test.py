# -*- coding: utf-8 -*-
"""
tests/field_test.py

Regression check built from a real field test: one 48-second inspection
record, spoken as ordinary sentences at a noisy site, transcribed by six
Whisper model sizes. Each transcript below is exactly what that model
produced, mistakes and all.

Every transcript is fed through the app's real parsing and row logic
(main.App — the same code a push-to-talk clip or an imported recording
goes through) against a temporary workbook, and the resulting row is
compared with what the app is expected to store. No microphone, model or
window is needed, so this runs anywhere in a few seconds:

    python tests/field_test.py

Exit code 0 means everything passed. A [FAIL] line means a change to the
parsing code altered what gets written to the sheet for real-world input
— either a regression, or an intended improvement (in which case update
the expectation here).

It also checks how the speech model is started — which processor, how
many threads, which model file — using a stand-in for the model itself.

What this does NOT cover: speech recognition itself, audio cleanup, the
recording splitter, the GUI, and anything that needs a real GPU.
"""

import datetime
import importlib.util
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import types

sys.dont_write_bytecode = True
PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_DIR)

try:  # a console that can't show some characters shouldn't fail the run
    sys.stdout.reconfigure(errors="backslashreplace")
except Exception:
    pass


# The GUI toolkit and the audio stack are replaced with empty stand-ins:
# only the parsing and spreadsheet code is exercised here, and this way
# the check behaves the same on a machine with no display or sound card.
class _Stub(types.ModuleType):
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return type(name, (), {})


for _name in [
    "tkinter", "tkinter.ttk", "tkinter.filedialog", "tkinter.messagebox",
    "tkinter.simpledialog", "tkinter.font", "sv_ttk", "sounddevice", "keyboard",
    "recorder", "transcriber", "audio_preprocess", "audio_file_loader", "audio_segmenter",
]:
    sys.modules[_name] = _Stub(_name)



class FakeWhisperModel:
    """Stands in for faster_whisper.WhisperModel: records how it was
    started and can be told to fail on the GPU."""

    created = []         # one dict of keyword arguments per model started
    fail_on_gpu = ()     # compute types that should fail to start on the GPU

    def __init__(self, model_name, **kwargs):
        if kwargs.get("device") == "cuda" and kwargs.get("compute_type") in FakeWhisperModel.fail_on_gpu:
            raise RuntimeError("CUDA failed with error out of memory")
        self.transcribed = 0
        FakeWhisperModel.created.append(dict(kwargs, model=model_name, instance=self))

    def transcribe(self, audio, **kwargs):
        self.transcribed += 1
        self.last_kwargs = kwargs
        return iter(()), None


sys.modules["faster_whisper"] = _Stub("faster_whisper")
sys.modules["faster_whisper"].WhisperModel = FakeWhisperModel

import openpyxl  # noqa: E402
import main  # noqa: E402

# Settings the app remembers by column names go to a scratch file here,
# so the user's own (in the app folder) never change what a test sees.
main.COLUMN_SETTINGS_PATH = os.path.join(tempfile.mkdtemp(prefix="field_test_settings_"), "column_settings.json")
import compute_device  # noqa: E402

# The real transcriber.py (the name "transcriber" itself is a stand-in
# above, so that main doesn't pull in the audio stack).
_spec = importlib.util.spec_from_file_location("real_transcriber", os.path.join(PROJECT_DIR, "transcriber.py"))
real_transcriber = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(real_transcriber)

# Log lines are recorded by message key ("matched_row_by_number") rather
# than as translated sentences, so rewording a message doesn't break this.
main.t = lambda key, **kwargs: key


# ---------------------------------------------------------------- data

SCRIPT = (
    "記録を開始します。本日の日付は、2026年10月5日。対象の製造番号は、TR-90524です。"
    "測定結果を報告します。まず、巻線抵抗は100です。続いて、絶縁抵抗も100です。"
    "変圧比は5000で、極性は減極性であることを確認しました。耐電圧試験を問題なくクリアし、"
    "励磁電流も安定しています。損失は基準値以下に収まっており、定格負荷時の温度上昇も"
    "許容範囲内でした。したがって、最終的な判定は『合格』とします。最後に備考として、"
    "外装に微小なかすり傷がありますが、性能には全く影響ありません。記録を終了します。"
)
LARGE_V3 = (
    "記録を開始します。本日の日付は、2026年10月5日、最小の製造番号は、DR90524です。"
    "測定結果を報告します。まず、巻線抵抗は100です。続いて、絶縁抵抗も100です。"
    "変圧比は5000で、極性は減極性であることを確認します。耐電圧試験を問題なくクリアし、"
    "励磁電流も安定しています損失は基準値以下に収まっており、計画付加時の温度上昇も"
    "許容範囲内でしたしたがって、最終的な判定は合格とします最後に備考として、"
    "外装に微小なパスリキスがありますが、性能には全く影響ありません記録を終了します"
)
MEDIUM = (
    "記録を開始します。本日の日付は、2026年10月1日、対象の製造番号はER90524です。"
    "特定結果を報告します。まず、巻線抵抗は100です。続いて、絶縁抵抗も100です。"
    "変圧比は5000で、極性は原極性であることを確認しました。耐電圧試験を問題なくクリアし、"
    "麗児電流も安定しています。損失は基準値以下におさませおり、計画不可時の温度上昇も"
    "許容範囲内でした。従って、最終的な判定は合格とします。最後に利口として、"
    "外装に理想な擦り傷がありますが、性能には全く影響ありません。記録を終了します。"
)
SMALL = (
    "広告を開始します。本日の日付は、2020年10月1日、会場の製造番号は、ER10504で、"
    "特定結果を広告します。まず、巻線抵抗は100です。続いて、絶縁抵抗も100です。"
    "変圧比は5000で、特定は減極性であることを確認します。耐電圧試験を問題なくクリア"
    "計測値の温度上昇を両範囲内でした。従って、最終的な判定は合格とします。"
    "最後にリコートして、外装に微笑なパスリキスがありますが、性能には全く冷却ありません。"
    "記録を終了します。"
)
BASE = (
    "記録を開始します。本日の日付は、2016年10月1日、最初の製造番号は、ir、10.524で、"
    "特定結果を報告します。まず、巻線抵抗は100です。ついて、絶縁抵抗、失縁抵抗、"
    "変圧比は5000で、特定は減極性であると、耐電圧試験を問題なく計画副立場の判断症状を"
    "両判にないでした。下がって、最終的な犯定は合格をします。最後に見交として、"
    "外側に理想なパスリフィスがありますが、性能には全く例行ありません、広告を終了します。"
)
TINY = (
    "経済、次の行長も、両判にないですが、スタガって、最終的な反県は、大学を押します。"
    "最後にに行として、ライトを日々上なパスリキスがありますが、専用には全く冷凍ありません、"
    "色更終了し、"
)

# The sheet the field test was aimed at. 耐電圧試験 / 励磁電流 / 損失 /
# 温度上昇 are number columns, and the script only describes them in
# words ("問題なくクリア"), so they are expected to stay empty.
COLUMNS = [
    "日付", "製造番号", "巻線抵抗(Ω)", "絶縁抵抗(MΩ)", "変圧比", "極性",
    "耐電圧試験", "励磁電流(A)", "損失(W)", "温度上昇(℃)", "判定", "備考",
]
ID_COLUMNS = ["日付", "製造番号"]
TEXT_COLUMNS = ["極性", "判定", "備考"]
EXPECTED_VALUES = {"極性": ["減極性", "加極性"], "判定": ["合格", "不合格", "要再検査"]}

OCT5 = datetime.date(2026, 10, 5)
REMARK = "外装に微小なかすり傷がありますが、性能には全く影響ありません"


# ------------------------------------------------------------- harness

class Dialogs:
    """Stands in for the yes/no popups; answers them from a script."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.asked = []

    def askyesno(self, title, body):
        self.asked.append(title)
        return self.answers.pop(0)


class Session:
    """A real main.App (minus its window) on a temporary workbook."""

    def __init__(self, existing_rows=()):
        self.tmpdir = tempfile.mkdtemp(prefix="field_test_")
        path = os.path.join(self.tmpdir, "sheet.xlsx")
        wb = openpyxl.Workbook()
        ws = wb.active
        for col, name in enumerate(COLUMNS, start=1):
            ws.cell(row=1, column=col, value=name)
        for r, row in enumerate(existing_rows, start=2):
            for name, value in row.items():
                ws.cell(row=r, column=COLUMNS.index(name) + 1, value=value)
        wb.save(path)

        app = main.App.__new__(main.App)  # no window: skip __init__
        app.excel = main.ExcelManager(path)
        app.aliases, app.hotkey, _k, _t, _e, _r, _found = main.load_config(path, app.excel.headers.keys())
        app.excel.key_columns = list(ID_COLUMNS)
        app.excel.text_columns = list(TEXT_COLUMNS)
        app.alias_map = main.build_alias_map(app.aliases)
        app.expected_values = {k: list(v) for k, v in EXPECTED_VALUES.items()}
        app.expected_ranges = {}
        app.event_queue = queue.Queue()
        app._voice_created_row = None
        app._pending_ids = []
        self.logs = []
        app._log = self.logs.append
        app._refresh_grid = lambda: None
        self.app = app

    def say(self, *utterances, live_answers=None):
        """Feeds utterances through the app. By default it behaves like a
        recording import (no popups); pass live_answers=[True, False, ...]
        to behave like live push-to-talk and answer the popups in turn."""
        dialogs = Dialogs(live_answers or [])
        main.messagebox = dialogs
        for text in utterances:
            for kind, payload in self.app._handle_transcript(text, log_transcript=False) or []:
                if kind == "command":
                    self.app._next_row() if payload == "next_row" else self.app._undo()
                else:
                    self.app._apply_fields(payload, auto_confirm_new_row=live_answers is None)
        return dialogs

    def rows(self):
        """{row_number: {column: value}} for every non-empty row."""
        headers, grid = self.app.excel.get_grid()
        result = {}
        for row_number, values in grid:
            filled = {h: _plain(v) for h, v in zip(headers, values) if v not in (None, "")}
            if filled:
                result[row_number] = filled
        return result

    def close(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)


def _plain(value):
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def sentences(text):
    """The transcript cut at every 。 — roughly what the recording
    splitter produces when the speaker pauses between sentences."""
    return [s for s in text.replace("。", "。\n").split("\n") if s.strip()]


_results = []


def check(name, got, expected):
    ok = got == expected
    _results.append(ok)
    print(f"[{'OK' if ok else 'FAIL'}] {name}")
    if not ok:
        print(f"         expected: {expected!r}")
        print(f"         got:      {got!r}")


def check_logged(name, logs, *keys, absent=()):
    missing = [k for k in keys if k not in logs]
    unwanted = [k for k in absent if k in logs]
    ok = not missing and not unwanted
    _results.append(ok)
    print(f"[{'OK' if ok else 'FAIL'}] {name}")
    if missing:
        print(f"         expected these log messages but didn't get them: {missing}")
    if unwanted:
        print(f"         got log messages that should not appear: {unwanted}")


# ------------------------------------------------- the field transcripts

def test_transcripts():
    print("--- field transcripts, each as one utterance ---")
    measured = {"巻線抵抗(Ω)": 100, "絶縁抵抗(MΩ)": 100, "変圧比": 5000}

    s = Session()
    s.say(SCRIPT)
    perfect = dict(measured, **{"日付": OCT5, "製造番号": "TR-90524", "極性": "減極性",
                                "判定": "合格", "備考": REMARK})
    check("script (a perfect transcription): every spoken value stored correctly", s.rows(), {2: perfect})
    check_logged("script: nothing flagged for review", s.logs,
                 absent=["no_expected_match", "fuzzy_match_used", "unassigned_text",
                         "command_phrase_ignored", "id_prefix_differs"])
    s.close()

    s = Session()
    s.say(LARGE_V3)
    check("large-v3: all values stored; serial letters and one word are as Whisper heard them", s.rows(), {
        2: dict(measured, **{"日付": OCT5, "製造番号": "DR90524", "極性": "減極性", "判定": "合格",
                             "備考": "外装に微小なパスリキスがありますが、性能には全く影響ありません"}),
    })
    s.close()

    s = Session()
    s.say(MEDIUM)
    check("medium: ambiguous 原極性 is not turned into a valid polarity", s.rows(), {
        2: dict(measured, **{"日付": datetime.date(2026, 10, 1), "製造番号": "ER90524",
                             "極性": "原極性であることを確認しました", "判定": "合格"}),
    })
    check_logged("medium: polarity, recovered keyword and the lost remark are all flagged", s.logs,
                 "no_expected_match", "fuzzy_match_used", "unassigned_text")
    s.close()

    s = Session()
    s.say(SMALL)
    check("small: 減極性 found although its keyword was misheard as 特定", s.rows(), {
        2: dict(measured, **{"日付": datetime.date(2020, 10, 1), "製造番号": "ER10504",
                             "極性": "減極性", "判定": "合格"}),
    })
    check_logged("small: wrong year and the lost remark are flagged", s.logs,
                 "expected_value_at_keyword", "date_far_from_today", "unassigned_text")
    s.close()

    s = Session()
    s.say(BASE)
    check("base: 判定 recovered from 犯定, 極性 from inside 減極性", s.rows(), {
        2: {"日付": datetime.date(2016, 10, 1), "製造番号": 10.524, "巻線抵抗(Ω)": 100,
            "変圧比": 5000, "極性": "減極性", "判定": "合格"},
    })
    check_logged("base: recovered keyword and wrong year are flagged", s.logs,
                 "fuzzy_match_used", "date_far_from_today")
    s.close()

    s = Session()
    s.say(TINY)
    check("tiny: garbled text writes nothing at all", s.rows(), {})
    check("tiny: the stray 次の行 does not move to a new row", s.app.excel.current_row, 2)
    check_logged("tiny: says the phrase was ignored and nothing was recognized", s.logs,
                 "command_phrase_ignored", "no_keyword_heard", absent=["moved_to_new_row"])
    s.close()

    print("--- the same script, one sentence per utterance ---")
    s = Session()
    s.say(*sentences(SCRIPT))
    check("date and serial said in separate sentences still make ONE row", s.rows(), {2: perfect})
    check_logged("the serial is added to the row the date started", s.logs, "added_id_to_new_row")
    s.close()


# ------------------------------------------------------------ row logic

def test_rows():
    print("--- finding the right row ---")
    sheet = [{"日付": OCT5, "製造番号": "TR-90523"},
             {"日付": OCT5, "製造番号": "TR-90524"},
             {"日付": OCT5, "製造番号": "TR-90525"}]

    s = Session(sheet)
    s.say(LARGE_V3)
    rows = s.rows()
    check("import: DR90524 heard, TR-90524 in the sheet -> that row is filled, no new row",
          (sorted(rows), rows[3].get("製造番号"), rows[3].get("判定"), rows[3].get("変圧比")),
          ([2, 3, 4], "TR-90524", "合格", 5000))
    check_logged("import: the digits-only match is logged", s.logs, "matched_row_by_number",
                 absent=["created_new_row"])
    s.close()

    s = Session(sheet)
    dialogs = s.say("製造番号はDR90524です。巻線抵抗は100です。", live_answers=[True])
    check("live: popup offers the row with the same digits; Yes uses it",
          (dialogs.asked, s.rows()[3].get("巻線抵抗(Ω)"), sorted(s.rows())),
          (["loose_row_confirm_title"], 100, [2, 3, 4]))
    s.close()

    s = Session(sheet)
    dialogs = s.say("製造番号はDR90524です。巻線抵抗は100です。", live_answers=[False, True])
    check("live: No to that row, Yes to a new one -> new row directly below the data",
          (dialogs.asked, s.rows().get(5)),
          (["loose_row_confirm_title", "new_row_confirm_title"], {"製造番号": "DR90524", "巻線抵抗(Ω)": 100}))
    check_logged("live: the odd prefix on the new row is flagged", s.logs, "id_prefix_differs")
    s.close()

    s = Session(sheet + [{"日付": OCT5, "製造番号": "AB-90524"}])
    s.say("製造番号はDR90524です。判定は合格です。")
    check("two rows share those digits -> no guessing, a new row is created",
          s.rows().get(6), {"製造番号": "DR90524", "判定": "合格"})
    s.close()

    s = Session(sheet)
    s.say("製造番号はTR90524です。判定は合格です。")
    check("TR90524 finds TR-90524 (hyphen and case don't matter)", s.rows()[3].get("判定"), "合格")
    check_logged("...as an ordinary exact match", s.logs, "matched_row", absent=["matched_row_by_number"])
    s.close()

    s = Session(sheet)
    s.say("製造番号は90524です。判定は不合格です。")
    check("digits alone find the row too", s.rows()[3].get("判定"), "不合格")
    s.close()

    s = Session()
    s.say("日付は2026年10月5日。", "製造番号はTR-90524です。", "巻線抵抗は100です。", "次の行へ",
          "日付は2026年10月5日。", "製造番号はTR-90525です。", "巻線抵抗は200")
    check("two records on the same date, IDs spoken one per clip", s.rows(), {
        2: {"日付": OCT5, "製造番号": "TR-90524", "巻線抵抗(Ω)": 100},
        3: {"日付": OCT5, "製造番号": "TR-90525", "巻線抵抗(Ω)": 200},
    })
    s.close()

    s = Session()
    s.say("製造番号はTR-90524です。", "製造番号はTR-90525です。")
    check("a second value for the SAME ID column starts a second row", s.rows(),
          {2: {"製造番号": "TR-90524"}, 3: {"製造番号": "TR-90525"}})
    s.close()


# ----------------------------------------------- commands and numbers

def test_commands_and_numbers():
    print("--- voice commands inside longer speech ---")
    s = Session()
    s.say("巻線抵抗は100です。次の行へ。巻線抵抗は200です。")
    check("values, 次の行へ, more values -> two rows, nothing dropped", s.rows(),
          {2: {"巻線抵抗(Ω)": 100}, 3: {"巻線抵抗(Ω)": 200}})
    s.close()

    s = Session()
    s.say("巻線抵抗は100です。", "次の行へ", "巻線抵抗は200です。取り消して")
    check("取り消して at the end of a clip undoes the value just said", s.rows(), {2: {"巻線抵抗(Ω)": 100}})
    s.close()

    s = Session()
    s.say("巻線抵抗は100です。備考は次の行程に進む前に再確認が必要です")
    check("次の行 inside 次の行程 is part of the remark, not a command", s.rows(),
          {2: {"巻線抵抗(Ω)": 100, "備考": "次の行程に進む前に再確認が必要です"}})
    s.close()

    print("--- a whole session in one breath (second field test) ---")
    # What Whisper wrote for the second field test, read with no long
    # pauses, so the app received it as ONE entry: three units, 次の行へ
    # written as 「次の下りへ」, 励磁電流 as 「冷磁電流」, a remark that names
    # two measurements, and a correction with 取り消して.
    heard = ("記録を開始します。本日の日付は2026年10月19日です。製造番号はTR-90525です。巻線抵抗は0.452Ωです。"
             "絶縁抵抗は2000MΩ、変圧比は31.43です。極性は減極性、耐電圧試験は22kV、1分間で異常ありません。"
             "冷磁電流は0.82Aです。損失は1250W、温度上昇は45℃でした。判定は合格です。備考、特になし、次の下りへ、"
             "続いて、製造番号TR90526の測定結果を報告します。まず、巻線抵抗は0.448、絶縁抵抗は1800MΩでした"
             "変圧比は31.42で、極性は減極性であることを確認しました耐電圧試験は22kVで問題なくクリアし、"
             "励磁電流は0.79Aです損失は1190W、定格負荷時の温度上昇は47℃で、許容範囲内でした判定は合格とします"
             "備考として、銘板の文字が一部かすれていますが、読み取りに支障はありません次の下りへ、製造番号はTR90527、"
             "えーと、巻線抵抗は0.521です取り消して、巻線抵抗は0.512です絶縁抵抗は850メガオームです変圧比は31.45、"
             "極性は過極性でした耐電圧試験は22キロボルトで異常なし、励磁電流は1.35アンペアとやや高めです。"
             "損失は1480W、温度上昇は58度で、基準を超えています。判定は要再検査とします。備考として、"
             "励磁電流と温度上昇が基準値を超えているため、再測定が必要です。記録を終了します。")
    s = Session()
    s.app._next_row = lambda: (s.app.excel.next_row(), setattr(s.app, "_pending_ids", []))
    s.app._undo = lambda: s.app.excel.undo_last()
    s.say(heard)
    check("three units in one entry become three rows, each with its own values", s.rows(), {
        2: {"日付": datetime.date(2026, 10, 19), "製造番号": "TR-90525", "巻線抵抗(Ω)": 0.452,
            "絶縁抵抗(MΩ)": 2000, "変圧比": 31.43, "極性": "減極性", "耐電圧試験": 22, "励磁電流(A)": 0.82,
            "損失(W)": 1250, "温度上昇(℃)": 45, "判定": "合格", "備考": "特になし"},
        3: {"製造番号": "TR90526", "巻線抵抗(Ω)": 0.448, "絶縁抵抗(MΩ)": 1800, "変圧比": 31.42, "極性": "減極性",
            "耐電圧試験": 22, "励磁電流(A)": 0.79, "損失(W)": 1190, "温度上昇(℃)": 47, "判定": "合格",
            "備考": "銘板の文字が一部かすれていますが、読み取りに支障はありません"},
        4: {"製造番号": "TR90527", "巻線抵抗(Ω)": 0.512, "絶縁抵抗(MΩ)": 850, "変圧比": 31.45, "極性": "加極性",
            "耐電圧試験": 22, "励磁電流(A)": 1.35, "損失(W)": 1480, "温度上昇(℃)": 58, "判定": "要再検査",
            "備考": "励磁電流と温度上昇が基準値を超えているため、再測定が必要です"},
    })
    s.close()

    s = Session()
    s.say("製造番号はTR-90525、いや、TR-90526です。巻線抵抗は0.45です。")
    check("an ID corrected before any value is given just replaces it (no extra row)",
          s.rows(), {2: {"製造番号": "TR-90526", "巻線抵抗(Ω)": 0.45}})
    s.close()

    # Sheet set up with only the date as an ID column (serial as a plain
    # number, measurements as text) — the third field test's setup.
    s = Session()
    s.app.excel.key_columns = ["日付"]
    s.say("本日の日付は2026年10月19日です。製造番号は90525です。巻線抵抗は0.452です。絶縁抵抗は2000。"
          "判定は合格です。備考、特になし、次のくだりへ。続いて、製造番号90526の結果です。巻線抵抗は0.448、"
          "絶縁抵抗は1800でした。変圧比は31.42です。判定は合格とします。巻線抵抗は0.5です。絶縁抵抗は850です。"
          "判定は要再検査とします。")
    check("without a serial ID column, a repeating set of columns still starts new rows "
          "(and 「次のくだりへ」 is next row)",
          [(r.get("製造番号"), r.get("巻線抵抗(Ω)"), r.get("判定")) for r in s.rows().values()],
          [(90525, 0.452, "合格"), (90526, 0.448, "合格"), (None, 0.5, "要再検査")])
    s.close()

    s = Session()
    check("an echo of the recognition hint is recognized as one (first live session)",
          [s.app._looks_like_hint_echo(text) for text in
           ("損失は基準値以下のいずれかです。", "判定は合格です。", "製造番号はTR-90525です。")],
          [True, False, False])
    s.close()

    s = Session()
    s.say("巻線抵抗は0.45、じゃなくて0.46です。判定は不合格、いや、合格です。")
    check("a number or a fixed value corrected mid-sentence takes the corrected one",
          s.rows(), {2: {"巻線抵抗(Ω)": 0.46, "判定": "合格"}})
    s.close()

    s = Session()
    s.say("備考は傷あり、判定は合格です。")
    check("a keyword followed by its value still ends a remark", s.rows(), {2: {"備考": "傷あり", "判定": "合格"}})
    s.close()

    # Fourth field test (import of the read-aloud script): 製造番号 is the
    # only ID column and 日付 a plain column. Whisper lost 「励磁電流…判定は」
    # of the first unit, and wrote 「えーと」 after the third serial as 「Aと」.
    fourth = ("記録を開始します。本日の日付は2026年10月19日です。製造番号はTR90525です。巻線抵抗は0.452Ωです。"
              "絶縁抵抗は2000MΩ。変圧比は31.43です。極性は減極性。耐電圧試験は22kV。1分間で異常ありません。"
              "合格です。備考、特になし、続いて、製造番号TR90526の測定結果を報告します。まず巻線抵抗は0.448、"
              "絶縁抵抗は1800MΩでした。変圧比は31.42で、極性は減極性であることを確認しました。"
              "耐電圧試験は22kVで問題なくクリアし、励磁電流は0.79Aです損失は1190W、計画負荷時の温度上昇は47℃で、"
              "都用範囲内でした判定は合格とします備考として、名番の文字が一部かすれていますが、読み取りに支障は"
              "ありません製造番号はDR90527Aと、巻線抵抗は0.521です取り消して、巻線抵抗は0.512です"
              "絶縁抵抗は850メガオームです変圧比は31.45、極性は加極性でした判定は要再検査とします。")
    expected = [
        (datetime.date(2026, 10, 19), "TR90525", 0.452, "合格", "特になし"),
        (None, "TR90526", 0.448, "合格", "名番の文字が一部かすれていますが、読み取りに支障はありません"),
        (None, "DR90527", 0.512, "要再検査", None),
    ]
    summary = lambda s: [(r.get("日付"), r.get("製造番号"), r.get("巻線抵抗(Ω)"), r.get("判定"), r.get("備考"))
                         for r in s.rows().values()]
    pieces = {
        "one piece": [fourth],
        "cut at pauses": re.sub(r"(合格です。|報告します。|確認しました。|範囲内でした|取り消して、)", r"\1|", fourth).split("|"),
        "one sentence per piece": re.sub(r"(。|です(?!。))", r"\1|", fourth).split("|"),
    }
    for name, texts in pieces.items():
        s = Session()
        s.app.excel.key_columns = ["製造番号"]
        s.app._next_row = lambda: (s.app.excel.next_row(), setattr(s.app, "_pending_ids", []))
        s.app._undo = lambda: s.app.excel.undo_last()
        s.say(*texts)
        check(f"fourth field test, {name}: date stored as a date, a lone 「合格です」 is 判定, "
              "values before the next serial stay on their unit, 「Aと」 is not part of the serial",
              summary(s), expected)
        s.close()

    # Fifth field test (live session, external microphone), entry by
    # entry as the session cut it: 「次の下へ」 with the り lost, and the
    # last entry cut after 「…超えているため、」 by the 30 s limit.
    entries = [
        "記録を開始します。本日の日付は2026年10月19日です。製造番号はTR90525です。巻線抵抗は0.452Ωです。"
        "絶縁抵抗は2000Ω。変圧比は31.43です。極性は減極性。耐電圧試験は22kV。",
        "1分間で異常はありません。励磁電流は0.82アンテアです。損失は1250ワット。温度上昇は45度でした。"
        "判定は合格です。備考、特になし。次の下へ。続いて、製造番号TR90526の測定結果を報告します。まず巻線抵抗は0.448",
        "絶縁抵抗は1800MΩでした。変圧比は31.42で、極性は減極性であることを確認しました。",
        "製造番号はTR90527、えーと、巻線抵抗は0.521です。取り消して、巻線抵抗は0.512です。",
        "判定は要再検査とします。備考として、励磁電流と温度上昇が基準値を超えているため、",
        "再測定が必要です。記録を終了します。",
    ]
    s = Session()
    s.app.excel.key_columns = ["製造番号"]
    s.app._next_row = lambda: (s.app.excel.next_row(), setattr(s.app, "_pending_ids", []))
    s.app._undo = lambda: s.app.excel.undo_last()
    s.say(*entries)
    check("fifth field test: 「次の下へ」 is next row (not part of the remark), and a remark cut off "
          "at the end of an entry is finished by the next one",
          [(r.get("製造番号"), r.get("励磁電流(A)"), r.get("巻線抵抗(Ω)"), r.get("備考")) for r in s.rows().values()],
          [("TR90525", 0.82, 0.452, "特になし"), ("TR90526", None, 0.448, None),
           ("TR90527", None, 0.512, "励磁電流と温度上昇が基準値を超えているため、再測定が必要です")])
    s.close()

    # Import of the fifth test's recording: the cut fell between 「TR」 and
    # its number. The date before the serial belongs to the new unit, not
    # to the row we were on.
    s = Session()
    s.app.excel.key_columns = ["製造番号"]
    s.say("製造番号はTR90001です。巻線抵抗は1です。",
          "本日の日付は2026年10月19日です。製造番号はTR。",
          "90525です。巻線抵抗は0.452Ωです。判定は合格です。")
    check("serial letters at the end of one entry and its number at the start of the next make one "
          "serial; the date said before it goes on the new row",
          [(r.get("日付"), r.get("製造番号"), r.get("巻線抵抗(Ω)"), r.get("判定")) for r in s.rows().values()],
          [(None, "TR90001", 1, None), (datetime.date(2026, 10, 19), "TR90525", 0.452, "合格")])
    s.close()

    # Sixth test: the fifth test's recording imported, cut where it paused
    # — after 「DR」, after 「備考、」, inside 「支障を|ありません」 (the 28 s
    # limit) — with TR set as 製造番号's expected value.
    pieces = [
        "記録を開始します。本日の日付は2026年10月19日です。製造番号はDR。",
        "90525です。巻線抵抗は0.452Ωです。絶縁抵抗は2000MΩ。変圧比は31.43です。判定は合格です。備考、",
        "特になし。次の行へ。続いて、製造番号DR90526の測定結果を報告します。まず巻線抵抗は0.448、",
        "判定は合格とします備考として、名番の文字が一部かすれていますが、読み取りに支障を",
        "ありません。次の行へ。製造番号は90527、えーと、巻線抵抗は0.521です。取り消して、巻線抵抗は0.512です。",
        "判定は要再検査とします。備考として、励磁電流と温度上昇が基準値を超えているため、",
        "えーと、再測定が必要です。記録を終了します。",
    ]
    s = Session()
    s.app.excel.key_columns = ["製造番号"]
    s.app.expected_values["製造番号"] = ["TR"]
    s.app._next_row = lambda: (s.app.excel.next_row(), setattr(s.app, "_pending_ids", []))
    s.app._undo = lambda: s.app.excel.undo_last()
    s.say(*pieces)
    check("sixth field test: serial letters set to TR fix DR and a bare number; a remark whose words "
          "start the next piece (after 「備考、」, mid-sentence, after 「、」) is completed",
          [(r.get("製造番号"), r.get("巻線抵抗(Ω)"), r.get("判定"), r.get("備考")) for r in s.rows().values()],
          [("TR90525", 0.452, "合格", "特になし"),
           ("TR90526", 0.448, "合格", "名番の文字が一部かすれていますが、読み取りに支障をありません"),
           ("TR90527", 0.512, "要再検査", "励磁電流と温度上昇が基準値を超えているため、再測定が必要です")])
    check("sixth field test: the hint names the serial with the set letters, not the misheard ones",
          "製造番号はTR90527です。" in (s.app._style_hint() or ""), True)
    s.close()

    # Seventh test: the same recording imported again, transcribed almost
    # perfectly — 「…判定は合格です。備考。」 then 「特になし。次の下りへ。…」.
    s = Session()
    s.app.excel.key_columns = ["製造番号"]
    s.app.expected_values["製造番号"] = ["TR-"]
    s.app._next_row = lambda: (s.app.excel.next_row(), setattr(s.app, "_pending_ids", []))
    s.app._undo = lambda: s.app.excel.undo_last()
    s.say("記録を開始します。本日の日付は2026年10月19日です。製造番号はTR-。",
          "90525です。巻線抵抗は0.452Ωです。判定は合格です。備考。",
          "特になし。次の下りへ。続いて、製造番号TR-90526の測定結果を報告します。まず、巻線抵抗は0.448。")
    check("seventh field test: 「備考。」 with its words in the next piece; serial letters with a hyphen",
          [(r.get("製造番号"), r.get("巻線抵抗(Ω)"), r.get("判定"), r.get("備考")) for r in s.rows().values()],
          [("TR-90525", 0.452, "合格", "特になし"), ("TR-90526", 0.448, None, None)])
    s.close()

    # Eighth test (live session read by a native speaker, slowly): 「備考として、」
    # lost before unit 2's remark, and the first serial heard without its hyphen.
    s = Session()
    s.app.excel.key_columns = ["製造番号"]
    s.app.expected_values["製造番号"] = ["TR-"]
    s.app._next_row = lambda: (s.app.excel.next_row(), setattr(s.app, "_pending_ids", []))
    s.app._undo = lambda: s.app.excel.undo_last()
    s.say("記録を開始します。本日の日付は2026年10月19日です。製造番号はTR90525です。巻線抵抗は0.452Ω、絶縁抵抗は2000Ω、変圧比は31.43です。",
          "極性は減極性、耐電圧試験は22kV、1分間で異常ありません。励磁電流は0.82Aです。損失は1250W、温度上昇は45℃でした。判定は合格です。備考、特になし。次の行へ。",
          "続いて、製造番号、TR-90526の測定結果を報告します。まず、巻線抵抗は0.448、絶縁抵抗は1800メガオームでした。",
          "変圧比は31.42で、極性は減極性であることを確認しました。耐電圧試験は22kVで問題なくクリアし、励磁電流は0.79Aです。"
          "損失は1190W、定格負荷時の温度上昇は47℃で許容範囲内でした。",
          "判定は合格とします。",
          "名版の文字が一部かすれていますが、読み取りに支障はありません。次の行へ。",
          "製造番号はTR-90527。えーと、巻線抵抗は0.521です。取り消して。",
          "1分間で異常ありません。")
    check("eighth field test: serial written the way 「TR-」 sets it; a keyword-less sentence after the "
          "unit's values is its remark, but not one said in the middle of a unit",
          [(r.get("製造番号"), r.get("判定"), r.get("備考")) for r in s.rows().values()],
          [("TR-90525", "合格", "特になし"),
           ("TR-90526", "合格", "名版の文字が一部かすれていますが、読み取りに支障はありません"),
           ("TR-90527", None, None)])
    s.close()

    # Two-person test: Whisper wrote the hint's 「励磁電流は1.42です」 (the
    # sheet's latest value) where 「備考、特になし」 was said.
    s = Session(existing_rows=[{"製造番号": "TR-90602", "励磁電流(A)": 1.42}])
    notes = s.app._preview_transcript("判定は合格です。励磁電流は1.42です。次の行へ。")[1]
    other = s.app._preview_transcript("判定は合格です。励磁電流は0.81です。")[1]
    check("a sentence that is word for word the hint's latest value is pointed out (not dropped)",
          ("hint_sentence_echo" in notes, "hint_sentence_echo" in other), (True, False))
    s.close()

    # A copy of the workbook (same columns) starts with the settings made
    # for the original, instead of none.
    folder = tempfile.mkdtemp(prefix="field_test_copy_")
    shared_settings, main.COLUMN_SETTINGS_PATH = main.COLUMN_SETTINGS_PATH, os.path.join(folder, "settings.json")
    original, copy = os.path.join(folder, "voice1.xlsx"), os.path.join(folder, "copy", "voice1.xlsx")
    os.makedirs(os.path.dirname(copy))
    main.save_config(original, {c: [c] for c in COLUMNS}, "`", ["製造番号"], ["極性", "判定", "備考"],
                     {"製造番号": ["TR"]}, {})
    _a, _h, keys, texts, expected, _r, found = main.load_config(copy, COLUMNS)
    check("a workbook with the same columns but no settings of its own gets the ones last saved",
          (keys, texts, expected, found), (["製造番号"], ["極性", "判定", "備考"], {"製造番号": ["TR"]}, ("copied", "voice1.xlsx")))
    _a, _h, keys, _t, _e, _r, found = main.load_config(os.path.join(folder, "other.xlsx"), ["A", "B"])
    check("a workbook with other columns does not", (keys, found), ([], False))
    main.COLUMN_SETTINGS_PATH = shared_settings
    shutil.rmtree(folder, ignore_errors=True)

    print("--- numbers ---")
    s = Session()
    s.say("絶縁抵抗は5,000です。変圧比は1万で、損失は問題ない点を確認しました")
    check("5,000 is 5000, 1万 is 10000, and 点 in a sentence is not a number", s.rows(),
          {2: {"絶縁抵抗(MΩ)": 5000, "変圧比": 10000}})
    s.close()


# ------------------------------------------- how the model is started

def _start(gpu=None, fail_on_gpu=(), **kwargs):
    """Starts a Transcriber against the fake model. `gpu` is what the
    GPU check should report: None (not consulted), or a
    (status, missing_libraries) pair."""
    FakeWhisperModel.created = []
    FakeWhisperModel.fail_on_gpu = fail_on_gpu
    consulted = []

    def fake_gpu_status():
        consulted.append(True)
        return gpu

    real_transcriber.gpu_status = fake_gpu_status
    transcriber = real_transcriber.Transcriber(**kwargs)
    started = [{k: v for k, v in c.items() if k != "instance"} for c in FakeWhisperModel.created]
    return transcriber, started, bool(consulted)


def test_model_startup():
    print("--- how the speech model is started ---")
    auto_threads = compute_device.default_cpu_threads()

    tr, started, consulted = _start(model_size="large-v3")
    check("default: CPU, int8, thread count chosen for this PC (not the engine's fixed 4)",
          (started, tr.device, tr.cpu_threads, tr.gpu_problem, consulted),
          ([{"model": "large-v3", "device": "cpu", "compute_type": "int8", "cpu_threads": auto_threads}],
           "cpu", auto_threads, None, False))

    tr, started, _ = _start(model_size="large-v3", cpu_threads=6)
    check("cpu_threads override is respected", started[0]["cpu_threads"], 6)

    tr, started, _ = _start(model_size="large-v3-turbo")
    check("large-v3-turbo is fetched from its repository on a faster-whisper that doesn't know the name",
          started[0]["model"], "mobiuslabsgmbh/faster-whisper-large-v3-turbo")

    tr, started, consulted = _start(model_size="large-v3", use_gpu=True, gpu=(compute_device.GPU_OK, []))
    check("GPU ready: model started on it in float16 and warmed up once",
          (started, tr.device, tr.gpu_problem, FakeWhisperModel.created[0]["instance"].transcribed),
          ([{"model": "large-v3", "device": "cuda", "compute_type": "float16"}], "cuda", None, 1))

    tr, started, _ = _start(model_size="large-v3", use_gpu=True, gpu=(compute_device.GPU_OK, []),
                            fail_on_gpu=("float16",))
    check("GPU short of memory in float16: int8_float16 is used instead",
          ([s["compute_type"] for s in started], tr.device), (["int8_float16"], "cuda"))

    tr, started, _ = _start(model_size="large-v3", use_gpu=True, gpu=(compute_device.GPU_OK, []),
                            fail_on_gpu=("float16", "int8_float16"))
    check("GPU fails to start: falls back to the CPU and keeps the reason",
          (started[-1]["device"], tr.device, tr.gpu_problem),
          ("cpu", "cpu", ("gpu_failed", "CUDA failed with error out of memory")))

    tr, started, _ = _start(model_size="large-v3", use_gpu=True, gpu=(compute_device.GPU_NONE, []))
    check("GPU asked for but there is none: CPU, GPU never touched",
          ([s["device"] for s in started], tr.gpu_problem), (["cpu"], ("gpu_none", "")))

    tr, started, _ = _start(model_size="large-v3", use_gpu=True,
                            gpu=(compute_device.GPU_LIBS_MISSING, ["cudnn_ops64_9.dll"]))
    check("GPU present but its libraries are missing: CPU, GPU never touched",
          ([s["device"] for s in started], tr.gpu_problem), (["cpu"], ("gpu_libs_missing", "cudnn_ops64_9.dll")))

    # How a clip is transcribed: hints and audio cleanup.
    cleaned_with = []
    real_clean = real_transcriber.clean_audio
    real_transcriber.clean_audio = lambda audio, sr, reduce_noise_enabled=True: (
        cleaned_with.append(reduce_noise_enabled) or audio)
    try:
        import numpy as np
        tr, _, _ = _start(model_size="large-v3")
        tr.transcribe(np.zeros(16000, dtype=np.float32), vocabulary_hint=["巻線抵抗", "備考"],
                      style_hint="製造番号はTR-90523です。")
        kwargs = tr.model.last_kwargs
        check("with a sentence hint: it is the prompt, and the word list goes in as hotwords",
              (kwargs.get("initial_prompt"), kwargs.get("hotwords")), ("製造番号はTR-90523です。", "巻線抵抗、備考"))
        tr.transcribe(np.zeros(16000, dtype=np.float32), vocabulary_hint=["巻線抵抗"])
        kwargs = tr.model.last_kwargs
        check("without one: the word list is both, as before",
              (kwargs.get("initial_prompt"), kwargs.get("hotwords")), ("巻線抵抗", "巻線抵抗"))
        check("spectral noise reduction is off by default (hum filter still runs)", cleaned_with[:2], [False, False])
        tr, _, _ = _start(model_size="large-v3", noise_reduction=True)
        tr.transcribe(np.zeros(16000, dtype=np.float32))
        check("...and can be switched back on", cleaned_with[-1], True)
    finally:
        real_transcriber.clean_audio = real_clean

    # The example sentence, built from the open sheet.
    s = Session([{"日付": datetime.date(2026, 10, 1), "製造番号": "TR-90523", "巻線抵抗(Ω)": 120.0,
                  "判定": "合格", "備考": "長い備考の文章"}])
    today = datetime.date.today()
    check("sentence hint: today's date, latest serial and numbers, valid values; free text by name only",
          s.app._style_hint(),
          f"本日の日付は{today.year}年{today.month}月{today.day}日。製造番号はTR-90523です。巻線抵抗は120です。"
          "極性は減極性、加極性のいずれかです。判定は合格、不合格、要再検査のいずれかです。"
          "絶縁抵抗、変圧比、耐電圧試験、励磁電流、損失、温度上昇、備考。次の行へ。")
    s.close()
    s = Session()
    check("on an empty sheet it still gives today's date and the valid values",
          s.app._style_hint().startswith(f"本日の日付は{today.year}年") and "減極性、加極性" in s.app._style_hint(), True)
    s.close()

    # What the app tells the user about it.
    def device_log(transcriber, gpus_visible):
        app = main.App.__new__(main.App)
        app.speech_settings = {"model_size": "large-v3"}
        app.transcriber = transcriber
        logs = []
        app._log = logs.append
        main.nvidia_gpu_count = lambda: gpus_visible
        app._log_model_device()
        return logs

    tr, _, _ = _start(model_size="large-v3")
    check("log: on CPU, no NVIDIA card", device_log(tr, 0), ["model_on_cpu"])
    check("log: on CPU, NVIDIA card available -> points to the GPU option", device_log(tr, 1),
          ["model_on_cpu", "gpu_available_hint"])
    tr, _, _ = _start(model_size="large-v3", use_gpu=True, gpu=(compute_device.GPU_LIBS_MISSING, ["x.dll"]))
    check("log: libraries missing -> says how to install them", device_log(tr, 1),
          ["model_on_cpu", "gpu_libs_missing"])
    tr, _, _ = _start(model_size="large-v3", use_gpu=True, gpu=(compute_device.GPU_OK, []))
    check("log: on GPU", device_log(tr, 1), ["model_on_gpu"])

    # The marker that lets the app recover if starting on the GPU kills it.
    tmpdir = tempfile.mkdtemp(prefix="field_test_")
    real_settings_path = main.APP_SETTINGS_PATH
    try:
        main.APP_SETTINGS_PATH = os.path.join(tmpdir, "app_settings.json")
        with open(main.APP_SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump({"model_size": "large-v3", "use_gpu": True}, f)
        main.App._mark_gpu_starting(True)
        during = main.load_app_settings()
        main.App._mark_gpu_starting(False)
        after = main.load_app_settings()
        check("gpu_starting marker is set while starting on the GPU and cleared afterwards",
              (during.get("gpu_starting"), after),
              (True, {"model_size": "large-v3", "use_gpu": True}))
    finally:
        main.APP_SETTINGS_PATH = real_settings_path
        shutil.rmtree(tmpdir, ignore_errors=True)


# --------------------------------------- when a model can't be loaded

def test_model_switch_failure():
    print("--- switching to a model that can't be downloaded ---")
    hub_error = RuntimeError(
        "The cached snapshot for 'mobiuslabsgmbh/faster-whisper-large-v3-turbo' (revision 'main') is "
        "incomplete: 1 file(s) are missing (model.bin). The Hub could not be reached "
        "(ConnectError: [Errno 11001] getaddrinfo failed)."
    )

    class WorkingModel:
        device, cpu_threads, gpu_problem = "cpu", 8, None

    def make_transcriber(fail_with=None):
        def factory(**kwargs):
            if fail_with is not None:
                raise fail_with
            return WorkingModel()
        return factory

    tmpdir = tempfile.mkdtemp(prefix="field_test_")
    real_settings_path, real_transcriber_class = main.APP_SETTINGS_PATH, main.Transcriber
    try:
        main.APP_SETTINGS_PATH = os.path.join(tmpdir, "app_settings.json")
        main.nvidia_gpu_count = lambda: 0
        app = main.App.__new__(main.App)
        app.logs = []
        app._log = app.logs.append
        app._set_status = lambda *args, **kwargs: None
        app._gpu_crashed_last_run = False
        app._loaded_speech_settings = None
        app.transcriber = None
        app.cpu_threads = None
        app.noise_reduction = False
        app.fill_silence = False

        working = {"model_size": "large-v3", "clean_audio": True, "vad_enabled": True, "use_gpu": False}
        app.speech_settings = dict(working)
        main.save_app_settings(dict(working, ui_language="ja"))
        main.Transcriber = make_transcriber()
        app._load_model()
        loaded = app.transcriber

        # What the Speech Settings dialog does: save the new choice, reload.
        wanted = dict(working, model_size="large-v3-turbo")
        app.speech_settings = dict(wanted)
        main.save_app_settings(dict(wanted, ui_language="ja"))
        app.logs.clear()
        main.Transcriber = make_transcriber(fail_with=hub_error)
        app._load_model()

        check("the download failure is explained, and the previous model kept",
              app.logs, ["model_download_failed", "model_kept_previous"])
        check("...the previous model is still the one in use", app.transcriber is loaded, True)
        check("...and the settings (in the app and on disk) point back at it",
              (app.speech_settings["model_size"], main.load_app_settings()),
              ("large-v3", dict(working, ui_language="ja")))

        app.logs.clear()
        main.Transcriber = make_transcriber(fail_with=ValueError("Invalid model size 'large-v9'"))
        app.speech_settings = dict(working, model_size="large-v9")
        app._load_model()
        check("any other loading error is shown as it is", app.logs, ["model_load_error", "model_kept_previous"])
    finally:
        main.APP_SETTINGS_PATH, main.Transcriber = real_settings_path, real_transcriber_class
        shutil.rmtree(tmpdir, ignore_errors=True)


# ------------------------------------------------------- window size

def test_window_size():
    print("--- window size ---")

    class FakeRoot:
        def __init__(self, state="normal"):
            self.geometry_set, self._state = None, state
        def winfo_screenwidth(self): return 2560
        def winfo_screenheight(self): return 1600
        def update_idletasks(self): pass
        def winfo_reqwidth(self): return 1210
        def winfo_reqheight(self): return 1020
        def winfo_width(self): return 1400
        def winfo_height(self): return 950
        def geometry(self, spec): self.geometry_set = spec
        def state(self): return self._state

    app = main.App.__new__(main.App)
    app.root = FakeRoot()
    app._set_initial_size({})
    check("first start: just big enough for the contents (not the old 1984x1458)", app.root.geometry_set, "1210x1020")
    app._set_initial_size({"window_size": [1500, 1000]})
    check("later starts: the size it was closed at", app.root.geometry_set, "1500x1000")
    app._set_initial_size({"window_size": [4000, 3000]})
    check("never larger than the screen", app.root.geometry_set, "2520x1480")
    app._set_initial_size({"window_size": "garbage"})
    check("a damaged saved size is ignored", app.root.geometry_set, "1210x1020")

    tmpdir = tempfile.mkdtemp(prefix="field_test_")
    real_settings_path = main.APP_SETTINGS_PATH
    try:
        main.APP_SETTINGS_PATH = os.path.join(tmpdir, "app_settings.json")
        main.save_app_settings({"ui_language": "ja"})
        app.root = FakeRoot()
        app._remember_window_size()
        check("closing saves the size", main.load_app_settings(), {"ui_language": "ja", "window_size": [1400, 950]})
        main.save_app_settings({"ui_language": "ja"})
        app.root = FakeRoot(state="zoomed")
        app._remember_window_size()
        check("...but not when maximized", main.load_app_settings(), {"ui_language": "ja"})
    finally:
        main.APP_SETTINGS_PATH = real_settings_path
        shutil.rmtree(tmpdir, ignore_errors=True)


# ------------------------------------------------- hands-free session

def test_session():
    print("--- hands-free session ---")
    import threading
    import time
    import numpy as np
    import session_recorder
    import session_review

    # A stand-in microphone: three bursts of "speech" separated by pauses.
    # A frame's first sample says whether it's speech; the stand-in
    # detector reads that.
    def frames(pattern):
        out = []
        for seconds, speech in pattern:
            for _ in range(int(seconds * 1000 / session_recorder.FRAME_MS)):
                out.append(np.full(session_recorder.FRAME, 1.0 if speech else 0.0, dtype=np.float32))
        return out

    class FakeMicrophone:
        def __init__(self, samplerate, channels, dtype, blocksize, callback, device=None):
            self.callback, self.device = callback, device
        def start(self):
            def play():
                for f in frames([(0.5, 0), (1.5, 1), (1.5, 0), (1.0, 1), (1.5, 0), (1.5, 1), (1.5, 0)]):
                    self.callback(f.reshape(-1, 1), session_recorder.FRAME, None, None)
            threading.Thread(target=play, daemon=True).start()
        def stop(self): pass
        def close(self): pass

    class TestSession(session_recorder.ListeningSession):
        def __init__(self, **kwargs):
            super().__init__(speech_prob=lambda f: 0.9 if f[0] > 0.5 else 0.05,
                             input_stream=FakeMicrophone, **kwargs)

    heard = ["製造番号はTR-90524です。巻線抵抗は100です", "えーと", "絶縁抵抗は200です。次の行へ"]

    class FakeTranscriber:
        def __init__(self, texts):
            self.texts = iter(texts)
        def transcribe_segments(self, audio, vocabulary_hint=None, style_hint=None, word_timestamps=False):
            # One sentence covering the whole entry (with word times: one
            # "word" per character, spread evenly over it).
            text, length = next(self.texts), len(audio) / 16000
            if not word_timestamps:
                return [(0.0, length, text)]
            step = length / len(text)
            return [(0.0, length, text, [(k * step, (k + 1) * step, ch) for k, ch in enumerate(text)])]

    class FakeButton:
        def __init__(self): self.options = {}
        def config(self, **kwargs): self.options.update(kwargs)

    reviews = []
    real_session_class, real_review_class = main.ListeningSession, main.ReviewWindow
    main.ListeningSession = TestSession
    main.ReviewWindow = lambda app, records, wav: reviews.append((list(records), wav))
    s = Session()
    app = s.app
    try:
        app.transcriber = FakeTranscriber(heard)
        app.main_mic, app.bt_mic = "", ""
        app.session, app._session_entries, app._session_busy = None, None, False
        app._session_records, app._session_transcript, app._session_wav = [], None, None
        app.session_minutes, app.session_beeps = 30, False
        app.btn_session = FakeButton()
        app.root = types.SimpleNamespace(after=lambda ms, fn: None)
        statuses = []
        app._set_status = lambda key, **kw: statuses.append(key)

        def pump(seconds, until):
            """Plays the main thread: handles what the background threads send."""
            end = time.time() + seconds
            while time.time() < end:
                try:
                    kind, payload = app.event_queue.get(timeout=0.05)
                except queue.Empty:
                    if until():
                        return
                    continue
                if kind == "session_ended":
                    app._session_ended(payload)
                elif kind == "session_review":
                    app._open_review()
                elif kind == "batch_step":
                    raise AssertionError("a session must not write to the sheet")

        app._toggle_session()
        check("session starts: button turns into Stop, backup goes next to the sheet",
              (app.btn_session.options.get("text"), "session_started" in s.logs,
               os.path.dirname(app.session.wav_path) == os.path.join(s.tmpdir, "voice_sessions")),
              ("session_stop", True, True))

        app._on_audio_ready(np.zeros(16000, dtype=np.float32))
        check("push-to-talk audio is ignored while a session is listening", "transcribing" in statuses, False)

        pump(3.0, until=lambda: len(app._session_records) == 3)
        check("during the session every entry is recorded exactly as heard",
              [r["text"] for r in app._session_records], heard)
        check("...and nothing is written to the sheet", s.rows(), {})
        check("...each one is logged with its preview", s.logs.count("session_heard"), 3)
        check("the preview says what it would write, in order",
              [app._preview_transcript(text)[0] for text in heard],
              ["[製造番号=TR-90524]  巻線抵抗(Ω)=100", "", "絶縁抵抗(MΩ)=200  preview_next_row"])

        transcript_path = app._session_transcript.path
        app._toggle_session()
        pump(3.0, until=lambda: bool(reviews))
        records, wav = reviews[0] if reviews else ([], None)
        check("when the session ends the review opens with every entry and the recording",
              ([r["text"] for r in records], wav == app._session_wav and os.path.exists(wav)), (heard, True))
        saved, saved_wav = session_review.load_transcript(transcript_path)
        check("the transcript file holds the same entries, unedited, and points at the recording",
              ([r["text"] for r in saved], saved_wav == wav), (heard, True))
        check("stopping: button back to Start, still nothing in the sheet",
              (app.btn_session.options.get("text"), app.btn_session.options.get("state"), s.rows()),
              ("session_start", "normal", {}))

        # The same session with the Bluetooth earphone our side's inspector
        # wears (LR-system's speaker detection): it hears its wearer loudly
        # during the 1st and 3rd entries, only faintly during the 2nd —
        # the client speaking.
        rng = np.random.default_rng(1)
        mic_frames = frames([(0.5, 0), (1.5, 1), (1.5, 0), (1.0, 1), (1.5, 0), (1.5, 1), (1.5, 0)])
        earphone_sound = np.concatenate([rng.normal(0, level, int(sec * 16000)).astype(np.float32)
                                         for sec, level in [(0.5, 0.002), (1.5, 0.2), (4.0, 0.004),
                                                            (1.5, 0.2), (1.5, 0.002)]])
        fake_now = [0.0]
        streams = {}

        class InStep:
            """Both microphones, played together in real-time order on a
            pretend clock (the session times the earphone by arrival)."""
            def __init__(self, samplerate, channels, dtype, blocksize, callback, device=None):
                self.callback = callback
                streams["earphone" if device == 7 else "mic"] = self
            def start(self):
                if len(streams) < 2:
                    return
                def play():
                    events = [((i + 1) * 512 / 16000, "mic", f) for i, f in enumerate(mic_frames)]
                    events += [((i + 512) / 16000, "earphone", earphone_sound[i:i + 512])
                               for i in range(0, len(earphone_sound) - 511, 512)]
                    for when, which, block in sorted(events, key=lambda e: (e[0], e[1])):
                        fake_now[0] = when
                        streams[which].callback(block.reshape(-1, 1), len(block), None, None)
                threading.Thread(target=play, daemon=True).start()
            def stop(self): pass
            def close(self): pass

        class TestSessionWithEarphone(session_recorder.ListeningSession):
            def __init__(self, **kwargs):
                streams.clear()
                super().__init__(speech_prob=lambda f: 0.9 if f[0] > 0.5 else 0.05, input_stream=InStep,
                                 bt_input_stream=InStep, clock=lambda: fake_now[0], **kwargs)

        main.ListeningSession = TestSessionWithEarphone
        real_resolve = main.resolve_input_device
        main.resolve_input_device = lambda name: 7 if name == "ヘッドセット (BT)" else None
        try:
            reviews.clear()
            spoken = ["製造番号はTR-90524です。巻線抵抗は100です", "規格内ですね", "絶縁抵抗は200です。次の行へ"]
            app.transcriber = FakeTranscriber(spoken)
            app.bt_mic = "ヘッドセット (BT)"
            s.logs.clear()
            app._toggle_session()
            pump(3.0, until=lambda: len(app._session_records) == 3)
            check("with the earphone: our side's words are what can fill the sheet, the client's are kept apart",
                  [(r["text"], r.get("client")) for r in app._session_records],
                  [(spoken[0], ""), ("", spoken[1]), (spoken[2], "")])
            check("...the client's words are logged as the client's, not previewed",
                  (s.logs.count("session_heard_ours"), s.logs.count("session_heard_client")), (2, 1))
            check("...and the earphone's own recording is kept next to the session's",
                  os.path.exists(os.path.splitext(app.session.wav_path)[0] + "_bt.wav"), True)
            transcript_path = app._session_transcript.path
            app._toggle_session()
            pump(3.0, until=lambda: bool(reviews))
            saved, _wav = session_review.load_transcript(transcript_path)
            check("the transcript keeps both speakers, sentence by sentence",
                  [[seg["speaker"] for seg in r["segments"]] for r in saved],
                  [["our_side"], ["client"], ["our_side"]])
            check("a session with an earphone writes nothing to the sheet either", s.rows(), {})
        finally:
            main.resolve_input_device = real_resolve
    finally:
        main.ListeningSession, main.ReviewWindow = real_session_class, real_review_class
        s.close()


# ------------------------------- speech Whisper skipped is transcribed again

def test_skipped_speech():
    print("--- a stretch of speech Whisper skipped ---")
    import numpy as np
    tr = real_transcriber.Transcriber.__new__(real_transcriber.Transcriber)
    rng = np.random.default_rng(3)
    # 20 s: speech 0-8 s, a pause, speech 10-20 s (two-person test: Whisper
    # wrote nothing for the first 8.7 s of a 29 s entry).
    audio = np.concatenate([rng.normal(0, 0.1, 8 * 16000), rng.normal(0, 0.001, 2 * 16000),
                            rng.normal(0, 0.1, 10 * 16000)]).astype(np.float32)
    calls = []

    def once(clip, sample_rate, vocabulary_hint, style_hint, word_timestamps):
        calls.append(round(len(clip) / 16000, 1))
        if len(clip) > 15 * 16000:   # the whole entry: only the second half written
            return [(10.0, 19.8, "極性は減極性です。")]
        return [(0.1, 7.9, "絶縁抵抗は2100メガオームです。"), (8.0, 8.3, "極性は減極性です。")]

    tr._transcribe_once = once
    got = tr.transcribe_segments(audio)
    check("speech left out by Whisper is transcribed on its own and put back in order "
          "(text already there is not repeated)",
          ([round(a, 1) for a, _b, _t in got], [t for _a, _b, t in got]),
          ([0.1, 10.0], ["絶縁抵抗は2100メガオームです。", "極性は減極性です。"]))
    calls.clear()
    tr._transcribe_once = lambda clip, *a: [(0.0, 7.9, "前半です。"), (10.1, 19.9, "後半です。")]
    check("a pause with nothing said (2 s of quiet) is not transcribed again",
          (len(tr.transcribe_segments(audio)), calls), (2, []))


# --------------------------------------------- minutes (議事録) via Ollama

def test_minutes():
    print("--- minutes from a labelled session transcript ---")
    import http.server
    import minutes

    calls = []

    class FakeOllama(http.server.BaseHTTPRequestHandler):
        """Stands in for Ollama: Stage 1 and Stage 2 answers as JSON."""
        def log_message(self, *args):
            pass

        def _send(self, body):
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._send({"models": [{"name": "qwen3.5:9b"}]})

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8"))
            calls.append(payload)
            if "prompt" not in payload:          # unload
                self._send({})
                return
            stage2 = "trial_name" in json.dumps(payload.get("format", {}))
            if stage2:
                answer = {"trial_name": "油入変圧器 立会試験", "date": "2026年10月30日", "location": "試験場",
                          "attendees": {"client": ["山田 隆"], "our_side": ["田中 誠"]},
                          "discussions": [{"topic": "絶縁抵抗試験", "client_request": "1000MΩ以上か確認",
                                           "our_response": "2100MΩで規格内", "status": "合意済み"},
                                          {"topic": "極性試験", "client_request": "",
                                           "our_response": "減極性です", "status": "合意済み"}],
                          "action_items": [{"content": "再検査の結果を送付", "owner": "our_side", "deadline": "後日"}]}
            else:
                answer = {"discussions": [{"topic": "絶縁抵抗試験", "client_request": "1000MΩ以上か確認",
                                           "our_response": "2100MΩ", "status": "合意済み"}], "action_items": []}
            self._send({"response": json.dumps(answer, ensure_ascii=False)})

    server = http.server.HTTPServer(("127.0.0.1", 0), FakeOllama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"

    records = [
        {"text": "製造番号はTR-90601です。絶縁抵抗は2100メガオームです。", "client": "",
         "segments": [{"speaker": "our_side", "text": "製造番号はTR-90601です。絶縁抵抗は2100メガオームです。"}]},
        {"text": "", "client": "絶縁抵抗は1000メガオーム以上あれば問題ありません。",
         "segments": [{"speaker": "client", "text": "絶縁抵抗は1000メガオーム以上あれば問題ありません。"}]},
    ]
    check("the transcript goes to the LLM one utterance per line, with its speaker",
          minutes.transcript_text(records),
          "[our_side] 製造番号はTR-90601です。絶縁抵抗は2100メガオームです。\n"
          "[client] 絶縁抵抗は1000メガオーム以上あれば問題ありません。")

    # The sheet holds this session's unit and an earlier one.
    s = Session(existing_rows=[
        {"製造番号": "TR-90525", "巻線抵抗(Ω)": 0.452, "判定": "合格"},
        {"日付": datetime.datetime(2026, 10, 30), "製造番号": "TR-90601", "巻線抵抗(Ω)": 0.455,
         "絶縁抵抗(MΩ)": 2100, "判定": "合格"},
    ])
    app = s.app
    loads = []
    real_settings = main.load_app_settings
    try:
        main.load_app_settings = lambda: {"minutes": {"url": url}}
        app.transcriber = object()
        app._load_model = lambda: loads.append(True)
        app._set_status = lambda *a, **k: None
        app.session = None
        meta = {"trial_name": "油入変圧器 立会試験", "location": "試験場", "date": "2026年10月30日",
                "attendees": {"client": ["山田 隆"], "our_side": ["田中 誠"]}}
        transcript = os.path.join(s.tmpdir, "voice_sessions", "検査_20261030_144251.transcript.jsonl")
        app._minutes_worker(transcript, records, meta)
        out = os.path.join(s.tmpdir, "議事録_検査_20261030_144251.docx")
        text = ""
        if os.path.exists(out):
            import docx
            d = docx.Document(out)
            text = "\n".join(c.text for table in d.tables for row in table.rows for c in row.cells)
        prompts = [c for c in calls if "prompt" in c]
        check("minutes: Stage 1 and Stage 2 asked of the LLM, with the speakers in the prompt",
              (len(prompts), "[client] 絶縁抵抗は1000" in prompts[0]["prompt"] if prompts else False), (2, True))
        check("minutes: a Word file next to the sheet, with the test's details and the topic",
              (os.path.exists(out), "油入変圧器 立会試験" in text, "2100MΩで規格内" in text), (True, True, True))
        check("minutes: the speech model was taken off the card and loaded again; the LLM unloaded after",
              (app.transcriber, loads, any(c.get("keep_alive") == 0 for c in calls)), (None, [True], True))
        check("minutes: logged where they were saved", "minutes_saved" in s.logs, True)
        paragraphs = [p.text for p in docx.Document(out).paragraphs] if os.path.exists(out) else []
        first_table = docx.Document(out).tables[1] if os.path.exists(out) else None
        check("minutes: a 試験結果 table first, with the unit said in the session (not the earlier one), "
              "values from the sheet",
              ([p for p in paragraphs if "．" in p][:2],
               [[c.text for c in row.cells] for row in first_table.rows] if first_table else None),
              (["１．試験結果", "２．協議事項"],
               [["項目", "TR-90601"], ["日付", "2026-10-30"], ["巻線抵抗(Ω)", "0.455"],
                ["絶縁抵抗(MΩ)", "2100"], ["判定", "合格"]]))
        check("minutes: the AI is told to leave plain readings out of the discussions",
              all("試験結果」の表として別に記載" in c["prompt"] for c in prompts), True)
        check("minutes: a reading it listed anyway (nothing from the client, 合意済み) is left out",
              ("極性試験" in text, "minutes_readings_dropped" in s.logs), (False, True))

        s.logs.clear()
        main.load_app_settings = lambda: {"minutes": {"url": "http://127.0.0.1:9"}}
        app._minutes_worker(transcript, records, meta)
        check("Ollama not running: says so, and the speech model is not touched",
              (any(k in s.logs for k in ("minutes_ollama_not_running", "minutes_ollama_not_running_linux")), loads), (True, [True]))
    finally:
        main.load_app_settings = real_settings
        server.shutdown()
        s.close()


# --------------------------------------------- the modules' own checks

def test_module_self_checks():
    print("--- each module's built-in checks ---")
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    for module in ["number_parser.py", "identifier_parser.py", "text_parser.py", "audio_segmenter.py",
                   "expected_values.py", "keyword_matcher.py", "compute_device.py",
                   "session_recorder.py", "session_review.py", "speaker_detector.py"]:
        proc = subprocess.run(
            [sys.executable, os.path.join(PROJECT_DIR, module)],
            cwd=PROJECT_DIR, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        bad = [line for line in proc.stdout.splitlines() if line.startswith(("[CHECK]", "[FAIL]"))]
        ok = proc.returncode == 0 and not bad
        _results.append(ok)
        passed = sum(1 for line in proc.stdout.splitlines() if line.startswith("[OK]"))
        print(f"[{'OK' if ok else 'FAIL'}] {module}: {passed} checks passed" + ("" if ok else f", {len(bad)} failed"))
        for line in bad:
            print("         " + line)
        if proc.returncode != 0:
            print("         " + proc.stderr.strip().replace("\n", "\n         "))


if __name__ == "__main__":
    test_transcripts()
    test_rows()
    test_commands_and_numbers()
    test_model_startup()
    test_model_switch_failure()
    test_window_size()
    test_session()
    test_skipped_speech()
    test_minutes()
    test_module_self_checks()
    failed = _results.count(False)
    print()
    print(f"{len(_results) - failed} of {len(_results)} checks passed." + ("" if not failed else f"  {failed} FAILED."))
    sys.exit(1 if failed else 0)
