"""
session_recorder.py

Hands-free "session" recording: the microphone stays open for the whole
session, speech is cut into entries at pauses as it comes in, and each
finished entry is handed over for recognition straight away — while the
recording carries on. The whole session is also written to a WAV file as
a backup, which can be re-processed later with "Import Recording".

Entries are cut by the same rule the recording import uses (a pause of
about 1.2 s), using the same voice detector (Silero, bundled with
faster-whisper), but frame by frame as the audio arrives instead of over
a finished file.
"""

import collections
import os
import queue
import sys
import threading
import time
import wave

import numpy as np

SAMPLE_RATE = 16000
FRAME = 512                                   # samples per detector step (32 ms)
FRAME_MS = FRAME * 1000 / SAMPLE_RATE


class EntrySplitter:
    """
    Turns a stream of audio frames into entries (one per thing said),
    given a function that says how likely each frame is to be speech.

      threshold / release: a frame at or above `threshold` is speech, one
          below `release` is silence; in between keeps the current state
          (the same hysteresis the file splitter uses)
      min_silence_ms: a pause this long ends an entry
      min_speech_ms:  entries with less speech than this are dropped
          (coughs, clicks, a door)
      pad_ms: audio kept before and after the speech, so the first and
          last syllables aren't clipped
      max_entry_s: an entry that runs this long without a pause is cut
          anyway (someone talking continuously nearby, or a speaker who
          never pauses for long) — at the best short pause in its last
          few seconds, so a word or a number isn't split in half
    """

    # How far back to look for a short pause when an entry has to be cut,
    # and the shortest dip that counts as one (64 ms).
    # (A gap of 64 ms turned out to occur inside numbers — 「0.|82」 in the
    # first live session — so a gap has to be ~0.13 s, and the longest one
    # in the last 20 s is used: between sentences, not between syllables.)
    CUT_SEARCH_S = 20
    MIN_CUT_FRAMES = 4

    def __init__(self, speech_prob, threshold=0.5, release=0.35, min_silence_ms=1200,
                 min_speech_ms=300, pad_ms=200, max_entry_s=30):
        self.speech_prob = speech_prob
        self.threshold, self.release = threshold, release
        self.silence_frames = int(min_silence_ms / FRAME_MS)
        self.min_speech_frames = max(1, int(min_speech_ms / FRAME_MS))
        self.pad_frames = int(pad_ms / FRAME_MS)
        self.max_frames = int(max_entry_s * 1000 / FRAME_MS)
        self._preroll = collections.deque(maxlen=self.pad_frames)
        self._reset()

    def _reset(self):
        self._entry = None          # list of frames while inside an entry
        self._probs = []            # speech probability of each of those frames
        self._speech = 0
        self._silence_run = 0

    # Frames fed so far, and where (in seconds from the start of the
    # stream) the entry most recently returned begins — so it can be found
    # again in the session's backup recording.
    frames_fed = 0
    last_start = 0.0

    def feed(self, frame):
        """Takes one FRAME-sample frame; returns a finished entry (1-D
        float32 array) when this frame completes one, else None."""
        p = self.speech_prob(frame)
        self.frames_fed += 1
        if self._entry is None:
            if p >= self.threshold:
                self._entry_start_frame = self.frames_fed - 1 - len(self._preroll)
                self._entry = list(self._preroll) + [frame]
                self._probs = [0.0] * len(self._preroll) + [p]
                self._preroll.clear()
                self._speech, self._silence_run = 1, 0
            else:
                self._preroll.append(frame)
            return None

        self._entry.append(frame)
        self._probs.append(p)
        if p >= self.threshold:
            self._speech += 1
            self._silence_run = 0
        elif p < self.release:
            self._silence_run += 1

        if self._silence_run >= self.silence_frames:
            keep = len(self._entry) - self._silence_run + self.pad_frames
            return self._finish(self._entry[:keep])
        if len(self._entry) >= self.max_frames:
            return self._cut_long_entry()
        return None

    def _cut_long_entry(self):
        """Cuts an over-long entry at the middle of the longest dip in
        speech within its last CUT_SEARCH_S seconds; what follows the cut
        carries on as the next entry. Without any dip, cuts right here."""
        search_from = max(1, len(self._entry) - int(self.CUT_SEARCH_S * 1000 / FRAME_MS))
        best_start, best_length, run_start = None, 0, None
        for index in range(search_from, len(self._entry)):
            if self._probs[index] < self.threshold:
                if run_start is None:
                    run_start = index
                length = index - run_start + 1
                if length > best_length:
                    best_start, best_length = run_start, length
            else:
                run_start = None
        if best_length >= self.MIN_CUT_FRAMES:
            cut = best_start + best_length // 2
        else:
            # The detector saw no pause (it can stay "in speech" through
            # the breaths of someone reading on): cut at the quietest moment.
            from audio_segmenter import quietest_point
            quiet = quietest_point(self._entry[search_from:])
            if quiet is None:
                return self._finish(self._entry)
            cut = search_from + quiet
        head, tail = self._entry[:cut], self._entry[cut:]
        tail_probs = self._probs[cut:]
        start_frame = self._entry_start_frame
        entry = self._finish(head)
        # The rest is the beginning of the next entry, still being spoken.
        self._entry, self._probs = tail, tail_probs
        self._entry_start_frame = start_frame + cut
        self._speech = sum(1 for q in tail_probs if q >= self.threshold)
        self._silence_run = 0
        return entry

    def flush(self):
        """End of the session: whatever is still being said is an entry."""
        if self._entry is None:
            return None
        entry = self._entry
        if self._silence_run:
            entry = entry[:len(entry) - self._silence_run + self.pad_frames]
        return self._finish(entry)

    def _finish(self, frames):
        enough = self._speech >= self.min_speech_frames
        self.last_start = self._entry_start_frame * FRAME / SAMPLE_RATE
        self._reset()
        return np.concatenate(frames).astype(np.float32) if enough and frames else None


