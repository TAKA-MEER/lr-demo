"""
linux_audio.py

Microphone input on Linux (Ubuntu), through the desktop's sound server
(PipeWire, which Ubuntu uses; plain PulseAudio works the same).

Why not sounddevice, as on Windows: the PortAudio library Ubuntu ships
talks to ALSA, where a Bluetooth earphone isn't a device of its own —
every sound-server microphone hides behind one "pulse"/"default" entry.
A session needs two specific microphones open at once (the PC's and our
inspector's Bluetooth earphone, for speaker_detector.py), so each is
recorded with `parec` (from the pulseaudio-utils package), which can
name any microphone the sound server knows, Bluetooth ones included.

Microphones are listed with `pactl` and shown by their description (the
name Ubuntu's Sound settings show, e.g. "Technics EAH-AZ100"). A
Bluetooth earphone only offers a microphone in its headset (call) mode;
one that is connected in music mode is listed too, and switched to
headset mode when it is opened (see resolve_source).

PulseInputStream has the same shape as sounddevice.InputStream as the
app uses it (samplerate, channels, dtype, blocksize, callback, device;
start / stop / close), so session_recorder.py can use either.
"""

import os
import shutil
import subprocess
import threading
import time

import numpy as np

# Bluetooth headset profiles, best first: mSBC is 16 kHz wideband speech,
# CVSD 8 kHz. PipeWire names them headset-head-unit[-msbc|-cvsd];
# PulseAudio headset_head_unit.
HEADSET_PROFILES = ("headset-head-unit-msbc", "headset-head-unit", "headset_head_unit",
                    "headset-head-unit-cvsd")


def available():
    """True if pactl and parec are installed (package pulseaudio-utils)."""
    return bool(shutil.which("pactl") and shutil.which("parec"))


def _pactl(*args, timeout=5):
    # LC_ALL=C: pactl translates its field names ("Name:" is "名前:" on a
    # Japanese desktop); the parsers below read the English ones.
    env = dict(os.environ, LC_ALL="C", LANG="C")
    result = subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=timeout, env=env)
    if result.returncode != 0:
        raise OSError(result.stderr.strip() or f"pactl {' '.join(args)} failed")
    return result.stdout


def _blocks(text, header):
    """Splits `pactl list ...` output into one dict per entry: Name,
    Description, the properties (key = "value" lines) and Profiles."""
    entries, cur, section = [], None, None
    for raw in text.splitlines():
        if raw.startswith(header):
            cur = {"props": {}, "profiles": []}
            entries.append(cur)
            section = None
            continue
        if cur is None:
            continue
        line = raw.strip()
        indent = len(raw) - len(raw.lstrip("\t"))
        if indent == 1 and line.endswith(":") and " " not in line[:-1].strip():
            section = line[:-1]
            continue
        if indent == 1 and ":" in line:
            key, value = line.split(":", 1)
            cur[key.strip()] = value.strip()
            section = key.strip() if not value.strip() else None
            continue
        if section == "Properties" and " = " in line:
            key, value = line.split(" = ", 1)
            cur["props"][key.strip()] = value.strip().strip('"')
        elif section == "Profiles" and ":" in line:
            cur["profiles"].append(line.split(":", 1)[0].strip())
    return entries


def parse_sources(text):
    """(name, description) of every microphone in `pactl list sources`
    output — speaker monitors ("Monitor of ...") left out."""
    out = []
    for src in _blocks(text, "Source #"):
        name = src.get("Name", "")
        if not name or name.endswith(".monitor") or src.get("props", {}).get("device.class") == "monitor":
            continue
        if src.get("Monitor of Sink", "n/a") not in ("n/a", ""):
            continue
        out.append((name, src.get("Description") or name))
    return out


def parse_headset_cards(text):
    """(card name, description, best headset profile) for every Bluetooth
    card in `pactl list cards` output that can be put in headset mode."""
    out = []
    for card in _blocks(text, "Card #"):
        name = card.get("Name", "")
        if not name.startswith("bluez_card."):
            continue
        profiles = card.get("profiles", [])
        best = next((p for p in HEADSET_PROFILES if p in profiles), None)
        if best is None:
            best = next((p for p in profiles if p.startswith("headset")), None)
        if best:
            desc = card["props"].get("device.description") or card["props"].get("device.alias") or name
            out.append((name, desc, best))
    return out


def _bt_address(name):
    """'bluez_card.AA_BB_..' / 'bluez_input.AA_BB_...' -> 'AA_BB_...'"""
    rest = name.split(".", 1)[1] if "." in name else name
    return rest.split(".", 1)[0]


def list_microphones():
    """
    [(description, source name or "card:<card name>:<profile>")], for
    the microphone menu: every microphone the sound server has now, plus
    Bluetooth earphones connected in music mode (no microphone yet).
    Duplicate descriptions get " (2)", " (3)" ... added.
    """
    found = []
    try:
        sources = parse_sources(_pactl("list", "sources"))
    except Exception:
        sources = []
    found.extend((desc, name) for name, desc in sources)
    have_bt = {_bt_address(name) for name, _ in sources if name.startswith("bluez_")}
    try:
        cards = parse_headset_cards(_pactl("list", "cards"))
    except Exception:
        cards = []
    for card, desc, profile in cards:
        if _bt_address(card) not in have_bt:
            found.append((desc, f"card:{card}:{profile}"))
    seen, out = {}, []
    for desc, ident in found:
        seen[desc] = seen.get(desc, 0) + 1
        out.append((desc if seen[desc] == 1 else f"{desc} ({seen[desc]})", ident))
    return out


