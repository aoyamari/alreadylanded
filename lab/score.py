"""Score the experiment from ground truth. No judgement by eye: counts come from what the service really stored.

Reads   lab/results/trials.jsonl          what the driver did and what the agent saw
        lab/results/service.json          GET /messages from the slow service, fetched from outside the Sprites
        lab/results/github_issues.json    issues in the sandbox repo, fetched with gh from outside the Sprites
Writes  lab/results/results.json
"""
import collections, json, os, sys

R = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")


def load(name, default):
    p = os.path.join(R, name)
    return json.load(open(p)) if os.path.exists(p) else default


def score(trials, stored, run):
    """stored: {action_id: number of times the service has it}."""
    out = {}
    for t in trials:
        if t["run"] != run:
            continue
        s = out.setdefault(t["scenario"], {}).setdefault(t["arm"], collections.Counter())
        s["trials"] += 1
        if t.get("error"):
            s["broken_trials"] += 1                       # counted and shown, left out of the action totals
            continue
        ids = t.get("actions") or [t["action"]]
        seen = t.get("before_restore", []) + t["agent"]
        for a in ids:
            n, rows = stored.get(a, 0), [r for r in seen if r["id"] == a]
            s["actions_asked"] += 1
            s["actions_at_service"] += n
            s["duplicates"] += max(0, n - 1)
            s["lost"] += n == 0
            s["exactly_once"] += n == 1
            told_ok = any(r["status"] and 200 <= r["status"] < 300 for r in rows)
            s["agent_thinks_done_but_lost"] += told_ok and n == 0
            s["agent_thinks_failed_but_landed"] += not told_ok and n > 0
            s["agent_saw_sleep_502"] += any(r["status"] == 502 and "Socket not connected" in r["body"] for r in rows)
            s["agent_saw_full_502"] += any(r["status"] == 502 and "stream limit" in r["body"] for r in rows)
            s["proxy_recovered"] += any((r["outcome"] or "").startswith("landed_despite") for r in rows)
            s["proxy_skipped_resend"] += any(r["outcome"] == "already_landed" for r in rows)
    return {k: {arm: dict(c) for arm, c in v.items()} for k, v in out.items()}


def false_502(trials, service, run):
    """First tries the agent saw fail although the service had stored that very request before the agent got its 502."""
    rows = []
    for t in trials:
        if t["run"] != run or t["arm"] != "direct" or t["scenario"] not in ("idle", "forced") or t.get("error"):
            continue
        first = next((r for r in t["agent"] if r["try"] == 1), None)
        hits = sorted((m for m in service if m["action"] == t["action"]), key=lambda m: m["received"])
        if first and first["status"] == 502 and hits:
            rows.append({"action": t["action"], "scenario": t["scenario"], "sent": first["at"], "service_received": hits[0]["received"],
                         "service_stored": hits[0]["stored"], "agent_got_502_at": round(first["at"] + first["s"], 1),
                         "stored_before_502": hits[0]["stored"] <= first["at"] + first["s"]})
    return rows


if __name__ == "__main__":
    run = sys.argv[1] if len(sys.argv) > 1 else "r1"
    trials = [json.loads(l) for l in open(os.path.join(R, "trials.jsonl"))]
    service, issues = load("service.json", []), load("github_issues.json", [])
    stored = collections.Counter(m["action"] for m in service) + collections.Counter(i["title"] for i in issues)
    lies = false_502(trials, service, run)
    res = {"run": run, "scenarios": score(trials, stored, run),
           "false_502": {"first_try_502_while_service_stored_it": len(lies), "already_stored_when_the_502_arrived":
                         sum(r["stored_before_502"] for r in lies), "rows": lies}}
    json.dump(res, open(os.path.join(R, "results.json"), "w"), indent=1)
    cols = ["actions_asked", "actions_at_service", "duplicates", "lost", "exactly_once", "broken_trials"]
    print(f"{'scenario':16}{'arm':8}" + "".join(f"{c:>20}" for c in cols))
    for sc, arms in res["scenarios"].items():
        for arm in ("direct", "proxy"):
            if arm in arms:
                print(f"{sc:16}{arm:8}" + "".join(f"{arms[arm].get(c, 0):>20}" for c in cols))
    print("false 502:", {k: v for k, v in res["false_502"].items() if k != "rows"})
