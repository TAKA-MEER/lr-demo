"""
platform_support.py

The few things the app does differently on Windows and on Linux
(Ubuntu), kept in one place so the rest of the code doesn't need to
care which one it is running on:

  - whether push-to-talk (a global hotkey) is offered at all — Windows
    only; on Linux the hands-free session is the way to speak, since a
    global hotkey there needs root and doesn't work under Wayland
  - which installed font to draw Japanese text with
  - how big to draw the window (display scaling)
  - opening a finished file (the minutes) in its usual app
  - the short beep after each entry in a session

Nothing here needs anything beyond the standard library at import time.
"""

import os
import shutil
import subprocess
import sys
import threading

IS_WINDOWS = sys.platform == "win32"
IS_LINUX = sys.platform.startswith("linux")
IS_MAC = sys.platform == "darwin"

# Push-to-talk uses the `keyboard` library, which on Linux needs root and
# can't see key presses under Wayland (Ubuntu's default desktop). There,
# the app is used through the hands-free session only.
PUSH_TO_TALK = IS_WINDOWS

# Fonts tried in order; the first one installed is used. Windows has Yu
# Gothic UI; Ubuntu's Japanese font is Noto Sans CJK JP (package
# fonts-noto-cjk, installed with the desktop).
JP_FONT_CANDIDATES = (
    "Yu Gothic UI", "Meiryo UI", "Meiryo",
    "Noto Sans CJK JP", "Noto Sans JP", "IPAexGothic", "IPAPGothic", "TakaoPGothic",
    "Hiragino Sans",
)
# Latin-only labels (status line): Segoe UI on Windows, else the same
# Japanese font, which has good Latin letters too.
UI_FONT_CANDIDATES = ("Segoe UI",) + JP_FONT_CANDIDATES


def pick_font(root, candidates):
    """The first of `candidates` installed on this PC, or "TkDefaultFont"
    (Tk's own choice) if none is."""
    try:
        import tkinter.font as tkfont
        installed = {f.lower() for f in tkfont.families(root)}
    except Exception:
        return "TkDefaultFont"
    for family in candidates:
        if family.lower() in installed:
            return family
    return "TkDefaultFont"


def linux_display_scale():
    """
    The desktop's text scaling on Linux, as a factor (1.0 = 100 %).

    GNOME passes its scaling to X11 apps (Tk is one, also under Wayland)
    as the Xft.dpi resource: 96 = 100 %, 120 = 125 %, 144 = 150 %. If
    it can't be read, 1.0. "ui_scale" in app_settings.json overrides it.
    """
    xrdb = shutil.which("xrdb")
    if not xrdb or not os.environ.get("DISPLAY"):
        return 1.0
    try:
        out = subprocess.run([xrdb, "-query"], capture_output=True, text=True, timeout=3).stdout
    except Exception:
        return 1.0
    for line in out.splitlines():
        if line.startswith("Xft.dpi:"):
            try:
                return max(1.0, float(line.split(":", 1)[1]) / 96.0)
            except ValueError:
                return 1.0
    return 1.0


def open_with_default_app(path):
    """Opens `path` in the app the system uses for that kind of file
    (Word on Windows; LibreOffice Writer on Ubuntu for a .docx).
    Raises OSError if it can't."""
    if IS_WINDOWS:
        os.startfile(path)
        return
    opener = "open" if IS_MAC else "xdg-open"
    if not shutil.which(opener):
        raise OSError(f"{opener} not found")
    subprocess.Popen([opener, path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


def beep(frequency, duration_ms):
    """A short tone, without waiting for it to finish. Windows uses its
    own beep; elsewhere the tone is played through the speakers with
    sounddevice. Never raises."""
    def play():
        try:
            if IS_WINDOWS:
                import winsound
                winsound.Beep(frequency, duration_ms)
                return
            import numpy as np
            import sounddevice as sd
            rate = 44100
            n = int(rate * duration_ms / 1000)
            t = np.arange(n) / rate
            tone = 0.25 * np.sin(2 * np.pi * frequency * t)
            fade = min(n // 2, int(rate * 0.005))   # 5 ms fade in/out, no clicks
            if fade:
                ramp = np.linspace(0.0, 1.0, fade)
                tone[:fade] *= ramp
                tone[-fade:] *= ramp[::-1]
            sd.play(tone.astype(np.float32), rate, blocking=True)
        except Exception:
            pass
    threading.Thread(target=play, daemon=True).start()


if __name__ == "__main__":
    print("platform:", sys.platform, "| push-to-talk:", PUSH_TO_TALK)
    if IS_LINUX:
        print("display scale:", linux_display_scale())
    try:
        import tkinter as tk
        r = tk.Tk()
        r.withdraw()
        print("Japanese font:", pick_font(r, JP_FONT_CANDIDATES))
        print("UI font:", pick_font(r, UI_FONT_CANDIDATES))
        r.destroy()
    except Exception as e:
        print("no display:", e)
