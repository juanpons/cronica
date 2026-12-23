"""The live view's pictures. A camera is opened by one ffmpeg at a time, so whoever has it open, the live view
or a recording, gives its pictures to all who want them."""
import subprocess
import threading

from cronica.devices import DETACHED, Failed, ffmpeg_path

LIVE_RATE, FIRST_WAIT = 15, 15.0
# What an ffmpeg adds to its command to give its pictures, as JPEGs one after another on standard output.
AS_FRAMES = ["-map", "0:v", "-r", str(LIVE_RATE), "-q:v", "3", "-f", "mjpeg", "pipe:1"]


class Frames:
    """The last picture of a source, and how many there have been."""

    def __init__(self):
        self.count, self.jpeg, self._new = 0, None, threading.Condition()

    def add(self, jpeg):
        with self._new:
            self.count, self.jpeg = self.count + 1, jpeg
            self._new.notify_all()

    def after(self, seen, wait):
        """(count, JPEG) of a picture later than number `seen`, or None when none came in time."""
        with self._new:
            if self._new.wait_for(lambda: self.count > seen, wait):
                return self.count, self.jpeg
            return None

    def read(self, stream):
        """Takes the JPEGs of ffmpeg's output until it ends. No JPEG of ffmpeg's holds FF D9 but at its end."""
        held = b""
        while chunk := stream.read1(1 << 16):
            held += chunk
            while (end := held.find(b"\xff\xd9")) >= 0:
                self.add(held[:end + 2])
                held = held[end + 2:]


class Live:
    """One source, open while somebody watches it."""

    def __init__(self, source, input_):
        self.source, self._input, self.frames = source, input_, Frames()
        self.device, self.watchers, self._process, self._lent = None, 0, None, False
        self._lock = threading.RLock()

    def running(self):
        return self._lent or (self._process is not None and self._process.poll() is None)

    def watch(self):
        with self._lock:
            if not self.running():
                self._open()
            self.watchers += 1

    def unwatch(self):
        with self._lock:
            self.watchers -= 1
            if not self.watchers:
                self._close()

    def lend(self, device):
        """A recording opens the source itself, and gives its pictures to `frames`."""
        with self._lock:
            self._close()
            self._lent, self.device = True, device

    def give_back(self):
        with self._lock:
            self._lent = False
            if self.watchers:
                try:
                    self._open()
                except Failed:
                    pass  # The watchers' stream ends for want of pictures.

    def close(self):
        with self._lock:
            self.watchers = 0
            self._close()

    def _open(self):
        given, self.device = self._input()
        shrink = ["-vf", "scale=w='min(1600,iw)':h=-2"] if self.source == "screen" else []
        self._process = subprocess.Popen(
            [ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-nostdin", *map(str, given), *shrink, *AS_FRAMES],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=DETACHED)
        threading.Thread(target=self.frames.read, args=(self._process.stdout,), daemon=True).start()

    def _close(self):
        if self._process:
            self._process.kill()
            self._process.wait()
            self._process = None
