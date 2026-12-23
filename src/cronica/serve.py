"""`cronica serve`: an MCP server over HTTP whose tools capture this computer's screen, camera and
sound. It keeps drome's tool specification, TOOLS.md, as an endpoint tool whose calls are all short
(T-1 to T-5, T-11, T-12, T-14 to T-16): a recording is the server's own run, named by a key that
`view` and `stop` take.

The same call sent again with its `drome/idempotencyKey` is answered as the first was, and captures
nothing twice.
"""
import argparse
import base64
import collections
import hashlib
import hmac
import json
import os
import re
import sys
import threading
import traceback
from pathlib import Path

from cronica import __version__
from cronica.devices import SOURCES, Devices, Failed
from cronica.listen import LANGUAGES, MODEL
from cronica.live import FIRST_WAIT
from cronica.recorder import MAX_SECONDS, MAX_WAIT, SOUNDS, Recorder, say
from cronica.talk import LONGEST_TEXT, Talk

PATH, OLDER, KEY, CLASS = "/mcp", "2025-06-18", "drome/idempotencyKey", "drome/class"
KEPT_KEYS, KEPT_PUT, KEPT_FILES, LARGEST = 256, 8, 512, 8 << 20
TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".mp4": "video/mp4", ".m4a": "audio/mp4"}
SERVED = Path(__file__).with_name("drome")
INSTRUCTIONS = (
    "cronica captures the Windows computer it runs on: photos of its screen or camera, and recordings of the "
    "screen, the camera, the microphone and what the computer plays. Call `status` first for what there is. "
    "`record` answers at once with a key; `view` waits for the finished file and `stop` ends it early. Capture "
    "only what the person asked for, and use the camera or a microphone only when they asked for that one. "
    "To talk with the person at that computer, `listen` and `unlisten` start and stop the listening, `messages` reads "
    "what they said, and `say` reads a text aloud to them: answer with it, unless they want their answers in text.")


def tool(description, required=(), **properties):
    return {"description": description,
            "inputSchema": {"type": "object", "properties": properties, "required": list(required),
                            "additionalProperties": False}}


DISPLAY = {"type": "integer", "minimum": 0, "maximum": 16, "default": 1,
           "description": "Which display, as `status` numbers them, 1 the primary; 0 for all of them in one picture."}
CAMERA = {"type": "string", "description": "The camera's name, or a part of it, as `status` lists them; the first "
                                           "when left out."}
