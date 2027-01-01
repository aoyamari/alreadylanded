"""Off-Sprite records, reached through the same connector as the action. No key and no state on this disk.

The receipt is a marker inside the action itself, so action and receipt land in one request or not at all.
The intent is a small note written before sending. It covers the one case a receipt cannot: after a restore,
a request may still be running at the service with nothing to see yet.
"""
import json, re, time
from urllib.parse import quote


class Unreadable(Exception):
    """The record could not be read. Callers must not send: a guess here is a duplicate."""


class Conflict(Exception):
    """A receipt is there, but it does not prove this action: a copy, an edit, or the same id with other content."""


class GitHubIssue:
    """POST /repos/O/R/issues. Receipt: HTML comment in the issue body. Intent: comment on a ledger issue."""
    path = re.compile(r"^(?P<base>/v1/gateway/[^/]+/[^/]+)/repos/(?P<repo>[^/]+/[^/]+)/issues$")
    max_pages = 10

    def __init__(self, m, call, opts):
        self.root, self.call, self.opts = f"{m['base']}/repos/{m['repo']}", call, opts

    def _get(self, path, role):
        status, body = self.call("GET", self.root + path, None, role)
        if status != 200:
            raise Unreadable(f"GET {path.split('?')[0]} -> {status}")
        return json.loads(body)

    def mark(self, payload, key):
        payload["body"] = f"{payload.get('body') or ''}\n\n<!-- alreadylanded:{key} -->"
        return payload

    @staticmethod
    def _says(issue):
        """What an issue says, marker included. White space is left out of the comparison."""
        return [" ".join(str(issue.get(k) or "").split()) for k in ("title", "body")]

    def find(self, key, sent):
        """The one issue that carries this key and says what we send. Every page is read, so that a copy cannot hide."""
        tag, hits = f"<!-- alreadylanded:{key} -->", {}
        for page in range(1, self.max_pages + 1):
            rows = self._get(f"/issues?state=all&sort=created&direction=desc&per_page=100&page={page}", "receipt")
            hits.update({r.get("number"): r for r in rows if tag in (r.get("body") or "") and "pull_request" not in r})
            if len(rows) < 100:                                 # by number: a new issue can push a row onto the next page
                break
        else:
            if not hits:
                raise Unreadable(f"no receipt in the newest {self.max_pages * 100} issues and there are more")
        if len(hits) > 1:
            raise Conflict(f"{len(hits)} issues carry this receipt")
        for r in hits.values():
            if self._says(r) != self._says(sent):
                raise Conflict("the issue with this receipt says something else")
            return r
        return None

    def intent(self, key, settle_s):
        n = self.opts.get("ledger_issue")
        if not n:
            return None
        since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - settle_s - 5))
        sent = [json.loads(c["body"])["at"] for c in self._get(f"/issues/{n}/comments?since={since}&per_page=100", "intent")
                if f'"key": "{key}"' in c["body"]]
        return max(sent, default=None)

    def note(self, key):
        n = self.opts.get("ledger_issue")
        if n:
            body = json.dumps({"body": json.dumps({"key": key, "at": round(time.time(), 1)})}).encode()
            status, _ = self.call("POST", f"{self.root}/issues/{n}/comments", body, "intent")
            if status != 201:
                raise Unreadable(f"intent note -> {status}")


class Message:
    """POST /messages on a service that stores a caller reference and can list by it (many send APIs can)."""
    path = re.compile(r"^(?P<base>/v1/gateway/[^/]+/[^/]+)/messages$")

    def __init__(self, m, call, opts):
        self.root, self.call = m["base"], call

    def _get(self, path, role):
        status, body = self.call("GET", self.root + path, None, role)
        if status != 200:
            raise Unreadable(f"GET {path.split('?')[0]} -> {status}")
        return json.loads(body)

    def mark(self, payload, key):
        payload["ref"] = key
        return payload

    def find(self, key, sent):
        rows = self._get(f"/messages?ref={quote(key)}", "receipt")
        return rows[0] if rows else None

    def intent(self, key, settle_s):
        return self._get(f"/notes/{quote(key)}", "intent").get("at")

    def note(self, key):
        status, _ = self.call("PUT", f"{self.root}/notes/{quote(key)}", json.dumps({"at": time.time()}).encode(), "intent")
        if status != 200:
            raise Unreadable(f"intent note -> {status}")


KINDS = {"github_issue": GitHubIssue, "message": Message}
