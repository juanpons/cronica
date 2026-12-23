# <img src="cronica-title.png" alt="cronica" width="508">

> from *khronika* = annals

**cronica** is the tool [drome](https://github.com/juanpons/drome) installs to capture a Windows computer:
photos, video and sound of its screen, its camera and its microphone. A job or a session takes a
screenshot, records the screen, listens to the person there and speaks to them.

It is an MCP server. It knows nothing of drome, so Claude Code or any other MCP client can call it too.

<p><br><img src="cronica-c.png" alt="" width="16"><br><br></p>

## Status

**Alpha.** Tried on Windows 11, in a Remote Desktop session, through drome: the screen, the system sound, and
a camera with its microphone, a Logitech C270. More than one display was not tried.

## Install

On the Windows computer to capture, with Python 3.12 or later and [ffmpeg](https://ffmpeg.org) on the PATH
(`winget install Gyan.FFmpeg`):

```powershell
git clone https://github.com/juanpons/cronica.git
cd cronica
uv venv .venv
uv pip install --python .venv\Scripts\python.exe .
```

The last `.` is this folder: it installs cronica from the code just fetched. Run the rest from here too.

To be listened to, fetch the speech model once, 464 MB from Hugging Face:

```powershell
.venv\Scripts\cronica fetch-speech
```

## Quick start

1. In a window of the Windows session to capture, start cronica and its tunnel to drome's host:

   ```powershell
   .\start.ps1 -DromeHost homelab      # add -Simulate camera,microphone to make those up
   ```

2. On drome's host, once:

   ```bash
   drome install mcp://127.0.0.1:8791/mcp
   ```

Then ask in your session: *What is on my screen?* or *Record my screen for a minute, with the microphone.*

Without drome, any MCP client on the same computer reaches it at `http://127.0.0.1:8791/mcp`. On any other
address `cronica serve --http` wants a token its clients send as a bearer, in `CRONICA_TOKEN`.

## Tools

| Call | What it does |
|---|---|
| `status` | The displays, cameras and microphones there are, and the recording under way |
| `photo` | One picture of the screen (PNG) or the camera (JPEG) |
| `record` | Starts a recording, an hour at most: video of the screen or the camera, sound of the microphone, the system, or both, or video and sound together |
| `view` | Reads a recording by its key, and waits for its end |
| `stop` | Ends a recording now, and answers its file |
| `listen` | Starts listening to the person, until it is stopped |
| `unlisten` | Stops the listening |
| `messages` | Reads what the person said, written down |
| `say` | Reads a text aloud to the person |

A recording is an MP4 (H.264 and AAC), or an M4A for sound alone. One is made at a time.

## Listening and speaking

Say in your session *start listening* and *stop listening*. In between, each thing you say comes to the session as
a message, a sentence soon after its end and an unfinished one after two seconds of silence. The answers are read
aloud on the computer's speakers, and shown in the session. It does not listen while it speaks.

Say *answer in text* to have them only written in the session, and *answer by voice* to hear them again.

- `cronica follow` writes a line for each thing said, as it is said. A session on the same computer runs it in the
  background, and goes on with its work meanwhile. Any other reads with `messages`.
- The words are made out on this computer by Whisper's *small* model. Neither the sound nor the words are kept on
  disk; the words go to the session.
- Listening takes no picture. Photos, videos and pictures of the screen are taken when they are asked for.
- It ends by itself when nobody has read what was said for 30 minutes, and when cronica ends.
- Texts are read by Windows' voices, in a language it has one for: *Settings > Time & language > Speech* adds more.

## Live view

While cronica runs, open `http://127.0.0.1:8791/video` in a browser on the same computer to watch the camera,
or `/video?source=screen` for the primary display. The camera is open only while a page watches it or a capture
uses it. Photos and recordings go on working meanwhile. Nothing of the live view is kept, and it has no sound.

It is refused to other sites open in the browser. With `CRONICA_TOKEN` set it cannot be opened, as a browser
does not send the token.

## Privacy

- **Whoever can call cronica can watch and listen.** It captures only while it runs: close its window to end it.
- Its window writes a line for each photo, recording, live view and listening.
- `photo`, `record` and `listen` are of the risk class `capture-person`. To have a person approve each one a job makes,
  add that class to `reservedForPerson` in the project's policy. A session's direct calls are not held.
- Every capture stays in `Videos\cronica`, or the folder `-Folder` names. cronica deletes none. drome keeps
  its own copy of what it was answered.

## Good to know

- It captures the Windows session it runs in. That session must be on screen: a locked one, or a Remote
  Desktop one that is disconnected, has no picture.
- The microphone is the camera's own where a camera has one, unless a call names another; otherwise Windows'
  default.
- In a Remote Desktop session, Windows lists the connection's sound devices in place of the computer's. cronica
  reaches the camera's microphone beneath that list, and where it lists none, the computer's others too. Those
  may be sockets with nothing plugged in, which record silence.
- While it listens, it also writes down other voices it can hear, such as a television in the next room.
- A camera gives its largest size up to 1080p that it offers at 24 pictures a second. In a dim room it may
  give fewer pictures.
- Windows gives a camera to one program at a time. To use it while Teams, Zoom or another has it, switch on *Allow
  multiple apps to use camera at the same time* in its advanced options, in *Settings > Bluetooth & devices >
  Cameras* (Windows 11 24H2 or later). Windows then chooses the size, 1280x720 for a Logitech C270.

## Development

To change cronica, install it so that it runs from this folder's code (`-e`), with what its tests need (`[test]`):

```powershell
uv pip install --python .venv\Scripts\python.exe -e ".[test]"
```

`.venv\Scripts\python -m pytest -n 4 tests` runs the tests. They simulate every source, and capture nothing
real. The manifest and the skill drome installs are in [`src/cronica/drome/`](src/cronica/drome/).

## Community

- **Ask** a question or share an idea in [Discussions](https://github.com/juanpons/cronica/discussions).
- **Report** a bug with an issue: what you did and what cronica did.
- **Report a security problem** [privately](https://github.com/juanpons/cronica/security/advisories/new), not
  in an issue.

## License

[Apache License 2.0](LICENSE).
