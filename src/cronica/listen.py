"""Listening to the person: what they say, cut at their pauses and written down by a speech model on this computer. Nothing heard is kept but its words."""
import queue
import sys
import threading
import time

from cronica.devices import Failed

MODEL, HZ, WINDOW, LONGEST, UNREAD = "small", 16000, 3.0, 60.0, 1800
# Seconds of silence: after EARLY the words are written down, and sent at once where they end a sentence. Where they
# do not, the person may be thinking: they are sent after PAUSE, unless more was said.
EARLY, PAUSE = 0.6, 2.0

LANGUAGES = ["en", "pt", "es", "fr", "de", "it", "nl", "ca", "gl", "pl", "ro", "sv", "da", "no", "fi", "cs", "hu", "el",
             "tr", "ru", "uk", "ar", "he", "hi", "zh", "ja", "ko"]


def to_16k(sound, rate):
    """One channel at 16 kHz, what the speech model hears."""
    import numpy as np
    mono = sound.mean(axis=1)
    if rate == HZ:
        return mono.astype("float32")
    if rate > HZ:  # What 16 kHz cannot hold is taken out first, or it would come back as noise.
        n = np.arange(-24, 25)
        low = np.sinc(n * HZ / rate * 0.95) * np.hamming(len(n))
        mono = np.convolve(mono, low / low.sum(), "same")
    at = np.arange(int(len(mono) * HZ / rate)) * rate / HZ
    return np.interp(at, np.arange(len(mono)), mono).astype("float32")


def louder(sound):
    """A webcam's microphone is faint: brought up, eight times at most."""
    import numpy as np
    peak = float(np.abs(sound).max()) if len(sound) else 0
    return sound * min(8.0, 0.7 / peak) if peak > 0 else sound


class Speech:
    """The speech model, Whisper, loaded when first needed and never fetched by itself."""

    def __init__(self):
        self._model, self._lock, self._last = None, threading.Lock(), "en"

    def load(self):
        with self._lock:
            if self._model is None:
                try:
                    from faster_whisper import WhisperModel
                    self._model = WhisperModel(MODEL, device="cpu", compute_type="int8", cpu_threads=6,
                                               local_files_only=True)
                except Exception as e:  # noqa: BLE001 - not installed or not fetched, by several names
                    raise Failed("capability", "the speech model is not on this computer: run `cronica fetch-speech` "
                                 f"once ({type(e).__name__})")
        return self._model

    def spans(self, sound):
        """[(from, to)] in seconds, where somebody speaks. The sound is taken as it is: brought up, a room's noise
        passed for speech, and speech at -55 dB was found without."""
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        found = get_speech_timestamps(sound, VadOptions(min_silence_duration_ms=200, speech_pad_ms=0,
                                                                min_speech_duration_ms=150))
        return [(s["start"] / HZ, s["end"] / HZ) for s in found]

    def words(self, sound, language=None):
        """(text, its language), the text empty where no words were made out. The language of a few words is a
        guess: an unsure one is taken for the last sure one."""
        parts, info = self.load().transcribe(louder(sound), beam_size=1, vad_filter=True, language=language,
                                             condition_on_previous_text=False)
        text = " ".join(p.text.strip() for p in parts if not (p.no_speech_prob > 0.6 and p.avg_logprob < -0.8))
        if language or info.language_probability > 0.7:
            self._last = info.language
        return text.strip(), self._last


class Said:
    """Something said, on its way to words: sent when both they are made out and it is known to be all."""

    def __init__(self, sound):
        self.sound, self.text, self.language, self.done, self.send, self.dropped = sound, "", None, False, False, False

    def ends(self):
        return self.done and (not self.text or self.text[-1] in ".!?…。？！" and not self.text.endswith("..."))


