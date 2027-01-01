import contextlib, datetime as dt, http.client, io, json, os, subprocess, sys, tempfile, threading, time, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agent.outbox import deliver
from agent.promises import action, by_rules
from alreadylanded import proxy as P
from alreadylanded.keepawake import KeepAwake
from alreadylanded.outcome import classify
from alreadylanded.records import Conflict, GitHubIssue
from alreadylanded.whois import caller

SLEPT = b'{"error":"bridge_error: Socket not connected (os error 107)"}'
FULL = b'{"error":"bridge_error: bridge stream limit exceeded"}'
MSG = "/v1/gateway/custom_api/c1/messages"
GH = "/v1/gateway/github/g1/repos/me/box/issues"


class FakeGateway:
    """Behaves like the measured gateway: can lose replies, can be full, and the service behind it can finish late."""
    def __init__(self):
        self.stored, self.notes, self.issues, self.comments = [], {}, [], []
        self.script, self.open, self.peak, self.posts, self.read_status, self.work_s, self.resets, self.read_s = [], 0, 0, 0, 200, 0, 0, 0
        self.lock, self.raw, self.list_delay, self.posted = threading.Lock(), {}, lambda: 0, None      # raw: a strange answer, per list
        gw = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def log_message(self, *a): pass
            def leave(self):
                with gw.lock: gw.open -= self.inside; self.inside = 0
            def out(self, status, body):
                self.leave()                                # before the answer: the caller may start its next request at once
                self.send_response(status); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
            def go(self):
                path = self.path.split("?")[0]; raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                with gw.lock:
                    self.inside = 1; gw.open += 1; gw.peak = max(gw.peak, gw.open); full = gw.open > 16
                try:
                    if full: return self.out(502, FULL)
                    if self.command == "GET" and gw.resets and gw.posts:
                        gw.resets -= 1; self.close_connection = True; return                  # measured right after a wake
                    if path.endswith("/stream"):
                        self.send_response(200); self.send_header("Transfer-Encoding", "chunked"); self.end_headers()
                        for d in (b"one\n", b"two\n"): self.wfile.write(b"%x\r\n%s\r\n" % (len(d), d)); self.wfile.flush(); time.sleep(0.05)
                        if "cut" in self.path: self.close_connection = True; return
                        return self.wfile.write(b"0\r\n\r\n")
                    if path.endswith("/fixed"):                                            # a fixed length, kept or not
                        self.send_response(200); self.send_header("Content-Length", "100"); self.end_headers()
                        self.wfile.write(b"abc" if "cut" in self.path else b"x" * 100); self.close_connection = True; return
                    if self.command == "GET" and path.rsplit("/", 1)[1] in gw.raw: return self.out(200, gw.raw[path.rsplit("/", 1)[1]])
                    if "/notes/" in path:
                        k = path.rsplit("/", 1)[1]
                        if self.command == "PUT": gw.notes[k] = json.loads(raw)["at"]
                        at = gw.notes.get(k); time.sleep(gw.read_s)                     # slow answer: what it says is already old
                        return self.out(gw.read_status, json.dumps({"at": at}).encode())
                    if path.endswith("/comments"):
                        if self.command == "POST": gw.comments.append(json.loads(raw)); return self.out(201, b"{}")
                        return self.out(gw.read_status, json.dumps(gw.comments).encode())
                    box = gw.issues if "/repos/" in path else gw.stored
                    if self.command == "GET":
                        q = dict(x.split("=") for x in self.path.split("?")[1].split("&"))
                        rows = [r for r in box if r.get("ref") == q["ref"]] if "ref" in q else box[::-1][(int(q["page"]) - 1) * 100:int(q["page"]) * 100]
                        time.sleep(gw.list_delay())                                     # the list is read first and arrives later
                        return self.out(gw.read_status, json.dumps(rows).encode())
                    gw.posts += 1; row = json.loads(raw); step = gw.script.pop(0) if gw.script else "ok"
                    if box is gw.issues: row["number"] = max([r["number"] for r in box], default=0) + 1
                    gw.posted = gw.posted or time.time()
                    if isinstance(step, float): threading.Timer(step, box.append, [row]).start(); return self.out(502, SLEPT)
                    if step == "twice": box += [row, {**row, "number": row["number"] + 1}]; return self.out(502, SLEPT)
                    if step == "full": return self.out(502, FULL)
                    if step == "lost": return self.out(502, SLEPT)                       # never reached the service
                    if step == "late": threading.Timer(1.0, box.append, [row]).start(); return self.out(502, SLEPT)
                    time.sleep(gw.work_s); box.append(row)
                    return self.out(502, SLEPT) if step == "landed" else self.out(201, json.dumps(row).encode())
                finally:
                    self.leave()
            do_GET = do_POST = do_PUT = go
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H); self.server.daemon_threads = True
        self.server.request_queue_size = 128
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.port = self.server.server_address[1]


