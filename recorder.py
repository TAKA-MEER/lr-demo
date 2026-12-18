"""
recorder.py

Push-to-talk microphone recording. Hold a hotkey to record, release to
stop. Runs a background thread that watches the hotkey and calls back
into the app with the recorded audio.

Windows only (see platform_support.PUSH_TO_TALK): the `keyboard`
library needs root on Linux and can't see keys under Wayland, so it is
imported only when listening starts.
"""

import threading
import numpy as np
import sounddevice as sd

SAMPLE_RATE = 16000


class PushToTalkRecorder:
    def __init__(self, hotkey="`", on_recording_start=None, on_recording_stop=None, device=None):
        """
        hotkey: key name as understood by the `keyboard` library, e.g.
                "`", "f9", "space", "right ctrl"
        on_recording_start: callback() called when recording begins
        on_recording_stop: callback(audio_float32_numpy_array) called when
                            recording ends
        device: the microphone's device number (None = Windows' default),
                or a function returning it — called at each press, since
                device numbers change when a Bluetooth earphone connects
        """
        self.hotkey = hotkey
        self.device = device
        self.on_recording_start = on_recording_start
        self.on_recording_stop = on_recording_stop

        self._recording = False
        self._frames = []
        self._stream = None
        self._stop_event = threading.Event()
        self._thread = None
        self._keyboard = None   # the keyboard module, once listening

    def start_listening(self):
        """Begin watching the hotkey in a background thread. Non-blocking."""
        import keyboard
        self._keyboard = keyboard
        keyboard.on_press_key(self.hotkey, self._handle_press, suppress=False)
        keyboard.on_release_key(self.hotkey, self._handle_release, suppress=False)

    def stop_listening(self):
        if self._keyboard is not None:
            self._keyboard.unhook_all()
        if self._recording:
            self._stop_recording()

    def _handle_press(self, event):
        if not self._recording:
            self._start_recording()

    def _handle_release(self, event):
        if self._recording:
            self._stop_recording()

    def _start_recording(self):
        self._recording = True
        self._frames = []

        def callback(indata, frames, time_info, status):
            self._frames.append(indata.copy())

        self._stream = sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="float32",
            callback=callback,
            device=self.device() if callable(self.device) else self.device,
        )
        self._stream.start()

        if self.on_recording_start:
            self.on_recording_start()

    def _stop_recording(self):
        self._recording = False
        if self._stream:
            self._stream.stop()
            self._stream.close()
            self._stream = None

        if self._frames:
            audio = np.concatenate(self._frames, axis=0).flatten()
        else:
            audio = np.zeros(0, dtype="float32")
        self._frames = []

        if self.on_recording_stop:
            self.on_recording_stop(audio)