RECORDING = {"type": "string", "description": "The recording's key, as `record` answered it."}
TOOLS = {
    "status": tool(
        "What this computer can capture: displays, cameras, microphones, and speaker, the output whose sound "
        "`system` records; the key of the recording under way; and the folder captures are kept in. Captures "
        "nothing. A source named in simulated is made up, a test picture or a tone."),
    "photo": tool(
        "Takes one picture of the screen or with the camera, and answers it as an image, scaled down, and as the "
        "artifact `picture`, at full size: a PNG of the screen, a JPEG of the camera. `file` is where it stays on "
        "that computer.",
        source={"type": "string", "enum": ["screen", "camera"], "default": "screen",
                "description": "What to take the picture of."},
        display=DISPLAY, camera=CAMERA),
    "record": tool(
        "Starts a recording and answers at once with its key, `recording`; it goes on by itself, and ends after "
        "`seconds` or when `stop` is called. Read the finished file with `view`. It takes video of the screen or "
        "the camera, sound, or both together. One recording is made at a time.", ["seconds"],
        seconds={"type": "number", "exclusiveMinimum": 0, "maximum": MAX_SECONDS,
                 "description": f"The longest it may last, {MAX_SECONDS} at most."},
        video={"type": "string", "enum": ["screen", "camera", "none"], "default": "screen",
               "description": "The picture; none for sound alone."},
        sound={"type": "string", "enum": list(SOUNDS), "default": "none",
               "description": "The sound: microphone, system, what the computer plays, or both mixed."},
        display=DISPLAY, camera=CAMERA,
        microphone={"type": "string", "description": "The microphone's name, or a part of it, as `status` lists "
                                                     "them; when left out, the camera's own where there is one."}),
    "view": tool(
        "Reads a recording by its key. state is recording, saving, or completed, and then the artifact `media` is "
        "the file, MP4, or M4A for sound alone, and `file` where it stays on that computer. endedEarly says why "
        "one was cut short. With wait, it is answered when the recording ends, or after that many seconds.",
        ["recording"], recording=RECORDING,
        wait={"type": "number", "minimum": 0, "maximum": MAX_WAIT, "default": 0,
              "description": f"Seconds to wait for its end, {MAX_WAIT} at most."}),
    "stop": tool(
        "Ends a recording now and answers it as `view` does, with what was recorded until here. Without a key, it "
        "ends the one under way.", recording=RECORDING),
    "listen": tool(
        "Starts listening to the person at this computer, and answers once it listens. It goes on by itself until "
        "`unlisten`: each thing they say is written down when they pause, by a speech model on this computer, and read "
        "with `messages`, or as it comes with the command `follow`. The sound is not kept. It does not hear while `say` "
        "speaks. It ends by itself when nobody has read for 30 minutes.",
        microphone={"type": "string", "description": "The microphone's name, or a part of it, as `status` lists "
                                                     "them; when left out, the camera's own where there is one."},
        language={"type": "string", "enum": LANGUAGES,
                  "description": "The language they speak, such as en or pt. Give it when you can: made out from each "
                                 "sentence when left out, which takes twice as long and may be wrong."}),
    "unlisten": tool("Stops the listening. The last thing said is written down first: read it with `messages`."),
    "messages": tool(
        "Reads what the person said since the listening began, numbered above `after`, oldest first: each its seq, at, "
        "text, as the speech model made it out, and language. listening is whether it goes on, and problem why it "
        "ended by itself. With wait, it is held until something is said, or that many seconds. To follow, call again "
        "with after set to the last seq you were given.",
        after={"type": "integer", "minimum": 0, "maximum": 1 << 53, "default": 0,
               "description": "The number above which entries are given."},
        wait={"type": "number", "minimum": 0, "maximum": MAX_WAIT, "default": 0,
              "description": f"Seconds to wait when there is nothing, {MAX_WAIT} at most."}),
    "say": tool(
        "Reads a text aloud to the person at this computer, on its speakers, and answers when it was read. Not "
        "for a person who asked for their answers in text. Keep it short and plain, "
        f"{LONGEST_TEXT} characters at most.", ["text"],
        text={"type": "string", "description": "What to say."},
        language={"type": "string", "description": "The text's language, such as en or pt, for its voice; the one "
                                                   "the person last spoke when left out."}),
}
LISTENING = ("listen", "unlisten", "messages", "say")


def checked(name, arguments):
    """The arguments, or Failed `underspecified` for what the schema does not allow."""
    schema = TOOLS[name]["inputSchema"]
    known = schema["properties"]

    def refuse(why):
        raise Failed("underspecified", f"{name}: {why}")

    for argument, value in arguments.items():
        if argument not in known:
            refuse(f"takes no argument {argument}" + (f": it takes {', '.join(known)}" if known else ""))
        p, shown = known[argument], json.dumps(value)[:80]
        if p["type"] == "string":
            if not isinstance(value, str):
                refuse(f"{argument} is {shown}: give a text")
            if "enum" in p and value not in p["enum"]:
                refuse(f"{argument} is {shown}: give one of {', '.join(p['enum'])}")
            continue
        whole = p["type"] == "integer"
        if isinstance(value, bool) or not isinstance(value, (int, float)) or (whole and value != int(value)):
            refuse(f"{argument} is {shown}: give a {'whole ' if whole else ''}number")
        low = p.get("minimum", p.get("exclusiveMinimum"))
        # Written so that NaN, which compares false, is refused.
        if not low <= value <= p["maximum"] or value == p.get("exclusiveMinimum"):
            refuse(f"{argument} is {shown}: give {'more than ' if 'exclusiveMinimum' in p else ''}{low} "
                   f"to {p['maximum']}")
        if whole:
            arguments = dict(arguments, **{argument: int(value)})
    for argument in schema["required"]:
        if argument not in arguments:
            refuse(f"needs {argument}")
    return arguments


