import contextlib, datetime as dt, http.client, io, json, os, socket, subprocess, sys, tempfile, threading, time, unittest, unittest.mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agent import app
from agent.promises import action, by_rules
FRI = dt.date(2027, 1, 1)

class Promises(unittest.TestCase):
    def test_splits_and_dates(self):
        got = by_rules("Remind me to pay the rent by Friday; I'll send Rina the slides tomorrow\ncall mum", FRI)
        self.assertEqual(got, [{"what": "Pay the rent", "due": "2027-01-08"}, {"what": "Send Rina the slides", "due": "2027-01-02"}, {"what": "Call mum", "due": None}])
    def test_same_promise_same_action_other_date_other_action(self):
        a, b, c = (action(by_rules(s, FRI)[0])["id"] for s in ("pay the rent by friday", "Remind me to pay the rent by Friday!", "pay the rent by 2027-02-05"))
        self.assertEqual(a, b); self.assertNotEqual(a, c)
    def test_punctuation_can_be_the_whole_difference(self):
        cpp, cs, again = (action(by_rules(s, FRI)[0])["id"] for s in ("Study C++ by Friday", "study C# by friday", "I'll  study c++ by Friday."))
        self.assertNotEqual(cpp, cs); self.assertEqual(cpp, again)
    def test_question_marks_and_quotes_at_the_end_are_not_part_of_the_promise(self):
        for a, b in (("Pay the rent by Friday", "Pay the rent by Friday?"), ("Call mum", "Call mum?"), ("Call mum", "'call  MUM'"), ("Call mum", "\u201cCall mum\u201d!?")):
            x, y = (action(by_rules(s, FRI)[0]) for s in (a, b)); self.assertEqual(x["id"], y["id"]); self.assertEqual(x["payload"]["title"].lower(), y["payload"]["title"].lower())
        self.assertEqual(by_rules("?! ; \"\"", FRI), []); self.assertEqual(action(by_rules("Read O'Reilly?", FRI)[0])["what"], "Read O'Reilly")
    def test_plain_promises_keep_the_id_they_had_before(self):
        self.assertEqual(action({"what": "Pay the rent", "due": "2027-01-08"})["id"], "ed1c6345e10f19eb")
    def test_empty(self):
        self.assertEqual(by_rules(" ;\n. ", FRI), [])


class Worker(unittest.TestCase):
    """The one background worker has to outlive a broken answer and a broken item."""
    def run_queue(self, answers, acts):
        got = []
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"])); got.append(self.headers["X-Action-Id"]); status, cut = answers.pop(0) if answers else (201, False)
                self.send_response(status); self.send_header("Content-Length", "100" if cut else "2"); self.end_headers(); self.wfile.write(b"{}")
        srv = ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close); self.addCleanup(srv.shutdown)
        with tempfile.TemporaryDirectory() as home, unittest.mock.patch.multiple(app, HOME=home, BASE=f"http://127.0.0.1:{srv.server_address[1]}", WORK=app.queue.Queue()), \
                unittest.mock.patch.dict(os.environ, ISSUES_PATH="/issues"), contextlib.redirect_stdout(io.StringIO()) as out:
            for a in acts: app.WORK.put(a)
            threading.Thread(target=app.worker, daemon=True).start()
            end = time.time() + 15
            while out.getvalue().count("\n") < len(acts) and time.time() < end: time.sleep(0.05)
            tries = app.rows("agent.log")
        return got, [json.loads(l) for l in out.getvalue().splitlines()], tries
    def test_answer_cut_off_halfway_is_unclear_and_the_next_promise_is_still_filed(self):
        for first in ((201, True), (502, True)):
            got, out, tries = self.run_queue([first], [{"id": "one", "payload": {}}, {"id": "two", "payload": {}}])
            self.assertEqual(got, ["one", "one", "two"]); self.assertEqual([(r["id"], r["filed"]) for r in out], [("one", True), ("two", True)])
            self.assertEqual([t["status"] for t in tries], [None, 201, 201])
    def test_broken_item_is_reported_and_the_next_promise_is_still_filed(self):
        got, out, _ = self.run_queue([], [{"id": "one"}, {"id": "two", "payload": {}}])
        self.assertEqual(got, ["two"]); self.assertEqual([(r["id"], r["filed"], r["error"]) for r in out], [("one", False, "KeyError"), ("two", True, None)])


