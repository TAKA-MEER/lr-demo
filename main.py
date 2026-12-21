"""
main.py - Voice-to-Excel offline filler

Hold a hotkey (Windows), or start a hands-free session (Windows and
Linux), and speak a column keyword followed by a number. The value gets
written into the current row of your Excel file.

Say "next row" to advance, "undo" to clear the last value you set.

Columns flagged as "ID columns" (e.g. a serial number or a date) work
differently: saying that keyword + a value looks up the matching row
(by serial number match, or by date match) and switches to editing that
row instead of the current sequential row. If no row matches, you'll be
asked whether to create a new one.

Run:  python main.py
"""

import datetime
import json
import os
import sys
import queue
import re
import threading
import time
import unicodedata

import numpy as np
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog
import tkinter.font as tkfont

import i18n
from i18n import t
from excel_manager import ExcelManager
from keyword_matcher import (
    build_alias_map, split_into_segments, split_on_commands, unassigned_tail,
    is_session_marker_only, strip_session_markers,
    COMMAND_NEXT_ROW, COMMAND_UNDO,
)
from number_parser import parse_number
from identifier_parser import parse_identifier, parse_date, parse_code, id_prefix, canonical_id, parse_code_prefix, id_digits
from text_parser import parse_text_value, trim_lead_in
from expected_values import match_expected_value, match_expected_value_at_keyword
from recorder import PushToTalkRecorder
import platform_support
from platform_support import PUSH_TO_TALK
from transcriber import Transcriber
from compute_device import GPU_LIBS_MISSING, GPU_NONE, gpu_install_command, nvidia_gpu_count
import presets
import model_download

try:
    import sv_ttk
    SV_TTK_AVAILABLE = True
except ImportError:
    SV_TTK_AVAILABLE = False
from audio_file_loader import load_audio_file, SUPPORTED_EXTENSIONS
from audio_segmenter import segment_recording
from session_recorder import (ListeningSession, list_input_devices, resolve_input_device, bt_timing_path,
                              bt_session_times, EntrySplitter, silero_speech_prob, FRAME as SESSION_FRAME)
from speaker_detector import OUR_SIDE, SpeakerDetector, label_segments
import minutes
from minutes import OllamaClient, OllamaError
from session_review import (
    ReviewWindow, TranscriptWriter, format_offset, load_transcript, transcript_path_for,
)

DEFAULT_HOTKEY = "`"
DEFAULT_MODEL_SIZE = "medium"
DEFAULT_LANGUAGE = "ja"  # speech-recognition language (separate from GUI language)
AUDIO_SAMPLE_RATE = 16000  # what the recorder and the file loader both produce
JP_FONT = ("Yu Gothic UI", 11)   # family replaced by the first installed (platform_support)

# Extra font enlargement applied on top of any DPI scaling. Bump this if the
# GUI text still looks too small (or lower it if it's too big).
FONT_SCALE = 1.35

APP_SETTINGS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app_settings.json")


def load_app_settings():
    if os.path.exists(APP_SETTINGS_PATH):
        try:
            with open(APP_SETTINGS_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def save_app_settings(settings):
    try:
        with open(APP_SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2)
    except OSError:
        pass


def config_path_for(xlsx_path):
    return xlsx_path + ".voice_config.json"


_UNIT_SUFFIX_RE = re.compile(r"[（(][^）)]*[）)]\s*$")


def _default_alias(header):
    """Default spoken keyword for a column with no saved config: the header
    text with any trailing unit annotation like "(Ω)" or "（℃）" stripped,
    so "巻線抵抗(Ω)" defaults to the keyword "巻線抵抗" instead of the
    literal lowercased "巻線抵抗(ω)"."""
    stripped = _UNIT_SUFFIX_RE.sub("", header).strip()
    return (stripped or header).lower()


# Keyword settings remembered by the set of column names, so a copy of a
# workbook (or next month's sheet with the same columns) starts with the
# settings already made instead of every column a plain number column.
COLUMN_SETTINGS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "column_settings.json")


def _columns_signature(headers):
    return "|".join(sorted(str(h) for h in headers))


