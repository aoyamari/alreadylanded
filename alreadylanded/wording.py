"""One rule for when two promises are the same. The agent makes IDs and titles with it, the proxy compares titles with it."""
EDGE = " ?!'\"\u201c\u201d\u2018\u2019"


def tidy(text):
    """Single spaces, and no ?, ! or quote at either end. Case and inner punctuation stay: C++ and C# are two promises."""
    return " ".join(text.split()).strip(EDGE)


def canon(text):
    return tidy(text).lower()