class Listener:
    """On from start() to stop(): what is said is sent at each pause. It ends by itself when nobody has read what was
    said for UNREAD seconds: the session that switched it on is gone."""

    def __init__(self, devices, speech, said, changed):
        """said(text, language) is told each sentence; changed(), that something here did."""
        self.devices, self.speech, self._said, self._changed = devices, speech, said, changed
        self.on, self.problem, self.device, self.ready = False, None, None, threading.Event()
        self.state = "off"
        self._lock, self._thread, self._hush, self._hushed = threading.RLock(), None, 0, 0.0
        self._pauses, self._released, self._read = 0, threading.Event(), 0.0
        self._released.set()
        self._name = self._language = None
        self._spoken = queue.Queue()
        threading.Thread(target=self._write_down, daemon=True).start()

    def start(self, name=None, language=None):
        if not self.on:
            self.settle(20)  # A listening just stopped comes to its end first.
        with self._lock:
            self.problem, self._name, self._language = None, name, language
            self.read()
            self.on = True
            if self._thread is None or not self._thread.is_alive():
                self.ready.clear()
                self._thread = threading.Thread(target=self._run, daemon=True)
                self._thread.start()

    def stop(self):
        self.on = False
        self._changed()

    def busy(self):
        """Whether something may still come: it listens, or writes down the last sentence."""
        return self.on or self._spoken.unfinished_tasks > 0 or (self._thread is not None and self._thread.is_alive())

    def settle(self, seconds):
        end = time.monotonic() + seconds
        while self.busy() and time.monotonic() < end:
            time.sleep(0.05)

    def read(self):
        self._read = time.monotonic()

    def hush(self, on):
        """While a text is read aloud, nothing is heard: it would be taken for the person. A little longer, as the
        sound of a Remote Desktop session comes late."""
        with self._lock:
            self._hush += 1 if on else -1
            self._hushed = time.monotonic() + 0.8

    def pause(self):
        """A recording needs the microphone: answers when it is free."""
        with self._lock:
            self._pauses += 1
        self._released.wait(10)

    def resume(self):
        with self._lock:
            self._pauses -= 1

    def _run(self):
        try:
            self.speech.load()
            while self.on:
                with self._lock:
                    paused = self._pauses > 0
                    if not paused:
                        self._released.clear()
                if paused:
                    self.state = "paused"
                    time.sleep(0.1)
                    continue
                try:
                    self.device, open_ = self.devices.sound("microphone", self._name)
                    with open_() as microphone:
                        self._hear(microphone)
                finally:
                    self._released.set()
        except Exception as e:  # noqa: BLE001 - whatever the sound driver raises, the session is told
            self.problem = str(e)
            print(f"cronica: listening ended: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        finally:
            self.on, self.state = False, "off"
            self.ready.set()
            self._changed()

    def _hear(self, microphone):
        import numpy as np
        rate = getattr(microphone, "rate", 48000)
        held, speaking, said, ticks = np.zeros(0, "float32"), False, None, 0
        while self.on and not self._pauses:
            block = to_16k(microphone.record(numframes=rate // 10), rate)
            self.ready.set()
            if time.monotonic() - self._read > UNREAD:
                self.problem = f"nobody read what was said for {UNREAD // 60} minutes"
                self.on = False
                break
            if self._hush or time.monotonic() < self._hushed:
                if speaking:  # What the person said before the reading began is not lost.
                    self._send(said or self._begin(held))
                held, speaking, said, self.state = held[:0], False, None, "hushed"
                continue
            held, ticks = np.concatenate([held, block]), ticks + 1
            if ticks % 3:
                continue
            window = held[-int(WINDOW * HZ):]
            spans, long = self.speech.spans(window), len(window) / HZ
            if not speaking:
                if spans:
                    speaking = True
                    held = held[max(0, len(held) - len(window) + int((spans[0][0] - 0.5) * HZ)):]
                else:
                    held = window
            if speaking:
                silent = long - spans[-1][1] if spans else WINDOW
                if said and silent < EARLY:  # There was more to say: it is written down again, with the rest.
                    said.dropped, said = True, None
                if said is None and silent >= EARLY:
                    said = self._begin(held)
                if len(held) > LONGEST * HZ or said and (silent >= PAUSE or said.ends()):
                    self._send(said or self._begin(held))
                    held, speaking, said = held[-HZ // 2:], False, None
            self.state = "hearing" if speaking else "listening"
        if speaking:  # Stopped in the middle of a sentence: it is sent as it is.
            self._send(said or self._begin(held))

    def _begin(self, held):
        said = Said(held)
        self._spoken.put(said)
        return said

    def _send(self, said):
        with self._lock:
            said.send = True
            if said.done and said.text:
                self._said(said.text, said.language)

    def _write_down(self):
        while True:
            said = self._spoken.get()
            try:
                if said.dropped:
                    continue
                said.text, said.language = self.speech.words(said.sound, self._language)
                with self._lock:
                    said.done = True
                    if said.send and said.text:
                        self._said(said.text, said.language)
            except Exception as e:  # noqa: BLE001 - one sentence is lost, not the listening
                self.problem = f"a sentence could not be written down: {e}"
            finally:
                self._spoken.task_done()
                self._changed()
