"""The agent's own "send once" logic. It is deliberately ordinary: a local sent list and a retry on failure.

Both arms of the experiment run exactly this code. Only BASE differs: the gateway, or the local proxy.
"""
import http.client, json, os, time, urllib.error, urllib.request


def post(url, payload, action_id, timeout):
    req = urllib.request.Request(url, json.dumps(payload).encode(), {"Content-Type": "application/json", "X-Action-Id": action_id,
                                                                      "User-Agent": "promise-agent"}, method="POST")
    try:
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read(), dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers)
    except (OSError, http.client.HTTPException) as e:       # no answer, or one cut off halfway: either way it proves nothing
        return None, repr(e).encode(), {}


def deliver(base, path, action, home, tries=3, wait_s=1.0, timeout=240):
    """Send one action unless the local list says it was sent. Returns True once the agent believes it is done."""
    sent = os.path.join(home, "sent.txt")
    log = os.path.join(home, "agent.log")
    if os.path.exists(sent) and action["id"] in open(sent).read().split():
        return True
    for n in range(1, tries + 1):
        t0 = time.time()
        status, body, head = post(base + path, action["payload"], action["id"], timeout)
        ok = status is not None and 200 <= status < 300
        with open(log, "a") as f:
            f.write(json.dumps({"at": round(t0, 2), "id": action["id"], "try": n, "status": status, "s": round(time.time() - t0, 1),
                                "outcome": head.get("X-Al-Outcome"), "body": body[:160].decode("utf-8", "replace") if not ok else ""}) + "\n")
        if ok:
            with open(sent, "a") as f:
                f.write(action["id"] + "\n")
            return True
        if status is not None and 400 <= status < 500 and status != 429:
            return False
        time.sleep(wait_s)
    return False
