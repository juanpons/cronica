"""What this computer can capture, and ffmpeg's and WASAPI's ways to it."""
import ctypes
import re
import shutil
import subprocess
import threading
import time
import wave

from cronica import shared

SOURCES = ("screen", "camera", "microphone", "system")
RATE, BLOCK = 48000, 4800
# No console window, and a Ctrl+C in cronica's own is not ffmpeg's: cronica ends it, so that its file is whole.
DETACHED = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)


class Failed(Exception):
    """A capture that cannot be made, with drome's class of the failure."""

    def __init__(self, cls, why):
        super().__init__(why)
        self.cls = cls


def ffmpeg_path():
    found = shutil.which("ffmpeg")
    if not found:
        raise Failed("capability", "ffmpeg is not on this computer's PATH: winget install Gyan.FFmpeg")
    return found


def ffmpeg(*arguments, timeout=60):
    """Runs ffmpeg to its end, and answers what it wrote on standard error."""
    try:
        done = subprocess.run([ffmpeg_path(), "-hide_banner", "-nostdin", "-nostats", *map(str, arguments)],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, creationflags=DETACHED)
    except subprocess.TimeoutExpired:
        raise Failed("transient", f"ffmpeg did not end in {timeout} seconds")
    return done.returncode, done.stderr.decode("utf-8", "replace")