def lease():
    state = {"until": None, "log": []}
    def cli(*a):
        state["log"].append(a[0])
        if a[0] == "--for": state["until"] = int((time.time() + int(a[1][:-1])) * 1000)
        if a[0] == "--release": state["until"] = None
        return {"keep_awake_until_ms": state["until"]}
    return state, cli


def fill(n, start=1000):
    return [{"number": start + i, "title": "other", "body": None} for i in range(n)]


class Base(unittest.TestCase):
    def setUp(self):
        self.gw = FakeGateway(); self.lease, self.cli = lease(); self.p, self.port = self.start()
    def tearDown(self):
        self.gw.server.shutdown(); self.gw.server.server_close()
    def start(self):
        """A fresh proxy: also what is left after a restore, because nothing is kept on disk."""
        cfg = {"message": {"settle_s": 2}, "github_issue": {"settle_s": 2, "ledger_issue": 1}}
        p = P.Proxy("127.0.0.1", self.gw.port, cfg, KeepAwake(cli=self.cli), None, poll_s=0.1, read_tries=5)
        s = P.Server(("127.0.0.1", 0), P.handler(p))
        threading.Thread(target=s.serve_forever, daemon=True).start(); self.addCleanup(s.server_close); self.addCleanup(s.shutdown)
        return p, s.server_address[1]
    def post(self, path=MSG, aid="a1", payload=None, port=None):
        c = http.client.HTTPConnection("127.0.0.1", port or self.port, timeout=30)
        c.request("POST", path, json.dumps(payload or {"text": "hi"}), {"X-Action-Id": aid} if aid else {})
        r = c.getresponse(); b = r.read(); c.close(); return r.status, r.getheader("X-Al-Outcome"), b


