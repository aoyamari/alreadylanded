"""Promise agent. Tell it what you promised; it files each promise as one GitHub issue, in the background.

It answers 202 at once and then works with no connection open: exactly when a Sprite goes to sleep.
"""
import datetime as dt, html, json, os, queue, re, subprocess, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .outbox import deliver
from .promises import action, by_model, by_rules

HOME = os.environ.get("AGENT_HOME", os.path.expanduser("~/promises"))
BASE = os.environ.get("AL_BASE", "http://127.0.0.1:8502")
REPO = os.environ.get("REPO", "")
MODEL_PATH, MODEL = os.environ.get("MODEL_PATH"), os.environ.get("MODEL", "")
OUTBOX, WORK, LOCK = os.path.join(HOME, "outbox.jsonl"), queue.Queue(), threading.RLock()
LIMIT = 20000                                               # bytes in one /tell
PAGE = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "page.html")).read()


def issues_path():
    """Ask the Sprite which GitHub connector it may use. The agent never sees a token, only this path."""
    if os.environ.get("ISSUES_PATH"):
        return os.environ["ISSUES_PATH"]
    out = subprocess.run(["sprite-env", "connectors", "find", "github"], capture_output=True, text=True, timeout=20).stdout
    c = json.loads(out).get("connector") or {}
    base = (c.get("gateway_base_url") or "").split("sprite.internal", 1)[-1]
    return f"{base}/repos/{REPO}/issues" if base else None


def rows(name):
    p = os.path.join(HOME, name)
    return [json.loads(l) for l in open(p)] if os.path.exists(p) else []


def is_promise(r):
    return (isinstance(r, dict) and isinstance(r.get("id"), str) and isinstance(r.get("what"), str) and "due" in r
            and isinstance(r.get("payload"), dict))


def save(path, data, mode):
    with open(path, mode) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def outbox():
    """Every promise we know of. A line that is not one, such as the half line a crash leaves behind, is moved to
    outbox.bad.jsonl with its line number. It is not dropped, and it does not keep the others from being filed."""
    with LOCK:
        if not os.path.exists(OUTBOX):
            return []
        with open(OUTBOX, "rb") as f:
            data = f.read()
        good, bad = [], []
        for n, line in enumerate(data.split(b"\n"), 1):
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except (ValueError, RecursionError):
                r = None
            good.append((line, r)) if is_promise(r) else bad.append((n, line))
        if bad or (data and not data.endswith(b"\n")):      # the next line must not be glued to an unfinished one
            try:
                aside = [json.dumps({"at": round(time.time(), 1), "line": n, "raw": line.decode("utf-8", "replace")}) for n, line in bad]
                if bad:
                    save(OUTBOX.replace(".jsonl", ".bad.jsonl"), "".join(a + "\n" for a in aside).encode(), "ab")
                save(OUTBOX + ".new", b"".join(line + b"\n" for line, _ in good), "wb")
                os.replace(OUTBOX + ".new", OUTBOX)
                err = None
            except OSError as e:                            # it stays where it is, and the good lines are still filed
                err = type(e).__name__
            for n, line in bad:
                print(json.dumps({"ev": "outbox_bad_line", "line": n, "bytes": len(line), "moved": err is None, "error": err}), flush=True)
        return [r for _, r in good]


def hear(text):
    today = dt.date.today()
    try:
        found = by_model(text, today, BASE, MODEL_PATH, MODEL) if MODEL_PATH else by_rules(text, today)
    except Exception as e:                                  # a model is a convenience here, not a dependency
        print(json.dumps({"ev": "model_failed", "error": repr(e)}), flush=True)
        found = by_rules(text, today)
    acts = [action(p) for p in found]
    with LOCK:
        known = {r["id"] for r in outbox()}
        with open(OUTBOX, "a") as f:
            for a in acts:
                if a["id"] not in known:
                    f.write(json.dumps(a) + "\n")
            f.flush()
            os.fsync(f.fileno())
    for a in acts:
        WORK.put(a)
    return acts


def worker():
    path = None
    while True:
        a, ok, err = WORK.get(), False, None
        try:
            path = path or issues_path()
            ok = bool(path) and deliver(BASE, path, a, HOME)
        except Exception as e:                              # one bad promise must not stop the ones behind it
            err = type(e).__name__
        print(json.dumps({"ev": "promise", "id": a.get("id"), "filed": ok, "error": err}), flush=True)


SHOWN = ("at", "pid", "exe", "role", "method", "endpoint", "status", "ms", "slept_s", "verdict", "reason")


def shown(call):
    """The only columns of a proxy log row that leave this process. The connector id is cut out of the route."""
    row = {k: call.get(k) for k in SHOWN}
    row["endpoint"] = re.sub(r"^/v1/gateway/([^/]+)/[^/]+", r"\1", row["endpoint"] or "")
    return row


def state():
    tries = rows("agent.log")
    done = set(open(os.path.join(HOME, "sent.txt")).read().split()) if os.path.exists(os.path.join(HOME, "sent.txt")) else set()
    try:
        calls = json.load(urllib.request.urlopen(BASE + "/_al/calls", timeout=3))
    except (OSError, ValueError):
        calls = []
    return {"repo": REPO, "promises": [{**{k: a[k] for k in ("id", "what", "due")}, "filed": a["id"] in done,
            "tries": [{k: t[k] for k in ("try", "status", "s", "outcome")} for t in tries if t["id"] == a["id"]]}
            for a in outbox()][::-1], "calls": [shown(c) for c in calls[::-1] if c.get("ev") == "call"][:60]}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, status, body, ctype="application/json"):
        b = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/state":
            return self.reply(200, state())
        self.reply(200, PAGE.replace("{{repo}}", html.escape(REPO)), "text/html; charset=utf-8")

    def do_POST(self):
        if self.path != "/tell":
            return self.reply(404, {"error": "POST /tell"})
        size = self.headers.get("Content-Length") or "0"
        if not size.isdecimal():
            return self.reply(400, {"error": "bad Content-Length"})
        if int(size) > LIMIT:
            self.rfile.read(min(int(size), 1 << 20))        # let the sender finish, or it sees a reset instead of this answer
            return self.reply(413, {"error": f"too long: {LIMIT} bytes at most"})
        body = self.rfile.read(int(size))
        text = body.decode("utf-8", "replace")
        if text.lstrip().startswith("{"):                   # JSON, or a broken try at it. Anything else is plain text.
            try:
                text = json.loads(text)["text"]
            except (ValueError, KeyError, RecursionError):
                text = None
        if len(body) < int(size) or not isinstance(text, str):
            return self.reply(400, {"error": 'send {"text": "..."} or plain text'})
        self.reply(202, {"heard": [{k: a[k] for k in ("id", "what", "due")} for a in hear(text)]})


if __name__ == "__main__":
    os.makedirs(HOME, exist_ok=True)
    for a in outbox():                                      # after a restart or a restore: work through everything we know of
        WORK.put(a)
    threading.Thread(target=worker, daemon=True).start()
    print(json.dumps({"ev": "start", "repo": REPO, "base": BASE}), flush=True)
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", 8080))), H).serve_forever()