class Agent(unittest.TestCase):
    """The agent as it really starts: its own process, its own files."""
    GOOD = [json.dumps(action({"what": w, "due": None})) for w in ("Call mum", "Pay the rent")]
    def setUp(self):
        got = self.got = []
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self): self.send_response(200); self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"[]")
            def do_POST(self):
                got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"])))["title"]); self.send_response(201); self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"{}")
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close); self.addCleanup(self.srv.shutdown)
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup); self.home = tmp.name
    def path(self, name): return os.path.join(self.home, name)
    def read(self, name):
        with open(self.path(name)) as f: return f.read()
    def begin(self, outbox=None):
        if outbox is not None:
            with open(self.path("outbox.jsonl"), "w") as f: f.write(outbox)
        with socket.socket() as s: s.bind(("127.0.0.1", 0)); self.port = s.getsockname()[1]
        env = {**os.environ, "AGENT_HOME": self.home, "PORT": str(self.port), "AL_BASE": f"http://127.0.0.1:{self.srv.server_address[1]}", "ISSUES_PATH": "/issues", "MODEL_PATH": ""}
        log = open(self.path("out.txt"), "a"); self.addCleanup(log.close)
        p = subprocess.Popen([sys.executable, "-B", "-m", "agent.app"], cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))), env=env, stdout=log, stderr=log)
        self.addCleanup(p.wait); self.addCleanup(p.kill)
        self.until(self.answers); return p
    def answers(self):
        with socket.socket() as s: return s.connect_ex(("127.0.0.1", self.port)) == 0
    def until(self, done):
        end = time.time() + 10
        while not done() and time.time() < end: time.sleep(0.05)
        self.assertTrue(done(), self.read("out.txt"))
    def ask(self, method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try: c.request(method, path, body); r = c.getresponse(); return r.status, json.loads(r.read())
        finally: c.close()
    def test_broken_outbox_lines_are_set_aside_and_the_rest_is_filed(self):
        p = self.begin("\n".join([self.GOOD[0], "null", "[]", '{"id": "x"}', self.GOOD[1], '{"id":']))      # the last one has no end of line: a crash
        self.until(lambda: len(self.got) == 2); self.assertEqual(self.got, ["Call mum", "Pay the rent"])
        aside = [json.loads(l) for l in self.read("outbox.bad.jsonl").splitlines()]; self.assertEqual([(r["line"], r["raw"]) for r in aside], [(2, "null"), (3, "[]"), (4, '{"id": "x"}'), (6, '{"id":')])
        logged = [json.loads(l) for l in self.read("out.txt").splitlines() if "outbox_bad_line" in l]; self.assertEqual([(r["line"], r["moved"]) for r in logged], [(2, True), (3, True), (4, True), (6, True)])
        self.assertEqual(self.ask("GET", "/state")[0], 200); self.assertEqual(self.ask("POST", "/tell", "Book the dentist")[0], 202)
        self.until(lambda: len(self.got) == 3); self.assertEqual(len([json.loads(l) for l in self.read("outbox.jsonl").splitlines()]), 3)
        p.kill(); p.wait(); self.begin(); self.assertEqual(len(self.ask("GET", "/state")[1]["promises"]), 3); self.assertEqual(len(self.got), 3)
        self.assertEqual(len(self.read("outbox.bad.jsonl").splitlines()), 4)
    def test_whole_last_line_without_an_end_is_kept_and_the_next_one_is_not_glued_to_it(self):
        self.begin(self.GOOD[0]); self.assertEqual(self.ask("POST", "/tell", "Pay the rent")[0], 202)
        self.assertEqual([json.loads(l)["what"] for l in self.read("outbox.jsonl").splitlines()], ["Call mum", "Pay the rent"]); self.assertFalse(os.path.exists(self.path("outbox.bad.jsonl")))
    def test_tell_refuses_what_it_cannot_keep_whole_and_the_outbox_stays_as_it_was(self):
        self.begin(self.GOOD[0] + "\n"); before = self.read("outbox.jsonl"); wrap = len(json.dumps({"text": ""}))
        fits, over = (json.dumps({"text": "\u00e9" * ((app.LIMIT - wrap) // 2) + "x" * extra}, ensure_ascii=False).encode() for extra in (0, 1)); self.assertEqual((len(fits), len(over)), (app.LIMIT, app.LIMIT + 1))
        for body, status in ((over, 413), (json.dumps({"text": "x" * 300000}), 413), (b"y" * 20001, 413), ('{"text": 5}', 400), ('{"text": null}', 400), ('{"text": ["a"]}', 400), ('{"other": "a"}', 400), ('{"text": "cut', 400)):
            with self.subTest(body[:30]): self.assertEqual(self.ask("POST", "/tell", body)[0], status); self.assertEqual(self.read("outbox.jsonl"), before)
        self.assertEqual(self.ask("POST", "/tell", fits)[0], 202); self.assertEqual(self.ask("POST", "/tell", "Book the dentist")[1]["heard"][0]["what"], "Book the dentist")
        self.assertEqual(self.ask("POST", "/tell", '{"text": "Pay the rent"}')[1]["heard"][0]["what"], "Pay the rent")

if __name__ == "__main__": unittest.main()