class Actions(Base):
    def test_plain_send(self):
        self.assertEqual(self.post()[:2], (201, "sent")); self.assertEqual(len(self.gw.stored), 1)
    def test_landed_but_reply_lost(self):
        self.gw.script = ["landed"]
        self.assertEqual(self.post()[:2], (200, "landed_despite_502")); self.assertEqual((len(self.gw.stored), self.gw.posts), (1, 1))
    def test_gateway_resets_connections_right_after_waking(self):
        self.gw.script, self.gw.resets = ["landed"], 3
        self.assertEqual(self.post()[:2], (200, "landed_despite_502")); self.assertEqual(self.gw.posts, 1)
    def test_lost_before_landing_is_sent_again(self):
        self.gw.script = ["lost"]
        self.assertEqual(self.post()[:2], (201, "sent")); self.assertEqual((len(self.gw.stored), self.gw.posts), (1, 2))
    def test_service_still_working_when_we_wake(self):
        self.gw.script = ["late"]
        self.assertEqual(self.post()[1], "landed_despite_502"); time.sleep(0.3); self.assertEqual((len(self.gw.stored), self.gw.posts), (1, 1))
    def test_full_gateway_is_retried_without_a_receipt_wait(self):
        self.gw.script = ["full"]; t = time.time()
        self.assertEqual(self.post()[1], "sent"); self.assertLess(time.time() - t, 1.5); self.assertEqual(len(self.gw.stored), 1)
    def test_after_restore_nothing_is_sent_again(self):
        self.post(); _, port = self.start()
        self.assertEqual(self.post(port=port)[:2], (200, "already_landed")); self.assertEqual(self.gw.posts, 1)
    def test_receipt_alone_is_enough_long_after_the_intent_expired(self):
        self.post(); self.gw.notes.clear(); _, port = self.start()
        self.assertEqual(self.post(port=port)[:2], (200, "already_landed")); self.assertEqual(self.gw.posts, 1)
    def test_restore_while_the_request_is_still_running(self):
        key = P.Proxy.key_for(MSG, {}, "a1"); self.gw.notes[key] = time.time()
        threading.Timer(0.8, self.gw.stored.append, [{"ref": key}]).start()
        self.assertEqual(self.post()[1], "already_landed"); self.assertEqual(self.gw.posts, 0)
    def test_unreadable_record_means_no_send(self):
        self.gw.read_status = 500
        self.assertEqual(self.post()[:2], (503, "not_sent")); self.assertEqual(self.gw.posts, 0)
    def test_forty_at_once_all_land_once_within_sixteen(self):
        self.gw.work_s = 0.6; ts = [threading.Thread(target=self.post, kwargs={"aid": f"n{i}"}) for i in range(40)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(len({r["ref"] for r in self.gw.stored}), 40); self.assertEqual(len(self.gw.stored), 40); self.assertLessEqual(self.gw.peak, 16)
    def test_same_action_in_parallel_lands_once(self):
        self.gw.read_s = self.gw.work_s = 0.2; ts = [threading.Thread(target=self.post) for _ in range(6)]; [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(len(self.gw.stored), 1)
    def test_action_id_separates_equal_payloads_and_content_is_the_default(self):
        self.post(aid="x"); self.post(aid="y"); self.assertEqual(len(self.gw.stored), 2)
        self.post(aid=None); self.post(aid=None); self.assertEqual(len(self.gw.stored), 3)


class GitHub(Base):
    def test_marker_and_restore(self):
        self.gw.script = ["landed"]
        self.assertEqual(self.post(GH, payload={"title": "t", "body": "b"})[1], "landed_despite_502")
        self.assertIn("<!-- alreadylanded:", self.gw.issues[0]["body"]); self.assertEqual(len(self.gw.comments), 1)
        _, port = self.start(); self.assertEqual(self.post(GH, payload={"title": "t", "body": "b"}, port=port)[1], "already_landed")
    def test_receipt_on_a_later_page(self):
        self.post(GH); self.gw.issues += fill(150)
        self.assertEqual(self.post(GH)[1], "already_landed")

    # A marker proves nothing by itself: it has to sit in one real issue that says what we send.
    SAID = {"title": "Study C++", "body": "b"}
    def issue(self, number=7, **other):
        key = P.Proxy.key_for(GH, {}, "a1"); return {"number": number, "title": "Study C++", "body": f"b\n\n<!-- alreadylanded:{key} -->", **other}
    def check(self, outcome, posts, status=503):
        self.assertEqual(self.post(GH, payload=self.SAID)[:2], (status, outcome)); self.assertEqual(self.gw.posts, posts)
    def test_the_real_issue_is_accepted_whatever_github_does_to_white_space(self):
        self.gw.issues = [self.issue(body=self.issue()["body"].replace("\n", "\r\n") + "\n")]; self.check("already_landed", 0, 200)
    def test_marker_copied_into_another_issue_is_unknown(self):
        self.gw.issues = [self.issue(title="Something else")]; self.check("unknown", 0)
    def test_edited_issue_is_unknown_and_not_sent_again(self):
        self.gw.issues = [self.issue(body=self.issue()["body"].replace("b", "changed", 1))]; self.check("unknown", 0)
    def test_same_action_id_with_other_content_is_unknown(self):
        self.post(GH, payload={"title": "Study C#", "body": "b"}); self.check("unknown", 1)
    def test_two_issues_with_the_receipt_are_unknown_even_pages_apart(self):
        self.gw.issues = [self.issue(7), *fill(150), self.issue(200)]; self.check("unknown", 0)
    def test_two_copies_seen_after_a_502_are_unknown_and_nothing_more_is_sent(self):
        self.gw.script = ["twice"]; self.check("unknown", 1)
    def test_pull_request_is_not_a_receipt(self):
        self.gw.issues = [self.issue(pull_request={"url": "x"})]; self.check("sent", 1, 201)
        self.gw.issues[0]["number"] = 900; self.check("already_landed", 1, 200)
    def test_one_issue_pushed_onto_the_next_page_is_still_one(self):
        fill, pages = [{"number": n, "body": None} for n in range(300, 399)], []
        def call(method, path, body, role):
            pages.append(path); return 200, json.dumps(fill + [self.issue()] if len(pages) == 1 else [self.issue()]).encode()
        rec = GitHubIssue({"base": "/g", "repo": "me/box"}, call, {})
        self.assertEqual(rec.find(P.Proxy.key_for(GH, {}, "a1"), self.issue())["number"], 7); self.assertEqual(len(pages), 2)
        with self.assertRaises(Conflict): rec.find(P.Proxy.key_for(GH, {}, "a1"), self.issue(title="x"))


    def test_a_search_that_stops_at_page_ten_proves_nothing(self):
        for total, at, outcome, status in ((999, [], "sent", 201), (999, [999], "already_landed", 200), (999, [1, 999], "unknown", 503), (1000, [], "not_sent", 503),
                                           (1000, [1000], "unknown", 503), (1001, [1001], "not_sent", 503), (1001, [1], "unknown", 503), (1001, [1, 1001], "unknown", 503)):
            with self.subTest(total=total, at=at):
                rows = fill(total)                          # newest first is position 1, so the list is filled from the other end
                for p in at: rows[-p] = self.issue(rows[-p]["number"])
                for r in rows[300:310]: r.setdefault("pull_request", {}) if r["title"] == "other" else None      # these take up room too
                self.gw.issues, self.gw.posts = rows, 0; self.check(outcome, int(outcome == "sent"), status)
    def test_an_answer_of_the_wrong_shape_is_unreadable_and_nothing_is_sent(self):
        odd = [b"{}", b"[{}]", b"[", b"", b"null", b"[null]", b'["x"]', b'{"message":"no"}', b'[{"number":7,"body":5}]', b"\xff", b"[" * 5000]
        key = P.Proxy.key_for(GH, {}, "a1"); said = json.dumps({"key": key, "at": "soon"})
        notes = [json.dumps([{"body": b}]).encode() for b in (said, said.replace('"soon"', "NaN"), said.replace('"soon"', "1e400"), said + "x")]
        for where, answers in (("issues", odd + [b'[{"number":"7","body":null}]']), ("comments", odd + notes)):
            for raw in answers:
                with self.subTest(where=where, raw=raw[:60]): self.gw.raw = {where: raw}; self.check("not_sent", 0)
        self.gw.raw = {"comments": b'[{"body": null}, {"body": "hello"}]'}; self.check("sent", 1, 201)
    def test_an_odd_list_after_a_502_is_unknown_and_nothing_more_is_sent(self):
        self.gw.script = [5.0]; threading.Timer(0.5, self.gw.raw.update, [{"issues": b"{}"}]).start(); self.check("unknown", 1)
    def test_other_clients_still_get_an_exact_title_check(self):
        self.gw.issues = [self.issue(title="STUDY C++")]; self.check("unknown", 0)


class Deadlines(Base):
    """"Not there" lets the proxy send again. It has to come from a search that began after the service had its full time."""
    def file(self, text, port=None):
        """One promise through the agent's own code, with an empty memory: what is left after a restore."""
        with tempfile.TemporaryDirectory() as home:
            ok = deliver(f"http://127.0.0.1:{port or self.port}", GH, action(by_rules(text, dt.date(2027, 1, 1))[0]), home, wait_s=0.05)
            return ok, [json.loads(l)["outcome"] for l in open(os.path.join(home, "agent.log"))]
    def test_issue_seen_at_14_5_s_while_a_slow_search_is_running(self):
        self.p.config, self.p.poll_s, self.gw.script = {"github_issue": {"ledger_issue": 1}}, 2.0, [14.5]                 # the real settings
        self.gw.list_delay = lambda: 1.2 if self.gw.posted and 13.5 < time.time() - self.gw.posted < 14.5 else 0
        self.assertEqual(self.file("Pay the rent by Friday"), (True, ["landed_despite_502"])); self.assertEqual((len(self.gw.issues), self.gw.posts), (1, 1))
    def test_the_time_starts_when_the_request_is_out_not_when_it_queued(self):
        self.gw.script = ["full"] * 4 + [1.0]                # 3.75 s of waiting for a place, then a 502, then the issue one second later
        self.assertEqual(self.post(GH)[1], "landed_despite_502"); time.sleep(0.3); self.assertEqual((len(self.gw.issues), self.gw.posts), (1, 5))
    def test_note_that_runs_out_during_the_first_search(self):
        key = P.Proxy.key_for(GH, {}, "a1"); self.gw.comments = [{"body": json.dumps({"key": key, "at": time.time() - 1.2})}]
        delays = [1.5]; self.gw.list_delay = lambda: delays.pop() if delays else 0
        threading.Timer(0.4, self.gw.issues.append, [{"number": 5, "title": None, "body": f"<!-- alreadylanded:{key} -->"}]).start()
        self.assertEqual(self.post(GH)[1], "already_landed"); self.assertEqual(self.gw.posts, 0)
    def test_note_from_the_future_means_just_now_and_no_longer(self):
        for path, aid in ((GH, "a1"), (MSG, "a2")):
            key, at = P.Proxy.key_for(path, {}, aid), time.time() + 3600; self.gw.comments, self.gw.notes[key] = [{"body": json.dumps({"key": key, "at": at})}], at
            t, n = time.time(), self.gw.posts; self.assertEqual(self.post(path, aid=aid)[1], "sent"); self.assertEqual(self.gw.posts, n + 1)
            self.assertTrue(1.9 < time.time() - t < 6, time.time() - t)
    def test_same_promise_in_other_words_is_found_after_a_restore(self):
        self.assertEqual(self.file("Pay the rent by Friday"), (True, ["sent"]))
        for text in ("PAY THE RENT by Friday", "Pay the  rent by Friday", "Pay the rent by Friday?", "Pay the rent? by Friday", "'Pay the rent' by Friday", "\u201cpay the rent.\u201d by Friday"):
            with self.subTest(text): self.assertEqual(self.file(text, self.start()[1]), (True, ["already_landed"]))
        self.assertEqual(self.gw.posts, 1)
        for text, outcome in (("Study C++ by Friday", "sent"), ("Study C# by Friday", "sent"), ("I'll  study c++ by Friday.", "already_landed"), ("study c#? by Friday", "already_landed")):
            with self.subTest(text): self.assertEqual(self.file(text, self.start()[1]), (True, [outcome]))
        self.assertEqual([i["title"] for i in self.gw.issues], ["Pay the rent (due 2027-01-08)", "Study C++ (due 2027-01-08)", "Study C# (due 2027-01-08)"])


class Rest(Base):
    def test_every_call_is_logged_with_its_process(self):
        self.post(); row = [r for r in self.p.recent if r.get("role") == "action"][0]
        self.assertEqual(row["pid"], os.getpid()); self.assertEqual((row["method"], row["endpoint"], row["status"]), ("POST", MSG, 201)); self.assertIsInstance(row["ms"], int)
    def test_arguments_headers_and_queries_never_reach_a_log_or_the_page(self):
        from agent import app
        mark = "MARK-not-a-real-token"; log = tempfile.NamedTemporaryFile("r", delete=False); self.addCleanup(os.unlink, log.name); self.addCleanup(log.close)
        code = ("import http.client as h, sys\nfor p in sys.argv[3:]:\n c = h.HTTPConnection('127.0.0.1', int(sys.argv[1])); "
                "c.request('GET', p, headers={'Authorization': sys.argv[2]})\n try: c.getresponse().read()\n except h.IncompleteRead: pass")
        self.p.log_path, out, old = log.name, io.StringIO(), app.BASE
        with contextlib.redirect_stdout(out):               # the shell stays alive as the parent, with the same arguments
            subprocess.run(["sh", "-c", '"$0" "$@"; true', sys.executable, "-c", code, str(self.port), f"Authorization: Bearer {mark}",
                            f"{MSG}?ref={mark}", f"/v1/gateway/custom_api/c1/stream?cut={mark}"], check=True, timeout=30)
            self.post(aid=mark); self.p.log(ev="call", pid=1, cmd=f"curl {mark}", parent=mark, endpoint=MSG)      # a row from an older proxy
        app.BASE = f"http://127.0.0.1:{self.port}"
        try: state = app.state()
        finally: app.BASE = old
        c = http.client.HTTPConnection("127.0.0.1", self.port); c.request("GET", "/_al/calls"); calls = json.loads(c.getresponse().read())[:-1]; c.close()
        lines = [json.loads(l) for l in log.read().splitlines()][:-1]; printed = [json.loads(l) for l in out.getvalue().splitlines()][:-1]
        self.assertEqual(lines, calls); self.assertEqual(lines, printed); self.assertGreater(len(lines), 5)
        for where in (lines, calls, printed, state):
            self.assertNotIn(mark, json.dumps(where)); self.assertNotIn("Authorization", json.dumps(where))
        self.assertIn(os.path.basename(os.path.realpath(sys.executable)), {r["exe"] for r in lines}); self.assertEqual(lines[1]["error"], "IncompleteRead")
        self.assertEqual({k for r in lines for k in r} & {"cmd", "parent", "uid", "action", "request_id"}, set())
        self.assertEqual({k for r in state["calls"] for k in r}, {"at", "pid", "exe", "role", "method", "endpoint", "status", "ms", "slept_s", "verdict", "reason"})
        self.assertEqual(state["calls"][-1]["endpoint"], "custom_api/messages")
    def test_stream_passes_and_a_cut_stream_is_not_hidden(self):
        for q, ok in (("", True), ("?cut=1", False)):
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10); c.request("GET", "/v1/gateway/custom_api/c1/stream" + q); r = c.getresponse()
            if ok: self.assertEqual(r.read(), b"one\ntwo\n")
            else: self.assertRaises(http.client.IncompleteRead, r.read)
    def test_fixed_length_answer_cut_short_is_not_passed_on_as_complete(self):
        for q, size, seen in (("", 100, ("answered", "ok")), ("?cut=1", None, ("unknown", "stream_cut"))):
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10); self.addCleanup(c.close)
            c.request("GET", "/v1/gateway/custom_api/c1/fixed" + q); r = c.getresponse()
            if size: self.assertEqual(len(r.read()), size)
            else: self.assertRaises(http.client.IncompleteRead, r.read)
            time.sleep(0.1); self.assertEqual((self.p.recent[-1]["verdict"], self.p.recent[-1]["reason"]), seen)
    def test_lease_is_taken_first_and_released(self):
        self.post(); self.assertEqual(self.lease["log"][:2], ["status", "--for"]); time.sleep(0.1); self.assertIsNone(self.lease["until"])
    def test_longer_lease_of_someone_else_is_kept(self):
        mine = self.lease["until"] = int((time.time() + 3000) * 1000); self.post(); time.sleep(0.1); self.assertEqual(self.lease["until"], mine)
    def test_the_two_502s(self):
        self.assertEqual(classify(502, FULL), ("not_sent", "gateway_full")); self.assertEqual(classify(502, SLEPT), ("unknown", "slept"))
        self.assertEqual(classify(None, b"", 30), ("unknown", "slept")); self.assertEqual(classify(404), ("answered", "rejected"))


if __name__ == "__main__":
    unittest.main()
