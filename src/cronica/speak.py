"""Reading aloud, with Windows' own voices, on the output Windows plays on."""
import base64
import io
import re
import subprocess
import threading
import wave

from cronica.devices import DETACHED, Failed, last_line

# Windows keeps its newer voices, the only ones of most languages, apart from those SAPI lists by itself.
SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$given = [Console]::In.ReadToEnd().Trim().Split(' ')
$language = $given[0]; $text = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($given[1]))
$want = [Globalization.CultureInfo]::GetCultureInfo($language).LCID -band 0x3ff
$voice = New-Object -ComObject SAPI.SpVoice
$found = $null
foreach ($at in 'Speech_OneCore', 'Speech') {
    $all = New-Object -ComObject SAPI.SpObjectTokenCategory
    try { $all.SetId("HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\$at\Voices", $false) } catch { continue }
    foreach ($one in $all.EnumerateTokens()) {
        $lcid = [Convert]::ToInt32($one.GetAttribute('Language').Split(';')[0], 16)
        if (-not $found -and ($lcid -band 0x3ff) -eq $want) { $found = $one }
    }
}
if ($found) { $voice.Voice = $found }
$sound = New-Object -ComObject SAPI.SpMemoryStream
$sound.Format.Type = 22
$voice.AudioOutputStream = $sound
[void]$voice.Speak($text, 16)
[Console]::Out.Write($(if ($found) { 'own ' } else { 'other ' }) + [Convert]::ToBase64String([byte[]]$sound.GetData()))
"""
RATE = 22050  # Of the format 22: 16 bits, one channel.
# Windows' voices are silent for almost a second between two sentences, and after the last: it sounds as if they had
# ended, and the person begins to answer while nothing is heard. No silence is longer than this, in seconds.
PAUSE = 0.3
_one = threading.Lock()


def tighten(samples):
    """The same speech with its silences cut down to PAUSE, and none at its beginning and end."""
    import numpy as np
    step, keep = RATE // 100, round(PAUSE * 100)
    steps = samples[:len(samples) // step * step].reshape(-1, step)
    loud = np.flatnonzero(np.abs(steps.astype("int32")).max(1) > 150)
    if not len(loud):
        return samples[:0]
    kept = [steps[max(loud[0] - 2, 0):loud[0] + 1]]
    for before, at in zip(loud, loud[1:]):
        silent = min(at - before - 1, keep)  # Half from each side: a word's faint end and beginning stay.
        kept += [steps[before + 1:before + 1 + silent - silent // 2], steps[at - silent // 2:at + 1]]
    return np.concatenate([*kept, steps[loud[-1] + 1:loud[-1] + 6]]).reshape(-1)


def play(samples):
    """Plays it to its end."""
    import winsound
    held = io.BytesIO()
    with wave.open(held, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(samples.tobytes())
    try:
        winsound.PlaySound(held.getvalue(), winsound.SND_MEMORY | winsound.SND_NODEFAULT)
    except RuntimeError as e:
        raise Failed("transient", f"it could not be read aloud: {e}")


def read_aloud(text, language):
    """Reads it to its end, one text at a time. Answers whether a voice of that language read it."""
    if not re.fullmatch(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*", language):
        raise Failed("underspecified", f"language is {language[:20]}: give one such as en or pt")
    given = f"{language} {base64.b64encode(text.encode()).decode()}"
    script = base64.b64encode(SCRIPT.encode("utf-16-le")).decode()
    with _one:
        try:
            done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", script],
                                  input=given.encode(), capture_output=True, timeout=120, creationflags=DETACHED)
        except subprocess.TimeoutExpired:
            raise Failed("transient", "the voice was not made in two minutes")
        said, _, sound = done.stdout.decode("utf-8", "replace").strip().partition(" ")
        if done.returncode or said not in ("own", "other"):
            raise Failed("transient",
                         f"it could not be read aloud: {last_line(done.stderr.decode('utf-8', 'replace'))}")
        import numpy as np
        play(tighten(np.frombuffer(base64.b64decode(sound), "<i2")))
    return said == "own"
