# -*- coding: utf-8 -*-
"""
tools/window_drag_test.py

Finds out what makes the app's window lag when it is dragged around.

It opens five test windows, one after another. Each of the first four
adds one more thing the real app does to its window:

  1. a plain Tk window
  2. + the sharp-display (DPI awareness) setting
  3. + the Sun Valley (Windows 11) theme
  4. + the app's enlarged text and full window size
  5. like 4, but with the window shrunk to fit the screen
  6. like 4, but normal window size (only the text enlarged)
  7. like 4, but normal text size (only the window enlarged)
  8. like 4, but without the Sun Valley theme

To run only some of them, list their numbers:

    venv\\Scripts\\python tools\\window_drag_test.py 6 7 8

Drag each window around for a few seconds, close it, and answer y/n in
the console. The first window that lags points at the cause.

Run it from the app's folder, with the app closed:

    venv\\Scripts\\python tools\\window_drag_test.py

Nothing here touches the app, its settings or any spreadsheet.
"""

import json
import os
import subprocess
import sys
import time

VARIANTS = {
    1: dict(dpi=False, theme=False, big=False,
            en="Plain window", ja="普通のウィンドウ"),
    2: dict(dpi=True, theme=False, big=False,
            en="+ sharp-display (DPI) setting", ja="＋高解像度（DPI）設定"),
    3: dict(dpi=True, theme=True, big=False,
            en="+ Sun Valley theme", ja="＋Sun Valley テーマ"),
    4: dict(dpi=True, theme=True, big=True, fit=False,
            en="+ app's enlarged text and full size", ja="＋アプリと同じ拡大文字・ウィンドウサイズ"),
    5: dict(dpi=True, theme=True, big=True, fit=True,
            en="like 4, window fitted to the screen", ja="4と同じ、ただし画面に収まるサイズ"),
    6: dict(dpi=True, theme=True, big=True, big_size=False,
            en="big text, normal window size", ja="拡大文字・通常のウィンドウサイズ"),
    7: dict(dpi=True, theme=True, big=True, big_fonts=False,
            en="normal text, big window size", ja="通常の文字・大きいウィンドウサイズ"),
    8: dict(dpi=True, theme=False, big=True,
            en="like 4, without the Sun Valley theme", ja="4と同じ、ただし Sun Valley テーマなし"),
}
FONT_SCALE = 1.35  # same as main.py
JP_FONT = ("Yu Gothic UI", 11)


def _enable_high_dpi():
    """Same as main._enable_high_dpi()."""
    if sys.platform != "win32":
        return 1.0
    import ctypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            return 1.0
    try:
        return ctypes.windll.shcore.GetScaleFactorForDevice(0) / 100.0
    except Exception:
        return 1.0


