import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lab"))
import score as S

def t(arm, a, *rows, **k): return {"run": "r", "scenario": "idle", "arm": arm, "action": a, "agent": [dict(id=a, outcome=None, body="", s=1, at=10, **{"try": i + 1}, **r) for i, r in enumerate(rows)], **k}

class Score(unittest.TestCase):
    def test_counts(self):
        bad = {"status": 502}; ok = {"status": 201}
        trials = [t("direct", "a", bad, ok), t("direct", "b", bad), t("direct", "c", ok), {"run": "r", "scenario": "idle", "arm": "direct", "i": 3, "error": "x"}]
        c = S.score(trials, {"a": 3, "b": 1}, "r")["idle"]["direct"]
        self.assertEqual((c["trials"], c["broken_trials"], c["actions_asked"], c["actions_at_service"]), (4, 1, 3, 4))
        self.assertEqual((c["duplicates"], c["lost"], c["exactly_once"]), (2, 1, 1))
        self.assertEqual((c["agent_thinks_done_but_lost"], c["agent_thinks_failed_but_landed"]), (1, 1))
    def test_false_502_needs_a_stored_first_request(self):
        svc = [{"action": "a", "received": 10.1, "stored": 10.5}]
        rows = S.false_502([t("direct", "a", {"status": 502}), t("direct", "b", {"status": 502})], svc, "r")
        self.assertEqual([(r["action"], r["stored_before_502"]) for r in rows], [("a", True)])

if __name__ == "__main__": unittest.main()
