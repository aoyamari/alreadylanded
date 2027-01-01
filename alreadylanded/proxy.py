"""Local proxy between an agent and the Sprites connector gateway.

Use the gateway path unchanged, only the host differs:
    http://sprite.internal/v1/gateway/github/<id>/...   ->   http://127.0.0.1:8502/v1/gateway/github/<id>/...
"""
import argparse, hashlib, http.client, json, os, sys, threading, time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .keepawake import KeepAwake
from .outcome import ANSWERED, NOT_SENT, UNKNOWN, boottime, classify, sleep_offset
from .records import KINDS, Conflict, Unreadable
from .whois import caller

MAX_OPEN = 16            # measured: the 17th open request gets 502 "bridge stream limit exceeded"
HOP = {"host", "connection", "content-length", "transfer-encoding", "keep-alive", "x-action-id", "accept-encoding"}
DEFAULTS = {"github_issue": {"settle_s": 15}, "message": {"settle_s": 60}}


class Proxy:
    def __init__(self, gateway="sprite.internal", port=80, config=None, keep_awake=None, log_path=None, max_open=MAX_OPEN,
                 timeout_s=180, attempts=3, poll_s=2.0, read_tries=8):
        self.gateway, self.port, self.timeout_s, self.attempts, self.poll_s = gateway, port, timeout_s, attempts, poll_s
        self.read_tries = read_tries
        self.config = config or {}
        self.awake = keep_awake or KeepAwake()
        self.slots = threading.BoundedSemaphore(max_open)
        self.log_path, self.recent, self.loglock = log_path, deque(maxlen=500), threading.Lock()
        self.keylocks, self.keyguard = {}, threading.Lock()

    # -- log -----------------------------------------------------------------------------------------------------
    def log(self, **row):
        """One line per call. Never a command line, a header, a query string or the text of an error: any of them can hold a token."""
        row = {"at": round(time.time(), 3), **row}
        line = json.dumps(row, ensure_ascii=False)
        with self.loglock:
            self.recent.append(row)
            print(line, flush=True)                # service stdout: kept by `fly sprites logs`, outside this disk
            if self.log_path:
                with open(self.log_path, "a") as f:
                    f.write(line + "\n")

    # -- one trip through the gateway ----------------------------------------------------------------------------
    def trip(self, method, path, body, headers, who, role, key=None, sink=None):
        """Send until the gateway accepts it. Only `gateway_full` is retried here: that request never left.

        The last value returned is when the final try went out, on the boot clock: after any wait for a slot, not before it.
        """
        backoff, tries = 0.25, 0
        while True:
            tries += 1
            q0 = time.time()
            with self.slots:
                queued, t0, off0 = time.time() - q0, time.time(), sleep_offset()
                status, rhead, rbody, err, connected, left = None, {}, b"", None, False, boottime()
                conn = http.client.HTTPConnection(self.gateway, self.port, timeout=self.timeout_s)
                try:
                    conn.connect()
                    connected = True
                    conn.request(method, path, body=body, headers=headers)
                    left = boottime()
                    r = conn.getresponse()
                    status, rhead = r.status, {k.lower(): v for k, v in r.getheaders()}
                    if sink and status < 500:
                        sink(r)
                    else:
                        rbody = r.read()
                except (OSError, http.client.HTTPException) as e:
                    err = type(e).__name__
                    status = None if not sink or not getattr(sink, "started", False) else status
                finally:
                    conn.close()
                slept = max(0.0, sleep_offset() - off0)
            verdict, reason = classify(status, rbody, slept)
            if not connected:
                verdict, reason = NOT_SENT, "no_connection"
            if err and getattr(sink, "started", False):
                verdict, reason = UNKNOWN, "stream_cut"                  # the client already has a 200: break its stream too
            self.log(ev="call", role=role, pid=who.get("pid"), exe=who.get("exe"), method=method, endpoint=path.split("?")[0],
                     status=status, verdict=verdict, reason=reason, ms=round((time.time() - t0) * 1000),
                     queued_ms=round(queued * 1000), slept_s=round(slept, 1), key=key, error=err)
            if verdict == NOT_SENT and tries < 40:
                time.sleep(backoff)
                backoff = min(backoff * 2, 4)
                continue
            return status, rhead, rbody, verdict, reason, left

    # -- a keyed action: at most one at the service --------------------------------------------------------------
    def keylock(self, key):
        with self.keyguard:
            return self.keylocks.setdefault(key, threading.Lock())

    def route(self, method, path):
        if method == "POST":
            for kind, cls in KINDS.items():
                m = cls.path.match(path.split("?")[0])
                if m:
                    opts = {**DEFAULTS[kind], **self.config.get(kind, {})}
                    return cls, m.groupdict(), opts
        return None

    @staticmethod
    def key_for(path, payload, action_id):
        """Same action, same key, with nothing stored: it has to survive a restore that wipes this disk."""
        what = action_id or json.dumps(payload, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(f"{path.split('?')[0]}\n{what}".encode()).hexdigest()[:24]

    def act(self, route, path, payload, headers, who, action_id):
        cls, groups, opts = route
        key, settle = self.key_for(path, payload, action_id), opts["settle_s"]

        def call(method, p, body, role):
            for n in range(self.read_tries):                            # reads and notes are harmless to repeat, and for a
                if n:                                                   # moment after waking the gateway resets connections
                    time.sleep(min(0.2 * 2 ** n, 2))
                status, _h, rbody, verdict, _r, _l = self.trip(method, p, body, {"Content-Type": "application/json",
                                                           "User-Agent": "alreadylanded"}, who, role, key)
                if verdict == ANSWERED:
                    break
            return status, rbody

        promise = any(k.lower() == "user-agent" and v == "promise-agent" for k, v in headers.items())
        rec = cls(groups, call, {**opts, "promise": promise})
        marked = rec.mark(dict(payload), key)

        def wait_receipt(until):
            """Poll until the service shows the action, or has had its full time to finish. "Not there" counts only from a search
            that began after that time: an earlier one may have read its page just before the action showed up."""
            while True:
                began = boottime()
                found = rec.find(key, marked)
                if found or began >= until:
                    return found
                time.sleep(min(self.poll_s, max(0.1, until - boottime())))

        def done(outcome, status, body, sends):
            self.log(ev="action", key=key, outcome=outcome, status=status, sends=sends, pid=who.get("pid"), exe=who.get("exe"))
            return status, body, outcome, key

        with self.keylock(key):
            sends = 0
            try:
                began, wall = boottime(), time.time()
                found = rec.find(key, marked)
                if not found:
                    before = rec.intent(key, settle, wall)
                    wait = 0 if before is None else min(before + settle - wall, settle)      # a time in the future means "just now"
                    if wait > 0:                                        # sent moments ago, maybe by a life we lost
                        found = wait_receipt(began + wait)
                if found:
                    return done("already_landed", 200, json.dumps(found).encode(), sends)
                body, status = json.dumps(marked).encode(), None
                while sends < self.attempts:
                    rec.note(key)
                    sends += 1
                    status, _h, rbody, verdict, reason, left = self.trip("POST", path, body, headers, who, "action", key)
                    if verdict == ANSWERED:
                        return done("sent" if status < 400 else "rejected", status, rbody, sends)
                    if verdict == UNKNOWN:
                        self.awake.take()                               # a forced stop also ended our lease
                        found = wait_receipt(left + settle)
                        if found:
                            return done(f"landed_despite_{status or 'no_answer'}", 200, json.dumps(found).encode(), sends)
                return done("gave_up", 502, json.dumps({"error": "not confirmed", "last_status": status}).encode(), sends)
            except Conflict as e:                                       # something is there, but it does not prove this action
                return done("unknown", 503, json.dumps({"error": f"receipt conflict: {e}", "sent": bool(sends)}).encode(), sends)
            except Unreadable as e:
                outcome = "unknown" if sends else "not_sent"
                return done(outcome, 503, json.dumps({"error": f"record unreadable: {e}", "sent": bool(sends)}).encode(), sends)


def handler(proxy):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def reply(self, status, body, extra=None, ctype="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def go(self):
            if self.path.startswith("/_al/calls"):
                with proxy.loglock:
                    rows = list(proxy.recent)
                return self.reply(200, json.dumps(rows[-200:]).encode())
            if not self.path.startswith("/v1/gateway/"):
                return self.reply(404, b'{"error":"use the gateway path: /v1/gateway/<provider>/<id>/..."}')
            who = caller(self.client_address[1])
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0)) or None
            headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
            route = proxy.route(self.command, self.path)
            with proxy.awake as held:
                if route:
                    try:
                        payload = json.loads(body or b"{}")
                    except ValueError:
                        return self.reply(400, b'{"error":"body must be JSON"}')
                    status, rbody, outcome, key = proxy.act(route, self.path, payload, headers, who, self.headers.get("X-Action-Id"))
                    return self.reply(status, rbody, {"X-Al-Outcome": outcome, "X-Al-Key": key, "X-Al-Awake": str(bool(held)).lower()})
                sink = self.sink()
                status, rhead, rbody, verdict, reason, _left = proxy.trip(self.command, self.path, body, headers, who, "agent", sink=sink)
                if sink.started:
                    self.close_connection = self.close_connection or verdict == UNKNOWN
                    return None
                self.reply(status or 502, rbody or b'{"error":"no answer from gateway"}',
                           {"X-Al-Outcome": verdict, "X-Al-Reason": reason}, rhead.get("content-type", "application/json"))

        def sink(self):
            """Stream anything that is not a keyed action straight through, chunk by chunk."""
            def write(r):
                write.started = True
                self.send_response(r.status)
                for k, v in r.getheaders():
                    if k.lower() not in ("connection", "transfer-encoding", "content-length", "keep-alive"):
                        self.send_header(k, v)
                bare = self.command == "HEAD" or r.status in (204, 304)
                if not bare:
                    self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                want, got = r.length, 0                                 # None when the answer has no fixed length
                while not bare:
                    chunk = r.read1(65536)
                    got += len(chunk)
                    if not chunk:
                        if want is not None and got < want:             # cut off: no clean end for the client either
                            raise http.client.IncompleteRead(b"", want - got)
                        self.wfile.write(b"0\r\n\r\n")
                        break
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
                    self.wfile.flush()
            write.started = False
            return write

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = go
    return H


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128             # the default of 5 resets local callers when many arrive at once


def main():
    a = argparse.ArgumentParser(prog="alreadylanded")
    a.add_argument("--port", type=int, default=8502)
    a.add_argument("--config", default=os.path.expanduser("~/alreadylanded.json"))
    a.add_argument("--log", default=os.path.expanduser("~/alreadylanded.log"))
    o = a.parse_args()
    config = json.load(open(o.config)) if os.path.exists(o.config) else {}
    server = Server(("127.0.0.1", o.port), handler(Proxy(config=config, log_path=o.log)))
    print(json.dumps({"ev": "start", "port": o.port, "config": config}), flush=True)
    server.serve_forever()


if __name__ == "__main__":
    sys.exit(main())
