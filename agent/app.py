"""Promise agent. Tell it what you promised; it files each promise as one GitHub issue, in the background.

It answers 202 at once and then works with no connection open: exactly when a Sprite goes to sleep.
"""
import datetime as dt, html, json, os, queue, re, subprocess, threading, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .outbox import deliver
from .promises import action, by_model, by_rules

HOME = os.environ.get("AGENT_HOME", os.path.expanduser("~/promises"))
BASE = os.environ.get("AL_BASE", "http://127.0.0.1:8502")
REPO = os.environ.get("REPO", "")
MODEL_PATH, MODEL = os.environ.get("MODEL_PATH"), os.environ.get("MODEL", "")
OUTBOX, WORK, LOCK = os.path.join(HOME, "outbox.jsonl"), queue.Queue(), threading.Lock()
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


def hear(text):
    today = dt.date.today()
    try:
        found = by_model(text, today, BASE, MODEL_PATH, MODEL) if MODEL_PATH else by_rules(text, today)
    except Exception as e:                                  # a model is a convenience here, not a dependency
        print(json.dumps({"ev": "model_failed", "error": repr(e)}), flush=True)
        found = by_rules(text, today)
    acts = [action(p) for p in found]
    with LOCK:
        known = {r["id"] for r in rows("outbox.jsonl")}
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
            for a in rows("outbox.jsonl")][::-1], "calls": [shown(c) for c in calls[::-1] if c.get("ev") == "call"][:60]}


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
        raw = self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 20000)).decode("utf-8", "replace")
        try:
            text = json.loads(raw)["text"]
        except (ValueError, KeyError, TypeError):
            text = raw
        self.reply(202, {"heard": [{k: a[k] for k in ("id", "what", "due")} for a in hear(text)]})


if __name__ == "__main__":
    os.makedirs(HOME, exist_ok=True)
    for a in rows("outbox.jsonl"):                          # after a restart or a restore: work through everything we know of
        WORK.put(a)
    threading.Thread(target=worker, daemon=True).start()
    print(json.dumps({"ev": "start", "repo": REPO, "base": BASE}), flush=True)
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", 8080))), H).serve_forever()
