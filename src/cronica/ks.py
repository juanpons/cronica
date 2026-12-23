"""Microphones by kernel streaming, under Windows' own list of sound devices. A Remote Desktop session is shown the
connection's sound devices in place of the computer's, and this still reaches the computer's own."""
import queue
import threading
import time

from cronica.devices import Failed

_lock, _open, TRIES = threading.RLock(), [], 6


def inputs():
    """[(name, PortAudio's number, rate, channels)] of what records sound."""
    import sounddevice as sd
    with _lock:
        if not _open:  # PortAudio looks for devices when it starts alone, and starting it again ends its streams.
            sd._terminate()
            sd._initialize()
        apis = sd.query_hostapis()
        return [(" ".join(d["name"].split()), i, int(d["default_samplerate"]), d["max_input_channels"])
                for i, d in enumerate(sd.query_devices())
                if d["max_input_channels"] and apis[d["hostapi"]]["name"] == "Windows WDM-KS"]


def of_cameras(names, cameras):
    """Those of the names that are a camera's own microphone, as Microphone (HD Webcam C270) is."""
    def of_a_camera(name):
        inner = name[name.find("(") + 1:].rstrip(")").lower()
        return any(inner in c.lower() or c.lower() in inner for c in cameras)
    return [n for n in names if of_a_camera(n)]


class Microphone:
    """An open one: a context manager with record(numframes), as soundcard's are."""

    def __init__(self, name):
        self.name, self._blocks, self._held = name, queue.Queue(), None

    def __enter__(self):
        import sounddevice as sd
        with _lock:
            for left in reversed(range(TRIES)):
                found = next((i for i in inputs() if i[0] == self.name), None)
                try:
                    if found:
                        _, number, self.rate, channels = found
                        self._stream = sd.InputStream(
                            device=number, samplerate=self.rate, channels=min(channels, 2), dtype="float32",
                            callback=lambda data, *_: self._blocks.put(data.copy()))
                        self._stream.start()
                        _open.append(self)
                        return self
                except sd.PortAudioError:
                    pass  # One program at a time has it: whoever has it may be about to leave it.
                if left:
                    time.sleep(0.5)
            raise Failed("transient", f"{self.name} could not be opened: " + (
                "another program may be using it" if found else "it is not there any more"))

    def __exit__(self, *_):
        with _lock:
            _open.remove(self)
            self._stream.close()

    def record(self, numframes):
        import numpy as np
        parts, have = [], 0
        if self._held is not None:
            parts, have = [self._held], len(self._held)
        while have < numframes:
            try:
                parts.append(self._blocks.get(timeout=5))
            except queue.Empty:
                raise Failed("transient", f"no sound came from {self.name} in 5 seconds")
            have += len(parts[-1])
        got = np.concatenate(parts)
        self._held = got[numframes:]
        return got[:numframes]