def run_window(number):
    """One test window (runs in its own process: the DPI setting can only
    be made once per process, before the first window exists)."""
    v = VARIANTS[number]
    scale = _enable_high_dpi() if v["dpi"] else 1.0

    import tkinter as tk
    from tkinter import ttk
    import tkinter.font as tkfont

    root = tk.Tk()
    if scale > 1.0:
        root.tk.call("tk", "scaling", scale * (96 / 72))
    root.title(f"Test {number}/{len(VARIANTS)} — {v['en']} — drag me, then close")

    big_fonts = v.get("big_fonts", v["big"])
    big_size = v.get("big_size", v["big"])
    font_scale = FONT_SCALE if big_fonts else 1.0
    geom_scale = max(scale, 1.0) * (FONT_SCALE if big_size else 1.0)
    jp_font = (JP_FONT[0], max(1, round(JP_FONT[1] * font_scale)))
    width, height = (980, 720) if big_size else (760, 520)
    width, height = int(width * geom_scale), int(height * geom_scale)
    screen = (root.winfo_screenwidth(), root.winfo_screenheight())
    if v.get("fit"):  # same rule as main.App._fit_to_screen
        width, height = min(width, int(screen[0] * 0.92)), min(height, int(screen[1] * 0.85))
    root.geometry(f"{width}x{height}")

    if v["theme"]:
        try:
            import sv_ttk
            sv_ttk.set_theme("light")
        except ImportError:
            print("  (sv_ttk is not installed — this window shows the classic look)")
    if big_fonts:
        for name in ("TkDefaultFont", "TkTextFont", "TkFixedFont", "TkMenuFont", "TkHeadingFont"):
            try:
                f = tkfont.nametofont(name)
                size = f.cget("size")
                if size:
                    scaled = max(1, round(abs(size) * font_scale))
                    f.configure(size=scaled if size > 0 else -scaled)
            except tk.TclError:
                pass
        style = ttk.Style()
        style.configure(".", font=jp_font)
        for s in ("TButton", "Accent.TButton", "TLabel", "TLabelframe.Label", "TCheckbutton", "TCombobox"):
            style.configure(s, font=jp_font)

    # Roughly the app's layout: buttons, a status line, two text boxes, a table.
    top = ttk.Frame(root, padding=(14, 12, 14, 6))
    top.pack(fill="x")
    for label in ("Excelを開く", "キーワード設定", "ホットキー", "音声認識設定", "録音を読み込み"):
        ttk.Button(top, text=label).pack(side="left", padx=(0, 8))
    ttk.Combobox(top, values=["English", "日本語"], width=10, state="readonly").pack(side="right")

    info = ttk.Label(root, padding=(16, 4), text=(
        f"Test {number}/{len(VARIANTS)}: {v['en']}\n"
        f"テスト {number}/{len(VARIANTS)}: {v['ja']}\n"
        "Drag this window around for a few seconds, then close it.\n"
        "このウィンドウを数秒間ドラッグして動かしてから、閉じてください。"
    ))
    info.pack(anchor="w")
    stall_label = ttk.Label(root, padding=(16, 0), foreground="#777777")
    stall_label.pack(anchor="w")

    text_kwargs = dict(wrap="word", font=jp_font, relief="flat", height=3,
                       highlightthickness=1, highlightbackground="#d9d9d9", background="#fafafa")
    for title in ("認識結果", "ログ"):
        frame = ttk.LabelFrame(root, text=title, padding=10)
        frame.pack(fill="x", padx=14, pady=4)
        box = tk.Text(frame, **text_kwargs)
        box.insert("1.0", "本日の日付は2026年10月5日、製造番号はTR-90524です。巻線抵抗は100です。")
        box.pack(fill="x")

    columns = ["日付", "製造番号", "巻線抵抗", "絶縁抵抗", "変圧比", "極性", "判定", "備考"]
    grid = ttk.LabelFrame(root, text="シート", padding=10)
    grid.pack(fill="both", expand=True, padx=14, pady=(4, 10))
    if big_fonts:
        ttk.Style().configure("Treeview", font=jp_font, rowheight=int(30 * max(scale, 1.0) * font_scale))
    tree = ttk.Treeview(grid, columns=columns, show="headings")
    for c in columns:
        tree.heading(c, text=c)
        tree.column(c, width=110)
    for i in range(40):
        tree.insert("", "end", values=["2026-10-05", f"TR-{90500 + i}", 100, 100, 5000, "減極性", "合格", "外装に微小な傷"])
    tree.pack(fill="both", expand=True)

    # How long the window's event loop ever goes without running — if
    # something blocks it, the window can't follow the mouse.
    stats = {"last": time.perf_counter(), "longest": 0.0, "slow": 0, "ticks": 0}

    def tick():
        now = time.perf_counter()
        gap = (now - stats["last"]) * 1000
        stats["last"] = now
        stats["ticks"] += 1
        if stats["ticks"] > 20:  # ignore start-up
            stats["longest"] = max(stats["longest"], gap)
            stats["slow"] += gap > 50
        if stats["ticks"] % 25 == 0:
            stall_label.config(text=f"longest pause so far / 最長の停止: {stats['longest']:.0f} ms")
        root.after(10, tick)

    root.after(10, tick)
    root.mainloop()
    print("RESULT " + json.dumps({
        "dpi_scale": scale, "longest_pause_ms": round(stats["longest"]),
        "pauses_over_50ms": stats["slow"],
        "window": f"{width}x{height}", "screen": f"{screen[0]}x{screen[1]}",
    }))


def main():
    print(__doc__.split("Run it from")[0].strip())
    print()
    results = []
    chosen = [int(a) for a in sys.argv[1:] if a.isdigit() and int(a) in VARIANTS] or list(VARIANTS)
    for number in chosen:
        v = VARIANTS[number]
        print(f"Test {number}/{len(VARIANTS)} — {v['en']} / {v['ja']}: drag the window, then close it.")
        proc = subprocess.run([sys.executable, os.path.abspath(__file__), "--window", str(number)],
                              capture_output=True, text=True, encoding="utf-8", errors="replace",
                              env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        result = {}
        for line in proc.stdout.splitlines():
            if line.startswith("RESULT "):
                result = json.loads(line[len("RESULT "):])
            elif line.strip():
                print(line)
        if proc.returncode != 0:
            print("  This window failed to open:")
            print("  " + proc.stderr.strip().replace("\n", "\n  "))
        try:
            answer = input("  Did dragging it feel laggy? / ドラッグ時に遅延を感じましたか？ (y/n): ").strip().lower()
        except EOFError:
            answer = "?"
        result.update(test=number, laggy=answer[:1] or "?")
        results.append(result)
        print()

    print("Summary / 結果 (copy these lines back):")
    for r in results:
        print(f"  test {r['test']}: laggy={r['laggy']}  longest pause={r.get('longest_pause_ms', '?')} ms  "
              f"pauses>50ms={r.get('pauses_over_50ms', '?')}  dpi scale={r.get('dpi_scale', '?')}  "
              f"window={r.get('window', '?')}  screen={r.get('screen', '?')}")
    try:
        import tkinter
        print(f"  Python {sys.version.split()[0]}, Tk {tkinter.TkVersion}")
    except Exception:
        pass


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--window":
        run_window(int(sys.argv[2]))
    else:
        main()