def _remembered_settings():
    try:
        with open(COLUMN_SETTINGS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def load_config(xlsx_path, headers):
    """The keyword settings for a workbook. found_config is True if the
    workbook has its own settings file, ("copied", workbook name) if
    settings were taken from another workbook with the same columns, and
    False if there were none."""
    path = config_path_for(xlsx_path)
    headers = list(headers)
    found_config = os.path.exists(path)
    data = None
    if found_config:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    elif headers:
        remembered = _remembered_settings().get(_columns_signature(headers))
        if isinstance(remembered, dict):
            data = remembered
            found_config = ("copied", remembered.get("source", ""))
    if data is not None:
        aliases = data.get("aliases", {})
        hotkey = data.get("hotkey", DEFAULT_HOTKEY)
        key_columns = data.get("key_columns", [])
        text_columns = data.get("text_columns", [])
        expected_values = data.get("expected_values", {})
        expected_ranges = data.get("expected_ranges", {})
    else:
        aliases = {}
        hotkey = DEFAULT_HOTKEY
        key_columns = []
        text_columns = []
        expected_values = {}
        expected_ranges = {}

    for h in headers:
        if h not in aliases or not aliases[h]:
            aliases[h] = [_default_alias(h)]
    return aliases, hotkey, key_columns, text_columns, expected_values, expected_ranges, found_config


def save_config(xlsx_path, aliases, hotkey, key_columns, text_columns, expected_values, expected_ranges):
    path = config_path_for(xlsx_path)
    config = {
        "aliases": aliases, "hotkey": hotkey,
        "key_columns": key_columns, "text_columns": text_columns,
        "expected_values": expected_values, "expected_ranges": expected_ranges,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)
    # Also remembered for any other workbook with the same columns.
    remembered = _remembered_settings()
    remembered[_columns_signature(aliases)] = dict(config, source=os.path.basename(xlsx_path))
    try:
        with open(COLUMN_SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(remembered, f, indent=2, ensure_ascii=False)
    except OSError:
        pass


class App:
    def __init__(self, root, ui_scale=1.0):
        self.root = root
        self.ui_scale = max(ui_scale, 1.0)
        # Overall font enlargement: DPI scale (already applied to point sizes by
        # Tk) times an explicit boost so text is comfortably readable even at
        # 100% display scaling. self.jp_font / self.font() derive from this.
        self.font_scale = FONT_SCALE
        # Yu Gothic UI / Segoe UI on Windows; on Ubuntu, Noto Sans CJK JP.
        self.jp_family = platform_support.pick_font(root, platform_support.JP_FONT_CANDIDATES)
        self.ui_family = platform_support.pick_font(root, platform_support.UI_FONT_CANDIDATES)
        self.jp_font = (self.jp_family, max(1, round(JP_FONT[1] * self.font_scale)))
        # Pixel geometry (window/dialog sizes) must grow with BOTH the DPI scale
        # and the font boost, otherwise the enlarged text overflows the windows.
        self.geom_scale = self.ui_scale * self.font_scale

        settings = load_app_settings()
        i18n.set_language(settings.get("ui_language", "en"))
        self.speech_settings = {
            "model_size": settings.get("model_size", DEFAULT_MODEL_SIZE),
            "clean_audio": settings.get("clean_audio", True),
            "vad_enabled": settings.get("vad_enabled", True),
            "use_gpu": bool(settings.get("use_gpu", False)),
        }
        # Optional override in app_settings.json for the number of CPU
        # threads the speech model uses; normally chosen automatically.
        self.cpu_threads = settings.get("cpu_threads") or None
        # Spectral noise reduction is off unless "noise_reduction": true is
        # in app_settings.json — see Transcriber for why.
        self.noise_reduction = settings.get("noise_reduction", False) is True
        self.fill_silence = settings.get("fill_silence", False) is True
        # Hands-free session (see _toggle_session): time limit, whether
        # to beep after each entry, and the session currently running.
        try:
            self.session_minutes = max(1, int(settings.get("session_minutes", 30)))
        except (TypeError, ValueError):
            self.session_minutes = 30
        self.session_beeps = settings.get("session_beeps", True) is not False
        # Microphones, by name ("" = Windows' default / none). The second
        # one is the Bluetooth earphone our side's inspector wears: with
        # it, a session tells who is speaking and only our side's speech
        # fills the sheet (speaker_detector.py).
        self.main_mic = settings.get("main_mic") or ""
        self.bt_mic = settings.get("bt_mic") or ""
        # How much of a sentence's speech the earphone's wearer must account
        # for to count as our side (default 0.3); "speaker_share" in
        # app_settings.json, to tune for a particular earphone.
        try:
            share = settings.get("speaker_share")
            self.speaker_share = min(0.9, max(0.05, float(share))) if share is not None else None
        except (TypeError, ValueError):
            self.speaker_share = None
        self._session_detector = None
        self._bt_level_checked = False
        self.session = None
        self._session_entries = None
        self._session_busy = False
        self._session_records = []
        self._session_transcript = None
        self._session_wav = None
        # "gpu_starting" is written just before the model is started on
        # the GPU and removed once it is running. Finding it here means
        # the last run died in between — a broken GPU setup can take the
        # whole program down instead of raising an error — so the GPU is
        # switched off rather than walking into the same wall again.
        self._gpu_crashed_last_run = bool(settings.get("gpu_starting"))
        # Speech settings of the model currently loaded and working, so a
        # switch that fails (e.g. a new model that can't be downloaded)
        # can go back to them.
        self._loaded_speech_settings = None
        if self._gpu_crashed_last_run:
            self.speech_settings["use_gpu"] = False
            settings.pop("gpu_starting", None)
            settings["use_gpu"] = False
            save_app_settings(settings)

        self.excel = None
        self.aliases = {}
        self.expected_values = {}
        # Row most recently created by speaking an ID, and the IDs from
        # the last ID-only utterance (see _apply_fields / _go_to_row).
        self._voice_created_row = None
        self._pending_ids = []
        # (row, column) of a free-text value left unfinished at the end of
        # the last entry (see _apply_fields / _continuation_step).
        self._open_text = None
        self.expected_ranges = {}
        self.alias_map = {}
        self.hotkey = DEFAULT_HOTKEY
        self.recorder = None
        # While the review window applies entries: the values that couldn't
        # be written (see _log_problem). None the rest of the time.
        self._apply_problems = None
        self.transcriber = None
        self.event_queue = queue.Queue()
        self.current_status_key = "idle"
        self.current_status_kwargs = {}

        if SV_TTK_AVAILABLE:
            sv_ttk.set_theme("light")
        self._bump_named_fonts()
        self._bump_ttk_fonts()
        self._build_ui()
        self._apply_ui_language()
        import phonetics
        if not phonetics.KAKASI_AVAILABLE:
            # Without it, misheard keywords and values are matched exactly only.
            self._log(t("kakasi_missing", error=phonetics.KAKASI_ERROR or "",
                        command=f'"{sys.executable}" -m pip install -r requirements.txt'))
        self._set_initial_size(settings)
        self.root.after(100, self._poll_queue)

        self._set_status("model_loading")
        threading.Thread(target=self._load_model, daemon=True).start()

    # ---------------- UI ----------------

    def _set_initial_size(self, settings):
        """
        Opens the window at the size it was last closed at, or else just
        big enough for its contents — not bigger. Dragging a Tk window
        around gets laggy as its area grows, whatever is in it: on a
        2560x1600 screen at 150% scaling a 1140x780 window dragged
        smoothly and 1984x1360 or larger did not (tools/
        window_drag_test.py). The old fixed opening size, 980x720 times
        the display scale times the font boost, came to 1984x1458 there.
        """
        screen_w, screen_h = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        saved = settings.get("window_size")
        if (isinstance(saved, list) and len(saved) == 2
                and all(isinstance(v, int) and v >= 200 for v in saved)):
            width, height = saved
        else:
            self.root.update_idletasks()
            width, height = self.root.winfo_reqwidth(), self.root.winfo_reqheight()
        width, height = min(width, screen_w - 40), min(height, screen_h - 120)
        self.root.geometry(f"{width}x{height}")

    def _remember_window_size(self):
        """Saves the window's size for next time — unless it's maximized,
        so a maximized session doesn't become the normal opening size."""
        try:
            if self.root.state() != "normal":
                return
            settings = load_app_settings()
            settings["window_size"] = [self.root.winfo_width(), self.root.winfo_height()]
            save_app_settings(settings)
        except tk.TclError:
            pass

    def _talk_hint(self):
        """The hint next to the status: hold the hotkey to talk (Windows),
        or use the session button (Linux, where there is no hotkey)."""
        if PUSH_TO_TALK:
            return t("hold_to_talk", key=self.hotkey)
        return t("session_to_talk")

    def font(self, family, size, *rest):
        """Build a font tuple with `size` scaled by the global font boost."""
        return (family, max(1, round(size * self.font_scale)), *rest)

    def _bump_named_fonts(self):
        """Enlarge Tk's built-in named fonts so every widget that doesn't set
        an explicit font (buttons, labels, checkboxes, entries, dialog text,
        menus) grows proportionally."""
        named = (
            "TkDefaultFont", "TkTextFont", "TkFixedFont", "TkMenuFont",
            "TkHeadingFont", "TkCaptionFont", "TkSmallCaptionFont",
            "TkIconFont", "TkTooltipFont",
        )
        for name in named:
            try:
                f = tkfont.nametofont(name)
            except tk.TclError:
                continue
            size = f.cget("size")
            if not size:
                continue
            # Tk sizes: positive = points, negative = pixels; preserve the sign.
            scaled = max(1, round(abs(size) * self.font_scale))
            f.configure(size=scaled if size > 0 else -scaled)

    def _bump_ttk_fonts(self):
        """Themed ttk widgets (sv_ttk buttons, labels, section titles, entries,
        checkboxes, combobox) take their font from the ttk style system, not the
        Tk named fonts, so they must be enlarged separately."""
        style = ttk.Style()
        # "." is the root style every ttk widget inherits from.
        style.configure(".", font=self.jp_font)
        for s in (
            "TButton", "Accent.TButton", "TLabel", "TLabelframe.Label",
            "TCheckbutton", "TRadiobutton", "TEntry", "TCombobox",
            "TMenubutton", "TNotebook.Tab", "TSpinbox",
        ):
            try:
                style.configure(s, font=self.jp_font)
            except tk.TclError:
                pass
        # Combobox drop-down list is a classic Tk Listbox, styled via options.
        self.root.option_add("*TCombobox*Listbox.font", self.jp_font)

    def _build_ui(self):
        top = ttk.Frame(self.root, padding=(14, 12, 14, 6))
        top.pack(fill="x")

        self.btn_open = ttk.Button(top, command=self._open_file, style="Accent.TButton")
        self.btn_open.pack(side="left")
        self.btn_configure = ttk.Button(top, command=self._configure_keywords)
        self.btn_configure.pack(side="left", padx=(8, 0))
        self.btn_hotkey = ttk.Button(top, command=self._set_hotkey_dialog)
        if PUSH_TO_TALK:   # Windows only; on Linux the session is the way to speak
            self.btn_hotkey.pack(side="left", padx=(8, 0))
        self.btn_speech = ttk.Button(top, command=self._open_speech_settings)
        self.btn_speech.pack(side="left", padx=(8, 0))
        self.btn_import = ttk.Button(top, command=self._import_recording)
        self.btn_import.pack(side="left", padx=(8, 0))

        self.file_label = ttk.Label(top, foreground="#555555")
        self.file_label.pack(side="left", padx=15)

        lang = i18n.get_language()
        self.lang_var = tk.StringVar(value="日本語" if lang == "ja" else "English")
        self.lang_combo = ttk.Combobox(
            top, textvariable=self.lang_var, values=["English", "日本語"],
            width=10, state="readonly",
        )
        self.lang_combo.pack(side="right")
        self.lang_combo.bind("<<ComboboxSelected>>", self._on_language_change)

        status_frame = ttk.Frame(self.root, padding=(16, 4))
        status_frame.pack(fill="x")
        self.status_label = ttk.Label(status_frame, font=self.font(self.ui_family, 13, "bold"))
        self.status_label.pack(side="left")
        # Shown only while a speech model is being downloaded (first use).
        self.download_bar = ttk.Progressbar(status_frame, mode="determinate", maximum=100,
                                            length=int(220 * self.geom_scale))
        self.hotkey_label = ttk.Label(status_frame, foreground="#777777")
        self.hotkey_label.pack(side="left", padx=(6, 0))

        text_kwargs = dict(
            wrap="word", font=self.jp_font, relief="flat", borderwidth=0,
            highlightthickness=1, highlightbackground="#d9d9d9",
            highlightcolor="#0067c0", background="#fafafa", padx=8, pady=6,
        )

        self.transcript_frame = ttk.LabelFrame(self.root, padding=10)
        self.transcript_frame.pack(fill="x", padx=14, pady=(4, 6))
        # Everything heard in this session or import, one entry per line,
        # newest at the bottom (scroll up for earlier ones). Read-only, but
        # text can still be selected and copied.
        transcript_scroll = ttk.Scrollbar(self.transcript_frame, orient="vertical")
        transcript_scroll.pack(side="right", fill="y")
        self.transcript_text = tk.Text(self.transcript_frame, height=5, state="disabled",
                                       yscrollcommand=transcript_scroll.set, **text_kwargs)
        self.transcript_text.pack(fill="x", side="left", expand=True)
        transcript_scroll.config(command=self.transcript_text.yview)
        # A little space above each entry, so where one ends and the next
        # begins is visible even when an entry wraps onto several lines.
        self.transcript_text.tag_configure("entry", spacing1=int(6 * self.ui_scale))

        self.log_frame = ttk.LabelFrame(self.root, padding=10)
        self.log_frame.pack(fill="x", padx=14, pady=6)
        self.log_text = tk.Text(self.log_frame, height=4, state="disabled", **text_kwargs)
        self.log_text.pack(fill="x")

        self.grid_frame = ttk.LabelFrame(self.root, padding=10)
        self.grid_frame.pack(fill="both", expand=True, padx=14, pady=(6, 4))
        self.grid_hint_label = ttk.Label(self.grid_frame, foreground="#888888", font=self.font(self.ui_family, 9))
        self.grid_hint_label.pack(anchor="w", pady=(0, 6))
        style = ttk.Style()
        row_h = int(30 * self.ui_scale * self.font_scale)
        style.configure("Treeview", font=self.jp_font, rowheight=row_h)
        style.configure("Treeview.Heading", font=(self.jp_font[0], self.jp_font[1], "bold"))
        # height = rows shown when the window is at its smallest; the
        # table grows with the window.
        self.tree = ttk.Treeview(self.grid_frame, show="headings", height=6)
        self.tree.pack(fill="both", expand=True, side="left")
        self.tree.bind("<Double-1>", self._on_tree_double_click)
        self._tree_row_numbers = {}
        self._active_cell_editor = None
        scrollbar = ttk.Scrollbar(self.grid_frame, orient="vertical", command=self.tree.yview)
        scrollbar.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=scrollbar.set)

        bottom = ttk.Frame(self.root, padding=10)
        bottom.pack(fill="x")
        self.btn_new_row = ttk.Button(bottom, command=self._next_row)
        self.btn_new_row.pack(side="left")
        self.btn_undo = ttk.Button(bottom, command=self._undo)
        self.btn_undo.pack(side="left", padx=5)
        self.btn_session = ttk.Button(bottom, command=self._toggle_session, style="Accent.TButton")
        self.btn_session.pack(side="right")
        self.btn_review = ttk.Button(bottom, command=self._open_transcript)
        self.btn_review.pack(side="right", padx=(0, 8))
        self.btn_minutes = ttk.Button(bottom, command=self._make_minutes)
        self.btn_minutes.pack(side="right", padx=(0, 8))

    def _apply_ui_language(self):
        self.root.title(t("app_title"))
        self.btn_open.config(text=t("open_file"))
        self.btn_configure.config(text=t("configure_keywords"))
        self.btn_hotkey.config(text=t("set_hotkey"))
        self.btn_speech.config(text=t("speech_settings"))
        self.btn_import.config(text=t("import_recording"))
        if not self.excel:
            self.file_label.config(text=t("no_file"))
        self.status_label.config(text=t(self.current_status_key, **self.current_status_kwargs))
        self.hotkey_label.config(text=self._talk_hint())
        self.transcript_frame.config(text=t("live_transcript"))
        self.log_frame.config(text=t("log"))
        self.grid_frame.config(text=t("spreadsheet"))
        self.grid_hint_label.config(text=t("grid_edit_hint"))
        self.btn_new_row.config(text=t("new_row"))
        self.btn_undo.config(text=t("undo_last"))
        self.btn_session.config(text=t("session_stop" if self.session else "session_start"))
        self.btn_review.config(text=t("review_open"))
        self.btn_minutes.config(text=t("minutes_button"))

    def _on_language_change(self, event=None):
        lang = "ja" if self.lang_var.get() == "日本語" else "en"
        i18n.set_language(lang)
        self._apply_ui_language()
        settings = load_app_settings()
        settings["ui_language"] = lang
        save_app_settings(settings)

    def _set_status(self, key, **kwargs):
        self.current_status_key = key
        self.current_status_kwargs = kwargs
        self.event_queue.put(("status", (key, t(key, **kwargs))))

    def _log(self, text):
        self.event_queue.put(("log", text))

    # Oldest lines are dropped beyond this, so a long day stays responsive.
    TRANSCRIPT_MAX_LINES = 2000

    def _append_transcript(self, text):
        """Adds one heard entry to the transcript box (main thread)."""
        box = self.transcript_text
        box.config(state="normal")
        if box.get("1.0", "end-1c"):
            box.insert("end", "\n")
        box.insert("end", text.strip(), "entry")
        lines = int(box.index("end-1c").split(".")[0])
        if lines > self.TRANSCRIPT_MAX_LINES:
            box.delete("1.0", f"{lines - self.TRANSCRIPT_MAX_LINES + 1}.0")
        box.see("end")
        box.config(state="disabled")

    # ---------------- model loading ----------------

    def _load_model(self):
        if self._gpu_crashed_last_run:
            self._gpu_crashed_last_run = False
            self._log(t("gpu_crashed_last_run"))

        requested = dict(self.speech_settings)
        use_gpu = requested.get("use_gpu", False)
        if use_gpu:
            self._mark_gpu_starting(True)
        try:
            self.transcriber = Transcriber(
                model_size=requested["model_size"],
                language=DEFAULT_LANGUAGE,
                clean_audio_enabled=requested["clean_audio"],
                vad_enabled=requested["vad_enabled"],
                use_gpu=use_gpu,
                cpu_threads=self.cpu_threads,
                noise_reduction=self.noise_reduction,
                fill_silence=self.fill_silence,
                on_download_progress=self._make_download_reporter(requested["model_size"]),
            )
            self._loaded_speech_settings = requested
            self._set_status("idle")
            self._log(t("model_loaded"))
            self._log_model_device()
        except Exception as e:
            if getattr(self, "_download_bar_shown", False):   # a download broke off
                self._download_bar_shown = False
                self.event_queue.put(("download", None))
            self._set_status("idle")
            self._log(self._describe_load_error(e, requested["model_size"]))
            self._keep_previous_model(requested)
        finally:
            if use_gpu:
                self._mark_gpu_starting(False)

    def _make_download_reporter(self, model_size):
        """A progress callback for a first-time model download (background
        thread): status line with how much is done, the progress bar, and
        a log line when it starts and when it ends."""
        state = {"started": False, "last_pct": -1}

        def report(done, total):
            if state["last_pct"] >= 100:
                return   # finished already (the last report can repeat it)
            if not state["started"]:
                state["started"] = True
                self._log(t("model_download_start", name=model_size,
                            size=model_download.format_size(total) if total else "?"))
            if total:
                pct = min(100, int(done * 100 / total))
                self._set_status("model_downloading", name=model_size, pct=pct,
                                 done=model_download.format_size(done),
                                 total=model_download.format_size(total))
                self._download_bar_shown = True
                self.event_queue.put(("download", pct))
            else:
                self._set_status("model_downloading_unknown", name=model_size,
                                 done=model_download.format_size(done))
            if total and done >= total and state["last_pct"] < 100:
                state["last_pct"] = 100
                self._download_bar_shown = False
                self.event_queue.put(("download", None))
                self._log(t("model_download_done", name=model_size))
                self._set_status("model_loading")
            elif total:
                state["last_pct"] = min(100, int(done * 100 / total))
        return report

    # Signs that a model failed to load because it couldn't be downloaded
    # (first use with no internet, or the download cut off part-way).
    _DOWNLOAD_ERROR_MARKERS = (
        "could not be reached", "getaddrinfo", "connecterror", "connection", "timed out",
        "localentrynotfound", "offline", "incomplete", "snapshot", "proxy", "ssl",
    )

    @classmethod
    def _describe_load_error(cls, error, model_size):
        """A model-loading error as the log line to show: a plain
        explanation when the model simply couldn't be downloaded, the raw
        error otherwise."""
        text = f"{type(error).__name__}: {error}".lower()
        if any(marker in text for marker in cls._DOWNLOAD_ERROR_MARKERS):
            return t("model_download_failed", model=model_size, error=str(error))
        return t("model_load_error", error=str(error))

    def _keep_previous_model(self, requested):
        """After a model switch fails, carries on with the model that was
        already loaded — and puts the saved settings back to it, so the
        next start doesn't open with no working model at all."""
        previous = self._loaded_speech_settings
        if self.transcriber is None or not previous or previous == requested:
            return
        self.speech_settings = dict(previous)
        app_settings = load_app_settings()
        app_settings.update(previous)
        save_app_settings(app_settings)
        self._log(t("model_kept_previous", model=previous["model_size"]))

    @staticmethod
    def _mark_gpu_starting(starting):
        """Sets or clears the "gpu_starting" marker in app_settings.json
        (see __init__ for what it protects against)."""
        settings = load_app_settings()
        if starting:
            settings["gpu_starting"] = True
        else:
            settings.pop("gpu_starting", None)
        save_app_settings(settings)

    def _log_model_device(self):
        """Says what the model is running on — and, if the GPU was asked
        for but isn't being used, exactly why and what to do about it."""
        model = self.speech_settings["model_size"]
        if self.transcriber.device == "cuda":
            self._log(t("model_on_gpu", model=model))
            return
        self._log(t("model_on_cpu", model=model, threads=self.transcriber.cpu_threads))
        if self.transcriber.gpu_problem:
            reason, detail = self.transcriber.gpu_problem
            if reason == GPU_NONE:
                self._log(t("gpu_none"))
            elif reason == GPU_LIBS_MISSING:
                self._log(t("gpu_libs_missing", command=gpu_install_command()))
            else:
                self._log(t("gpu_failed", error=detail))
        elif nvidia_gpu_count() > 0:
            self._log(t("gpu_available_hint"))

    def _open_speech_settings(self):
        win = tk.Toplevel(self.root)
        win.title(t("speech_settings"))
        win.geometry(f"{int(560 * self.geom_scale)}x{int(500 * self.geom_scale)}")
        win.resizable(False, False)

        ttk.Label(win, text=t("speech_settings_instructions"), padding=10, justify="left", wraplength=int(390 * self.geom_scale)).pack(anchor="w")

        row1 = ttk.Frame(win, padding=(10, 5))
        row1.pack(fill="x")
        ttk.Label(row1, text=t("model_size_label"), width=18).pack(side="left")
        model_var = tk.StringVar(value=self.speech_settings["model_size"])
        model_combo = ttk.Combobox(
            row1, textvariable=model_var,
            values=["tiny", "base", "small", "medium", "large-v3-turbo", "large-v3"],
            width=16, state="readonly",
        )
        model_combo.pack(side="left")

        clean_var = tk.IntVar(value=1 if self.speech_settings["clean_audio"] else 0)
        ttk.Checkbutton(win, text=t("clean_audio_label"), variable=clean_var).pack(anchor="w", padx=10, pady=(10, 0))

        vad_var = tk.IntVar(value=1 if self.speech_settings["vad_enabled"] else 0)
        ttk.Checkbutton(win, text=t("vad_label"), variable=vad_var).pack(anchor="w", padx=10, pady=(5, 0))

        gpu_var = tk.IntVar(value=1 if self.speech_settings.get("use_gpu") else 0)
        ttk.Checkbutton(win, text=t("use_gpu_label"), variable=gpu_var).pack(anchor="w", padx=10, pady=(5, 0))

        # Microphones: the one everyone is heard on, and optionally the
        # Bluetooth earphone our side's inspector wears.
        devices = list_input_devices()
        default_label, none_label = t("mic_default"), t("mic_none")
        row_mic = ttk.Frame(win, padding=(10, 10, 10, 0))
        row_mic.pack(fill="x")
        ttk.Label(row_mic, text=t("main_mic_label"), width=18).pack(side="left")
        main_mic_var = tk.StringVar(value=self.main_mic or default_label)
        ttk.Combobox(row_mic, textvariable=main_mic_var, values=[default_label] + devices,
                     width=34, state="readonly").pack(side="left", fill="x", expand=True)
        row_bt = ttk.Frame(win, padding=(10, 6, 10, 0))
        row_bt.pack(fill="x")
        ttk.Label(row_bt, text=t("bt_mic_label"), width=18).pack(side="left")
        bt_mic_var = tk.StringVar(value=self.bt_mic or none_label)
        ttk.Combobox(row_bt, textvariable=bt_mic_var, values=[none_label] + devices,
                     width=34, state="readonly").pack(side="left", fill="x", expand=True)
        ttk.Label(win, text=t("bt_mic_hint"), foreground="#666666", justify="left",
                  wraplength=int(520 * self.geom_scale)).pack(anchor="w", padx=10, pady=(4, 0))

        row_session = ttk.Frame(win, padding=(10, 8, 10, 0))
        row_session.pack(fill="x")
        ttk.Label(row_session, text=t("session_minutes_label")).pack(side="left")
        session_var = tk.StringVar(value=str(self.session_minutes))
        ttk.Spinbox(row_session, from_=1, to=600, increment=5, textvariable=session_var, width=6).pack(
            side="left", padx=(8, 0))

        def save_and_reload():
            try:
                self.session_minutes = max(1, int(session_var.get()))
            except ValueError:
                pass
            new_settings = {
                "model_size": model_var.get(),
                "clean_audio": bool(clean_var.get()),
                "vad_enabled": bool(vad_var.get()),
                "use_gpu": bool(gpu_var.get()),
            }
            changed = new_settings != self.speech_settings
            self.speech_settings = new_settings
            self.main_mic = "" if main_mic_var.get() == default_label else main_mic_var.get()
            self.bt_mic = "" if bt_mic_var.get() == none_label else bt_mic_var.get()

            app_settings = load_app_settings()
            app_settings.update(new_settings)
            app_settings["session_minutes"] = self.session_minutes
            app_settings["main_mic"] = self.main_mic
            app_settings["bt_mic"] = self.bt_mic
            save_app_settings(app_settings)

            win.destroy()
            # While minutes are written the speech model is off the card on
            # purpose; it is loaded with the new settings when they're done.
            if changed and not getattr(self, "_minutes_busy", False):
                self._set_status("model_loading")
                threading.Thread(target=self._load_model, daemon=True).start()
            self._log(t("speech_settings_saved"))

        ttk.Button(win, text=t("save"), command=save_and_reload).pack(pady=15)

    # ---------------- file handling ----------------

    def _hints(self):
        """Both kinds of hint the speech model gets — see
        Transcriber.transcribe."""
        return {"vocabulary_hint": self._vocabulary_hint(), "style_hint": self._style_hint()}

    def _style_hint(self):
        """
        An example sentence in the style of a spoken record, built from the
        open sheet, e.g.

            本日の日付は2026年10月16日。製造番号はTR-90523です。巻線抵抗は120です。
            極性は減極性、加極性のいずれかです。…備考、耐電圧試験。

        Today's date (so the year comes out right), the latest value of each
        column (so serial numbers keep their letters and hyphen), and the
        valid values of each fixed-vocabulary column. None if no sheet is
        open.
        """
        if not self.excel:
            return None
        today = datetime.date.today()
        today_text = f"{today.year}年{today.month}月{today.day}日"
        sentences, names_only = [], []
        for column in sorted(self.excel.headers, key=self.excel.headers.get):
            name = (self.aliases.get(column) or [_default_alias(column)])[0]
            expected = self.expected_values.get(column)
            if expected and column not in self.excel.key_columns:
                sentences.append(f"{name}は{'、'.join(expected)}のいずれかです。")
                continue
            latest = self._latest_value(column)
            if latest is not None and column in self.excel.key_columns \
                    and not isinstance(latest, (datetime.date, datetime.datetime)):
                # With the serial letters set, a misheard first serial
                # (DR for TR) must not become the example the rest follow.
                latest = self._apply_id_prefix(
                    column, "number" if isinstance(latest, (int, float)) else "text", latest, lambda _m: None)[1]
            if isinstance(latest, (datetime.date, datetime.datetime)) or (latest is None and "日付" in name):
                sentences.append(f"本日の{name}は{today_text}。" if "日付" in name else f"{name}は{today_text}。")
            elif latest is None or column in self.excel.text_columns:
                names_only.append(name)
            else:
                sentences.append(f"{name}は{self._format_id(latest)}です。")
        hint = "".join(sentences)
        if names_only:
            hint += "、".join(names_only) + "。"
        # The record-boundary command, so it's written the usual way.
        return (hint + "次の行へ。") if hint else None

    def _latest_value(self, column, max_rows=300):
        """The most recent non-empty value in a column (searching up from
        the bottom of the sheet), or None."""
        col_idx = self.excel.headers.get(column)
        ws = self.excel.ws
        if col_idx is None:
            return None
        for r in range(ws.max_row, max(1, ws.max_row - max_rows), -1):
            value = ws.cell(row=r, column=col_idx).value
            if value not in (None, ""):
                return value
        return None

    def _vocabulary_hint(self):
        """Words to prime Whisper with, in priority order (the prompt is
        length-capped in Transcriber.transcribe(), keeping earlier words
        first): the user's configured keywords/aliases, their configured
        expected values (the exact words expected-value matching needs
        Whisper to get right), the voice command phrases, then the
        built-in electrical-engineering glossary."""
        words = []
        for alias_list in self.aliases.values():
            words.extend(alias_list)
        for value_list in self.expected_values.values():
            words.extend(value_list)
        words.extend(COMMAND_NEXT_ROW)
        words.extend(COMMAND_UNDO)
        words.extend(presets.EE_VOCABULARY)
        return words

    def _open_file(self):
        path = filedialog.askopenfilename(
            title=t("open_file"),
            filetypes=[("Excel files", "*.xlsx")],
        )
        if not path:
            return
        try:
            self.excel = ExcelManager(path)
        except Exception as e:
            messagebox.showerror(t("open_file_error_title"), str(e))
            return

        if not self.excel.headers:
            cols = simpledialog.askstring(t("ask_columns_title"), t("ask_columns_body"))
            if cols:
                self.excel.ensure_headers([c.strip() for c in cols.split(",") if c.strip()])

        self.aliases, self.hotkey, key_columns, text_columns, self.expected_values, self.expected_ranges, found_config = load_config(
            path, self.excel.headers.keys()
        )
        self.excel.key_columns = key_columns
        self.excel.text_columns = text_columns
        self.alias_map = build_alias_map(self.aliases)
        self._voice_created_row = None
        self._pending_ids = []
        self.hotkey_label.config(text=self._talk_hint())
        self.file_label.config(text=os.path.basename(path))

        self._restart_recorder()
        self._refresh_grid()
        self._log(t("opened_file", path=path))
        if isinstance(found_config, tuple):
            # Saved for this workbook too, so it keeps them from now on.
            save_config(path, self.aliases, self.hotkey, key_columns, text_columns,
                        self.expected_values, self.expected_ranges)
            self._log(t("config_copied", source=found_config[1]))
        elif not found_config:
            self._log(t("no_saved_config", config_name=os.path.basename(config_path_for(path))))
            # Without settings every column is a number column and no row
            # is found by its ID — worth setting up before recording.
            if messagebox.askyesno(t("setup_now_title"), t("setup_now_body")):
                self._configure_keywords()

    def _configure_keywords(self):
        if not self.excel:
            messagebox.showinfo(t("no_file_msgbox_title"), t("no_file_msgbox_body"))
            return

        win = tk.Toplevel(self.root)
        win.title(t("configure_window_title"))
        dlg_w = int(700 * self.geom_scale)
        dlg_h = min(int(620 * self.geom_scale), self.root.winfo_screenheight() - 80)
        win.geometry(f"{dlg_w}x{dlg_h}")
        win.minsize(int(500 * self.geom_scale), int(300 * self.geom_scale))

        ttk.Label(win, text=t("configure_instructions"), padding=10, justify="left").pack(anchor="w")

        # Footer is created and packed to the bottom edge BEFORE the
        # scrollable list: pack gives space in packing order, so whatever
        # is packed last gets squeezed out when the window is too small.
        # Packing the footer first guarantees the Save button always keeps
        # its space and the list is what shrinks. (The button itself is
        # added at the end, once save_and_close exists.)
        footer = ttk.Frame(win)
        footer.pack(side="bottom", fill="x", pady=10)

        # --- scrollable column list (Save button lives outside this, in its
        # own fixed frame below, so it's never pushed off-screen no matter
        # how many columns there are) ---
        list_container = ttk.Frame(win)
        list_container.pack(fill="both", expand=True, padx=10)

        canvas = tk.Canvas(list_container, highlightthickness=0)
        scrollbar = ttk.Scrollbar(list_container, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)

        scrollable_frame.bind(
            "<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        canvas_window = canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        # keep the inner frame's width matched to the visible canvas width
        canvas.bind("<Configure>", lambda e: canvas.itemconfig(canvas_window, width=e.width))

        def _on_mousewheel(event):
            canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        canvas.bind_all("<MouseWheel>", _on_mousewheel)

        def _cleanup_mousewheel():
            canvas.unbind_all("<MouseWheel>")

        entries = {}
        id_vars = {}
        text_vars = {}
        expected_entries = {}
        range_entries = {}

        for col_name in sorted(self.excel.headers, key=lambda h: self.excel.headers[h]):
            block = ttk.Frame(scrollable_frame, relief="groove", borderwidth=1)
            block.pack(fill="x", pady=4, padx=(0, 10))

            row1 = ttk.Frame(block)
            row1.pack(fill="x", padx=6, pady=(5, 2))
            ttk.Label(row1, text=col_name, width=16).pack(side="left")
            entry = ttk.Entry(row1)
            entry.insert(0, ", ".join(self.aliases.get(col_name, [col_name.lower()])))
            entry.pack(side="left", fill="x", expand=True, padx=5)
            entries[col_name] = entry

            id_var = tk.IntVar(value=1 if col_name in self.excel.key_columns else 0)
            ttk.Checkbutton(row1, text=t("id_column_header"), variable=id_var).pack(side="left", padx=6)
            id_vars[col_name] = id_var

            text_var = tk.IntVar(value=1 if col_name in self.excel.text_columns else 0)
            ttk.Checkbutton(row1, text=t("text_column_header"), variable=text_var).pack(side="left", padx=6)
            text_vars[col_name] = text_var

            row2 = ttk.Frame(block)
            row2.pack(fill="x", padx=6, pady=(0, 2))
            ttk.Label(row2, text=t("expected_values_label"), width=16).pack(side="left")
            expected_entry = ttk.Entry(row2)
            expected_entry.insert(0, ", ".join(self.expected_values.get(col_name, [])))
            expected_entry.pack(side="left", fill="x", expand=True, padx=5)
            expected_entries[col_name] = expected_entry

            row3 = ttk.Frame(block)
            row3.pack(fill="x", padx=6, pady=(0, 5))
            ttk.Label(row3, text=t("expected_range_label"), width=16).pack(side="left")
            min_val, max_val = self.expected_ranges.get(col_name, [None, None])
            min_entry = ttk.Entry(row3, width=10)
            if min_val is not None:
                min_entry.insert(0, str(min_val))
            min_entry.pack(side="left", padx=(5, 2))
            ttk.Label(row3, text="–").pack(side="left")
            max_entry = ttk.Entry(row3, width=10)
            if max_val is not None:
                max_entry.insert(0, str(max_val))
            max_entry.pack(side="left", padx=(2, 5))
            range_entries[col_name] = (min_entry, max_entry)

        def save_and_close():
            for col_name, entry in entries.items():
                vals = [v.strip().lower() for v in entry.get().split(",") if v.strip()]
                if vals:
                    self.aliases[col_name] = vals
            self.alias_map = build_alias_map(self.aliases)
            self.excel.key_columns = [c for c, v in id_vars.items() if v.get() == 1]
            self.excel.text_columns = [c for c, v in text_vars.items() if v.get() == 1]
            for col_name, entry in expected_entries.items():
                vals = [v.strip() for v in entry.get().split(",") if v.strip()]
                if vals:
                    self.expected_values[col_name] = vals
                elif col_name in self.expected_values:
                    del self.expected_values[col_name]
            for col_name, (min_entry, max_entry) in range_entries.items():
                min_text = min_entry.get().strip()
                max_text = max_entry.get().strip()
                try:
                    min_val = float(min_text) if min_text else None
                    max_val = float(max_text) if max_text else None
                except ValueError:
                    self._log(t("invalid_range_input", column=col_name))
                    min_val = max_val = None
                if min_val is not None or max_val is not None:
                    self.expected_ranges[col_name] = [min_val, max_val]
                elif col_name in self.expected_ranges:
                    del self.expected_ranges[col_name]
            save_config(
                self.excel.filepath, self.aliases, self.hotkey,
                self.excel.key_columns, self.excel.text_columns,
                self.expected_values, self.expected_ranges,
            )
            self._log(t("keyword_config_saved"))
            for col_name, vals in self.expected_values.items():
                # Serial letters (「TR-」) typed on a column that isn't an ID
                # column — most likely into the row above or below 製造番号.
                if col_name not in self.excel.key_columns and vals and all(
                        re.fullmatch(r"[A-Za-z]{1,4}-?", v) for v in vals):
                    self._log(t("prefix_on_non_id_column", column=col_name, value=", ".join(vals)))
            _cleanup_mousewheel()
            win.destroy()

        def on_close():
            _cleanup_mousewheel()
            win.destroy()

        win.protocol("WM_DELETE_WINDOW", on_close)

        ttk.Button(footer, text=t("save"), command=save_and_close, style="Accent.TButton").pack()

    def _set_hotkey_dialog(self):
        new_key = simpledialog.askstring(
            t("hotkey_dialog_title"), t("hotkey_dialog_body"), initialvalue=self.hotkey,
        )
        if new_key:
            self.hotkey = new_key.strip()
            self.hotkey_label.config(text=self._talk_hint())
            if self.excel:
                save_config(
                    self.excel.filepath, self.aliases, self.hotkey,
                    self.excel.key_columns, self.excel.text_columns,
                    self.expected_values, self.expected_ranges,
                )
            self._restart_recorder()

    # ---------------- recording ----------------

    def _restart_recorder(self):
        if not PUSH_TO_TALK:
            return   # no hotkey on Linux: hands-free session only
        if self.recorder:
            self.recorder.stop_listening()
        self.recorder = PushToTalkRecorder(
            hotkey=self.hotkey,
            on_recording_start=self._on_ptt_start,
            on_recording_stop=self._on_audio_ready,
            device=self._main_mic_device,
        )
        try:
            self.recorder.start_listening()
        except Exception as e:
            self._log(t("hotkey_listener_error", error=str(e)))

    def _main_mic_device(self):
        """The chosen microphone's device number, or None for Windows'
        default (also when the chosen one isn't connected)."""
        if not self.main_mic:
            return None
        device = resolve_input_device(self.main_mic)
        if device is None:
            self._log(t("mic_not_found", name=self.main_mic))
        return device

    def _on_ptt_start(self):
        if self.session is None:
            self._set_status("recording")

    def _on_audio_ready(self, audio):
        if self.session is not None:
            return  # a session is already listening to the microphone
        self._set_status("transcribing")
        threading.Thread(target=self._transcribe_and_apply, args=(audio,), daemon=True).start()

    def _handle_transcript(self, text, log_transcript=True, log=None):
        """
        Given a transcribed text string, works out what to do with it.
        Returns a list of steps in the order they were spoken — each one
        ("command", cmd_str) or ("fields", fields_list) — or None if
        there's nothing actionable (already logged why). A short clip is
        usually a single step; a longer one can be values, a voice command
        ("次の行へ"), then more values. Shared between live push-to-talk
        and batch recording import so both behave identically.
        """
        log = log or self._log
        if log_transcript:
            self.event_queue.put(("transcript", text))

        if not text:
            return None

        if not self.excel:
            log(t("no_excel_open"))
            return None

        parts, ignored_phrases = split_on_commands(text)
        for phrase in ignored_phrases:
            log(t("command_phrase_ignored", phrase=phrase))

        steps = []
        continuation = self._continuation_step(parts, log)
        if continuation:
            steps.append(continuation)
        for part_index, (kind, payload) in enumerate(parts):
            if kind == "command":
                steps.append(("command", payload))
            else:
                # Words already used to finish the previous entry's remark
                # are not a remark of their own as well.
                allow_free_text = not (continuation and part_index == 0)
                for index, record in enumerate(self._parse_fields(payload, log, allow_free_text) or []):
                    # A further unit with no ID of its own goes on a new
                    # row, as if 「次の行へ」 had been said before it.
                    if index and not any(f[1] and f[3] not in (None, "") for f in record):
                        steps.append(("command", "next_row"))
                    steps.append(("fields", record))

        if not steps:
            # 「記録を開始します」 on its own is expected to hold no data.
            if not is_session_marker_only(text):
                log(t("no_keyword_heard", text=text))
            return None
        return steps

    _LEADING_DIGITS_RE = re.compile(r"^[\s、,。]*([0-9]+(?:-[0-9]+)?)")

    def _id_completion_step(self, text, log):
        """The previous entry ended with just the letters of a serial
        (「製造番号はTR。」) and this one starts with its number
        (「90525です。巻線抵抗は…」): writes TR90525 to that row."""
        open_id = getattr(self, "_open_id", None)
        if not open_id:
            return None
        row, column, prefix = open_id
        if row != self.excel.current_row:
            return None
        normalized = unicodedata.normalize("NFKC", text)
        m = self._LEADING_DIGITS_RE.match(normalized)
        if not m:
            return None
        hyphen = any(letters == prefix and uses for letters, uses in self._id_prefix_forms(column))
        value = prefix + ("-" if hyphen else "") + m.group(1)
        log(t("id_completed", column=column, value=value))
        return ("fields", [(column, False, "text", value, m.group(0))])

    _FILLER_WORDS = {"えーと", "えっと", "えーっと", "ええと", "えー", "ええ", "あの", "あのー", "うーん", "はい",
                     "では", "じゃあ", "まず", "続いて", "次に", "それから", "そうですね", "よし"}

    def _continuation_step(self, parts, log):
        """
        The words at the start of this entry, before any keyword, finish a
        remark the previous entry broke off in the middle of (its text
        ended in 、): 「備考として、…超えているため、」 then
        「再測定が必要です。記録を終了します。」. Returns a fields step that
        writes the joined remark, or None.
        """
        if not parts or parts[0][0] != "text":
            return None
        id_step = self._id_completion_step(parts[0][1], log)
        if id_step:
            return id_step
        open_text = getattr(self, "_open_text", None)
        if not open_text:
            return None
        row, column, separator = open_text
        if row != self.excel.current_row or column not in self.excel.headers:
            return None
        existing = self.excel.ws.cell(row=row, column=self.excel.headers[column]).value
        text = parts[0][1]
        segments = split_into_segments(text, self.alias_map, with_spans=True)
        lead = text[:segments[0][3]] if segments else text
        lead = strip_session_markers(trim_lead_in(lead) if segments else lead, is_last=True)
        lead = lead.strip(" 、,，。\u3000")
        # Fillers at the start of an entry (「えーと、」) continue nothing.
        while lead:
            head, _sep, rest = lead.partition("、")
            if head.strip() in self._FILLER_WORDS:
                lead = rest.strip(" 、,，。\u3000")
            else:
                break
        if not lead or lead in self._FILLER_WORDS or is_session_marker_only(lead):
            return None
        joined = parse_text_value(f"{existing}{separator}{lead}" if existing not in (None, "") else lead)
        if not joined:
            return None
        log(t("continued_text", column=column, text=lead))
        return ("fields", [(column, False, "text", joined, lead)])

    def _parse_fields(self, text, log=None, allow_free_text=True):
        """
        Works out the column values spoken in `text` — one stretch of an
        utterance with no voice command in it. Returns a list of records,
        each a fields list for _apply_fields (usually just one; several
        when one breath covered several units — see _split_records), or
        None if no keyword was heard.
        """
        log = log or self._log
        segments = split_into_segments(text, self.alias_map, with_spans=True)
        if not segments:
            return (self._orphan_only_records(text, log)
                    or (self._free_text_without_keyword(text, log) if allow_free_text else None))
        self._segment_source = text
        segments = self._merge_remark_keywords(segments)

        # Implicit date reference: naturally-spoken utterances often lead
        # with a bare date ("7月18日の判定は合格でした") without saying the
        # ID column's keyword (日付) at all. If no ID keyword was matched
        # but the text BEFORE the first keyword parses as a date, look that
        # date up across the configured ID columns and jump to the matching
        # row — same effect as if the keyword had been spoken. Only an
        # existing row is jumped to this way; creating a new row still
        # requires the explicit keyword, since a bare date alone doesn't
        # say which ID column it belongs in.
        implicit_id_field = None
        has_key_field = any(seg[0] in self.excel.key_columns for seg in segments)
        if not has_key_field and self.excel.key_columns:
            preamble = text[:segments[0][3]]
            date_val = parse_date(preamble) if preamble.strip() else None
            if date_val is not None:
                for key_col in self.excel.key_columns:
                    row = self.excel.find_row_by_criteria([(key_col, "date", date_val)])
                    if row is not None:
                        implicit_id_field = (key_col, True, "date", date_val, preamble)
                        break
                if implicit_id_field is None:
                    log(t("implicit_date_no_row", date=date_val))

        # Parse each matched keyword's trailing text. ID columns are parsed
        # as identifiers (date/code/number/text) for row lookup; text
        # columns are matched against configured expected values if any
        # are set (more robust than generic cleanup — real speech has far
        # more filler patterns than a fixed strip-list can cover), falling
        # back to generic cleanup otherwise; everything else is a number.
        fields = [implicit_id_field] if implicit_id_field else []
        for index, (column, value_text, was_fuzzy, kw_start, kw_end, is_last) in enumerate(segments):
            if was_fuzzy:
                log(t("fuzzy_match_used", column=column))
            value_text, orphans = self._split_orphan_values(
                value_text, column, self._unit_columns(segments, index, fields))
            single_value = True  # a number, an ID, or one of a fixed set of words
            if column in self.excel.key_columns:
                kind, val = self._parse_corrected(value_text, parse_identifier,
                                                  ok=lambda r: r[1] not in (None, ""))
                prefix = parse_code_prefix(value_text) if kind == "text" else None
                if prefix:
                    # 「製造番号はTR。」 and the number cut off into the next
                    # entry (or lost): the row gets "TR", not "はTR。", and
                    # digits starting the next entry complete it.
                    val = prefix
                    log(t("id_letters_only", column=column, value=prefix))
                kind, val = self._apply_id_prefix(column, kind, val, log)
                fields.append((column, True, kind, val, value_text))
            elif column in self.excel.text_columns:
                expected = self.expected_values.get(column)
                val = self._parse_corrected(value_text, lambda v: match_expected_value(v, expected)) if expected else None
                if val is None and expected:
                    # The keyword may be part of its own value (極性 inside
                    # 減極性) with the keyword proper misheard — then the
                    # value sits ACROSS the keyword, not after it.
                    val = match_expected_value_at_keyword(text, kw_start, kw_end, expected)
                    if val is not None:
                        log(t("expected_value_at_keyword", column=column, value=val))
                if val is None:
                    single_value = False  # free text: it keeps everything said
                    # When another keyword follows, whatever comes after
                    # this value's last 。 is the lead-in to that keyword.
                    val = parse_text_value(value_text if is_last else trim_lead_in(value_text))
                    if expected and val:
                        log(t("no_expected_match", column=column, text=val))
                fields.append((column, False, "text", val, value_text))
            elif self.excel.is_date_column(column) and parse_date(value_text) is not None:
                # 「本日の日付は2026年10月19日です」 in a date column that
                # isn't an ID column: the date, not the number 2026.
                fields.append((column, False, "date", self._parse_corrected(value_text, parse_date), value_text))
            else:
                val = self._parse_corrected(value_text, parse_number)
                if val is not None:
                    self._check_range(column, val, log)
                fields.append((column, False, "number", val, value_text))

            if is_last and single_value:
                leftover = unassigned_tail(value_text)
                if leftover:
                    log(t("unassigned_text", column=column, text=leftover))
            for orphan_column, orphan_value, sentence in orphans:
                log(t("orphan_expected_value", text=sentence, column=orphan_column, value=orphan_value))
                fields.append((orphan_column, False, "text", orphan_value, sentence))

        return self._split_records(fields)

    # Shortest keyword-less sentence taken as a remark (shorter is more
    # likely a stray word or noise than a lost 「備考として、…」).
    FREE_TEXT_MIN_CHARS = 8

    def _free_text_without_keyword(self, text, log):
        """
        A sentence with no keyword at all, said where the remark comes:
        「備考として、」 was lost (「名版の文字が一部かすれていますが、
        読み取りに支障はありません。」 — fifth test). It goes to the free-text
        column, with a warning, only if there is exactly one such column,
        it's still empty in the row we're on, that row belongs to a unit
        (has its ID), and the columns before it are filled (at most one
        missing) — i.e. the unit's measurements are done and only the
        remark is left. Otherwise None.
        """
        excel = self.excel
        free = [c for c in excel.headers if self._is_free_text(c)]
        if len(free) != 1 or not excel.key_columns:
            return None
        column = free[0]
        value = strip_session_markers(text, is_last=True).strip(" 、,，。\u3000")
        core = "".join(ch for ch in value if ch.isalnum())
        if len(core) < self.FREE_TEXT_MIN_CHARS or is_session_marker_only(value) \
                or self._looks_like_hint_echo(value):
            return None
        row = excel.current_row

        def cell(col):
            try:
                return excel.ws.cell(row=row, column=excel.headers[col]).value
            except Exception:
                return None

        if cell(column) not in (None, "") or all(cell(k) in (None, "") for k in excel.key_columns):
            return None
        before = [c for c in excel.headers
                  if excel.headers[c] < excel.headers[column] and c not in excel.key_columns
                  and not excel.is_date_column(c)]
        if sum(1 for c in before if cell(c) in (None, "")) > 1:
            return None
        value = parse_text_value(value)
        if not value:
            return None
        log(t("free_text_without_keyword", column=column, text=value))
        return [[(column, False, "text", value, text)]]

    def _orphan_only_records(self, text, log):
        """Text with no keyword at all whose sentence is one of a column's
        expected values (「合格です。」 on its own, its 「判定は」 lost) —
        that column, if it's still empty in the row we're on. Otherwise
        None (nothing recognized)."""
        filled = set()
        excel = self.excel
        for col, col_idx in excel.headers.items():
            try:
                if excel.ws.cell(row=excel.current_row, column=col_idx).value not in (None, ""):
                    filled.add(col)
            except Exception:
                pass
        rest, orphans = self._split_orphan_values("。" + text, None, filled)
        if not orphans:
            return None
        fields = []
        for column, value, sentence in orphans:
            log(t("orphan_expected_value", text=sentence, column=column, value=value))
            fields.append((column, False, "text", value, sentence))
        rest = rest.strip("。、 \u3000")
        if rest and not is_session_marker_only(rest):
            log(t("no_keyword_heard", text=rest))
        return [fields]

    def _unit_columns(self, segments, index, fields):
        """Columns given a value for the same unit as segments[index]: those
        already in this unit's fields, and those spoken after it up to
        where the next unit starts (an ID column, or the same column again)."""
        columns = set()
        for field in reversed(fields):
            if field[1]:
                break
            columns.add(field[0])
        for column, *_rest in segments[index + 1:]:
            if column in self.excel.key_columns or column == segments[index][0]:
                break
            columns.add(column)
        return columns

    _COPULA_RE = re.compile(r"(です|でした|とします|とする|となります|になります|である|だ)?[。、,，.\s]*$")

    def _split_orphan_values(self, value_text, column, spoken_columns):
        """
        A later sentence of a value that is nothing but one of another
        column's expected values belongs to that column — its keyword was
        lost (「耐電圧試験は22kV。1分間で異常ありません。合格です」:
        Whisper dropped 「判定は」, and 合格 is 判定's). Only exact matches,
        only for columns not otherwise spoken here, and only a value that
        belongs to exactly one column. Returns the value text without
        those sentences, and [(column, value, sentence)].
        """
        if "。" not in value_text or not self.expected_values:
            return value_text, []
        sentences = value_text.split("。")
        keep, orphans = [sentences[0]], []
        for sentence in sentences[1:]:
            core = self._COPULA_RE.sub("", sentence.strip())
            owners = [(c, v) for c, values in self.expected_values.items()
                      if c != column and c not in spoken_columns and c not in self.excel.key_columns
                      for v in values or [] if core and v == core]
            if len(owners) == 1 and owners[0][0] not in {o[0] for o in orphans}:
                orphans.append((owners[0][0], owners[0][1], sentence.strip()))
            else:
                keep.append(sentence)
        if not orphans:
            return value_text, []
        return "。".join(keep), orphans

    # Said when correcting oneself mid-sentence: 「TR-90525、いや、TR-90526」
    # 「0.45、じゃなくて0.46」.
    _CORRECTION_RE = re.compile(r"(?:いや|いえ|じゃなくて|ではなく|訂正|失礼|間違えました|間違い|ごめん)")

    def _parse_corrected(self, value_text, parse, ok=lambda result: result is not None):
        """Parses a value, taking a self-correction into account: if a
        correction word is followed by something that parses, that is the
        value; otherwise the whole text is parsed as usual."""
        markers = list(self._CORRECTION_RE.finditer(value_text))
        if markers:
            corrected = parse(value_text[markers[-1].end():])
            if ok(corrected):
                return corrected
        return parse(value_text)

    def _split_records(self, fields):
        """
        One long entry can cover several units (a session read without
        long pauses: 「…製造番号はTR-90525です…判定は合格です。…製造番号は
        TR-90526…」). An ID column coming up again with a different value,
        after values have been given for the previous one, starts a new
        record; otherwise the second unit's values would overwrite the
        first's in the same row. An ID repeated before any value is a
        correction (「製造番号はTR-1、いや、TR-2」) and simply replaces it.
        """
        records, current = [], []
        for field in fields:
            column, is_key, _kind, value, _raw = field
            if not is_key and self._starts_new_unit(current, column):
                records.append(current)
                current = []
            if is_key:
                previous = [f for f in current if f[1] and f[0] == column]
                has_values = any(not f[1] and f[3] not in (None, "") for f in current)
                if previous and previous[-1][3] != value:
                    if has_values:
                        records.append(current)
                        current = []
                    else:
                        current = [f for f in current if not (f[1] and f[0] == column)]
                elif (not previous and has_values and not records and self._row_has_other_id(column, value)
                      and self._all_right_of(current, column)):
                    # 「備考、特になし。続いて、製造番号TR-90526の…」: the
                    # values before the new ID finish the unit whose row
                    # we're on (a recording cut into pieces at pauses puts
                    # the end of one unit and the start of the next together).
                    records.append(current)
                    current = []
            current.append(field)
        if current:
            records.append(current)
        return records

    def _all_right_of(self, fields, column):
        """Whether every value in `fields` is for a column to the right of
        `column` in the sheet. Said before a new serial, those (備考, 判定)
        end the previous unit; ones to its left (日付) start the new one."""
        id_index = self.excel.headers.get(column, 0)
        return all(self.excel.headers.get(f[0], 0) > id_index for f in fields if not f[1])

    def _id_prefix_forms(self, column):
        """The serial letters configured for an ID column as its expected
        values ("TR" or "TR-" or an example like "TR-90525"): [(letters,
        uses_hyphen)], or [] if none are set."""
        if column not in self.excel.key_columns:
            return []
        forms = []
        for value in self.expected_values.get(column) or []:
            letters = id_prefix(value)
            if letters and letters not in [f[0] for f in forms]:
                forms.append((letters, "-" in str(value)))
        return forms

    def _apply_id_prefix(self, column, kind, val, log):
        """
        Puts the configured serial letters on an ID heard with other or no
        letters: DR90525 -> TR90525 (one letter off, as D/T, B/P are often
        misheard), 90525 -> TR90525 (only when one set of letters is
        configured). Anything else — or no letters configured — is left
        as heard.
        """
        forms = self._id_prefix_forms(column)
        if not forms or kind == "date" or val in (None, ""):
            return kind, val
        if kind == "number":
            if not (isinstance(val, (int, float)) and float(val).is_integer()) or len(forms) != 1:
                return kind, val
            heard, rest = "", str(int(val))
        else:
            flat = canonical_id(val)
            heard = id_prefix(val)
            rest = flat[len(heard):]
        same = [f for f in forms if f[0] == heard]
        if same:
            # The right letters: just written the way the expected value
            # is (TR90525 -> TR-90525 for 「TR-」, and the other way round).
            letters, hyphen = same[0]
            tidy = letters + ("-" if hyphen and rest else "") + rest
            if kind == "text" and rest[:1].isdigit() and tidy != val and canonical_id(tidy) == canonical_id(val):
                return kind, tidy
            return kind, val
        if heard:
            close = [f for f in forms if len(f[0]) == len(heard)
                     and sum(a != b for a, b in zip(f[0], heard)) <= 1]
        else:
            close = forms if len(forms) == 1 else []
        if len(close) != 1:
            return kind, val
        letters, hyphen = close[0]
        value = letters + ("-" if hyphen and rest else "") + rest
        log(t("id_prefix_corrected", column=column, heard=self._format_id(val), value=value))
        return "text", value

    def _row_has_other_id(self, column, value):
        """Whether the row we're on already has a different ID in `column`."""
        if value in (None, "") or not self.excel or column not in self.excel.headers:
            return False
        try:
            current = self.excel.ws.cell(row=self.excel.current_row, column=self.excel.headers[column]).value
        except Exception:
            return False
        if current in (None, ""):
            return False
        if isinstance(value, (datetime.date, datetime.datetime)) or isinstance(current, (datetime.date, datetime.datetime)):
            as_date = lambda v: v.date() if isinstance(v, datetime.datetime) else v
            return as_date(current) != as_date(value)
        as_id = lambda v: canonical_id(int(v) if isinstance(v, float) and v.is_integer() else v)
        return as_id(current) != as_id(value)

    # How many other columns must have been filled since a column's last
    # value before that column coming up again means the next unit began.
    NEW_UNIT_AFTER_COLUMNS = 3

    def _starts_new_unit(self, current, column):
        """
        The same record-splitting for sheets without ID columns: a column
        that comes up again after at least NEW_UNIT_AFTER_COLUMNS other
        columns have been filled is the start of the next unit's values
        (「…判定は合格です。…巻線抵抗は0.448…」). A column repeated right
        away is a correction and stays in the same record.
        """
        earlier = [i for i, f in enumerate(current) if f[0] == column and f[3] not in (None, "")]
        if not earlier:
            return False
        since = {f[0] for f in current[earlier[-1] + 1:] if f[3] not in (None, "")}
        return len(since) >= self.NEW_UNIT_AFTER_COLUMNS

    _FIELD_START_RE = re.compile(r"^[\s、,，]*(は|も|:|：|=|＝)")

    def _merge_remark_keywords(self, segments):
        """
        A free-text remark often mentions measurements by name (「備考として、
        励磁電流と温度上昇が基準値を超えているため、再測定が必要です」); those
        names are part of the remark, not new fields. Within the remark's
        sentence, a later keyword only starts a new field if what follows
        it looks like a value for it (「…判定は合格」「温度上昇が58度」).
        """
        merged = []
        i = 0
        while i < len(segments):
            column, value, fuzzy, kw_start, kw_end, is_last = segments[i]
            if self._is_free_text(column):
                while i + 1 < len(segments) and "。" not in value:
                    n_column, n_value, _f, n_start, n_end, n_last = segments[i + 1]
                    if self._looks_like_field(n_column, n_value):
                        break
                    keyword_text = self._spoken_keyword(segments[i + 1])
                    value = value + keyword_text + n_value
                    is_last = n_last
                    i += 1
                if is_last:
                    value = strip_session_markers(value, is_last=True)
            merged.append((column, value, fuzzy, kw_start, kw_end, is_last))
            i += 1
        return merged

    def _spoken_keyword(self, segment):
        """The keyword of a segment as it appeared in the text."""
        return self._segment_source[segment[3]:segment[4]] if self._segment_source else ""

    def _is_free_text(self, column):
        return (column in self.excel.text_columns and column not in self.excel.key_columns
                and not self.expected_values.get(column))

    def _looks_like_field(self, column, value_text):
        """Whether the text after a keyword reads like a value for that
        column, rather than the keyword just being mentioned."""
        stripped = value_text.lstrip(" 、,，\u3000")
        if self._FIELD_START_RE.match(stripped):
            return True
        head = stripped[:10]
        if column in self.excel.key_columns:
            kind, _value = parse_identifier(head)
            return kind in ("date", "number") or parse_code(head) is not None
        if column in self.excel.text_columns:
            expected = self.expected_values.get(column)
            return bool(expected) and match_expected_value(head, expected) is not None
        return parse_number(head) is not None

    def _check_range(self, column, val, log=None):
        """Logs a warning if val falls outside the configured expected
        range for column. Never blocks — the value is still stored, this
        is purely informational so mistakes are easy to spot in the log."""
        log = log or self._log
        range_bounds = self.expected_ranges.get(column)
        if not range_bounds:
            return
        lo, hi = range_bounds
        if (lo is not None and val < lo) or (hi is not None and val > hi):
            log(t(
                "value_out_of_range", column=column, value=val,
                lo=lo if lo is not None else "-∞", hi=hi if hi is not None else "∞",
            ))

    def _transcribe_and_apply(self, audio):
        if self.transcriber is None:
            self._log(t("model_not_loaded"))
            self._set_status("idle")
            return
        if len(audio) < 1600:  # less than ~0.1s, probably an accidental tap
            self._set_status("idle")
            return

        started = time.perf_counter()
        try:
            text = self.transcriber.transcribe(audio, **self._hints())
        except Exception as e:
            self._log(t("transcription_error", error=str(e)))
            self._set_status("idle")
            return
        self._log(t(
            "transcribe_time",
            audio=f"{len(audio) / AUDIO_SAMPLE_RATE:.1f}", seconds=f"{time.perf_counter() - started:.1f}",
        ))

        for kind, payload in self._handle_transcript(text) or []:
            if kind == "command":
                self.event_queue.put(("command", payload))
            elif kind == "fields":
                self.event_queue.put(("apply_fields", payload))

        self._set_status("idle")

    # ---------------- hands-free session ----------------

    def _toggle_session(self):
        """
        The session button. Starts listening continuously — no hotkey to
        hold — cutting speech into entries at pauses and recognizing each
        one in the background while the recording carries on; pressing it
        again (or reaching the time limit) ends the session.

        Nothing is written to the spreadsheet during a session: each entry
        is logged exactly as heard, with a short preview of what it would
        write, and kept in a transcript file next to the session's backup
        recording. When the session ends, the review window opens — that
        is where entries are checked, corrected and applied.
        """
        if self.session is not None:
            self.btn_session.config(state="disabled")  # until it has wound down
            self.session.stop(wait=False)
            return
        if getattr(self, "_minutes_busy", False):
            messagebox.showinfo(t("minutes_button"), t("minutes_busy"))
            return
        if not self.excel:
            messagebox.showinfo(t("no_file_msgbox_title"), t("no_file_msgbox_body"))
            return
        if self.transcriber is None:
            messagebox.showinfo(t("speech_settings"), t("model_not_loaded"))
            return

        entries = queue.Queue()
        wav_path = self._session_wav_path()
        # With the Bluetooth earphone: who is speaking (our side / client).
        detector, bt_device = None, None
        if self.bt_mic:
            bt_device = resolve_input_device(self.bt_mic)
            if bt_device is None:
                self._log(t("bt_mic_not_found", name=self.bt_mic))
            else:
                detector = SpeakerDetector()
                if getattr(self, "speaker_share", None) is not None:
                    detector.SEGMENT_ACTIVE_RATIO = self.speaker_share
        session = ListeningSession(
            on_entry=lambda audio, start: entries.put((audio, start)),
            on_stopped=lambda reason: self.event_queue.put(("session_ended", reason)),
            wav_path=wav_path,
            max_seconds=self.session_minutes * 60,
            device=self._main_mic_device(),
            bt_device=bt_device,
            on_bt_audio=detector.add_audio if detector else None,
            on_audio=detector.add_main_audio if detector else None,
            bt_wav_path=(os.path.splitext(wav_path)[0] + "_bt.wav") if (wav_path and detector) else None,
        )
        try:
            session.start()
        except Exception as e:
            self._log(t("session_mic_error", error=str(e)))
            return
        self._session_detector = detector
        self._bt_level_checked = False
        self._speaker_counts = {"our_side": 0, "client": 0}
        self.session = session
        self._session_entries = entries
        self._session_records = []
        self.event_queue.put(("transcript_clear", None))
        self._session_transcript = None
        self._session_wav = session.wav_path
        if session.wav_path:
            try:
                self._session_transcript = TranscriptWriter(
                    transcript_path_for(session.wav_path), session.wav_path, self.excel.filepath)
            except OSError as e:
                self._log(t("session_backup_error", error=str(e)))
        threading.Thread(target=self._session_worker, args=(entries,), daemon=True).start()
        self.btn_session.config(text=t("session_stop"))
        self._log(t("session_started", minutes=self.session_minutes, path=session.wav_path or "-"))
        if detector:
            self._log(t("session_speakers_on", name=self.bt_mic))
        self._tick_session()

    def _session_wav_path(self):
        """<spreadsheet folder>/voice_sessions/<sheet>_<date>_<time>.wav,
        or None (no backup) if that folder can't be created."""
        folder = os.path.join(os.path.dirname(os.path.abspath(self.excel.filepath)), "voice_sessions")
        stem = os.path.splitext(os.path.basename(self.excel.filepath))[0]
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:
            self._log(t("session_backup_error", error=str(e)))
            return None
        return os.path.join(folder, f"{stem}_{datetime.datetime.now():%Y%m%d_%H%M%S}.wav")

    def _tick_session(self):
        """Once a second while a session runs: elapsed time and how many
        entries are waiting to be recognized."""
        if self.session is None:
            return
        elapsed = int(self.session.elapsed)
        if self._session_detector and not self._bt_level_checked and elapsed >= 30:
            self._bt_level_checked = True
            self._check_bt_level()
        pending = self._session_entries.qsize() + (1 if self._session_busy else 0)
        self._set_status("session_listening", elapsed=f"{elapsed // 60}:{elapsed % 60:02d}", pending=pending)
        self.root.after(1000, self._tick_session)

    def _check_bt_level(self):
        """30 s into a session with the earphone: warn if its microphone
        hears nothing useful — not connected as a headset (no microphone
        in music mode), muted, or the wearer hasn't spoken yet."""
        detector = self._session_detector
        levels = detector.level_range_db() if detector else None
        if levels is None:
            self._log(t("bt_no_sound"))
        elif levels[1] - levels[0] < SpeakerDetector.MIN_DYNAMIC_DB:
            self._log(t("bt_too_quiet"))

    def _session_ended(self, reason):
        """On the main thread, once the microphone has been released."""
        session, self.session = self.session, None
        if session is None:
            return
        self._session_entries.put(None)  # after any entries still queued
        self.btn_session.config(text=t("session_start"), state="normal")
        if reason == "time_limit":
            self._log(t("session_time_limit", minutes=self.session_minutes))
        elapsed = int(session.elapsed)
        self._log(t("session_stopped", elapsed=f"{elapsed // 60}:{elapsed % 60:02d}", entries=session.entries))
        if session.wav_path:
            self._log(t("session_backup_saved", path=session.wav_path))
        if self._session_detector:
            self._log(t("session_speakers_summary", ours=self._speaker_counts["our_side"],
                        client=self._speaker_counts["client"]))
        if self._session_transcript:
            self._log(t("session_transcript_saved", path=self._session_transcript.path))
        if not self._session_busy and self._session_entries.qsize() <= 1:
            self._set_status("idle")
        else:
            self._set_status("session_finishing")

    def _session_worker(self, entries):
        """Recognizes the session's entries one by one, in the order they
        were spoken, while the recording continues. Records them; writes
        nothing to the spreadsheet."""
        while True:
            item = entries.get()
            if item is None:
                break
            audio, start = item
            self._session_busy = True
            try:
                records = self._record_session_entry(audio, start)
            finally:
                self._session_busy = False
            for record in records:
                self._session_records.append(record)
                if self._session_transcript:
                    try:
                        self._session_transcript.add(record)
                    except OSError as e:
                        self._log(t("session_backup_error", error=str(e)))
            self._beep(any(r["would_write"] for r in records))
        self.event_queue.put(("session_review", None))

    def _record_session_entry(self, audio, start):
        """Recognizes one entry and logs it as heard, with the preview of
        what it would write and any warnings. Returns the records for the
        transcript and review — one per entry, or with the Bluetooth
        earphone one per speaker's turn, in order — or [] if nothing was
        recognized."""
        transcriber = self.transcriber
        if transcriber is None:
            self._log(t("model_not_loaded"))
            return []
        end = start + len(audio) / AUDIO_SAMPLE_RATE
        try:
            segments = transcriber.transcribe_segments(
                audio, word_timestamps=self._session_detector is not None, **self._hints())
        except Exception as e:
            self._log(t("transcription_error", error=str(e)))
            return []
        if not segments:
            return []
        detector = self._session_detector
        if detector is None:
            text = "".join(seg[2] for seg in segments).strip()
            if not text:
                return []
            self.event_queue.put(("transcript", text))
            return [self._log_turn(text, start, end)]

        # The earphone's sound for this entry has normally arrived long
        # before it's recognized; wait briefly if not.
        deadline = time.monotonic() + 3.0
        while detector.covered_until < end and time.monotonic() < deadline:
            time.sleep(0.1)
        records = []
        # Each speaker's turn is a record of its own: our side's sentences
        # either side of a client remark are separate utterances (joined,
        # a remark ran on into the next sentence: 「…再測定が必要です。
        # いえ、基準を超えているので…」 in the two-person test).
        for speaker, a, b, turn_text, share in label_segments(detector, segments, start):
            self._speaker_counts[speaker] = self._speaker_counts.get(speaker, 0) + 1
            shown = "—" if share is None else f"{round(100 * share)}%"
            self.event_queue.put(("transcript", t("speaker_line", speaker=t(f"speaker_{speaker}"),
                                                  share=shown, text=turn_text)))
            segment = {"speaker": speaker, "start": round(a, 2), "end": round(b, 2), "text": turn_text,
                       "share": None if share is None else round(share, 2)}
            if speaker == OUR_SIDE:
                record = self._log_turn(turn_text, a, b, share=shown)
                record["client"] = ""
            else:
                self._log(t("session_heard_client", time=format_offset(a), text=turn_text, share=shown))
                record = {"start": a, "end": b, "text": "", "would_write": False, "client": turn_text}
            record["segments"] = [segment]
            records.append(record)
        return records

    def _log_turn(self, text, start, end, share=None):
        """Logs what our side said, with its preview and warnings; the record."""
        preview, notes = self._preview_transcript(text)
        if self._looks_like_hint_echo(text):
            notes.insert(0, t("hint_echo"))
        line = t("session_heard", time=format_offset(start), text=text, preview=preview or t("preview_nothing"))
        if share is not None:
            line = t("session_heard_ours", line=line, share=share)
        self._log(line)
        for note in notes:
            self._log("      ⚠ " + note)
        return {"start": start, "end": end, "text": text, "would_write": bool(preview)}

    def _preview_transcript(self, text):
        """What `text` would do if applied — e.g. "[製造番号=TR-90524]
        巻線抵抗=100" — and the warnings parsing it raises, without
        writing or logging anything."""
        notes = []
        steps = self._handle_transcript(text, log_transcript=False, log=notes.append) or []
        # "No keyword heard" is already said by the empty preview.
        notes = [n for n in notes if n != t("no_keyword_heard", text=text)]
        for sentence in self._hint_sentence_echoes(text):
            notes.append(t("hint_sentence_echo", sentence=sentence))
        return self._describe_steps(steps), notes

    # Wording that appears in the example-sentence hint but that nobody
    # says when reporting a measurement.
    _HINT_ONLY_PHRASES = ("のいずれか",)

    def _looks_like_hint_echo(self, text):
        """Whisper sometimes "hears" its hint in a very short or unclear
        clip (the first live session produced 「損失は基準値以下のいずれかです」
        from 1.2 seconds of audio). True if `text` contains wording that only
        the hint uses, or is nothing but a piece of the hint."""
        if any(phrase in text for phrase in self._HINT_ONLY_PHRASES):
            return True
        hint = self._style_hint() or ""
        core = "".join(ch for ch in text if ch.isalnum())
        flat_hint = "".join(ch for ch in hint if ch.isalnum())
        return len(core) >= 6 and core in flat_hint

    @staticmethod
    def _flat(text):
        return "".join(ch for ch in unicodedata.normalize("NFKC", text) if ch.isalnum() or ch == ".")

    def _hint_sentence_echoes(self, text):
        """Sentences of `text` that are word for word a value sentence of
        the recognition hint (「励磁電流は1.42です」 — the latest value in
        the sheet). In the two-person test Whisper wrote exactly that where
        「備考、特になし」 was said. A real reading can match too (the same
        変圧比 for every unit), so it is only pointed out, not dropped."""
        hint = self._style_hint() or ""
        hint_sentences = {self._flat(h) for h in hint.split("。") if any(ch.isdigit() for ch in h)}
        hint_sentences.discard("")
        echoes = []
        for sentence in re.split(r"[。、]", text):
            flat = self._flat(sentence)
            if len(flat) >= 4 and flat in hint_sentences:
                echoes.append(sentence.strip())
        return echoes

    def _describe_steps(self, steps):
        parts = []
        for kind, payload in steps:
            if kind == "command":
                parts.append(t("preview_next_row" if payload == "next_row" else "preview_undo"))
                continue
            for column, is_key, _kind, val, _raw in payload:
                shown = "?" if val in (None, "") else self._format_id(val)
                parts.append(f"[{column}={shown}]" if is_key else f"{column}={shown}")
        return "  ".join(parts)

    def _open_review(self):
        """When a session's last entry has been recognized."""
        self._set_status("idle")
        if not self._session_records:
            self._log(t("review_nothing"))
            return
        ReviewWindow(self, self._session_records, self._session_wav)

    # ---------------- minutes (議事録) ----------------

    def _minutes_config(self):
        """LR-system's LLM settings, with any "minutes" overrides from
        app_settings.json (e.g. {"model": "qwen3.5:9b", "url": ...})."""
        overrides = load_app_settings().get("minutes")
        return dict(minutes.DEFAULT_CONFIG, **(overrides if isinstance(overrides, dict) else {}))

    def _make_minutes(self):
        """
        「議事録を作成...」: minutes of a witness test from a saved session
        transcript (who said what, as told apart by the Bluetooth earphone),
        written by a local LLM through Ollama — LR-system's two-stage
        method, ported. Asks for the transcript and the test's details,
        then works in the background: the speech model is taken off the
        graphics card first (both don't fit at once on an 8 GB card) and
        put back afterwards.
        """
        if self.session is not None:
            messagebox.showinfo(t("minutes_button"), t("minutes_not_during_session"))
            return
        if getattr(self, "_minutes_busy", False):
            messagebox.showinfo(t("minutes_button"), t("minutes_busy"))
            return
        base = os.path.dirname(os.path.abspath(self.excel.filepath)) if self.excel else os.getcwd()
        folder = os.path.join(base, "voice_sessions")
        path = filedialog.askopenfilename(
            title=t("minutes_choose_transcript"), initialdir=folder if os.path.isdir(folder) else base,
            filetypes=[("Transcript", "*.transcript.jsonl"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            records, _wav = load_transcript(path)
        except (OSError, UnicodeDecodeError) as e:
            self._log(t("review_load_error", error=str(e)))
            return
        if not minutes.transcript_text(records).strip():
            self._log(t("minutes_empty_transcript"))
            return
        if not minutes.has_speakers(records) and not messagebox.askyesno(
                t("minutes_button"), t("minutes_no_speakers")):
            return
        self._minutes_details_dialog(path, records)

    def _minutes_details_dialog(self, path, records):
        """The test's details for the minutes' header — remembered for next
        time (except the date, which is the session's)."""
        saved = load_app_settings().get("minutes_details") or {}
        started = None
        try:
            with open(path, encoding="utf-8") as f:
                started = json.loads(f.readline()).get("started")
        except (OSError, ValueError):
            pass
        day = datetime.date.fromisoformat(started[:10]) if started else datetime.date.today()

        win = tk.Toplevel(self.root)
        win.title(t("minutes_button"))
        win.resizable(False, False)
        ttk.Label(win, text=t("minutes_details_intro"), padding=(12, 10, 12, 4), justify="left",
                  wraplength=int(640 * self.geom_scale)).pack(anchor="w")
        fields = [("trial_name", t("minutes_trial_name"), saved.get("trial_name", "")),
                  ("location", t("minutes_location"), saved.get("location", "")),
                  ("date", t("minutes_date"), f"{day.year}年{day.month}月{day.day}日"),
                  ("client", t("minutes_client_attendees"), saved.get("client", "")),
                  ("our_side", t("minutes_our_attendees"), saved.get("our_side", ""))]
        variables = {}
        for key, label, value in fields:
            row = ttk.Frame(win, padding=(12, 4))
            row.pack(fill="x")
            ttk.Label(row, text=label, width=14).pack(side="left")
            variables[key] = tk.StringVar(value=value)
            ttk.Entry(row, textvariable=variables[key], width=40).pack(side="left", fill="x", expand=True)
        ttk.Label(win, text=t("minutes_attendees_hint"), foreground="#666666", padding=(12, 0)).pack(anchor="w")

        def names(text):
            return [n.strip() for n in re.split(r"[,、，]", text) if n.strip()]

        def start():
            values = {key: var.get().strip() for key, var in variables.items()}
            settings = load_app_settings()
            settings["minutes_details"] = {k: values[k] for k in ("trial_name", "location", "client", "our_side")}
            save_app_settings(settings)
            meta = {"trial_name": values["trial_name"], "location": values["location"], "date": values["date"],
                    "attendees": {"client": names(values["client"]), "our_side": names(values["our_side"])}}
            win.destroy()
            self._minutes_busy = True
            threading.Thread(target=self._minutes_worker, args=(path, records, meta), daemon=True).start()

        buttons = ttk.Frame(win, padding=12)
        buttons.pack(fill="x")
        ttk.Button(buttons, text=t("cancel"), command=win.destroy).pack(side="right")
        ttk.Button(buttons, text=t("minutes_start"), command=start, style="Accent.TButton").pack(
            side="right", padx=(0, 8))

    def _minutes_worker(self, path, records, meta):
        cfg = self._minutes_config()
        client = OllamaClient(cfg.get("url") or minutes.DEFAULT_URL)
        result = None
        freed = False
        try:
            if not client.is_ready():
                self._log(t("minutes_ollama_not_running" if platform_support.IS_WINDOWS
                            else "minutes_ollama_not_running_linux"))
                return
            if not client.has_model(cfg["model"]):
                self._log(t("minutes_model_missing", model=cfg["model"]))
                return
            try:
                from minutes.formatter import generate_docx
            except ImportError:
                self._log(t("minutes_docx_missing", command=f'"{sys.executable}" -m pip install python-docx==1.1.2'))
                return
            # Graphics memory: the speech model off first; back afterwards.
            had_model = self.transcriber is not None
            self.transcriber = None
            freed = True
            import gc
            gc.collect()
            if had_model:
                self._log(t("minutes_speech_model_freed"))
            started = time.perf_counter()
            self._log(t("minutes_started", model=cfg["model"]))

            def progress(stage, done, total):
                if stage == "stage1":
                    self._set_status("minutes_stage1", done=done + 1, total=total)
                else:
                    self._set_status("minutes_stage2")

            results = self._test_results_for(records)
            if results:
                self._log(t("minutes_results_rows", count=len(results["rows"]),
                            ids=", ".join(str(r[results["columns"].index(results["id_column"])])
                                          for r in results["rows"])))
            else:
                self._log(t("minutes_no_results"))
            try:
                result, info = minutes.build_minutes(minutes.transcript_text(records), meta, cfg, client, progress,
                                                     results_table=bool(results))
                if results:
                    result["test_results"] = results
                    # The AI didn't always follow the rule (9B model): items
                    # with nothing from the client, already settled, are
                    # readings — they are in the 試験結果 table already.
                    kept = [d for d in result.get("discussions") or []
                            if (d.get("client_request") or "").strip() or d.get("status") != "合意済み"]
                    dropped = len(result.get("discussions") or []) - len(kept)
                    if dropped:
                        result["discussions"] = kept
                        self._log(t("minutes_readings_dropped", count=dropped))
                out_dir = os.path.dirname(os.path.abspath(self.excel.filepath)) if self.excel else \
                    os.path.dirname(os.path.dirname(os.path.abspath(path)))
                stem = os.path.basename(path).replace(".transcript.jsonl", "")
                out_path = os.path.join(out_dir, f"議事録_{stem}.docx")
                generate_docx(result, out_path)
            except (OllamaError, OSError) as e:
                self._log(t("minutes_failed", error=str(e)))
                result = None
                return
            self._log(t("minutes_saved", path=out_path, topics=len(result.get("discussions") or []),
                        actions=len(result.get("action_items") or []),
                        seconds=f"{time.perf_counter() - started:.0f}"))
            if not info.get("stage2_parse_ok", True):
                self._log(t("minutes_fallback_used"))
            self.event_queue.put(("minutes_done", out_path))
        finally:
            if freed:
                try:
                    client.unload_model(cfg["model"])
                except Exception:
                    pass
                self._set_status("model_loading")
                self._load_model()
            else:
                self._set_status("idle")
            self._minutes_busy = False

    def _test_results_for(self, records):
        """
        The measured values for the minutes' 試験結果 table, straight from
        the open sheet: the rows of the units whose ID (serial number) was
        said in the session — by our side, the one reading the values.
        {"columns": [...], "rows": [[...], ...], "id_column": ...}, or None
        (no sheet, no ID column, or none of its IDs in the transcript).
        """
        excel = self.excel
        if not excel or not excel.key_columns:
            return None
        id_column = next((c for c in excel.key_columns if not excel.is_date_column(c)), excel.key_columns[0])
        said = canonical_id(" ".join(r.get("text") or "" for r in records))
        if not said:
            return None
        columns = sorted(excel.headers, key=excel.headers.get)
        ws = excel.ws
        rows = []
        for r in range(2, excel._last_data_row() + 1):
            value = ws.cell(row=r, column=excel.headers[id_column]).value
            if value in (None, ""):
                continue
            flat = canonical_id(self._format_id(value))
            digits = id_digits(value)
            if (flat and flat in said) or (len(digits) >= 5 and digits in said):
                rows.append([self._results_cell(ws.cell(row=r, column=excel.headers[c]).value) for c in columns])
        if not rows:
            return None
        # Columns empty for every one of these units are left out.
        keep = [i for i, c in enumerate(columns) if c == id_column or any(row[i] != "" for row in rows)]
        return {"columns": [columns[i] for i in keep], "rows": [[row[i] for i in keep] for row in rows],
                "id_column": id_column}

    def _results_cell(self, value):
        if value in (None, ""):
            return ""
        if isinstance(value, datetime.datetime):
            value = value.date()
        if isinstance(value, datetime.date):
            return value.isoformat()
        return self._format_id(value)

    def _minutes_done(self, out_path):
        if messagebox.askyesno(t("minutes_button"), t("minutes_open_now", path=os.path.basename(out_path))):
            try:
                platform_support.open_with_default_app(out_path)   # Word / LibreOffice Writer
            except (AttributeError, OSError) as e:
                self._log(t("minutes_open_failed", error=str(e)))

    def _open_transcript(self):
        """"Review transcript...": a saved session, to review or apply again
        (e.g. after changing keywords)."""
        if not self.excel:
            messagebox.showinfo(t("no_file_msgbox_title"), t("no_file_msgbox_body"))
            return
        folder = os.path.join(os.path.dirname(os.path.abspath(self.excel.filepath)), "voice_sessions")
        path = filedialog.askopenfilename(
            title=t("review_open"), initialdir=folder if os.path.isdir(folder) else None,
            filetypes=[("Transcript", "*.transcript.jsonl"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            records, wav = load_transcript(path)
        except (OSError, UnicodeDecodeError) as e:
            self._log(t("review_load_error", error=str(e)))
            return
        if not records:
            self._log(t("review_nothing"))
            return
        ReviewWindow(self, records, wav)

    def _beep(self, success):
        """A short high tone when an entry was written, a low one when
        nothing usable was heard — hands-free means not watching the
        screen. "session_beeps": false in app_settings.json turns it off."""
        if not self.session_beeps:
            return
        frequency, duration = (1320, 90) if success else (440, 250)
        platform_support.beep(frequency, duration)

    # ---------------- importing a pre-recorded session ----------------

    def _import_recording(self):
        if not self.excel:
            messagebox.showinfo(t("no_file_msgbox_title"), t("no_file_msgbox_body"))
            return
        if self.transcriber is None:
            messagebox.showinfo(t("speech_settings"), t("model_not_loaded"))
            return

        path = filedialog.askopenfilename(
            title=t("import_recording"),
            filetypes=[("Audio files", "*.wav *.mp3 *.m4a"), ("All files", "*.*")],
        )
        if not path:
            return

        ext = os.path.splitext(path)[1].lower()
        if ext not in SUPPORTED_EXTENSIONS:
            messagebox.showerror(t("import_error_title"), t("import_unsupported_format", ext=ext))
            return

        # A session's backup recording with the earphone's next to it: it
        # can be processed again as a session — speakers told apart with the
        # current method, a new transcript, the review window.
        bt_path = os.path.splitext(path)[0] + "_bt.wav"
        if ext == ".wav" and os.path.exists(bt_path) and self.session is None:
            answer = messagebox.askyesnocancel(t("reprocess_title"), t("reprocess_body"))
            if answer is None:
                return
            if answer:
                threading.Thread(target=self._reprocess_session, args=(path, bt_path), daemon=True).start()
                return

        threading.Thread(target=self._import_worker, args=(path,), daemon=True).start()

    def _reprocess_session(self, path, bt_path):
        """
        A saved session recorded with the Bluetooth earphone, processed
        again: cut into entries as during the session, recognized with word
        times, each part labelled our side / client with the current speaker
        detection. Writes a new transcript next to the old one
        (…_reprocessed.transcript.jsonl; the old one is kept) and opens the
        review window — nothing reaches the sheet until Apply.
        """
        self._set_status("importing_loading")
        self._log(t("reprocess_started", path=os.path.basename(path)))
        try:
            audio = load_audio_file(path)
            earphone = load_audio_file(bt_path)
        except RuntimeError as e:
            self._log(t("import_load_error", error=str(e)))
            self._set_status("idle")
            return
        timing = None
        try:
            with open(bt_timing_path(bt_path), encoding="utf-8") as f:
                timing = json.load(f)
        except (OSError, ValueError):
            pass

        detector = SpeakerDetector()
        if getattr(self, "speaker_share", None) is not None:
            detector.SEGMENT_ACTIVE_RATIO = self.speaker_share
        block = SESSION_FRAME
        bt_offsets = list(range(0, len(earphone), block))
        bt_starts = bt_session_times(np.array(bt_offsets), len(audio), timing)
        fed = {"bt": 0, "main": 0}

        def feed_until(seconds):
            """Both recordings into the detector up to `seconds` — in order,
            as during the session (it keeps only the last two minutes)."""
            while fed["bt"] < len(bt_offsets) and bt_starts[fed["bt"]] < seconds:
                i = bt_offsets[fed["bt"]]
                detector.add_audio(earphone[i:i + block], float(bt_starts[fed["bt"]]))
                fed["bt"] += 1
            while fed["main"] < len(audio) and fed["main"] / AUDIO_SAMPLE_RATE < seconds:
                detector.add_main_audio(audio[fed["main"]:fed["main"] + block], fed["main"] / AUDIO_SAMPLE_RATE)
                fed["main"] += block

        # Entries cut exactly as a live session cuts them.
        splitter = EntrySplitter(silero_speech_prob())
        entries = []
        for i in range(0, len(audio) - block + 1, block):
            entry = splitter.feed(audio[i:i + block])
            if entry is not None:
                entries.append((entry, splitter.last_start))
        entry = splitter.flush()
        if entry is not None:
            entries.append((entry, splitter.last_start))

        self.event_queue.put(("transcript_clear", None))
        self._session_detector = detector
        self._speaker_counts = {"our_side": 0, "client": 0}
        self._session_records = []
        self._session_wav = path
        new_path = os.path.splitext(path)[0] + "_reprocessed.transcript.jsonl"
        try:
            writer = TranscriptWriter(new_path, path, self.excel.filepath if self.excel else None)
        except OSError as e:
            self._log(t("session_backup_error", error=str(e)))
            writer = None
        try:
            for number, (entry_audio, start) in enumerate(entries, 1):
                self._set_status("importing_progress", current=number, total=len(entries))
                feed_until(start + len(entry_audio) / AUDIO_SAMPLE_RATE + 1.0)
                for record in self._record_session_entry(entry_audio, start):
                    self._session_records.append(record)
                    if writer:
                        try:
                            writer.add(record)
                        except OSError as e:
                            self._log(t("session_backup_error", error=str(e)))
        finally:
            self._session_detector = None
        self._log(t("session_speakers_summary", ours=self._speaker_counts["our_side"],
                    client=self._speaker_counts["client"]))
        if writer:
            self._log(t("reprocess_saved", path=new_path))
        self.event_queue.put(("session_review", None))

    def _import_worker(self, path):
        self.event_queue.put(("transcript_clear", None))
        self._set_status("importing_loading")
        self._log(t("import_started", path=os.path.basename(path)))

        try:
            audio = load_audio_file(path)
        except RuntimeError as e:
            self._log(t("import_load_error", error=str(e)))
            self._set_status("idle")
            return

        segments = segment_recording(audio)
        if not segments:
            self._log(t("import_no_speech"))
            self._set_status("idle")
            return

        total = len(segments)
        self._log(t("import_segments_found", count=total))
        started = time.perf_counter()

        applied = 0
        skipped = 0

        for i, (start, end, chunk) in enumerate(segments):
            self._set_status("importing_progress", current=i + 1, total=total)
            try:
                text = self.transcriber.transcribe(chunk, **self._hints())
            except Exception as e:
                self._log(t("import_segment_error", index=i + 1, error=str(e)))
                skipped += 1
                continue

            notes = []
            steps = self._handle_transcript(text, log=notes.append)
            notes = [n for n in notes if n != t("no_keyword_heard", text=text)]
            # What was heard and what it will write, like a live session's
            # log, so a wrong cell can be traced to the words behind it.
            self._log(t("session_heard", time=format_offset(start / AUDIO_SAMPLE_RATE), text=text.strip(),
                        preview=self._describe_steps(steps or []) or t("preview_nothing")))
            for note in notes:
                self._log(note)
            if not steps:
                skipped += 1
                continue

            # Apply on the main thread and wait for each step to finish
            # before moving on — row state (current row, ID lookups) must
            # stay in the same order the entries were spoken in, and
            # confirmation dialogs are auto-approved here since batch
            # import runs unattended.
            timed_out = False
            for kind, payload in steps:
                done_event = threading.Event()
                self.event_queue.put(("batch_step", (kind, payload, done_event)))
                if not done_event.wait(timeout=20):
                    self._log(t("import_step_timeout", index=i + 1))
                    timed_out = True
                    break
            if timed_out:
                skipped += 1
            else:
                applied += 1

        self._log(t("import_finished", applied=applied, skipped=skipped, total=total))
        self._log(t(
            "import_time",
            audio=f"{len(audio) / AUDIO_SAMPLE_RATE:.0f}", seconds=f"{time.perf_counter() - started:.0f}",
        ))
        self._set_status("idle")

    # ---------------- applying parsed fields (main thread only) ----------------

    def _log_problem(self, text):
        """Logs a value that couldn't be written — and, while the review
        window is applying entries (it sets self._apply_problems to a
        list), keeps it for the summary it shows afterwards."""
        self._log(text)
        problems = getattr(self, "_apply_problems", None)
        if problems is not None:
            problems.append(text)

    def _apply_fields(self, fields, auto_confirm_new_row=False):
        key_fields = [(col, kind, val) for col, is_key, kind, val, raw in fields if is_key]
        normal_fields = [(col, val, raw) for col, is_key, kind, val, raw in fields if not is_key]
        criteria = [(col, kind, val) for col, kind, val in key_fields if val not in (None, "")]

        carried = []
        if criteria:
            # IDs spoken one per breath belong to the same record
            # (「日付は10月5日。」 … 「製造番号はTR-90524です。」), so the IDs
            # from the directly preceding ID-only utterance are carried
            # over and looked up together with the ones spoken now.
            spoken_columns = {col for col, _kind, _val in criteria}
            carried = [c for c in self._pending_ids if c[0] not in spoken_columns]
            if not self._go_to_row(criteria, carried, auto_confirm_new_row):
                self._pending_ids = []
                self._refresh_grid()
                return  # new row declined: drop the rest of this utterance too

        # Only an utterance of nothing but IDs leaves them pending; once a
        # value has been written the record is under way.
        self._pending_ids = carried + criteria if criteria and not normal_fields else []

        for col, val, raw in normal_fields:
            if val is None:
                self._log_problem(t("couldnt_parse_number", column=col, text=raw.strip()))
            else:
                try:
                    self.excel.set_value(col, val)
                except Exception as e:
                    self._log_problem(t("write_error", error=str(e)))

        # An entry cut mid-sentence (a live session cuts one that runs past
        # 30 s) can end in the middle of a remark: 「…超えているため、」.
        # Remember it, so the start of the next entry can finish it.
        self._open_text = None
        self._open_id = None
        for col, is_key, kind, val, raw in fields:
            if is_key and kind == "text" and isinstance(val, str) and re.fullmatch(r"[A-Z]+", val) \
                    and parse_code_prefix(raw):
                self._open_id = (self.excel.current_row, col, val)
        if fields:
            col, is_key, kind, val, raw = fields[-1]
            # Open: nothing after the keyword yet (「…備考、」 then a pause),
            # or the sentence not finished (no 。 at the end: 「…支障を」).
            ending = (raw or "").rstrip(" \u3000")
            if (not is_key and kind == "text" and self._is_free_text(col)
                    and (val in (None, "") or not ending.endswith(("。", "！", "？", ".", "!", "?")))):
                self._open_text = (self.excel.current_row, col,
                                   "、" if ending.endswith(("、", ",", "，")) else "")

        self._refresh_grid()

    def _go_to_row(self, criteria, carried, auto_confirm_new_row):
        """
        Moves to the row identified by the ID values just spoken
        (`criteria`) together with any carried over from the previous
        ID-only utterance (`carried`) — finding it, completing the row
        that was just started, or creating a new one. Returns False only
        if the user declined to create a new row.
        """
        def describe(crit):
            return ", ".join(f"{c}={self._format_id(v)}" for c, _k, v in crit)

        def write_ids(crit):
            for col, _kind, val in crit:
                try:
                    self.excel.set_value(col, val)
                except Exception as e:
                    self._log_problem(t("write_error", error=str(e)))

        full = carried + criteria
        matched_by = describe(full)
        matched_by_number = False

        row = self.excel.find_row_by_criteria(full)
        if row is None:
            # No exact match — but the letters of a serial number are
            # misheard far more often than its digits, so a single row
            # with the same digits is very likely the one meant
            # ("DR90524" heard, "TR-90524" in the sheet).
            loose = self.excel.find_row_by_id_digits(full)
            if loose is not None:
                loose_row, differences = loose
                heard = ", ".join(self._format_id(v) for _c, v, _cell in differences)
                existing = ", ".join(str(cell) for _c, _v, cell in differences)
                if auto_confirm_new_row or messagebox.askyesno(
                    t("loose_row_confirm_title"),
                    t("loose_row_confirm_body", heard=heard, existing=existing),
                ):
                    row = loose_row
                    matched_by_number = True
                    self._log(t("matched_row_by_number", heard=heard, existing=existing))
        if row is None and carried:
            # Nothing has all of those IDs; what was just said may still
            # identify an existing row on its own.
            row = self.excel.find_row_by_criteria(criteria)
            matched_by = describe(criteria)

        if row is not None:
            if row != self._voice_created_row:
                self._voice_created_row = None
            self.excel.current_row = row
            if not matched_by_number:
                self._log(t("matched_row", criteria=matched_by))
            return True

        if self._completes_new_row(criteria):
            # A further ID for the row the previous ID just created, not
            # the start of yet another row.
            write_ids(criteria)
            self._log(t("added_id_to_new_row", criteria=describe(criteria)))
            return True

        if self._row_started_without_id():
            # 「本日の日付は…」 said before the first 「製造番号は…」: the row
            # already begun is this unit's, not a separate one.
            self._voice_created_row = self.excel.current_row
            write_ids(full)
            self._log(t("added_id_to_started_row", criteria=describe(full)))
            return True

        if not (auto_confirm_new_row or messagebox.askyesno(
            t("new_row_confirm_title"), t("new_row_confirm_body", criteria=describe(full))
        )):
            self._log(t("cancelled_new_row"))
            return False

        # Worked out before writing, so the new row isn't compared
        # against itself.
        warnings = self._new_row_warnings(full)
        self._voice_created_row = self.excel.start_new_row()
        write_ids(full)
        self._log(t("created_new_row", criteria=describe(full)))
        for warning in warnings:
            self._log(warning)
        return True

    @staticmethod
    def _format_id(value):
        """ID value as shown in log lines: 90524.0 reads as 90524."""
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value)

    def _row_started_without_id(self):
        """True if the row we're on is the last one with data, has some
        values, and has none of its ID columns filled in yet."""
        excel = self.excel
        row = excel.current_row
        if not excel.key_columns or row < 2 or row != excel._last_data_row():
            return False
        for col in excel.key_columns:
            col_idx = excel.headers.get(col)
            if col_idx is None or excel.ws.cell(row=row, column=col_idx).value not in (None, ""):
                return False
        return True

    def _completes_new_row(self, criteria):
        """True if `criteria` are further IDs for the row that was just
        created by voice: we're still on that row, and every ID column
        being spoken now is still empty in it."""
        row = self._voice_created_row
        if row is None or row != self.excel.current_row:
            return False
        for col, _kind, _val in criteria:
            col_idx = self.excel.headers.get(col)
            if col_idx is None:
                return False
            if self.excel.ws.cell(row=row, column=col_idx).value not in (None, ""):
                return False
        return True

    def _new_row_warnings(self, criteria):
        """
        Sanity checks on the ID values a new row is about to be created
        with — the two things a noisy recording most often gets wrong
        there. Purely informational: the row is still created as heard.
          - a date more than a year from today (a misheard year: 2026
            heard as 2016 or 2020)
          - a serial number whose letters differ from the prefix every
            other entry in that column shares (TR- heard as DR/ER)
        """
        warnings = []
        today = datetime.date.today()
        for col, kind, val in criteria:
            if kind == "date":
                if abs((val - today).days) > 366:
                    warnings.append(t("date_far_from_today", column=col, date=val))
            else:
                prefix = self.excel.common_id_prefix(col)
                if prefix and id_prefix(val) != prefix:
                    warnings.append(t(
                        "id_prefix_differs", column=col,
                        heard=self._format_id(val), prefix=prefix,
                    ))
        return warnings

    # ---------------- grid / row actions ----------------

    def _next_row(self):
        if self.excel:
            self.excel.next_row()
            self._pending_ids = []
            self._refresh_grid()
            self._log(t("moved_to_new_row"))

    def _undo(self):
        if self.excel:
            if self.excel.undo_last():
                self._refresh_grid()
                self._log(t("undid_value"))
            else:
                self._log(t("nothing_to_undo"))

    def _refresh_grid(self):
        if not self.excel:
            return
        # If a cell editor is open (double-click edit in progress), close it
        # without committing — the grid is about to be rebuilt underneath it
        # and a lingering editor would sit misaligned over the new rows.
        active_editor = getattr(self, "_active_cell_editor", None)
        if active_editor is not None and active_editor.winfo_exists():
            active_editor.destroy()
        self._active_cell_editor = None
        headers, rows = self.excel.get_grid()
        self.tree.delete(*self.tree.get_children())
        self.tree["columns"] = headers
        for h in headers:
            self.tree.heading(h, text=h)
            self.tree.column(h, width=100)

        self._tree_row_numbers = {}
        for row_number, row in rows:
            display = ["" if v is None else v for v in row]
            tags = ("current",) if row_number == self.excel.current_row else ()
            item_id = self.tree.insert("", "end", values=display, tags=tags)
            self._tree_row_numbers[item_id] = row_number
        self.tree.tag_configure("current", background="#fff3b0")

    def _on_tree_double_click(self, event):
        region = self.tree.identify("region", event.x, event.y)
        if region != "cell":
            return
        row_id = self.tree.identify_row(event.y)
        col_id = self.tree.identify_column(event.x)
        if not row_id or not col_id:
            return

        row_number = self._tree_row_numbers.get(row_id)
        columns = self.tree["columns"]
        try:
            col_index = int(col_id.replace("#", "")) - 1
        except ValueError:
            return
        if row_number is None or not (0 <= col_index < len(columns)):
            return
        column_name = columns[col_index]

        bbox = self.tree.bbox(row_id, col_id)
        if not bbox:
            return
        x, y, width, height = bbox

        current_value = self.tree.set(row_id, column_name)
        edit_var = tk.StringVar(value=current_value)
        edit_entry = ttk.Entry(self.tree, textvariable=edit_var)
        edit_entry.place(x=x, y=y, width=width, height=height)
        edit_entry.focus()
        edit_entry.select_range(0, "end")
        self._active_cell_editor = edit_entry

        committed = False

        def commit(event=None):
            nonlocal committed
            if committed:
                return
            committed = True
            new_text = edit_var.get()
            if edit_entry.winfo_exists():
                edit_entry.destroy()
            self._active_cell_editor = None
            self._save_cell_edit(row_number, column_name, new_text)

        def cancel(event=None):
            nonlocal committed
            committed = True
            if edit_entry.winfo_exists():
                edit_entry.destroy()
            self._active_cell_editor = None

        def on_destroy(event=None):
            # Destroyed externally (grid refreshed mid-edit): treat as a
            # cancel — the row layout just changed underneath the editor,
            # so silently committing could surprise the user.
            nonlocal committed
            committed = True

        edit_entry.bind("<Return>", commit)
        edit_entry.bind("<Escape>", cancel)
        edit_entry.bind("<FocusOut>", commit)
        edit_entry.bind("<Destroy>", on_destroy)

    def _save_cell_edit(self, row_number, column_name, new_text):
        new_text = new_text.strip()

        if new_text == "":
            val = None
        elif column_name in self.excel.key_columns:
            _, val = parse_identifier(new_text)
        elif column_name in self.excel.text_columns:
            val = new_text
        else:
            try:
                val = float(new_text)
            except ValueError:
                self._log(t("cell_edit_invalid_number", column=column_name, text=new_text))
                return
            self._check_range(column_name, val)

        try:
            self.excel.set_cell(row_number, column_name, val)
        except Exception as e:
            self._log(t("write_error", error=str(e)))
            return

        self._log(t("cell_edited", row=row_number, column=column_name))
        self._refresh_grid()

    # ---------------- event queue (thread-safe UI updates) ----------------

    def _poll_queue(self):
        try:
            while True:
                kind, payload = self.event_queue.get_nowait()
                if kind == "status":
                    status_key, status_text = payload
                    colors = {
                        "recording": "#c42b1c",
                        "session_listening": "#c42b1c",
                        "session_finishing": "#0067c0",
                        "transcribing": "#0067c0",
                        "importing_loading": "#0067c0",
                        "importing_progress": "#0067c0",
                        "minutes_stage1": "#0067c0",
                        "minutes_stage2": "#0067c0",
                        "model_loading": "#9a6a00",
                        "model_downloading": "#9a6a00",
                        "idle": "#107c10",
                    }
                    self.status_label.config(
                        text=status_text,
                        foreground=colors.get(status_key, "#333333"),
                    )
                elif kind == "download":
                    # payload: percent (0-100), or None when the download is over
                    if payload is None:
                        self.download_bar.pack_forget()
                    else:
                        if not self.download_bar.winfo_ismapped():
                            self.download_bar.pack(side="left", padx=(10, 0), before=self.hotkey_label)
                        self.download_bar.config(value=payload)
                elif kind == "log":
                    self.log_text.config(state="normal")
                    self.log_text.insert("end", payload + "\n")
                    self.log_text.see("end")
                    self.log_text.config(state="disabled")
                elif kind == "transcript":
                    self._append_transcript(payload)
                elif kind == "transcript_clear":
                    self.transcript_text.config(state="normal")
                    self.transcript_text.delete("1.0", "end")
                    self.transcript_text.config(state="disabled")
                elif kind == "apply_fields":
                    self._apply_fields(payload)
                elif kind == "batch_step":
                    step_kind, step_payload, done_event = payload
                    try:
                        if step_kind == "fields":
                            self._apply_fields(step_payload, auto_confirm_new_row=True)
                        elif step_kind == "command":
                            if step_payload == "next_row":
                                self._next_row()
                            elif step_payload == "undo":
                                self._undo()
                    finally:
                        done_event.set()
                elif kind == "session_ended":
                    self._session_ended(payload)
                elif kind == "session_review":
                    self._open_review()
                elif kind == "minutes_done":
                    self._minutes_done(payload)
                elif kind == "command":
                    if payload == "next_row":
                        self._next_row()
                    elif payload == "undo":
                        self._undo()
        except queue.Empty:
            pass
        self.root.after(100, self._poll_queue)

    def on_close(self):
        if self.recorder:
            self.recorder.stop_listening()
        if self.session is not None:
            self.session.stop(wait=True)  # closes the backup recording properly
        self._remember_window_size()
        self.root.destroy()


def _enable_high_dpi():
    """On Windows, declare the process DPI-aware BEFORE the Tk window is
    created. Without this, on displays scaled above 100% (125%/150% is
    standard on modern laptops) Windows renders the app at low resolution
    and bitmap-stretches it, which is what makes text look blurry.
    Returns the display scale factor (1.0 = 100%)."""
    if sys.platform != "win32":
        return 1.0
    import ctypes
    try:
        # Per-monitor DPI awareness (Windows 8.1+): crisp on any monitor,
        # including multi-monitor setups with different scale factors.
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            # System DPI awareness fallback (Vista+)
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            return 1.0
    try:
        return ctypes.windll.shcore.GetScaleFactorForDevice(0) / 100.0
    except Exception:
        return 1.0


def _display_scale():
    """The display scaling to draw the window at: Windows' own setting, or
    on Linux the desktop's text scaling. "ui_scale" in app_settings.json
    (e.g. 1.5) overrides it, for a screen where it comes out wrong."""
    scale = _enable_high_dpi()
    if platform_support.IS_LINUX:
        scale = platform_support.linux_display_scale()
    try:
        override = float(load_app_settings().get("ui_scale") or 0)
    except (TypeError, ValueError):
        override = 0
    return override if override > 0 else scale


def main():
    scale = _display_scale()
    root = tk.Tk()
    if scale > 1.0:
        # Now that the process is DPI-aware, Tk needs to be told to draw
        # everything proportionally larger — point-sized fonts follow this
        # automatically; the window geometry is scaled explicitly below.
        root.tk.call("tk", "scaling", scale * (96 / 72))
    app = App(root, ui_scale=scale)
    root.protocol("WM_DELETE_WINDOW", app.on_close)
    root.mainloop()


if __name__ == "__main__":
    main()
