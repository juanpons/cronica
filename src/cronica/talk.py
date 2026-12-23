"""Talking with the person at this computer, driven by the session: it switches the listening on and off, reads what
they said, and has its own words read aloud. What was said is kept in memory alone, until cronica ends."""
import sys
import threading
import time

from cronica import speak
from cronica.devices import Failed
from cronica.listen import Listener, Speech
from cronica.recorder import MAX_WAIT, say as tell

LONGEST_TEXT = 600


class Talk:
    def __init__(self, recorder, speech=None, port=8791):
        self.recorder, self.port = recorder, port
        self.entries, self._new = [], threading.Condition()
        self.listener = recorder.listener = Listener(recorder.devices, speech or Speech(), self._heard, self._changed)

    def _changed(self):
        with self._new:
            self._new.notify_all()

    def _heard(self, text, language):
        with self._new:
            self.entries.append({"seq": len(self.entries) + 1, "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                 "text": text, "language": language})
            self._new.notify_all()

    def listen(self, microphone=None, language=None):
        """Answers when it does listen, or why it cannot."""
        after = len(self.entries)
        self.listener.start(microphone, language)
        if not self.listener.ready.wait(45):
            self.listener.stop()
            raise Failed("transient", "the listening did not begin in 45 seconds")
        if not self.listener.on:
            raise Failed("transient", self.listener.problem or "the listening ended as it began")
        tell(f"LISTENING with {self.listener.device}, until it is stopped")
        command = f'"{sys.executable}" -m cronica follow --port {self.port} --after {after}'.replace("\\", "/")
        return {"listening": True, "microphone": self.listener.device, "after": after, "follow": command,
                "simulated": "microphone" in self.recorder.devices.simulated}

    def unlisten(self):
        was = self.listener.on
        self.listener.stop()
        self.listener.settle(20)  # The last sentence is written down first.
        if was:
            tell("listening stopped")
        return {"listening": False, "last": len(self.entries)}

    def messages(self, after=0, wait=0):
        self.listener.read()
        with self._new:
            self._new.wait_for(lambda: len(self.entries) > after or not self.listener.busy(), min(wait, MAX_WAIT))
            told = {"entries": self.entries[after:], "listening": self.listener.on}
        self.listener.read()
        if self.listener.problem:
            told["problem"] = self.listener.problem
        return told

    def say(self, text, language=None):
        text = text.strip()
        if not text:
            raise Failed("underspecified", "say: the text is empty")
        if len(text) > LONGEST_TEXT:
            raise Failed("underspecified", f"say: the text has {len(text)} characters: give {LONGEST_TEXT} at most, "
                         "as it is read aloud")
        if not language:  # In the language the person last spoke.
            language = self.entries[-1]["language"] if self.entries else "en"
        if self.recorder.devices.speaker() is None:
            raise Failed("capability", "this session has no sound output to read it aloud on")
        tell(f"says: {text}")
        self.listener.hush(True)
        try:
            simulated = "system" in self.recorder.devices.simulated
            own = True if simulated else speak.read_aloud(text, language)
        finally:
            self.listener.hush(False)
        told = {"said": True, "language": language, "simulated": simulated}
        return told if own else dict(told, note=f"Windows has no voice for {language}: another read it")
