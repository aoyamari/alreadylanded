import datetime as dt, os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agent.promises import action, by_rules
FRI = dt.date(2027, 1, 1)

class Promises(unittest.TestCase):
    def test_splits_and_dates(self):
        got = by_rules("Remind me to pay the rent by Friday; I'll send Rina the slides tomorrow\ncall mum", FRI)
        self.assertEqual(got, [{"what": "Pay the rent", "due": "2027-01-08"}, {"what": "Send Rina the slides", "due": "2027-01-02"}, {"what": "Call mum", "due": None}])
    def test_same_promise_same_action_other_date_other_action(self):
        a, b, c = (action(by_rules(s, FRI)[0])["id"] for s in ("pay the rent by friday", "Remind me to pay the rent by Friday!", "pay the rent by 2027-02-05"))
        self.assertEqual(a, b); self.assertNotEqual(a, c)
    def test_empty(self):
        self.assertEqual(by_rules(" ;\n. ", FRI), [])

if __name__ == "__main__": unittest.main()