def resolve_source(description, wait_seconds=4.0):
    """
    The sound-server name of the microphone shown as `description`, or
    None if it isn't connected. A Bluetooth earphone in music mode is
    switched to headset mode first, then its microphone is waited for.
    """
    for desc, ident in list_microphones():
        if desc != description:
            continue
        if not ident.startswith("card:"):
            return ident
        _, card, profile = ident.split(":", 2)
        try:
            _pactl("set-card-profile", card, profile)
        except Exception:
            return None
        address = _bt_address(card)
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            try:
                for name, _ in parse_sources(_pactl("list", "sources")):
                    if name.startswith("bluez_") and _bt_address(name) == address:
                        return name
            except Exception:
                pass
            time.sleep(0.25)
        return None
    return None


class PulseInputStream:
    """Records one microphone with parec; calls callback(indata, frames,
    time_info, status) with float32 blocks of shape (blocksize, channels),
    like sounddevice does, from a background thread."""

    def __init__(self, samplerate, channels, dtype, blocksize, callback, device=None):
        if dtype != "float32":
            raise ValueError("PulseInputStream records float32 only")
        self.samplerate = int(samplerate)
        self.channels = int(channels)
        self.blocksize = int(blocksize) or 1024
        self.callback = callback
        self.device = device       # sound-server source name; None = the default microphone
        self._proc = None
        self._thread = None
        self._stopping = False

    def start(self):
        cmd = ["parec", "--raw", "--format=float32le", f"--rate={self.samplerate}",
               f"--channels={self.channels}", "--latency-msec=40",
               "--client-name=lr-system", "--stream-name=microphone"]
        if self.device:
            cmd.append(f"--device={self.device}")
        self._stopping = False
        self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        # parec exits at once if the microphone doesn't exist — report that
        # here, as sounddevice would, instead of recording silence.
        time.sleep(0.15)
        if self._proc.poll() is not None:
            err = self._proc.stderr.read().decode(errors="replace").strip()
            self._proc = None
            raise OSError(f"could not open microphone {self.device or '(default)'}: {err or 'parec exited'}")
        self._thread = threading.Thread(target=self._read, daemon=True)
        self._thread.start()

    def _read(self):
        frame_bytes = 4 * self.channels
        want = self.blocksize * frame_bytes
        buf = b""
        out = self._proc.stdout
        while not self._stopping:
            chunk = out.read(want - len(buf))
            if not chunk:
                break                       # parec ended (stopped, or the microphone went away)
            buf += chunk
            if len(buf) < want:
                continue
            block = np.frombuffer(buf, dtype="<f4").reshape(-1, self.channels)
            buf = b""
            try:
                self.callback(block, len(block), None, None)
            except Exception:
                pass

    def stop(self):
        self._stopping = True
        proc = self._proc
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
        if self._thread is not None:
            self._thread.join(timeout=2)

    def close(self):
        self.stop()
        self._proc = None


if __name__ == "__main__":
    SOURCES = """Source #52
\tState: SUSPENDED
\tName: alsa_output.pci-0000_00_1f.3.analog-stereo.monitor
\tDescription: Monitor of Built-in Audio Analog Stereo
\tMonitor of Sink: alsa_output.pci-0000_00_1f.3.analog-stereo
\tProperties:
\t\tdevice.class = "monitor"
Source #53
\tState: RUNNING
\tName: alsa_input.pci-0000_00_1f.3.analog-stereo
\tDescription: Built-in Audio Analog Stereo
\tMonitor of Sink: n/a
\tProperties:
\t\tdevice.description = "Built-in Audio Analog Stereo"
Source #80
\tState: SUSPENDED
\tName: bluez_input.AC_80_0A_11_22_33.0
\tDescription: EAH-AZ100
\tMonitor of Sink: n/a
"""
    CARDS = """Card #60
\tName: bluez_card.AC_80_0A_11_22_33
\tDriver: module-bluez5-device.c
\tProperties:
\t\tdevice.description = "EAH-AZ100"
\tProfiles:
\t\toff: Off (sinks: 0, sources: 0, priority: 0, available: yes)
\t\ta2dp-sink: High Fidelity Playback (A2DP Sink, codec SBC) (sinks: 1, sources: 0, priority: 18, available: yes)
\t\theadset-head-unit-cvsd: Headset Head Unit (HSP/HFP, codec CVSD) (sinks: 1, sources: 1, priority: 1, available: yes)
\t\theadset-head-unit: Headset Head Unit (HSP/HFP, codec mSBC) (sinks: 1, sources: 1, priority: 2, available: yes)
\tActive Profile: headset-head-unit
Card #61
\tName: alsa_card.pci-0000_00_1f.3
\tProperties:
\t\tdevice.description = "Built-in Audio"
\tProfiles:
\t\toutput:analog-stereo+input:analog-stereo: Analog Stereo Duplex (sinks: 1, sources: 1, priority: 6565, available: yes)
"""

    def check(label, got, expected):
        print(f"[{'OK' if got == expected else 'CHECK'}] {label}: {got!r}")

    check("sources, monitors left out", parse_sources(SOURCES),
          [("alsa_input.pci-0000_00_1f.3.analog-stereo", "Built-in Audio Analog Stereo"),
           ("bluez_input.AC_80_0A_11_22_33.0", "EAH-AZ100")])
    check("bluetooth cards with a headset profile", parse_headset_cards(CARDS),
          [("bluez_card.AC_80_0A_11_22_33", "EAH-AZ100", "headset-head-unit")])
    check("address of a card and its source",
          (_bt_address("bluez_card.AC_80_0A_11_22_33"), _bt_address("bluez_input.AC_80_0A_11_22_33.0")),
          ("AC_80_0A_11_22_33", "AC_80_0A_11_22_33"))
    print("pactl/parec installed:", available())
    if available():
        for desc, ident in list_microphones():
            print("  ", desc, "->", ident)
