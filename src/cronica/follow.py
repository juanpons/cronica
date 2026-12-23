"""`cronica follow`: one line for each thing heard, as it is said, until the listening ends. A session on
the same computer runs it in the background, and is told each line."""
import json
import time
import urllib.error
import urllib.request

META = {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {},
        "io.modelcontextprotocol/clientInfo": {"name": "cronica-follow", "version": "1"}}


def messages(port, after, wait, token=None):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "messages", "arguments": {"after": after, "wait": wait}, "_meta": META}}
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
               "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/call", "Mcp-Name": "messages"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(f"http://127.0.0.1:{port}/mcp", json.dumps(body).encode(), headers)
    with urllib.request.urlopen(request, timeout=wait + 30) as answer:
        text = answer.read().decode()
    return answer_in(text)


def answer_in(text):
    """The answer in a body: JSON, or a stream, which a long wait begins with comments to keep it open."""
    if not text.lstrip().startswith("{"):
        text = next(line[5:] for line in reversed(text.splitlines()) if line.startswith("data:") and '"result"' in line)
    return json.loads(text)["result"]["structuredContent"]


def follow(port, after, token=None, out=print):
    failed = 0
    while True:
        try:
            told, failed = messages(port, after, 50, token), 0
        except (OSError, urllib.error.URLError, ValueError, KeyError, StopIteration) as e:
            failed += 1
            if failed == 5:
                out(f"Cronica: does not answer any more: {type(e).__name__} {e}")
                return 1
            time.sleep(1)
            continue
        for e in told["entries"]:
            out(f"Cronica ({e['seq']}): {e['text']}")
            after = e["seq"]
        if not told["listening"] and not told["entries"]:
            out("Cronica: the listening ended" + (f": {told['problem']}" if told.get("problem") else ""))
            return 0