def silero_speech_prob():
    """Per-frame speech probability from the Silero model that comes with
    faster-whisper (the same one the file splitter uses)."""
    from faster_whisper.vad import get_vad_model
    model = get_vad_model()
    state, context = model.get_initial_states(batch_size=1)
    holder = {"state": state, "context": context}

    def prob(frame):
        out, holder["state"], holder["context"] = model(frame, holder["state"], holder["context"], SAMPLE_RATE)
        return float(np.asarray(out).reshape(-1)[0])

    return prob


def bt_timing_path(bt_wav_path):
    """Where the earphone recording's timing is kept: <session>_bt.timing.json."""
    return os.path.splitext(bt_wav_path)[0] + ".timing.json"


def bt_session_times(bt_samples, main_samples, timing=None):
    """
    Session time (s) of each earphone sample index in `bt_samples` (a numpy
    array of indices), for re-processing a saved session: from the saved
    timing points if there are any, otherwise by stretching the earphone
    recording to the main one's length (it delivered 0.3 % too little in
    the first test; both start and stop within a moment of each other, so
    this is right to a few tenths of a second — enough for sentences, and
    only needed for sessions recorded before the timing was saved).
    """
    points = (timing or {}).get("points") or []
    if len(points) >= 2:
        xs = np.array([p[0] for p in points], dtype=np.float64)
        ys = np.array([p[1] for p in points], dtype=np.float64)
        rate = (ys[-1] - ys[0]) / max(xs[-1] - xs[0], 1)
        times = np.interp(bt_samples, xs, ys)
        beyond = bt_samples > xs[-1]
        times[beyond] = ys[-1] + (bt_samples[beyond] - xs[-1]) * rate
        return times
    scale = (main_samples / bt_samples.max()) if len(bt_samples) and bt_samples.max() > 0 else 1.0
    return bt_samples / SAMPLE_RATE * scale


def _use_linux_audio():
    """On Linux, microphones go through the sound server (linux_audio.py)
    when its tools are installed; otherwise through sounddevice."""
    if not sys.platform.startswith("linux"):
        return False
    import linux_audio
    return linux_audio.available()


def default_input_stream():
    """What records a microphone on this PC: sounddevice.InputStream, or
    on Linux linux_audio.PulseInputStream (same arguments)."""
    if _use_linux_audio():
        import linux_audio
        return linux_audio.PulseInputStream
    import sounddevice as sd
    return sd.InputStream


def list_input_devices():
    """Names of the PC's microphones (input devices of the default sound
    system, the one Windows' own settings use; on Linux, the ones Ubuntu's
    Sound settings show), for choosing one."""
    if _use_linux_audio():
        import linux_audio
        return [desc for desc, _ in linux_audio.list_microphones()]
    import sounddevice as sd
    try:
        hostapi = sd.default.hostapi
        names = []
        for device in sd.query_devices():
            if device["max_input_channels"] > 0 and device["hostapi"] == hostapi \
                    and device["name"] not in names:
                names.append(device["name"])
        return names
    except Exception:
        return []


