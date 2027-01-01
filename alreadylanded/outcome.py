"""What a gateway answer really tells you about whether the service did the work."""
import time

ANSWERED = "answered"   # the service (or the gateway's policy check) gave a definite answer
NOT_SENT = "not_sent"   # refused before it left the Sprite: safe to send again
UNKNOWN = "unknown"     # it left, the reply was lost: the action may have landed

FULL = "bridge stream limit exceeded"     # more than 16 requests open at once
SLEPT = "Socket not connected"            # the Sprite was suspended while the request was open


def sleep_offset():
    """Seconds this VM has spent suspended. CLOCK_MONOTONIC stops while it sleeps, CLOCK_BOOTTIME does not."""
    return time.clock_gettime(time.CLOCK_BOOTTIME) - time.clock_gettime(time.CLOCK_MONOTONIC)


def boottime():
    """A clock that never steps and keeps counting while the Sprite sleeps. Deadlines use it, never the wall clock."""
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def classify(status, body=b"", slept_s=0.0):
    """Return (verdict, reason). status is None when the connection broke without an answer."""
    text = body[:400].decode("utf-8", "replace") if body else ""
    if status is None:
        return UNKNOWN, "slept" if slept_s > 1 else "connection_lost"
    if status == 502 and FULL in text:
        return NOT_SENT, "gateway_full"
    if status == 502 and "bridge_error" in text:
        return UNKNOWN, "slept" if (SLEPT in text or slept_s > 1) else "bridge_error"
    if status >= 500:
        return UNKNOWN, "slept" if slept_s > 1 else "server_error"
    return ANSWERED, "ok" if status < 400 else "rejected"
