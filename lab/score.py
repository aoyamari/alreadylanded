"""Score the experiment from ground truth. No judgement by eye: counts come from what the service really stored.

Reads   lab/results/trials.jsonl          what the driver did and what the agent saw
        lab/results/service.json          GET /messages from the slow service, fetched from outside the Sprites
        lab/results/github_issues.json    issues in the sandbox repo, fetched with gh from outside the Sprites
Writes  lab/results/results.json
"""
import calendar, collections, json, os, sys, time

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


def false_502(trials, arrivals, run):
    """First tries the agent saw fail with 502 although the service had already stored that very request.

    arrivals: {action_id: [time stored, ...]} on the service's own clock (GitHub's has one-second resolution).
    """
    rows = []
    for t in trials:
        if t["run"] != run or t["arm"] != "direct" or t["scenario"] not in ("idle", "forced", "github") or t.get("error"):
            continue
        first = next((r for r in t["agent"] if r["try"] == 1), None)
        if not first or first["status"] != 502:
            continue
        got, stored = round(first["at"] + first["s"], 1), sorted(arrivals.get(t["action"], []))
        retry = next((r["at"] for r in t["agent"] if r["try"] == 2), float("inf"))
        mine = [x for x in stored if x < retry or len(stored) > 1][:1]      # the earliest one belongs to the first try
        rows.append({"action": t["action"], "scenario": t["scenario"], "sent": first["at"], "stored": mine[0] if mine else None,
                     "agent_got_502": got, "stored_before_502": bool(mine) and mine[0] <= got})
    return rows


if __name__ == "__main__":
    run = sys.argv[1] if len(sys.argv) > 1 else "r1"
    trials = [json.loads(l) for l in open(os.path.join(R, "trials.jsonl"))]
    service, issues = load("service.json", []), load("github_issues.json", [])
    stored = collections.Counter(m["action"] for m in service) + collections.Counter(i["title"] for i in issues)
    arrivals = collections.defaultdict(list)
    for m in service:
        arrivals[m["action"]].append(m["stored"])
    for i in issues:
        arrivals[i["title"]].append(calendar.timegm(time.strptime(i["created_at"], "%Y-%m-%dT%H:%M:%SZ")))
    lies = false_502(trials, arrivals, run)
    by = {}
    for r in lies:
        c = by.setdefault(r["scenario"], collections.Counter())
        c["first_try_502"] += 1
        c["already_stored_when_502_arrived"] += r["stored_before_502"]
        c["stored_after_502"] += r["stored"] is not None and not r["stored_before_502"]
        c["never_stored"] += r["stored"] is None
    res = {"run": run, "scenarios": score(trials, stored, run), "false_502": {"by_scenario": {k: dict(v) for k, v in by.items()}, "rows": lies}}
    json.dump(res, open(os.path.join(R, "results.json"), "w"), indent=1)
    cols = ["actions_asked", "actions_at_service", "duplicates", "lost", "exactly_once", "broken_trials"]
    print(f"{'scenario':16}{'arm':8}" + "".join(f"{c:>20}" for c in cols))
    for sc, arms in res["scenarios"].items():
        for arm in ("direct", "proxy"):
            if arm in arms:
                print(f"{sc:16}{arm:8}" + "".join(f"{arms[arm].get(c, 0):>20}" for c in cols))
    print("502 on the first try, without the proxy:")
    for k, v in res["false_502"]["by_scenario"].items():
        print("  ", k, v)