def resolve_input_device(name):
    """The device number of the microphone called `name` (as listed by
    list_input_devices), or None if it isn't connected now. On Linux, the
    sound server's name for it (a string) instead of a number."""
    if not name:
        return None
    if _use_linux_audio():
        import linux_audio
        return linux_audio.resolve_source(name)
    import sounddevice as sd
    try:
        hostapi = sd.default.hostapi
        for index, device in enumerate(sd.query_devices()):
            if device["max_input_channels"] > 0 and device["hostapi"] == hostapi and device["name"] == name:
                return index
    except Exception:
        pass
    return None


class ListeningSession:
    """
    One hands-free session. start() opens the microphone; every finished
    entry is passed to on_entry(audio, start_seconds) from a background
    thread (start_seconds: where it begins in the session); stop()
    (or reaching max_seconds) ends it. on_stopped(reason) is called once
    at the end with "stopped" or "time_limit".

    device: the microphone (device number, or on Linux the sound server's
    name for it; None = the system's default).
    on_audio: called with every block of the main microphone's sound and
    its start time (seconds into the session), as it is recorded.
    bt_device / on_bt_audio: a second microphone — the Bluetooth earphone
    worn by our side's inspector — recorded at the same time, only to
    tell who is speaking. Its sound is passed to on_bt_audio(samples,
    start_seconds) as it arrives, on the same clock as the entries
    (seconds into the session), and kept in bt_wav_path if given.
    """

    def __init__(self, on_entry, on_stopped=None, wav_path=None, max_seconds=30 * 60,
                 speech_prob=None, input_stream=None, device=None,
                 bt_device=None, on_bt_audio=None, bt_wav_path=None, bt_input_stream=None,
                 clock=time.monotonic, on_audio=None):
        self.on_entry = on_entry
        self.on_stopped = on_stopped
        self.wav_path = wav_path
        self.max_seconds = max_seconds
        self.entries = 0
        self._speech_prob = speech_prob
        self._input_stream = input_stream   # for tests: replaces sounddevice.InputStream
        self._device = device
        self._bt_device = bt_device
        self._on_bt_audio = on_bt_audio
        self._on_audio = on_audio   # the main microphone's sound too, with session times
        self.bt_wav_path = bt_wav_path if on_bt_audio else None
        self._bt_input_stream = bt_input_stream
        self._bt_stream = None
        self._bt_blocks = queue.Queue()
        self._bt_thread = None
        self._bt_wav = None
        # (earphone samples so far, session time) about once a second — saved
        # next to the earphone's WAV, so the session can be re-processed
        # later with the same timing (its sample count alone drifts).
        self.bt_timing = []
        # The session's clock is the main microphone's sample count. The
        # earphone runs on its own clock — and Bluetooth delivers a little
        # less (or more) than it should: 0.3 % less in the first test, so
        # its sound would have been 11 s out of step after an hour if timed
        # by its own sample count. So the latest (arrival time, samples so
        # far) of the main microphone is kept, and each earphone block is
        # placed by when it arrived, on the main microphone's clock.
        self._clock = clock
        self._main_mark = None   # (arrival time, main samples received by then)
        self._blocks = queue.Queue()
        self._stop = threading.Event()
        self._started_at = None
        self._recorded = 0                   # samples
        self._stream = None
        self._thread = None
        self._wav = None

    @property
    def elapsed(self):
        """Seconds of audio recorded so far."""
        return self._recorded / SAMPLE_RATE

    def start(self):
        splitter = EntrySplitter(self._speech_prob or silero_speech_prob())
        if self.wav_path:
            self._wav = wave.open(self.wav_path, "wb")
            self._wav.setnchannels(1)
            self._wav.setsampwidth(2)
            self._wav.setframerate(SAMPLE_RATE)

        main_received = [0]

        def callback(indata, frames, time_info, status):
            main_received[0] += frames
            self._main_mark = (self._clock(), main_received[0])
            self._blocks.put(indata[:, 0].copy())

        if self._input_stream is None:
            make_stream = default_input_stream()
        else:
            make_stream = self._input_stream
        extra = {} if self._device is None else {"device": self._device}
        try:
            self._stream = make_stream(samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                                       blocksize=FRAME, callback=callback, **extra)
            self._stream.start()
        except Exception:
            if self._wav:
                self._wav.close()
            raise
        if self._on_bt_audio is not None:
            try:
                self._start_bt()
            except Exception:
                self._stream.stop()
                self._stream.close()
                if self._wav:
                    self._wav.close()
                raise
        self._started_at = time.time()
        self._thread = threading.Thread(target=self._run, args=(splitter,), daemon=True)
        self._thread.start()

    def _start_bt(self):
        if self.bt_wav_path:
            self._bt_wav = wave.open(self.bt_wav_path, "wb")
            self._bt_wav.setnchannels(1)
            self._bt_wav.setsampwidth(2)
            self._bt_wav.setframerate(SAMPLE_RATE)

        def callback(indata, frames, time_info, status):
            # Where the end of this block is on the main microphone's clock.
            mark = self._main_mark
            now = mark[1] / SAMPLE_RATE + (self._clock() - mark[0]) if mark else None
            self._bt_blocks.put((indata[:, 0].copy(), now))

        if self._bt_input_stream is None:
            make_stream = default_input_stream()
        else:
            make_stream = self._bt_input_stream
        extra = {} if self._bt_device is None else {"device": self._bt_device}
        try:
            self._bt_stream = make_stream(samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                                          blocksize=FRAME, callback=callback, **extra)
            self._bt_stream.start()
        except Exception:
            if self._bt_wav:
                self._bt_wav.close()
            raise
        self._bt_thread = threading.Thread(target=self._run_bt, daemon=True)
        self._bt_thread.start()

    # How quickly the earphone's timing follows its arrival times: each
    # block moves it 2 % of the way, so the jitter of single blocks (tens of
    # ms) averages out while a steady drift is followed within a second or two.
    BT_TIMING_FOLLOW = 0.02

    def _run_bt(self):
        """Passes the earphone's sound on, with its time in the session."""
        received = 0      # earphone samples so far
        last_end = 0.0    # session time where the latest block ends
        origin = None     # session time of the earphone's first sample
        correction = 0.0  # how far its own sample count has drifted from that
        try:
            while True:
                try:
                    block, arrived_end = self._bt_blocks.get(timeout=0.2)
                except queue.Empty:
                    if self._stop.is_set():
                        break
                    continue
                if self._bt_wav:
                    pcm = (np.clip(block, -1.0, 1.0) * 32767).astype("<i2")
                    self._bt_wav.writeframes(pcm.tobytes())
                by_count = received / SAMPLE_RATE
                if arrived_end is not None:
                    arrived_start = arrived_end - len(block) / SAMPLE_RATE
                    if origin is None:
                        origin = arrived_start
                    else:
                        correction += self.BT_TIMING_FOLLOW * (arrived_start - (origin + by_count + correction))
                start = (origin or 0.0) + by_count + correction
                if not self.bt_timing or received - self.bt_timing[-1][0] >= SAMPLE_RATE:
                    self.bt_timing.append((received, round(start, 4)))
                received += len(block)
                last_end = start + len(block) / SAMPLE_RATE
                try:
                    self._on_bt_audio(block, start)
                except Exception:
                    pass
        finally:
            try:
                self._bt_stream.stop()
                self._bt_stream.close()
            except Exception:
                pass
            if self._bt_wav:
                self._bt_wav.close()
                try:
                    import json
                    with open(bt_timing_path(self.bt_wav_path), "w", encoding="utf-8") as f:
                        json.dump({"sample_rate": SAMPLE_RATE,
                                   "points": self.bt_timing + [(received, round(last_end, 4))]}, f)
                except OSError:
                    pass

    def stop(self, wait=True):
        self._stop.set()
        if wait and self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=10)

    def _run(self, splitter):
        pending = np.zeros(0, dtype=np.float32)
        reason = "stopped"
        try:
            while True:
                try:
                    block = self._blocks.get(timeout=0.2)
                except queue.Empty:
                    block = None
                if block is not None:
                    if self._on_audio is not None:
                        try:
                            self._on_audio(block, self._recorded / SAMPLE_RATE)
                        except Exception:
                            pass
                    self._recorded += len(block)
                    if self._wav:
                        pcm = (np.clip(block, -1.0, 1.0) * 32767).astype("<i2")
                        self._wav.writeframes(pcm.tobytes())
                    pending = np.concatenate([pending, block])
                    while len(pending) >= FRAME:
                        frame, pending = pending[:FRAME], pending[FRAME:]
                        entry = splitter.feed(frame)
                        if entry is not None:
                            self._hand_over(entry, splitter.last_start)
                if self.elapsed >= self.max_seconds:
                    reason = "time_limit"
                    break
                if self._stop.is_set() and self._blocks.empty():
                    break
        finally:
            try:
                if self._stream is not None:
                    self._stream.stop()
                    self._stream.close()
            except Exception:
                pass
            if self._bt_thread is not None:
                self._stop.set()
                self._bt_thread.join(timeout=5)
            entry = splitter.flush()
            if entry is not None:
                self._hand_over(entry, splitter.last_start)
            if self._wav:
                self._wav.close()
            if self.on_stopped:
                self.on_stopped(reason)

    def _hand_over(self, entry, start_seconds):
        self.entries += 1
        self.on_entry(entry, start_seconds)


