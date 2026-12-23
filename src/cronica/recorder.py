"""Photos and recordings, each a file of the folder, and one recording at a time."""
import collections
import datetime
import os
import sys
import threading
import time
import uuid
from pathlib import Path

from cronica.devices import Failed, Picture, Sound, ffmpeg, last_line, pick
from cronica.live import AS_FRAMES, FIRST_WAIT, Live

MAX_SECONDS, MAX_WAIT, KEPT_RUNS, SCREEN_RATE = 3600, 50, 64, 15
START_WAIT = 20.0
SOUNDS = {"none": (), "microphone": ("microphone",), "system": ("system",), "both": ("microphone", "system")}


def say(what):
    """In cronica's own window: whoever sits at this computer sees each capture."""
    print(f"cronica {time.strftime('%H:%M:%S')}  {what}", file=sys.stderr, flush=True)


class Run:
    def __init__(self, seconds):
        self.key, self.seconds, self.state = uuid.uuid4().hex[:12], seconds, "starting"
        self.told, self.path, self.why, self.cls = {}, None, None, None
        self.began = self.lasted = None
        self.stop, self.ended = threading.Event(), threading.Event()


class Recorder:
    def __init__(self, devices, folder):
        self.devices, self.folder = devices, Path(folder)
        self.lock, self.runs, self.active = threading.Lock(), collections.OrderedDict(), None
        self.live = {"camera": Live("camera", lambda: devices.camera_input(None)),
                     "screen": Live("screen", lambda: devices.screen_input(1, SCREEN_RATE))}
        self.listener = None  # Talk's, which gives the microphone up to a recording.

    def name(self, what, suffix):
        """A path of the folder no file has, named by the time."""
        self.folder.mkdir(parents=True, exist_ok=True)
        stem = f"{datetime.datetime.now():%Y-%m-%d %H-%M-%S} {what}"
        path, n = self.folder / f"{stem}{suffix}", 2
        while path.exists():
            path, n = self.folder / f"{stem} {n}{suffix}", n + 1
        return path

    def status(self):
        active = self.active
        return {"displays": self.devices.displays(), "cameras": self.devices.cameras(),
                "microphones": self.devices.microphones(), "speaker": self.devices.speaker(),
                "recording": active.key if active else None,
                "listening": bool(self.listener and self.listener.on), "folder": str(self.folder),
                "simulated": sorted(self.devices.simulated)}

    # --- photos

    def photo(self, source="screen", display=1, camera=None):
        """(what to tell, the picture's path, a JPEG of it small enough to show a model)."""
        live = self.live["camera"]
        if source == "camera" and live.running() and pick("camera", camera, self.devices.cameras()) == live.device:
            return self._photo_of(live)
        if source == "screen":
            given, device = self.devices.screen_input(display, SCREEN_RATE)
            path, first = self.name("screen", ".png"), "null"
        else:
            given, device = self.devices.camera_input(camera)
            # A camera's first pictures are dark: it is still setting its exposure.
            path, first = self.name("camera", ".jpg"), "select=gte(t-start_t\\,1)"
        small = path.with_name(path.stem + ".small.jpg")
        try:
            code, said = ffmpeg(
                "-y", *given, "-filter_complex",
                f"[0:v]{first},split[a][b];[b]scale=w='min(1568,iw)':h='min(1568,ih)':force_original_aspect_ratio=decrease[c]",
                "-map", "[a]", "-frames:v", 1, "-update", 1, *(["-q:v", 2] if path.suffix == ".jpg" else []), path,
                "-map", "[c]", "-frames:v", 1, "-update", 1, "-q:v", 4, small, timeout=30)
            if code or not path.exists() or not small.exists():
                path.unlink(missing_ok=True)
                raise Failed("transient", f"no picture came from {device}: {last_line(said)}")
            shown = small.read_bytes()
        finally:
            small.unlink(missing_ok=True)
        say(f"photo of {device}: {path}")
        return {"source": source, "device": device, "file": str(path),
                "simulated": source in self.devices.simulated}, path, shown

    def _photo_of(self, live):
        """A photo of the camera while it is open: its next picture."""
        got, device = live.frames.after(live.frames.count, FIRST_WAIT), live.device
        if got is None:
            raise Failed("transient", f"no picture came from {device}")
        path = self.name("camera", ".jpg")
        path.write_bytes(got[1])
        say(f"photo of {device}: {path}")
        return {"source": "camera", "device": device, "file": str(path),
                "simulated": "camera" in self.devices.simulated}, path, got[1]

    # --- recordings

    def record(self, seconds, video="screen", sound="none", display=1, camera=None, microphone=None):
        if video == "none" and sound == "none":
            raise Failed("underspecified", "record: video and sound are both none: there is nothing to record")
        run = Run(seconds)
        with self.lock:
            if self.active:
                raise Failed("transient", f"recording {self.active.key} is under way, and one is made at a time: "
                             "stop it, or wait for its end")
            self.active = run
        picture, sounds, parts, lent = None, [], [], None
        paused = self.listener if "microphone" in SOUNDS[sound] else None
        if paused:
            paused.pause()
        try:
            devices, opened = {}, []
            for source in SOUNDS[sound]:
                devices[source], open_ = self.devices.sound(source, microphone)
                opened.append((source, open_))
            given = None
            if video != "none":
                given, devices[video] = (self.devices.screen_input(display, SCREEN_RATE) if video == "screen"
                                         else self.devices.camera_input(camera))
            run.path = self.name("+".join(devices), ".m4a" if video == "none" else ".mp4")
            if given:
                parts.append(run.path.with_name(run.path.stem + ".part.mkv"))
                if video == "camera":
                    lent = self.live["camera"]
                    lent.lend(devices[video])
                    picture = Picture(given, parts[-1], None, lent.frames, AS_FRAMES)
                else:
                    picture = Picture(given, parts[-1], SCREEN_RATE)
            for source, open_ in opened:
                parts.append(run.path.with_name(f"{run.path.stem}.part.{source}.wav"))
                sounds.append(Sound(open_, parts[-1]))
            end = time.monotonic() + START_WAIT
            for each in [picture, *sounds]:
                if each and not each.started.wait(max(0, end - time.monotonic())):
                    raise Failed("transient", f"nothing came from {', '.join(devices.values())} "
                                 f"in {START_WAIT:.0f} seconds")
            self._still_going(picture, sounds)
        except BaseException:
            for each in [picture, *sounds]:
                if each:
                    each.end()
            if lent:
                lent.give_back()
            if paused:
                paused.resume()
            for part in parts:
                part.unlink(missing_ok=True)
            self.active = None
            raise
        run.state, run.began = "recording", time.monotonic()
        run.told = {"video": video, "sound": sound, "devices": devices,
                    "simulated": sorted(self.devices.simulated & set(devices))}
        self.runs[run.key] = run
        while len(self.runs) > KEPT_RUNS:
            self.runs.popitem(last=False)
        say(f"RECORDING {', '.join(devices.values())} for {seconds:g} seconds at most ({run.key})")
        # Not a daemon: when cronica ends, close() ends the recording and its file is still written.
        threading.Thread(target=self._keep, args=(run, picture, sounds, parts, lent, paused)).start()
        return self.view(run.key)

    @staticmethod
    def _still_going(picture, sounds):
        if picture and not picture.alive():
            raise Failed("transient", f"the picture ended: {picture.why()}")
        for sound in sounds:
            if not sound.alive():
                raise Failed("transient", f"the sound ended: {sound.failed}")

    def _keep(self, run, picture, sounds, parts, lent, paused):
        cut = None
        try:
            while not run.stop.wait(min(0.25, max(0.0, run.began + run.seconds - time.monotonic()))):
                if time.monotonic() >= run.began + run.seconds:
                    break
                try:
                    self._still_going(picture, sounds)
                except Failed as e:  # What there is until here is kept.
                    cut = str(e)
                    break
            run.lasted, run.state = time.monotonic() - run.began, "saving"
            threads = [threading.Thread(target=each.end) for each in [picture, *sounds] if each]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            if lent:
                lent, _ = None, lent.give_back()
            if paused:
                paused, _ = None, paused.resume()
            self._join(run.path, picture, sounds)
            for part in parts:
                part.unlink(missing_ok=True)
            run.why, run.state = cut, "completed"
            say(f"recorded {run.lasted:.0f} seconds: {run.path}")
        except Exception as e:  # noqa: BLE001 - the run says why, whatever it was
            run.why, run.cls, run.state = f"{cut + '; ' if cut else ''}{e}", getattr(e, "cls", "transient"), "failed"
            say(f"recording {run.key} FAILED: {run.why}. What was recorded is in {self.folder}, as .part files")
        finally:
            if lent:
                lent.give_back()
            if paused:
                paused.resume()
            self.active = None
            run.ended.set()

    @staticmethod
    def _join(path, picture, sounds):
        """One file of the picture and the sounds, each put at the time it began."""
        tracks = [s for s in sounds if s.began is not None]
        given, filters = [], []
        if picture:
            given += ["-i", picture.path]
        zero = picture.began if picture else min(s.began for s in tracks)
        for i, s in enumerate(tracks):
            given += ["-i", s.path]
            late = s.began - zero
            moved = (f"adelay={round(late * 1000)}:all=1" if late >= 0
                     else f"atrim=start={-late:.3f},asetpts=PTS-STARTPTS")
            filters.append(f"[{i + bool(picture)}:a]{moved}[s{i}]")
        out = ["-map", "0:v", "-c:v", "copy"] if picture else []
        if tracks:
            filters.append("".join(f"[s{i}]" for i in range(len(tracks)))
                           + f"amix=inputs={len(tracks)}:normalize=0,alimiter=limit=0.95:level=0[a]")
            given += ["-filter_complex", ";".join(filters)]
            out += ["-map", "[a]", "-c:a", "aac", "-b:a", "160k"]
        code, said = ffmpeg("-y", *given, *out, "-movflags", "+faststart", path, timeout=900)
        if code:
            path.unlink(missing_ok=True)
            raise Failed("transient", f"the recording could not be written: {last_line(said)}")

    def _run_of(self, key):
        run = self.runs.get(key)
        if run is None:
            raise Failed("underspecified", f"there is no recording {key} here: cronica knows the last {KEPT_RUNS} since it began")
        return run

    def view(self, recording, wait=0):
        run = self._run_of(recording)
        if wait:
            run.ended.wait(wait)
        state = run.state
        if state == "failed":
            raise Failed(run.cls, f"recording {run.key} failed: {run.why}")
        lasted = run.lasted if run.lasted is not None else time.monotonic() - run.began
        told = {"recording": run.key, "state": state, "seconds": round(lasted, 1), "atMost": run.seconds, **run.told}
        if state == "completed":
            told["file"] = str(run.path)
            if run.why:
                told["endedEarly"] = run.why
        return told

    def stop(self, recording=None):
        """Ends the recording named, or the one under way, and answers it."""
        if recording is None:
            active = self.active
            if active is None or active.key not in self.runs:
                raise Failed("underspecified", "nothing is being recorded")
            recording = active.key
        self._run_of(recording).stop.set()
        return self.view(recording, MAX_WAIT)

    def path_of(self, recording):
        return self.runs[recording].path

    def close(self):
        if self.listener:
            self.listener.stop()
        active = self.active
        if active:
            active.stop.set()
            active.ended.wait(60)
        for live in self.live.values():
            live.close()
