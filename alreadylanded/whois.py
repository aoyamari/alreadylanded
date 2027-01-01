"""Which local process is behind a loopback connection. Connectors are allowed per Sprite, so nothing upstream knows."""
import os


def _inode(port):
    want = f"0100007F:{port:04X}"
    with open("/proc/net/tcp") as f:
        next(f)
        for line in f:
            p = line.split()
            if p[1] == want:
                return p[9]
    return None


def _exe(pid):
    """Name of the program file, nothing else. Arguments can hold a token, and a process can rewrite its own argv[0]."""
    try:
        return os.path.basename(os.readlink(f"/proc/{pid}/exe")).removesuffix(" (deleted)")
    except OSError:
        return None


def caller(port):
    try:
        inode = _inode(port)
    except OSError:
        return {"pid": None}
    if not inode:
        return {"pid": None}
    target = f"socket:[{inode}]"
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            for fd in os.listdir(f"/proc/{pid}/fd"):
                if os.readlink(f"/proc/{pid}/fd/{fd}") == target:
                    return {"pid": int(pid), "exe": _exe(pid)}
        except OSError:
            continue                                        # gone, or another user's process
    return {"pid": None}
