"""Off-Sprite records, reached through the same connector as the action. No key and no state on this disk.

The receipt is a marker inside the action itself, so action and receipt land in one request or not at all.
The intent is a small note written before sending. It covers the one case a receipt cannot: after a restore,
a request may still be running at the service with nothing to see yet.
"""
import json, re, time
from urllib.parse import quote

from .wording import canon


class Unreadable(Exception):
    """The record could not be read. Callers must not send: a guess here is a duplicate."""


class Conflict(Exception):
    """A receipt is there, but it does not prove this action: a copy, an edit, or the same id with other content."""


class Records:
    def _get(self, path, role, valid):
        """What the service says, checked. An answer of the wrong shape must never read as "nothing there"."""
        status, body = self.call("GET", self.root + path, None, role)
        if status != 200:
            raise Unreadable(f"GET {path.split('?')[0]} -> {status}")
        try:
            data = json.loads(body)
            if valid(data):
                return data
        except (ValueError, RecursionError):
            pass
        raise Unreadable(f"GET {path.split('?')[0]} -> 200, but not in the expected form")

    @staticmethod
    def _time(note):
        """When a send note says the action left. Only a plausible number is a time."""
        at = note.get("at") if isinstance(note, dict) else None
        if type(at) not in (int, float) or not 0 <= at < 1e11:
            raise Unreadable("a send note without a valid time")
        return at


def _texts(rows):
    """A list of issues or comments: objects that each have a body, which may be null."""
    return isinstance(rows, list) and all(isinstance(r, dict) and isinstance(r.get("body", 0), (str, type(None))) for r in rows)


def _issues(rows):
    return _texts(rows) and all(type(r.get("number")) is int for r in rows)


class GitHubIssue(Records):
    """POST /repos/O/R/issues. Receipt: HTML comment in the issue body. Intent: comment on a ledger issue."""
    path = re.compile(r"^(?P<base>/v1/gateway/[^/]+/[^/]+)/repos/(?P<repo>[^/]+/[^/]+)/issues$")
    max_pages = 10

    def __init__(self, m, call, opts):
        self.root, self.call, self.opts = f"{m['base']}/repos/{m['repo']}", call, opts

    def mark(self, payload, key):
        payload["body"] = f"{payload.get('body') or ''}\n\n<!-- alreadylanded:{key} -->"
        return payload

    def _says(self, issue):
        """What an issue says, marker included, without white space. Titles of the agent's promises go by the agent's own rule."""
        title, body = (" ".join(str(issue.get(k) or "").split()) for k in ("title", "body"))
        return canon(title) if self.opts.get("promise") else title, body

    def find(self, key, sent):
        """The one issue that carries this key and says what we send. Every page is read, so that a copy cannot hide."""
        tag, hits = f"<!-- alreadylanded:{key} -->", {}
        for page in range(1, self.max_pages + 1):
            rows = self._get(f"/issues?state=all&sort=created&direction=desc&per_page=100&page={page}", "receipt", _issues)
            hits.update({r["number"]: r for r in rows if tag in (r.get("body") or "") and "pull_request" not in r})
            if len(rows) < 100:                                 # by number: a new issue can push a row onto the next page
                break
        else:
            if hits:
                raise Conflict(f"only the newest {self.max_pages * 100} issues were read, so this receipt may not be the only one")
            raise Unreadable(f"no receipt in the newest {self.max_pages * 100} issues, and there may be more")
        if len(hits) > 1:
            raise Conflict(f"{len(hits)} issues carry this receipt")
        for r in hits.values():
            if self._says(r) != self._says(sent):
                raise Conflict("the issue with this receipt says something else")
            return r
        return None

    def intent(self, key, settle_s, asof):
        n = self.opts.get("ledger_issue")
        if not n:
            return None
        since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(asof - settle_s - 5))
        mine = [c["body"] for c in self._get(f"/issues/{n}/comments?since={since}&per_page=100", "intent", _texts)
                if f'"key": "{key}"' in (c["body"] or "")]
        try:
            return max((self._time(json.loads(b)) for b in mine), default=None)
        except ValueError:
            raise Unreadable("a send note that is not JSON")

    def note(self, key):
        n = self.opts.get("ledger_issue")
        if n:
            body = json.dumps({"body": json.dumps({"key": key, "at": round(time.time(), 1)})}).encode()
            status, _ = self.call("POST", f"{self.root}/issues/{n}/comments", body, "intent")
            if status != 201:
                raise Unreadable(f"intent note -> {status}")


class Message(Records):
    """POST /messages on a service that stores a caller reference and can list by it (many send APIs can)."""
    path = re.compile(r"^(?P<base>/v1/gateway/[^/]+/[^/]+)/messages$")

    def __init__(self, m, call, opts):
        self.root, self.call = m["base"], call

    def mark(self, payload, key):
        payload["ref"] = key
        return payload

    def find(self, key, sent):
        rows = self._get(f"/messages?ref={quote(key)}", "receipt",
                         lambda d: isinstance(d, list) and all(isinstance(r, dict) and r.get("ref") == key for r in d))
        return rows[0] if rows else None

    def intent(self, key, settle_s, asof):
        note = self._get(f"/notes/{quote(key)}", "intent", lambda d: isinstance(d, dict) and "at" in d)
        return None if note["at"] is None else self._time(note)

    def note(self, key):
        status, _ = self.call("PUT", f"{self.root}/notes/{quote(key)}", json.dumps({"at": time.time()}).encode(), "intent")
        if status != 200:
            raise Unreadable(f"intent note -> {status}")


KINDS = {"github_issue": GitHubIssue, "message": Message}
