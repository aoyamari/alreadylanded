"""Hold the Sprite awake while a connector request is open. The gateway does not do this for silent requests."""
import json, subprocess, threading, time


def _cli(*args):
    try:
        out = subprocess.run(["sprite-env", "keep-awake", *args], capture_output=True, text=True, timeout=10)
        return json.loads(out.stdout) if out.returncode == 0 and out.stdout.strip() else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


class KeepAwake:
    """Reference-counted short lease. A Sprite has one lease and each call replaces it, so never shorten another's."""

    def __init__(self, lease_s=60, renew_s=20, cli=_cli, enabled=True):
        self.lease_s, self.renew_s, self.cli, self.enabled = lease_s, renew_s, cli, enabled
        self.lock, self.open, self.ours, self.stop = threading.Lock(), 0, None, None

    def take(self):
        if not self.enabled:
            return False
        now = (self.cli("status") or {}).get("keep_awake_until_ms") or 0
        if now != self.ours and now > (time.time() + self.lease_s) * 1000:
            return True                                     # somebody holds a longer lease: leave it alone
        got = self.cli("--for", f"{self.lease_s}s") or {}
        self.ours = got.get("keep_awake_until_ms")
        return self.ours is not None

    def _renew(self, stop):
        while not stop.wait(self.renew_s):
            with self.lock:
                if stop.is_set():
                    return
                self.take()

    def __enter__(self):
        with self.lock:
            self.open += 1
            if self.open == 1:
                held = self.take()                          # before the request leaves, never after
                self.stop = threading.Event()
                threading.Thread(target=self._renew, args=(self.stop,), daemon=True).start()
            else:
                held = self.ours is not None
        return held

    def __exit__(self, *exc):
        with self.lock:
            self.open -= 1
            if self.open == 0:
                self.stop.set()
                if self.ours and (self.cli("status") or {}).get("keep_awake_until_ms") == self.ours:
                    self.cli("--release")
                self.ours = None
