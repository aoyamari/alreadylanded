"""Turn a sentence into promises: what, and by when. Rules by default; any OpenAI-compatible connector can do it instead."""
import datetime as dt, hashlib, json, re, urllib.request

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
WHEN = re.compile(r"\s*\b(?:by|on|before|until|due)?\s*\b(today|tonight|tomorrow|next week|(?:next )?(?:%s)|\d{4}-\d{2}-\d{2})\b" % "|".join(DAYS), re.I)
LEAD = re.compile(r"^(?:and|then|also|please|remind me to|remember to|i(?:'ll| will| need to| have to| must| promised to)|i've got to|to)\s+", re.I)


def due_date(word, today):
    w = word.lower()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", w):
        return w
    if w in ("today", "tonight"):
        return today.isoformat()
    if w == "tomorrow":
        return (today + dt.timedelta(1)).isoformat()
    if w == "next week":
        return (today + dt.timedelta(7)).isoformat()
    ahead = (DAYS.index(w.split()[-1]) - today.weekday()) % 7 or 7
    return (today + dt.timedelta(ahead)).isoformat()


def by_rules(text, today):
    out = []
    for part in re.split(r"[\n;]+|(?<=[.!])\s+|,\s*(?:and|then)\s+", text):
        part = part.strip(" .!,\t")
        m = WHEN.search(part)
        what = (part[:m.start()] + part[m.end():] if m else part).strip(" ,.")
        while LEAD.match(what):
            what = LEAD.sub("", what, count=1)
        if what:
            out.append({"what": what[0].upper() + what[1:], "due": due_date(m.group(1), today) if m else None})
    return out


def by_model(text, today, base, path, model):
    ask = (f"Today is {today.isoformat()}. List every promise or task in the user's message as JSON: "
           '{"promises":[{"what":"short imperative","due":"YYYY-MM-DD or null"}]}. Only what the message says.')
    req = urllib.request.Request(base + path, json.dumps({"model": model, "response_format": {"type": "json_object"}, "messages": [
        {"role": "system", "content": ask}, {"role": "user", "content": text}]}).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=170) as r:
        rows = json.loads(json.load(r)["choices"][0]["message"]["content"])["promises"]
    return [{"what": str(p["what"])[:200], "due": p.get("due")} for p in rows if p.get("what")]


def action(p):
    """The id comes from the promise itself, so hearing it again, in this life or the next, is the same action."""
    norm = " ".join(p["what"].lower().split())              # punctuation stays: C++ and C# are two promises
    return {"id": hashlib.sha256(f"{norm}|{p['due']}".encode()).hexdigest()[:16], "what": p["what"], "due": p["due"],
            "payload": {"title": p["what"] + (f" (due {p['due']})" if p["due"] else ""),
                        "body": f"You promised this. Due: **{p['due'] or 'no date given'}**."}}
