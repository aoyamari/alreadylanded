import contextlib, datetime as dt, io, json, os, sys, tempfile, threading, time, unittest, unittest.mock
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

if __name__ == "__main__": unittest.main()