class Artifacts:
    """The files of the captures by digest, read from their folder, and in memory the last few that were put."""

    def __init__(self):
        self.files, self.put, self.lock = collections.OrderedDict(), collections.OrderedDict(), threading.Lock()

    def file(self, path):
        with open(path, "rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        with self.lock:
            self.files[digest] = path
            while len(self.files) > KEPT_FILES:
                self.files.popitem(last=False)
        return {"artifact": "sha256:" + digest, "bytes": path.stat().st_size, "mediaType": TYPES[path.suffix]}

    def keep(self, data):
        with self.lock:
            self.put[hashlib.sha256(data).hexdigest()] = data
            while len(self.put) > KEPT_PUT:
                self.put.popitem(last=False)


class Service:
    def __init__(self, recorder, speech=None, port=8791):
        self.recorder, self.artifacts, self.media = recorder, Artifacts(), {}
        self.talk = Talk(recorder, speech, port)
        self.keys, self.lock = collections.OrderedDict(), threading.Lock()

    def call(self, name, arguments, key=None):
        if not key:
            return self._made(name, arguments)
        with self.lock:
            first = key not in self.keys
            if first:
                self.keys[key] = {"ended": threading.Event(), "result": None, "call": (name, arguments)}
                while len(self.keys) > KEPT_KEYS:
                    self.keys.popitem(last=False)
            kept = self.keys[key]
        if kept["call"] != (name, arguments):
            return error("underspecified", "this idempotency key was given with another call")
        if first:
            try:
                kept["result"] = self._made(name, arguments)
            finally:
                kept["ended"].set()
        kept["ended"].wait()
        return kept["result"]

    def _made(self, name, arguments):
        try:
            arguments = checked(name, arguments)
            told = getattr(self.talk if name in LISTENING else self.recorder, name)(**arguments)
            if name == "photo":
                told, path, shown = told
                out = result(dict(told, picture=self.artifacts.file(path)))
                out["content"].append({"type": "image", "data": base64.b64encode(shown).decode(),
                                       "mimeType": "image/jpeg"})
                return out
            if told.get("state") == "completed":
                told = dict(told, media=self._media(told["recording"]))
            return result(told)
        except Failed as e:
            return error(e.cls, str(e))
        except Exception as e:  # noqa: BLE001 - a fault of cronica's own is the call's error
            traceback.print_exc()
            return error("transient", f"{name} failed inside cronica: {type(e).__name__}: {e}")

    def _media(self, recording):
        if recording not in self.media:  # Its file is long: its digest is made once.
            self.media[recording] = self.artifacts.file(self.recorder.path_of(recording))
        return self.media[recording]


def result(told):
    return {"resultType": "complete", "isError": False, "structuredContent": told,
            "content": [{"type": "text", "text": json.dumps(told)}]}


def error(cls, why):
    return {"resultType": "complete", "isError": True, "_meta": {CLASS: cls},
            "content": [{"type": "text", "text": why}]}


def resources():
    """{uri: (type, text)}: the manifest and the skill drome installs cronica with (T-15, T-16)."""
    files = {"drome://tool.yaml": ("application/yaml", SERVED / "tool.yaml"),
             "skill://cronica/SKILL.md": ("text/markdown", SERVED / "skills" / "cronica" / "SKILL.md")}
    # LF whatever a Windows checkout made of them, so the digests drome keeps are the same everywhere.
    return {uri: (kind, path.read_bytes().replace(b"\r\n", b"\n").decode()) for uri, (kind, path) in files.items()}


def names_both_revisions():
    """T-3 wants the error for an unknown version to name both revisions; the SDK names the modern
    ones alone. As academia does, for mcp 2.3.0, which pyproject.toml pins."""
    import mcp.shared.inbound as inbound
    real = inbound.UnsupportedProtocolVersionErrorData
    if getattr(real, "both", False):
        return

    def both(*, supported, requested):
        return real(supported=[*supported, *({OLDER} - set(supported))], requested=requested)

    both.both, both.model_validate = True, real.model_validate
    inbound.UnsupportedProtocolVersionErrorData = both


def server_of(service):
    import anyio
    from mcp.server.lowlevel import Server
    from mcp.shared.exceptions import MCPError
    names_both_revisions()
    served, always = resources(), {"resultType": "complete", "ttlMs": 0, "cacheScope": "public"}

    async def list_tools(ctx, params):
        return dict(always, tools=[dict(t, name=name) for name, t in TOOLS.items()])

    async def list_resources(ctx, params):
        return dict(always, resources=[{"uri": uri, "name": uri.split("://")[1], "mimeType": kind}
                                       for uri, (kind, _) in served.items()])

    async def read_resource(ctx, params):
        uri = str(params.uri)
        if uri not in served:
            raise MCPError(-32602, f"no resource {uri}: cronica has {', '.join(served)}")
        kind, text = served[uri]
        return dict(always, contents=[{"uri": uri, "mimeType": kind, "text": text}])

    async def call_tool(ctx, params):
        if params.name not in TOOLS:
            raise MCPError(-32602, f"no tool {params.name}: cronica has {', '.join(TOOLS)}")
        key = ((ctx.params or {}).get("_meta") or {}).get(KEY)
        return await anyio.to_thread.run_sync(
            service.call, params.name, params.arguments or {}, key if isinstance(key, str) else None,
            abandon_on_cancel=True)

    return Server("cronica", version=__version__, instructions=INSTRUCTIONS, on_list_tools=list_tools,
                  on_call_tool=call_tool, on_list_resources=list_resources, on_read_resource=read_resource)


def routes(service):
    from starlette.responses import FileResponse, Response
    from starlette.routing import Route

    async def artifact(request):
        digest = request.path_params["digest"]
        if not re.fullmatch("[0-9a-f]{64}", digest):
            return Response("not a SHA-256 digest\n", status_code=400)
        if request.method in ("GET", "HEAD"):
            path, data = service.artifacts.files.get(digest), service.artifacts.put.get(digest)
            if path and path.exists():
                return FileResponse(path, media_type=TYPES[path.suffix])
            return Response(status_code=404) if data is None else Response(data)
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > LARGEST:
                return Response(status_code=413)
        if hashlib.sha256(body).hexdigest() != digest:
            return Response("the body is not that digest's: nothing was stored\n", status_code=400)
        service.artifacts.keep(body)
        return Response(status_code=204)

    return [Route(PATH + "/artifacts/{digest}", artifact, methods=["GET", "HEAD", "PUT"])]


PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>cronica: live SOURCE</title>
<style>
html, body { margin: 0; height: 100%; background: #0d1117; color: #c9d1d9; font: 16px/1.4 "Segoe UI", sans-serif; }
body { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 12px; }
img { max-width: 100vw; max-height: calc(100vh - 60px); background: #000; }
a { color: #58a6ff; }
</style></head>
<body><img src="video.mjpg?source=SOURCE" alt="The SOURCE, live">
<div>LIVE: DEVICE &middot; <a href="?source=OTHER">watch the OTHER</a> &middot; it ends when this page is closed</div>
</body></html>
"""


def refusal(request):
    """A site open in the same browser must not switch the camera on, nor a name it points here read it."""
    from starlette.responses import Response
    host = request.headers.get("host", "").rpartition(":")[0] or request.headers.get("host", "")
    site = request.headers.get("sec-fetch-site", "none")
    if host in ("127.0.0.1", "localhost") and site in ("none", "same-origin"):
        return None
    return Response("this page is opened from this computer, by its own address\n", status_code=403)


def video_routes(recorder):
    """The live view, for a browser on this computer: /video, a page, and /video.mjpg, its stream."""
    import anyio
    from starlette.responses import HTMLResponse, Response, StreamingResponse
    from starlette.routing import Route

    def refused(request):
        if no := refusal(request):
            return no
        if request.query_params.get("source", "camera") not in recorder.live:
            return Response("source: give camera or screen\n", status_code=400)
        return None

    async def page(request):
        if no := refused(request):
            return no
        source = request.query_params.get("source", "camera")
        shown = f"a SIMULATED {source}" if source in recorder.devices.simulated else f"the {source}"
        return HTMLResponse(PAGE.replace("SOURCE", source).replace("DEVICE", shown)
                            .replace("OTHER", "screen" if source == "camera" else "camera"),
                            headers={"Cache-Control": "no-store"})

    async def stream(request):
        if no := refused(request):
            return no
        live = recorder.live[request.query_params.get("source", "camera")]
        try:
            await anyio.to_thread.run_sync(live.watch)
        except Failed as e:
            return Response(f"{e}\n", status_code=503, media_type="text/plain")
        say(f"LIVE VIEW of {live.device} opened")

        async def frames():
            try:
                seen = live.frames.count
                while True:
                    got = await anyio.to_thread.run_sync(live.frames.after, seen, FIRST_WAIT, abandon_on_cancel=True)
                    if got is None:
                        return
                    seen, jpeg = got
                    yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                           + str(len(jpeg)).encode() + b"\r\n\r\n" + jpeg + b"\r\n")
            finally:
                # Even when the page closing cancelled the stream.
                with anyio.CancelScope(shield=True):
                    await anyio.to_thread.run_sync(live.unwatch)
                say(f"live view of {live.device} closed")

        return StreamingResponse(frames(), media_type="multipart/x-mixed-replace; boundary=frame",
                                 headers={"Cache-Control": "no-store", "Cross-Origin-Resource-Policy": "same-origin"})

    return [Route("/video", page), Route("/video.mjpg", stream)]


def guarded(app, token):
    """Every request needs the token."""
    want = b"Bearer " + token.encode()

    async def asgi(scope, receive, send):
        if scope["type"] == "http" and not hmac.compare_digest(
                dict(scope["headers"]).get(b"authorization", b""), want):
            await send({"type": "http.response.start", "status": 401,
                        "headers": [(b"www-authenticate", b"Bearer"), (b"content-length", b"0")]})
            await send({"type": "http.response.body"})
            return
        await app(scope, receive, send)

    return asgi


def app_of(service, host="127.0.0.1", token=None):
    app = server_of(service).streamable_http_app(streamable_http_path=PATH, host=host, stateless_http=True,
                                                 custom_starlette_routes=routes(service) + video_routes(service.recorder))
    return guarded(app, token) if token else app


def main(argv=None):
    p = argparse.ArgumentParser(prog="cronica", description="Captures this computer's screen, camera and sound, "
                                                            "as an MCP server.")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("serve", help="serve MCP over HTTP at /mcp")
    s.add_argument("--http", default="127.0.0.1:8791", metavar="HOST:PORT")
    s.add_argument("--folder", type=Path, default=Path.home() / "Videos" / "cronica",
                   help="where captures are kept (%(default)s)")
    s.add_argument("--simulate", nargs="+", choices=SOURCES, default=[], metavar="SOURCE",
                   help=f"make up these sources, and capture nothing real of them: {', '.join(SOURCES)}")
    sub.add_parser("fetch-speech", help="download the speech model that writes down what is said, once")
    f = sub.add_parser("follow", help="write a line for each thing said, until the listening ends")
    f.add_argument("--port", type=int, default=8791)
    f.add_argument("--after", type=int, default=0, help="only what was said after this number")
    args = p.parse_args(argv)
    if args.command == "follow":
        from cronica.follow import follow
        sys.stdout.reconfigure(encoding="utf-8")
        sys.exit(follow(args.port, args.after, os.environ.get("CRONICA_TOKEN"), lambda line: print(line, flush=True)))
    if args.command == "fetch-speech":
        from faster_whisper import download_model
        print(f"the speech model is in {download_model(MODEL)}")
        return
    host, _, port = args.http.rpartition(":")
    if not host or not port.isdigit():
        p.error("--http: give HOST:PORT")
    token = os.environ.get("CRONICA_TOKEN")
    if host not in ("127.0.0.1", "localhost") and not token:
        p.error("on an address other than 127.0.0.1 anyone on the network could watch and listen: "
                "set CRONICA_TOKEN to the token its clients must send")
    import uvicorn
    if not {"microphone", "system"} <= set(args.simulate):
        import soundcard  # noqa: F401 - Windows' sound is set up by, and lives as long as, the thread that imports it
    recorder = Recorder(Devices(args.simulate), args.folder.resolve())
    made_up = f"; SIMULATED: {', '.join(args.simulate)}" if args.simulate else ""
    print(f"cronica {__version__}: MCP at http://{host}:{port}{PATH}, live view at http://{host}:{port}/video, captures in {recorder.folder}{made_up}",
          file=sys.stderr, flush=True)
    try:
        uvicorn.run(app_of(Service(recorder, port=int(port)), host, token), host=host, port=int(port), log_level="warning",
                    timeout_graceful_shutdown=1)
    finally:
        recorder.close()
