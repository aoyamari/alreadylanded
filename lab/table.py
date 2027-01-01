"""Write the results table into README.md from lab/results/results.json, so no number is typed by hand."""
import json, os, re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
res = json.load(open(os.path.join(ROOT, "lab/results/results.json")))
NAMES = [("github", "Real GitHub, Sprite suspended during the request"), ("idle", "Slow service, Sprite falls asleep by itself"),
         ("forced", "Slow service, Sprite suspended by force"), ("github_restore", "Real GitHub, Sprite restored after the send"),
         ("restore", "Slow service, Sprite restored during or after the send"), ("burst", "40 sends at once, three rounds")]


def cell(c):
    extra = [f"{c[k]} {w}" for k, w in (("duplicates", "twice"), ("lost", "never")) if c.get(k)]
    return f"{c['actions_at_service']} stored" + (f" ({', '.join(extra)})" if extra else "")


rows = ["| | Asked for | Without the proxy | With the proxy |", "|---|---:|---|---|"]
for key, name in NAMES:
    a = res["scenarios"][key]
    assert a["direct"]["actions_asked"] == a["proxy"]["actions_asked"], key
    assert not a["direct"].get("broken_trials") and not a["proxy"].get("broken_trials"), key
    rows.append(f"| {name} | {a['direct']['actions_asked']} | {cell(a['direct'])} | **{cell(a['proxy'])}** |")
p = os.path.join(ROOT, "README.md")
s = re.sub(r"<!-- table:start -->.*?<!-- table:end -->", lambda m: "<!-- table:start -->\n" + "\n".join(rows) + "\n<!-- table:end -->", open(p).read(), flags=re.S)
lies = res["false_502"]["by_scenario"].values()
n, before = sum(c["first_try_502"] for c in lies), sum(c["already_stored_when_502_arrived"] for c in lies)
assert sum(c.get("never_stored", 0) for c in lies) == 0
s = re.sub(r"Without the proxy, the agent got a 502 .*", f"Without the proxy, the agent got a 502 on its first try in {n} sleep trials. The service stored all {n} of those "
           f"requests, {before} of them before the agent even saw the 502.", s)
open(p, "w").write(s)
print("\n".join(rows)); print(n, before)