def last_line(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else "it said nothing"


def displays():
    """The displays, the primary first: [{display, x, y, width, height, primary}], in physical pixels."""
    user32 = ctypes.windll.user32
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # refused once it is set, which does no harm

    class Rect(ctypes.Structure):
        _fields_ = [(n, ctypes.c_long) for n in ("left", "top", "right", "bottom")]

    class Info(ctypes.Structure):
        _fields_ = [("size", ctypes.c_ulong), ("monitor", Rect), ("work", Rect), ("flags", ctypes.c_ulong)]

    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
    def each(handle, _dc, _rect, _data):
        info = Info(size=ctypes.sizeof(Info))
        if user32.GetMonitorInfoW(ctypes.c_void_p(handle), ctypes.byref(info)):
            m = info.monitor
            found.append({"x": m.left, "y": m.top, "width": m.right - m.left, "height": m.bottom - m.top,
                          "primary": bool(info.flags & 1)})
        return 1

    user32.EnumDisplayMonitors(None, None, each, None)
    found.sort(key=lambda d: (not d["primary"], d["x"], d["y"]))
    return [dict(display=i, **d) for i, d in enumerate(found, 1)]


def cameras_in(listing):
    """The cameras in what `ffmpeg -list_devices` writes."""
    return [name for name, kinds in re.findall(r'"([^"\n]+)" \(([a-z, ]+)\)', listing) if "video" in kinds]


def best_size(options):
    """The largest size, 1080p at most, of what `ffmpeg -list_options` writes that comes at 24 pictures a second.
    None where there is none: the camera then chooses."""
    sizes = {(int(w), int(h)) for w, h, fps in re.findall(r"max s=(\d+)x(\d+) fps=([\d.]+)", options)
             if float(fps) >= 24 and int(w) <= 1920 and int(h) <= 1080}
    return max(sizes, key=lambda s: (s[0] * s[1], s), default=None)


class Devices:
    """The four sources. One in `simulated` is made up: a test picture, or a tone."""

    def __init__(self, simulated=()):
        self.simulated, self._sizes = frozenset(simulated), {}

    # --- what there is

    def displays(self):
        if "screen" in self.simulated:
            return [{"display": 1, "x": 0, "y": 0, "width": 640, "height": 360, "primary": True}]
        return displays()

    def cameras(self):
        if "camera" in self.simulated:
            return ["Simulated camera"]
        return cameras_in(ffmpeg("-list_devices", "true", "-f", "dshow", "-i", "dummy", timeout=20)[1])

    def microphones(self):
        if "microphone" in self.simulated:
            return ["Simulated microphone"]
        import soundcard
        return self._microphones([m.name for m in soundcard.all_microphones()])[0]

    def _microphones(self, listed):
        """(names, the default, those only kernel streaming reaches). listed is what Windows lists to this session;
        a camera's microphone it leaves out is added, or every one where it lists none. A camera's is the default."""
        from cronica import ks
        cameras = self.cameras()
        own = [name for name, *_ in ks.inputs() if name not in listed]
        if listed:
            own = [] if ks.of_cameras(listed, cameras) else ks.of_cameras(own, cameras)
        first = ks.of_cameras(listed + own, cameras)
        return first + [n for n in listed + own if n not in first], first[0] if first else None, own

    def speaker(self):
        """The output whose sound `system` records: the one Windows plays on. None where there is none."""
        if "system" in self.simulated:
            return "Simulated speaker"
        import soundcard
        try:
            return soundcard.default_speaker().name
        except Exception:  # noqa: BLE001 - soundcard raises a RuntimeError or its own, by version
            return None

    # --- ffmpeg's input for a picture

    def screen_input(self, display, rate):
        there = self.displays()
        if not there:
            raise Failed("transient", "this session has no display: is its Remote Desktop window closed?")
        if "screen" in self.simulated:
            return ["-re", "-f", "lavfi", "-i", f"testsrc2=size=640x360:rate={rate}"], "display 1"
        grab = ["-f", "gdigrab", "-framerate", rate]
        if display == 0:
            return [*grab, "-i", "desktop"], "all displays"
        if display > len(there):
            raise Failed("underspecified", f"there is no display {display}: give 1 to {len(there)}, or 0 for all")
        d = there[display - 1]
        return [*grab, "-offset_x", d["x"], "-offset_y", d["y"], "-video_size", f"{d['width']}x{d['height']}",
                "-i", "desktop"], f"display {display}"

    def camera_input(self, name):
        there = self.cameras()
        camera = pick("camera", name, there)
        if "camera" in self.simulated:
            return ["-re", "-f", "lavfi", "-i", "testsrc=size=640x480:rate=30"], camera
        # Asked each time, as Windows' sharing of the camera, which changes it all, may have been switched.
        options = ffmpeg("-list_options", "true", "-f", "dshow", "-i", f"video={camera}", timeout=20)[1]
        size = best_size(options)
        if size and shared.is_shared(options):
            return shared.feed(there.index(camera), *size), camera
        if size:
            self._sizes[camera] = size
        if camera not in self._sizes:  # Left to itself, a camera gives its default, often 640x480.
            return ["-f", "dshow", "-rtbufsize", "256M", "-i", f"video={camera}"], camera
        w, h = self._sizes[camera]
        return ["-f", "dshow", "-rtbufsize", "256M", "-video_size", f"{w}x{h}", "-i", f"video={camera}"], camera

    # --- sound

    def sound(self, source, name=None):
        """(device, open): `open()` is a context manager whose value has record(numframes)."""
        if source in self.simulated:
            return f"Simulated {'speaker' if source == 'system' else source}", lambda: Tone(source)
        import soundcard
        if source == "system":
            speaker = self.speaker()
            if speaker is None:
                raise Failed("capability", "this session has no sound output, so there is no system sound to record")
            device = soundcard.get_microphone(str(soundcard.default_speaker().id), include_loopback=True)
            return speaker, lambda: device.recorder(samplerate=RATE, channels=2)
        there = soundcard.all_microphones()
        names, default, own = self._microphones([m.name for m in there])
        if default is None and there:
            default = soundcard.default_microphone().name
        chosen = pick("microphone", name, names, default)
        if chosen in own:
            from cronica import ks
            return chosen, lambda: ks.Microphone(chosen)
        device = next(m for m in there if m.name == chosen)
        return chosen, lambda: device.recorder(samplerate=RATE, channels=1)


def pick(kind, name, there, default=None):
    """The device called name, or whose name holds it; without a name, the default or the first."""
    if not there:
        raise Failed("capability", f"Windows shows no {kind} to this session: is one plugged in?")
    if not name:
        return default if default in there else there[0]
    for match in (lambda n: n == name, lambda n: name.lower() in n.lower()):
        found = [n for n in there if match(n)]
        if found:
            return found[0]
    raise Failed("underspecified", f"there is no {kind} {name}: there is {', '.join(there)}")


class Tone:
    """A made-up sound, at the pace of a real one."""

    def __init__(self, source):
        self.hertz, self.channels, self.at = (440, 1, 0) if source == "microphone" else (660, 2, 0)

    def __enter__(self):
        self.began = time.monotonic()
        return self

    def __exit__(self, *_):
        pass

    def record(self, numframes):
        import numpy as np
        wave_ = 0.2 * np.sin(2 * np.pi * self.hertz * np.arange(self.at, self.at + numframes) / RATE)
        self.at += numframes
        time.sleep(max(0, self.began + self.at / RATE - time.monotonic()))
        return np.repeat(wave_[:, None], self.channels, axis=1)


class Sound:
    """One sound source, written to a WAV file by a thread of its own until it is ended."""

    def __init__(self, open_, path):
        self.path, self.began, self.failed = path, None, None
        self._open, self._end, self.started = open_, threading.Event(), threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        import numpy as np
        try:
            with self._open() as recorder:
                rate = getattr(recorder, "rate", RATE)
                first = recorder.record(numframes=BLOCK)
                self.began = time.time() - len(first) / rate
                with wave.open(str(self.path), "wb") as out:
                    out.setnchannels(first.shape[1])
                    out.setsampwidth(2)
                    out.setframerate(rate)
                    block = first
                    self.started.set()
                    while True:
                        out.writeframes((np.clip(block, -1, 1) * 32767).astype("<i2").tobytes())
                        if self._end.is_set():
                            return
                        block = recorder.record(numframes=BLOCK)
        except Exception as e:  # noqa: BLE001 - whatever the sound driver raises ends this source
            self.failed = f"{type(e).__name__}: {e}"
        finally:
            self.started.set()

    def alive(self):
        return self._thread.is_alive()

    def end(self):
        self._end.set()
        self._thread.join(10)


class Picture:
    """A moving picture, written by an ffmpeg of its own until it is ended."""

    def __init__(self, source, path, rate=None, frames=None, as_frames=()):
        """With frames, a live.Frames, it is given the pictures too, while they are recorded."""
        self.path, self.began, self.lines = path, None, []
        self.started = threading.Event()
        # Matroska, for a file that still plays if cronica is killed. The crop: H.264 wants even sides.
        self.process = subprocess.Popen(
            [ffmpeg_path(), "-hide_banner", "-nostats", "-y", *map(str, source), "-an",
             "-vf", "crop=trunc(iw/2)*2:trunc(ih/2)*2", *(["-r", str(rate)] if rate else []),
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", "-f", "matroska", str(path), *as_frames],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE if frames else subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=DETACHED)
        if frames:
            threading.Thread(target=frames.read, args=(self.process.stdout,), daemon=True).start()
        self._thread = threading.Thread(target=self._read, daemon=True)
        self._thread.start()

    def _read(self):
        for raw in self.process.stderr:
            line = raw.decode("utf-8", "replace").strip()
            if line:
                self.lines = [*self.lines[-19:], line]
            found = re.match(r"Duration: .*start: (-?[\d.]+)", line)
            if found and self.began is None:
                # gdigrab stamps its frames with the time of day; the other inputs with a clock of their own.
                stamp = float(found[1])
                self.began = stamp if abs(stamp - time.time()) < 60 else time.time()
                self.started.set()
        self.started.set()

    def alive(self):
        return self.process.poll() is None

    def why(self):
        return self.lines[-1] if self.lines else "ffmpeg said nothing"

    def end(self):
        try:
            self.process.stdin.write(b"q")
            self.process.stdin.close()
        except OSError:
            pass  # it has ended already
        try:
            self.process.wait(30)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self._thread.join(5)
