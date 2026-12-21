"""
session_review.py

What happens to a hands-free session's speech after it has been heard:

  - TranscriptWriter keeps the raw record: every entry exactly as it was
    recognized, with where it sits in the backup recording, written to
    <recording>.transcript.jsonl as the session goes. The app never edits
    this file, so a session can be reviewed — or re-processed after the
    keywords or the parsing change — at any time.
  - ReviewWindow is where nothing has reached the spreadsheet yet: each
    entry with what it would write and any warnings; entries can be
    unticked, corrected or played back, and "Apply" writes only the
    ticked ones.
"""

import datetime
import json
import os
import time
import wave

from i18n import t

SAMPLE_RATE = 16000


def format_offset(seconds):
    """Position in the session as m:ss."""
    seconds = int(seconds)
    return f"{seconds // 60}:{seconds % 60:02d}"


def transcript_path_for(wav_path):
    return os.path.splitext(wav_path)[0] + ".transcript.jsonl"


class TranscriptWriter:
    """Appends entries to a transcript file as they come in (one JSON
    object per line, flushed each time, so a crash loses at most the
    entry being written)."""

    def __init__(self, path, wav_path=None, sheet_path=None):
        self.path = path
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps({
                "type": "session",
                "started": datetime.datetime.now().isoformat(timespec="seconds"),
                "wav": os.path.basename(wav_path) if wav_path else None,
                "sheet": os.path.basename(sheet_path) if sheet_path else None,
            }, ensure_ascii=False) + "\n")

    def add(self, record):
        entry = {"type": "entry", "start": round(record["start"], 2),
                 "end": round(record["end"], 2), "text": record["text"]}
        # With the Bluetooth earphone: "text" is our side's speech only (what
        # can fill the sheet); the client's words and every sentence with
        # its speaker are kept as well, for the minutes.
        if "client" in record:
            entry["client"] = record["client"]
        if "segments" in record:
            entry["segments"] = record["segments"]
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def load_transcript(path):
    """Returns (records, wav_path_or_None) from a transcript file; the
    recording is looked for next to the transcript."""
    records, wav_path = [], None
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue  # a line cut short by a crash
            if item.get("type") == "session" and item.get("wav"):
                candidate = os.path.join(os.path.dirname(os.path.abspath(path)), item["wav"])
                wav_path = candidate if os.path.exists(candidate) else None
            elif item.get("type") == "entry" and isinstance(item.get("text"), str):
                record = {"start": float(item.get("start", 0)), "end": float(item.get("end", 0)),
                          "text": item["text"]}
                if isinstance(item.get("client"), str):
                    record["client"] = item["client"]
                if isinstance(item.get("segments"), list):
                    record["segments"] = item["segments"]
                records.append(record)
    return records, wav_path


def read_clip(wav_path, start, end):
    """Samples (float32) of [start, end] seconds of a 16 kHz mono WAV."""
    import numpy as np
    with wave.open(wav_path, "rb") as w:
        rate = w.getframerate()
        w.setpos(max(0, min(int(start * rate), w.getnframes())))
        frames = w.readframes(max(0, int((end - start) * rate)))
    return np.frombuffer(frames, dtype="<i2").astype("float32") / 32768.0, rate


