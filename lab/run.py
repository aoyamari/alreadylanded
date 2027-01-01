"""Experiment driver. Runs outside the Sprites. Each trial is appended to lab/results/trials.jsonl as it happens.

run.py SCENARIO ARM N [--start I]     SCENARIO: idle | forced | restore | burst | github | github_restore
"""
import argparse, json, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "lab.json")))
OUT = os.path.join(HERE, "results", "trials.jsonl")
FLY = os.path.expanduser("~/.fly/bin/fly")
HOME = "/home/sprite/state"
BASE = {"direct": "http://sprite.internal", "proxy": "http://127.0.0.1:8502"}


def fly(*a, timeout=240):
    r = subprocess.run([FLY, "sprites", *a], capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stdout + r.stderr


def ex(sprite, script, timeout=240):
    return fly("exec", "-s", sprite, "--", "bash", "-c", script, timeout=timeout)


def status(sprite):
    _, out = fly("api", f"/v1/sprites/{sprite}")
    try:
        return json.JSONDecoder().raw_decode(out, out.index("{"))[0]["status"]
    except ValueError:
        return "?"


def start(sprite, arm, path, ids, workers=1):
    cmd = f"setsid nohup python3 /home/sprite/al/lab/client.py {BASE[arm]} '{path}' {HOME} {workers} {' '.join(ids)} >/tmp/client.out 2>&1 &"
    ex(sprite, cmd + " sleep 0.2")
    return time.time()


def until(t):
    time.sleep(max(0, t - time.time()))


def finish(sprite, ids):
    """Wake the Sprite, wait for the agent to finish, return its own log for these actions."""
    _, out = ex(sprite, f"while pgrep -f '[a]l/lab/client.py' >/dev/null; do sleep 0.3; done; cat {HOME}/agent.log")
    rows = [json.loads(l) for l in out.splitlines() if l.startswith("{")]
    return [r for r in rows if r["id"] in ids]


def trial(scn, arm, i, run):
    s, aid, msg = CFG["github_sprite"] if scn.startswith("github") else CFG["sprites"][arm], f"{run}-{scn}-{arm}-{i:02d}", CFG["message_path"]
    rec = {"run": run, "scenario": scn, "arm": arm, "i": i, "action": aid, "sprite": s, "started": round(time.time(), 1)}
    if scn == "idle":                                   # nobody is connected; the Sprite idles out by itself
        t0 = start(s, arm, msg + "?work_s=20", [aid])
        while time.time() < t0 + 50:
            st = status(s)
            if st != "running":
                rec["left_running_after_s"] = round(time.time() - t0, 1)
                break
            time.sleep(1)
        until(t0 + 24)                                  # the service is done by now
        rec["agent"] = finish(s, [aid])
    elif scn == "forced":                               # explicit suspend mid-request; this also ends any keep-awake lease
        t0 = start(s, arm, msg + "?work_s=12", [aid])
        until(t0 + 3)
        rec["suspend"] = fly("suspend", s)[1].strip().splitlines()[-1:]
        rec["wake"] = "early" if i % 2 == 0 else "late"
        until(t0 + (8 if rec["wake"] == "early" else 16))
        rec["agent"] = finish(s, [aid])
    elif scn in ("restore", "github_restore"):
        gh = scn == "github_restore"
        ex(s, "sync")
        cp = fly("checkpoint", "create", "-s", s, "--comment", aid)[1]
        ck = [w for w in cp.split() if w.startswith("v") and w[1:].isdigit()][0]
        path = CFG["github_path"] if gh else msg + "?work_s=12"
        rec["restore"] = "during" if i % 2 == 0 and not gh else "after"
        t0 = start(s, arm, path, [aid])
        if rec["restore"] == "during":
            until(t0 + 3)
        else:
            rec["before_restore"] = finish(s, [aid])
        rec["restored"] = fly("restore", "-s", s, ck, "--yes")[1].strip().splitlines()[-1:]
        rec["trace_left"] = aid in ex(s, f"cat {HOME}/sent.txt 2>/dev/null")[1]
        start(s, arm, path, [aid])                      # the agent comes back up and works through its outbox again
        rec["agent"] = finish(s, [aid])
        fly("checkpoint", "delete", "-s", s, ck, "--yes")
    elif scn == "burst":
        ids = [f"{aid}-{k:02d}" for k in range(40)]
        rec["action"], rec["actions"] = None, ids
        start(s, arm, msg + "?work_s=4", ids, workers=40)
        rec["agent"] = finish(s, ids)
    elif scn == "github":
        # The real GitHub stores an issue in about 0.4 s and the Sprite freezes 0.45 s after `suspend` is called, so the call is
        # timed to put the freeze inside the request. Offsets are seconds from agent start and differ per arm only because the
        # proxy reads its records before it sends.
        at = CFG["github_suspend_at_s"][arm] + [-0.05, 0, 0.05][i % 3]
        rec["suspend_at_s"] = round(at, 2)
        client = f"python3 /home/sprite/al/lab/client.py {BASE[arm]} {CFG['github_path']} {HOME} 1 {aid}"
        nap = "sprite-env suspend --wake-after 5000 >/tmp/suspend.out 2>&1"
        seq = f"{client} & sleep {at:.2f}; {nap}" if at >= 0 else f"{nap} & sleep {-at:.2f}; {client}"
        ex(s, f"setsid nohup bash -c '{seq}' >/tmp/client.out 2>&1 & sleep 0.05")
        time.sleep(8)
        rec["agent"] = finish(s, [aid])
    rec["ended"] = round(time.time(), 1)
    return rec


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("scenario"); a.add_argument("arm", choices=["direct", "proxy"]); a.add_argument("n", type=int)
    a.add_argument("--start", type=int, default=0); a.add_argument("--run", default=CFG["run"])
    o = a.parse_args()
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    for i in range(o.start, o.start + o.n):
        try:
            rec = trial(o.scenario, o.arm, i, o.run)
        except Exception as e:                          # a broken trial is kept and counted, never dropped
            rec = {"run": o.run, "scenario": o.scenario, "arm": o.arm, "i": i, "error": repr(e)}
        with open(OUT, "a") as f:
            f.write(json.dumps(rec) + "\n")
        print(o.scenario, o.arm, i, rec.get("error") or [(r["try"], r["status"], r["s"], r["outcome"]) for r in rec["agent"]][:4], flush=True)
