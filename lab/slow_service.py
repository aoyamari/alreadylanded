"""A message service that takes its time. It knows nothing about sleep, retries or this project.

POST /messages?work_s=N   stores one message after N seconds of work, then answers 201
GET  /messages[?ref=K]    what was really stored: the ground truth for scoring
PUT/GET /notes/K          a small note
"""
import json, os, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

FILE = os.environ.get("SERVICE_FILE", os.path.expanduser("~/service.jsonl"))
LOCK, ROWS, NOTES = threading.Lock(), [], {}
if os.path.exists(FILE):
    for line in open(FILE):
        r = json.loads(line)
        (ROWS.append(r) if r["ev"] == "stored" else NOTES.update({r["key"]: r["at"]}) if r["ev"] == "note" else None)


def write(row):
    with LOCK:
        with open(FILE, "a") as f:
            f.write(json.dumps(row) + "\n")
        if row["ev"] == "stored":
            ROWS.append(row)


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def reply(self, status, obj):
        b = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def go(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if u.path == "/messages" and self.command == "POST":
            m, t0 = json.loads(body), time.time()
            time.sleep(float(q.get("work_s", 0)))
            row = {"ev": "stored", "n": len(ROWS) + 1, "text": m.get("text"), "action": m.get("action"), "ref": m.get("ref"),
                   "received": round(t0, 2), "stored": round(time.time(), 2)}
            write(row)
            try:
                self.reply(201, row)
                write({"ev": "answered", "action": row["action"], "at": round(time.time(), 2)})
            except OSError as e:
                write({"ev": "client_gone", "action": row["action"], "at": round(time.time(), 2), "err": repr(e)})
        elif u.path == "/messages":
            with LOCK:
                self.reply(200, [r for r in ROWS if ("ref" not in q or r["ref"] == q["ref"])
                                 and (r["action"] or "").startswith(q.get("prefix", ""))])
        elif u.path.startswith("/notes/"):
            k = u.path[7:]
            if self.command == "PUT":
                NOTES[k] = json.loads(body)["at"]
                write({"ev": "note", "key": k, "at": NOTES[k]})
            self.reply(200, {"at": NOTES.get(k)})
        else:
            self.reply(200, {"ok": True})

    do_GET = do_POST = do_PUT = go


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(sys.argv[1]) if len(sys.argv) > 1 else 8080), H).serve_forever()