class ReviewWindow:
    """
    The review screen. `app` is the main App: its parsing
    (_preview_transcript, _handle_transcript) and writing (_apply_fields,
    _next_row, _undo) are used unchanged, so what is previewed here is
    exactly what Apply does.
    """

    COLUMNS = ("use", "time", "heard", "result")

    def __init__(self, app, records, wav_path=None):
        import tkinter as tk
        from tkinter import ttk

        self.app = app
        self.wav_path = wav_path if wav_path and os.path.exists(wav_path) else None
        self.items = [dict(text=r["text"], start=r["start"], end=r["end"], edited=None,
                           checked=bool(r["text"].strip()), applied=False, notes=[], preview="",
                           client=r.get("client", ""))
                      for r in records]

        self.win = win = tk.Toplevel(app.root)
        win.title(t("review_title"))
        # Kept moderate on purpose — large Tk windows drag sluggishly.
        scale = max(getattr(app, "ui_scale", 1.0), 1.0)
        win.geometry(f"{int(860 * scale)}x{int(540 * scale)}")

        ttk.Label(win, text=t("review_instructions"), padding=(12, 10, 12, 4), justify="left",
                  wraplength=int(820 * scale)).pack(anchor="w")
        # What the last "Apply" did — shown once something has been applied,
        # green if everything was written and saved, yellow if not.
        self.result_bar = tk.Label(win, anchor="w", justify="left", padx=10, pady=6,
                                   wraplength=int(820 * scale),
                                   font=getattr(app, "jp_font", None) or "TkDefaultFont")
        self.result_text = ""

        footer = ttk.Frame(win, padding=10)
        footer.pack(side="bottom", fill="x")
        # Fixed height (scrolls if needed), so a long entry can't squeeze
        # the list.
        self.detail = tk.Text(win, height=5, wrap="word", relief="flat", borderwidth=0,
                              highlightthickness=1, highlightbackground="#d9d9d9", background="#fafafa",
                              padx=8, pady=6, font=getattr(app, "jp_font", None) or "TkDefaultFont")
        self.detail.pack(side="bottom", fill="x", padx=12, pady=(4, 0))
        self.detail.config(state="disabled")

        body = ttk.Frame(win, padding=(12, 4))
        body.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(body, columns=self.COLUMNS, show="headings", selectmode="browse")
        for col, width, stretch in (("use", 50, False), ("time", 70, False), ("heard", 380, True),
                                    ("result", 320, True)):
            self.tree.heading(col, text=t(f"review_col_{col}"))
            self.tree.column(col, width=int(width * scale), stretch=stretch,
                             anchor="center" if col in ("use", "time") else "w")
        self.tree.tag_configure("warn", background="#fff4ce")
        self.tree.tag_configure("applied", foreground="#8a8a8a")
        self.tree.tag_configure("client", foreground="#8a8a8a")
        self.tree.pack(side="left", fill="both", expand=True)
        scrollbar = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        scrollbar.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=scrollbar.set)

        self.btn_play = ttk.Button(footer, text=t("review_play"), command=self.play_selected)
        self.btn_play.pack(side="left")
        if not self.wav_path:
            self.btn_play.config(state="disabled")
        ttk.Button(footer, text=t("review_select_all"), command=lambda: self.set_all(True)).pack(side="left", padx=(8, 0))
        ttk.Button(footer, text=t("review_select_none"), command=lambda: self.set_all(False)).pack(side="left", padx=(8, 0))
        ttk.Button(footer, text=t("review_close"), command=win.destroy).pack(side="right")
        self.btn_apply = ttk.Button(footer, text=t("review_apply"), command=self.apply_checked,
                                    style="Accent.TButton")
        self.btn_apply.pack(side="right", padx=(0, 8))

        self.tree.bind("<ButtonRelease-1>", self._on_click)
        self.tree.bind("<Double-1>", self._on_double_click)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._show_detail())
        self.tree.bind("<space>", lambda e: self.toggle(self.selected_index()))

        for index, item in enumerate(self.items):
            # An echo of the recognition hint is not something that was said.
            if app._looks_like_hint_echo(item["text"]):
                item["checked"] = False
                item["echo"] = True
        for index in range(len(self.items)):
            self._recompute(index)
            self.tree.insert("", "end", iid=str(index), values=self._values(index), tags=self._tags(index))

    # ---------- state ----------

    def text_of(self, index):
        item = self.items[index]
        return item["edited"] if item["edited"] is not None else item["text"]

    def _recompute(self, index):
        preview, notes = self.app._preview_transcript(self.text_of(index))
        if self.items[index].get("echo") and self.items[index]["edited"] is None:
            notes = [t("hint_echo")] + notes
        self.items[index]["preview"], self.items[index]["notes"] = preview, notes

    def _values(self, index):
        item = self.items[index]
        if item["applied"]:
            use = "✔"
        else:
            use = "☑" if item["checked"] else "☐"
        heard = ("✎ " if item["edited"] is not None else "") + self.text_of(index)
        if not heard and item["client"]:
            # Only the client spoke: shown, but nothing of it is written.
            heard = t("review_client_only", text=item["client"])
        result = ("⚠ " if item["notes"] else "") + (item["preview"] or t("preview_nothing"))
        return (use, format_offset(item["start"]), heard, result)

    def _tags(self, index):
        item = self.items[index]
        if item["applied"]:
            return ("applied",)
        if not self.text_of(index) and item["client"]:
            return ("client",)
        return ("warn",) if item["notes"] or not item["preview"] else ()

    def _refresh(self, index):
        self.tree.item(str(index), values=self._values(index), tags=self._tags(index))

    def selected_index(self):
        selection = self.tree.selection()
        return int(selection[0]) if selection else None

    def _show_detail(self):
        index = self.selected_index()
        if index is None:
            self._set_detail("")
            return
        # The full entry — the list's columns cut long sentences short.
        item = self.items[index]
        lines = [t("review_detail_heard", text=self.text_of(index)),
                 t("review_detail_result", preview=item["preview"] or t("preview_nothing"))]
        if item["client"]:
            lines.append(t("review_detail_client", text=item["client"]))
        if item["edited"] is not None:
            lines.append(t("review_original", text=item["text"]))
        if item["notes"]:
            lines.append(t("review_detail_notes"))
            lines.extend("  ⚠ " + note for note in item["notes"])
        self._set_detail("\n".join(lines))

    def _set_detail(self, text):
        self.detail.config(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("1.0", text)
        self.detail.config(state="disabled")

    def detail_text(self):
        return self.detail.get("1.0", "end-1c")

    # ---------- actions ----------

    def toggle(self, index):
        if index is None or self.items[index]["applied"]:
            return
        self.items[index]["checked"] = not self.items[index]["checked"]
        self._refresh(index)

    def set_all(self, checked):
        for index, item in enumerate(self.items):
            if not item["applied"]:
                item["checked"] = checked
                self._refresh(index)

    def set_text(self, index, new_text):
        """A corrected transcription; the preview follows it. The raw
        transcript file is not changed."""
        item = self.items[index]
        new_text = new_text.strip()
        item["edited"] = None if new_text == item["text"] else new_text
        self._recompute(index)
        self._refresh(index)
        self._show_detail()

    def apply_checked(self):
        """Writes the ticked entries, in the order they were spoken —
        through the same code as live input, so new rows are created and
        logged the same way. Applied entries are greyed out and can't be
        applied twice. Afterwards, says what happened — in a popup and in
        the bar at the top of this window — so it can be seen without
        closing the window."""
        applied, rows = 0, []
        self.app._apply_problems = problems = []
        try:
            for index, item in enumerate(self.items):
                if not item["checked"] or item["applied"]:
                    continue
                wrote = False
                for kind, payload in self.app._handle_transcript(self.text_of(index), log_transcript=False) or []:
                    if kind == "command":
                        if payload == "next_row":
                            self.app._next_row()
                        elif payload == "undo":
                            self.app._undo()
                    else:
                        self.app._apply_fields(payload, auto_confirm_new_row=True)
                        wrote = True
                excel = getattr(self.app, "excel", None)
                if wrote and excel is not None and excel.current_row not in rows:
                    rows.append(excel.current_row)
                item["applied"], item["checked"] = True, False
                self._refresh(index)
                applied += 1
        finally:
            self.app._apply_problems = None
        self.app._log(t("review_applied", count=applied))
        self._report(applied, rows, problems)
        return applied

    @staticmethod
    def summary(applied, rows, problems):
        """(text, ok) describing one Apply: ok is False if nothing was
        ticked or a value couldn't be written or saved."""
        if applied == 0:
            return t("review_apply_none"), False
        where = t("review_apply_rows", rows="、".join(str(r) for r in sorted(rows))) if rows else ""
        if not problems:
            return t("review_apply_done", count=applied, rows=where), True
        detail = "\n".join("・" + p for p in problems[:5])
        if len(problems) > 5:
            detail += "\n" + t("review_apply_more", count=len(problems) - 5)
        return t("review_apply_problems", count=applied, rows=where, problems=len(problems), detail=detail), False

    def _report(self, applied, rows, problems):
        from tkinter import messagebox
        text, ok = self.summary(applied, rows, problems)
        stamp = time.strftime("%H:%M")
        self.result_text = f"{text}  ({stamp})"
        self.result_bar.config(text=self.result_text,
                               background="#dff6dd" if ok else "#fff4ce",
                               foreground="#0e5c0e" if ok else "#5c4400")
        if not self.result_bar.winfo_ismapped():
            # just under the instructions, above the list
            self.result_bar.pack(fill="x", padx=12, pady=(2, 4), before=self.tree.master)
        show = messagebox.showinfo if ok else messagebox.showwarning
        show(t("review_title"), text, parent=self.win)

    def play_selected(self):
        index = self.selected_index()
        if index is None or not self.wav_path:
            return
        item = self.items[index]
        try:
            import sounddevice as sd
            audio, rate = read_clip(self.wav_path, item["start"], item["end"])
            sd.stop()
            sd.play(audio, rate)
        except Exception as e:
            self.app._log(t("review_play_error", error=str(e)))

    # ---------- mouse ----------

    def _on_click(self, event):
        if self.tree.identify("region", event.x, event.y) != "cell":
            return
        if self.tree.identify_column(event.x) == "#1":
            row = self.tree.identify_row(event.y)
            if row:
                self.toggle(int(row))

    def _on_double_click(self, event):
        from tkinter import ttk
        import tkinter as tk
        row = self.tree.identify_row(event.y)
        if not row or self.tree.identify_column(event.x) != "#3":
            return
        index = int(row)
        if self.items[index]["applied"]:
            return
        bbox = self.tree.bbox(row, "#3")
        if not bbox:
            return
        x, y, width, height = bbox
        var = tk.StringVar(value=self.text_of(index))
        entry = ttk.Entry(self.tree, textvariable=var)
        entry.place(x=x, y=y, width=width, height=height)
        entry.focus()
        entry.select_range(0, "end")
        done = {"flag": False}

        def finish(save):
            if done["flag"]:
                return
            done["flag"] = True
            text = var.get()
            entry.destroy()
            if save:
                self.set_text(index, text)

        entry.bind("<Return>", lambda e: finish(True))
        entry.bind("<FocusOut>", lambda e: finish(True))
        entry.bind("<Escape>", lambda e: finish(False))


if __name__ == "__main__":
    import tempfile

    def check(label, got, expected):
        print(f"[{'OK' if got == expected else 'CHECK'}] {label}: {got!r}"
              + ("" if got == expected else f" (expected {expected!r})"))

    check("offsets read as m:ss", [format_offset(s) for s in (0, 59.9, 192.4, 3725)], ["0:00", "0:59", "3:12", "62:05"])
    with tempfile.TemporaryDirectory() as tmp:
        wav = os.path.join(tmp, "sheet_20261016_150000.wav")
        with wave.open(wav, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(SAMPLE_RATE)
            w.writeframes(b"\x00\x10" * SAMPLE_RATE * 3)
        path = transcript_path_for(wav)
        check("transcript sits next to its recording", os.path.basename(path), "sheet_20261016_150000.transcript.jsonl")
        writer = TranscriptWriter(path, wav, os.path.join(tmp, "sheet.xlsx"))
        writer.add({"start": 1.234, "end": 2.5, "text": "巻線抵抗は100です"})
        writer.add({"start": 3.0, "end": 4.0, "text": "えーと、\"引用\"も"})
        with open(path, "a", encoding="utf-8") as f:
            f.write('{"type": "entry", "start": 5.0, "te')  # cut short by a crash
        records, found_wav = load_transcript(path)
        check("entries come back exactly as heard (a half-written last line is skipped)",
              [(r["start"], r["text"]) for r in records], [(1.23, "巻線抵抗は100です"), (3.0, "えーと、\"引用\"も")])
        check("the recording is found next to the transcript", found_wav == wav, True)
        audio, rate = read_clip(wav, 1.0, 1.5)
        check("a half-second clip is read from the recording", (len(audio), rate), (8000, SAMPLE_RATE))
        os.remove(wav)
        check("a missing recording is reported as None", load_transcript(path)[1], None)