if __name__ == "__main__":
    import os
    import tempfile

    def check(label, got, expected):
        print(f"[{'OK' if got == expected else 'CHECK'}] {label}: {got!r}"
              + ("" if got == expected else f" (expected {expected!r})"))

    # A stand-in "microphone": frames whose first sample says whether
    # they are speech (1.0) or silence (0.0); the fake detector reads it.
    def frames(pattern):
        """pattern: list of (seconds, is_speech)"""
        out = []
        for seconds, is_speech in pattern:
            for _ in range(int(seconds * 1000 / FRAME_MS)):
                out.append(np.full(FRAME, 1.0 if is_speech else 0.0, dtype=np.float32))
        return out

    def fake_prob(frame):
        return 0.9 if frame[0] > 0.5 else 0.05

    def split(pattern, with_starts=False, **kwargs):
        s = EntrySplitter(fake_prob, **kwargs)
        entries, starts = [], []
        for f in frames(pattern):
            e = s.feed(f)
            if e is not None:
                entries.append(e)
                starts.append(round(s.last_start, 1))
        last = s.flush()
        if last is not None:
            entries.append(last)
            starts.append(round(s.last_start, 1))
        lengths = [round(len(e) / SAMPLE_RATE, 1) for e in entries]
        return (lengths, starts) if with_starts else lengths

    check("two sentences with a 2 s pause -> two entries (speech + 0.2 s padding each side)",
          split([(1, 0), (3, 1), (2, 0), (2, 1), (2, 0)]), [3.4, 2.4])
    check("each entry knows where it starts in the session (0.2 s before the speech)",
          split([(1, 0), (3, 1), (2, 0), (2, 1), (2, 0)], with_starts=True)[1], [0.8, 5.8])
    check("a short 0.5 s pause inside a sentence doesn't cut it",
          split([(1, 0), (2, 1), (0.5, 0), (2, 1), (2, 0)]), [4.8])
    check("a 0.1 s click is not an entry", split([(1, 0), (0.1, 1), (2, 0)]), [])
    check("continuous talk with no dip at all is cut every 30 s", split([(65, 1)]), [30.0, 30.0, 5.0])
    # Like the second field test: sentences separated by ~0.4 s, never a
    # 1.2 s pause. Each "sentence" here is 4.6 s, so the 30 s limit falls
    # in the middle of one; the cut moves back to the dip before it.
    talk = []
    for _ in range(12):
        talk += [(4.6, 1), (0.4, 0)]
    lengths, starts = split(talk, with_starts=True)
    dips, t = [], 0.0          # where the 0.4 s gaps really are, in 32 ms frames
    for seconds, speech in talk:
        length = int(seconds * 1000 / FRAME_MS) * FRAME_MS / 1000
        if not speech:
            dips.append((t, t + length))
        t += length
    check("a speaker who never pauses long: every cut falls inside a short gap, never mid-word",
          (len(lengths) > 1, all(any(a <= s <= b for a, b in dips) for s in starts[1:]), max(lengths) <= 30.0),
          (True, True, True))
    check("...and no speech is lost", sum(lengths) >= t - 0.4, True)
    # A 0.1 s pause inside a number (「0.|82」) must not be chosen over the
    # 0.4 s gap between sentences a few seconds earlier.
    lengths, starts = split([(20, 1), (0.4, 0), (8, 1), (0.1, 0), (5, 1), (1.5, 0)], with_starts=True)
    check("a long entry is cut at the sentence gap, not at a tiny pause inside a number",
          round(starts[1], 1), 20.2)
    check("speech still going when the session stops is kept", split([(1, 0), (3, 1)]), [3.2])

    # A whole session against a fake input stream.
    class FakeStream:
        def __init__(self, samplerate, channels, dtype, blocksize, callback):
            self.callback = callback
        def start(self):
            def play():
                for f in frames([(0.5, 0), (2, 1), (1.5, 0), (1, 1), (1.5, 0)]):
                    self.callback(f.reshape(-1, 1), FRAME, None, None)
            threading.Thread(target=play).start()
        def stop(self): pass
        def close(self): pass

    with tempfile.TemporaryDirectory() as tmp:
        got, ended = [], []
        wav_path = os.path.join(tmp, "session.wav")
        session = ListeningSession(lambda a, start: got.append(round(len(a) / SAMPLE_RATE, 1)), ended.append,
                                   wav_path=wav_path, speech_prob=fake_prob, input_stream=FakeStream)
        session.start()
        time.sleep(1.0)
        session.stop()
        with wave.open(wav_path, "rb") as w:
            wav_seconds = round(w.getnframes() / w.getframerate(), 1)
        check("session: entries handed over as they finish, stopped cleanly",
              (got, ended, session.entries), ([2.4, 1.4], ["stopped"], 2))
        check("session: the backup WAV holds the whole session (200 frames of 32 ms)", wav_seconds, 6.4)

        # With the Bluetooth earphone as a second microphone: its sound is
        # passed on with session times, and kept in its own WAV. Both
        # streams are played in step on a pretend clock: 3 minutes, the
        # main microphone exactly on time, the earphone delivering 0.3 %
        # too little (like the first earphone test) and 0.2 s late to start.
        fake_now = [0.0]
        lock = threading.Lock()
        main_blocks = int(180 * SAMPLE_RATE / FRAME)
        bt_block = int(FRAME * 0.997)
        events = []
        for i in range(main_blocks):
            events.append(((i + 1) * FRAME / SAMPLE_RATE, "main"))
        t = 0.2
        while t < 179:
            t += FRAME / SAMPLE_RATE
            events.append((t, "bt"))
        events.sort()
        streams = {}

        class ClockedStream:
            def __init__(self, samplerate, channels, dtype, blocksize, callback, device=None):
                self.callback = callback
                streams["bt" if device == "bt" else "main"] = self
            def start(self):
                if len(streams) == 2:
                    def play():
                        for when, which in events:
                            fake_now[0] = when
                            size = FRAME if which == "main" else bt_block
                            streams[which].callback(np.zeros((size, 1), dtype=np.float32), size, None, None)
                    threading.Thread(target=play).start()
            def stop(self): pass
            def close(self): pass

        bt_got = []
        bt_wav = os.path.join(tmp, "session_bt.wav")
        session = ListeningSession(lambda a, start: None, None, wav_path=None, speech_prob=fake_prob,
                                   input_stream=ClockedStream, bt_device="bt", bt_input_stream=ClockedStream,
                                   on_bt_audio=lambda b, start: bt_got.append(start), bt_wav_path=bt_wav,
                                   clock=lambda: fake_now[0])
        session.start()
        deadline = time.time() + 20
        while len(bt_got) < len([e for e in events if e[1] == "bt"]) and time.time() < deadline:
            time.sleep(0.1)
        session.stop()
        real_starts = [when - FRAME / SAMPLE_RATE for when, which in events if which == "bt"]
        worst = max(abs(a - b) for a, b in zip(bt_got[100:], real_starts[100:]))
        check("earphone: placed on the session clock by when its sound arrived, though it delivers 0.3 % "
              "too little — still within 0.05 s after 3 minutes (by its own count: 0.54 s off)",
              (round(bt_got[0], 1), worst < 0.05), (0.2, True))
        with wave.open(bt_wav, "rb") as w:
            bt_seconds = round(w.getnframes() / w.getframerate(), 1)
        check("earphone: its own WAV holds all of it", bt_seconds, round(len(bt_got) * bt_block / SAMPLE_RATE, 1))
        import json
        with open(bt_timing_path(bt_wav), encoding="utf-8") as f:
            timing = json.load(f)
        again = bt_session_times(np.arange(len(bt_got)) * bt_block, main_blocks * FRAME, timing)
        check("earphone: its timing is saved, so re-processing places it as the live session did",
              max(abs(a - b) for a, b in zip(again, bt_got)) < 0.02, True)


        got, ended = [], []
        session = ListeningSession(lambda a, start: got.append(a), ended.append, max_seconds=3,
                                   speech_prob=fake_prob, input_stream=FakeStream)
        session.start()
        time.sleep(1.0)
        check("session: stops itself at the time limit", ended, ["time_limit"])
