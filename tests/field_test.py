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

What this does NOT cover: speech recognition itself, audio cleanup, the
recording splitter and the GUI.
"""

import datetime
import os
import queue
import shutil
import subprocess
import sys
import tempfile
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

import openpyxl  # noqa: E402
import main  # noqa: E402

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
          {2: {"巻線抵抗(Ω)": 100, "備考": "次の行程に進む前に再確認が必要"}})
    s.close()

    print("--- numbers ---")
    s = Session()
    s.say("絶縁抵抗は5,000です。変圧比は1万で、損失は問題ない点を確認しました")
    check("5,000 is 5000, 1万 is 10000, and 点 in a sentence is not a number", s.rows(),
          {2: {"絶縁抵抗(MΩ)": 5000, "変圧比": 10000}})
    s.close()


# --------------------------------------------- the modules' own checks

def test_module_self_checks():
    print("--- each module's built-in checks ---")
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    for module in ["number_parser.py", "identifier_parser.py", "text_parser.py",
                   "expected_values.py", "keyword_matcher.py"]:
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
    test_module_self_checks()
    failed = _results.count(False)
    print()
    print(f"{len(_results) - failed} of {len(_results)} checks passed." + ("" if not failed else f"  {failed} FAILED."))
    sys.exit(1 if failed else 0)
