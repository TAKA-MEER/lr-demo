"""
main.py - Voice-to-Excel offline filler

Hold a hotkey, speak a column keyword followed by a number, release.
The value gets written into the current row of your Excel file.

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
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog
import tkinter.font as tkfont

import i18n
from i18n import t
from excel_manager import ExcelManager
from keyword_matcher import (
    build_alias_map, split_into_segments, split_on_commands, unassigned_tail,
    is_session_marker_only,
    COMMAND_NEXT_ROW, COMMAND_UNDO,
)
from number_parser import parse_number
from identifier_parser import parse_identifier, parse_date, id_prefix
from text_parser import parse_text_value, trim_lead_in
from expected_values import match_expected_value, match_expected_value_at_keyword
from recorder import PushToTalkRecorder
from transcriber import Transcriber
from compute_device import GPU_LIBS_MISSING, GPU_NONE, gpu_install_command, nvidia_gpu_count
import presets

try:
    import sv_ttk
    SV_TTK_AVAILABLE = True
except ImportError:
    SV_TTK_AVAILABLE = False
from audio_file_loader import load_audio_file, SUPPORTED_EXTENSIONS
from audio_segmenter import segment_recording
from session_recorder import ListeningSession
from session_review import (
    ReviewWindow, TranscriptWriter, format_offset, load_transcript, transcript_path_for,
)

DEFAULT_HOTKEY = "`"
DEFAULT_MODEL_SIZE = "medium"
DEFAULT_LANGUAGE = "ja"  # speech-recognition language (separate from GUI language)
AUDIO_SAMPLE_RATE = 16000  # what the recorder and the file loader both produce
JP_FONT = ("Yu Gothic UI", 11)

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


def load_config(xlsx_path, headers):
    path = config_path_for(xlsx_path)
    found_config = os.path.exists(path)
    if found_config:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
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
    with open(path, "w", encoding="utf-8") as f:
        json.dump({
            "aliases": aliases, "hotkey": hotkey,
            "key_columns": key_columns, "text_columns": text_columns,
            "expected_values": expected_values, "expected_ranges": expected_ranges,
        }, f, indent=2)


class App:
    def __init__(self, root, ui_scale=1.0):
        self.root = root
        self.ui_scale = max(ui_scale, 1.0)
        # Overall font enlargement: DPI scale (already applied to point sizes by
        # Tk) times an explicit boost so text is comfortably readable even at
        # 100% display scaling. self.jp_font / self.font() derive from this.
        self.font_scale = FONT_SCALE
        self.jp_font = (JP_FONT[0], max(1, round(JP_FONT[1] * self.font_scale)))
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
        # Hands-free session (see _toggle_session): time limit, whether
        # to beep after each entry, and the session currently running.
        try:
            self.session_minutes = max(1, int(settings.get("session_minutes", 30)))
        except (TypeError, ValueError):
            self.session_minutes = 30
        self.session_beeps = settings.get("session_beeps", True) is not False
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
        self.expected_ranges = {}
        self.alias_map = {}
        self.hotkey = DEFAULT_HOTKEY
        self.recorder = None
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
        self.status_label = ttk.Label(status_frame, font=self.font("Segoe UI", 13, "bold"))
        self.status_label.pack(side="left")
        self.hotkey_label = ttk.Label(status_frame, foreground="#777777")
        self.hotkey_label.pack(side="left", padx=(6, 0))

        text_kwargs = dict(
            wrap="word", font=self.jp_font, relief="flat", borderwidth=0,
            highlightthickness=1, highlightbackground="#d9d9d9",
            highlightcolor="#0067c0", background="#fafafa", padx=8, pady=6,
        )

        self.transcript_frame = ttk.LabelFrame(self.root, padding=10)
        self.transcript_frame.pack(fill="x", padx=14, pady=(4, 6))
        self.transcript_text = tk.Text(self.transcript_frame, height=3, **text_kwargs)
        self.transcript_text.pack(fill="x")

        self.log_frame = ttk.LabelFrame(self.root, padding=10)
        self.log_frame.pack(fill="x", padx=14, pady=6)
        self.log_text = tk.Text(self.log_frame, height=4, state="disabled", **text_kwargs)
        self.log_text.pack(fill="x")

        self.grid_frame = ttk.LabelFrame(self.root, padding=10)
        self.grid_frame.pack(fill="both", expand=True, padx=14, pady=(6, 4))
        self.grid_hint_label = ttk.Label(self.grid_frame, foreground="#888888", font=self.font("Segoe UI", 9))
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
        self.hotkey_label.config(text=t("hold_to_talk", key=self.hotkey))
        self.transcript_frame.config(text=t("live_transcript"))
        self.log_frame.config(text=t("log"))
        self.grid_frame.config(text=t("spreadsheet"))
        self.grid_hint_label.config(text=t("grid_edit_hint"))
        self.btn_new_row.config(text=t("new_row"))
        self.btn_undo.config(text=t("undo_last"))
        self.btn_session.config(text=t("session_stop" if self.session else "session_start"))
        self.btn_review.config(text=t("review_open"))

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
            )
            self._loaded_speech_settings = requested
            self._set_status("idle")
            self._log(t("model_loaded"))
            self._log_model_device()
        except Exception as e:
            self._set_status("idle")
            self._log(self._describe_load_error(e, requested["model_size"]))
            self._keep_previous_model(requested)
        finally:
            if use_gpu:
                self._mark_gpu_starting(False)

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
        win.geometry(f"{int(420 * self.geom_scale)}x{int(350 * self.geom_scale)}")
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

            app_settings = load_app_settings()
            app_settings.update(new_settings)
            app_settings["session_minutes"] = self.session_minutes
            save_app_settings(app_settings)

            win.destroy()
            if changed:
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
            if expected:
                sentences.append(f"{name}は{'、'.join(expected)}のいずれかです。")
                continue
            latest = self._latest_value(column)
            if isinstance(latest, (datetime.date, datetime.datetime)) or (latest is None and "日付" in name):
                sentences.append(f"本日の{name}は{today_text}。" if "日付" in name else f"{name}は{today_text}。")
            elif latest is None or column in self.excel.text_columns:
                names_only.append(name)
            else:
                sentences.append(f"{name}は{self._format_id(latest)}です。")
        hint = "".join(sentences)
        if names_only:
            hint += "、".join(names_only) + "。"
        return hint or None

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
        self.hotkey_label.config(text=t("hold_to_talk", key=self.hotkey))
        self.file_label.config(text=os.path.basename(path))

        self._restart_recorder()
        self._refresh_grid()
        self._log(t("opened_file", path=path))
        if not found_config:
            self._log(t("no_saved_config", config_name=os.path.basename(config_path_for(path))))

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
            self.hotkey_label.config(text=t("hold_to_talk", key=self.hotkey))
            if self.excel:
                save_config(
                    self.excel.filepath, self.aliases, self.hotkey,
                    self.excel.key_columns, self.excel.text_columns,
                    self.expected_values, self.expected_ranges,
                )
            self._restart_recorder()

    # ---------------- recording ----------------

    def _restart_recorder(self):
        if self.recorder:
            self.recorder.stop_listening()
        self.recorder = PushToTalkRecorder(
            hotkey=self.hotkey,
            on_recording_start=self._on_ptt_start,
            on_recording_stop=self._on_audio_ready,
        )
        try:
            self.recorder.start_listening()
        except Exception as e:
            self._log(t("hotkey_listener_error", error=str(e)))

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
        for kind, payload in parts:
            if kind == "command":
                steps.append(("command", payload))
            else:
                fields = self._parse_fields(payload, log)
                if fields:
                    steps.append(("fields", fields))

        if not steps:
            # 「記録を開始します」 on its own is expected to hold no data.
            if not is_session_marker_only(text):
                log(t("no_keyword_heard", text=text))
            return None
        return steps

    def _parse_fields(self, text, log=None):
        """
        Works out the column values spoken in `text` — one stretch of an
        utterance with no voice command in it. Returns a fields list for
        _apply_fields, or None if no keyword was heard.
        """
        log = log or self._log
        segments = split_into_segments(text, self.alias_map, with_spans=True)
        if not segments:
            return None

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
        for column, value_text, was_fuzzy, kw_start, kw_end, is_last in segments:
            if was_fuzzy:
                log(t("fuzzy_match_used", column=column))
            single_value = True  # a number, an ID, or one of a fixed set of words
            if column in self.excel.key_columns:
                kind, val = parse_identifier(value_text)
                fields.append((column, True, kind, val, value_text))
            elif column in self.excel.text_columns:
                expected = self.expected_values.get(column)
                val = match_expected_value(value_text, expected) if expected else None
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
            else:
                val = parse_number(value_text)
                if val is not None:
                    self._check_range(column, val, log)
                fields.append((column, False, "number", val, value_text))

            if is_last and single_value:
                leftover = unassigned_tail(value_text)
                if leftover:
                    log(t("unassigned_text", column=column, text=leftover))

        return fields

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
        if not self.excel:
            messagebox.showinfo(t("no_file_msgbox_title"), t("no_file_msgbox_body"))
            return
        if self.transcriber is None:
            messagebox.showinfo(t("speech_settings"), t("model_not_loaded"))
            return

        entries = queue.Queue()
        session = ListeningSession(
            on_entry=lambda audio, start: entries.put((audio, start)),
            on_stopped=lambda reason: self.event_queue.put(("session_ended", reason)),
            wav_path=self._session_wav_path(),
            max_seconds=self.session_minutes * 60,
        )
        try:
            session.start()
        except Exception as e:
            self._log(t("session_mic_error", error=str(e)))
            return
        self.session = session
        self._session_entries = entries
        self._session_records = []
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
        pending = self._session_entries.qsize() + (1 if self._session_busy else 0)
        self._set_status("session_listening", elapsed=f"{elapsed // 60}:{elapsed % 60:02d}", pending=pending)
        self.root.after(1000, self._tick_session)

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
                record = self._record_session_entry(audio, start)
            finally:
                self._session_busy = False
            if record is not None:
                self._session_records.append(record)
                if self._session_transcript:
                    try:
                        self._session_transcript.add(record)
                    except OSError as e:
                        self._log(t("session_backup_error", error=str(e)))
            self._beep(record is not None and record["would_write"])
        self.event_queue.put(("session_review", None))

    def _record_session_entry(self, audio, start):
        """Recognizes one entry and logs it as heard, with the preview of
        what it would write and any warnings. Returns the record for the
        transcript and review, or None if nothing was recognized."""
        transcriber = self.transcriber
        if transcriber is None:
            self._log(t("model_not_loaded"))
            return None
        try:
            text = transcriber.transcribe(audio, **self._hints()).strip()
        except Exception as e:
            self._log(t("transcription_error", error=str(e)))
            return None
        if not text:
            return None
        self.event_queue.put(("transcript", text))
        preview, notes = self._preview_transcript(text)
        self._log(t("session_heard", time=format_offset(start), text=text,
                    preview=preview or t("preview_nothing")))
        for note in notes:
            self._log("      ⚠ " + note)
        return {"start": start, "end": start + len(audio) / AUDIO_SAMPLE_RATE, "text": text,
                "would_write": bool(preview)}

    def _preview_transcript(self, text):
        """What `text` would do if applied — e.g. "[製造番号=TR-90524]
        巻線抵抗=100" — and the warnings parsing it raises, without
        writing or logging anything."""
        notes = []
        steps = self._handle_transcript(text, log_transcript=False, log=notes.append) or []
        # "No keyword heard" is already said by the empty preview.
        notes = [n for n in notes if n != t("no_keyword_heard", text=text)]
        return self._describe_steps(steps), notes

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
        screen. Windows only; "session_beeps": false in app_settings.json
        turns it off."""
        if not self.session_beeps:
            return
        try:
            import winsound
        except ImportError:
            return
        frequency, duration = (1320, 90) if success else (440, 250)
        threading.Thread(target=winsound.Beep, args=(frequency, duration), daemon=True).start()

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

        threading.Thread(target=self._import_worker, args=(path,), daemon=True).start()

    def _import_worker(self, path):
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

            steps = self._handle_transcript(text)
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
                self._log(t("couldnt_parse_number", column=col, text=raw.strip()))
            else:
                try:
                    self.excel.set_value(col, val)
                except Exception as e:
                    self._log(t("write_error", error=str(e)))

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
                    self._log(t("write_error", error=str(e)))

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
                        "model_loading": "#9a6a00",
                        "idle": "#107c10",
                    }
                    self.status_label.config(
                        text=status_text,
                        foreground=colors.get(status_key, "#333333"),
                    )
                elif kind == "log":
                    self.log_text.config(state="normal")
                    self.log_text.insert("end", payload + "\n")
                    self.log_text.see("end")
                    self.log_text.config(state="disabled")
                elif kind == "transcript":
                    self.transcript_text.delete("1.0", "end")
                    self.transcript_text.insert("1.0", payload)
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


def main():
    scale = _enable_high_dpi()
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
