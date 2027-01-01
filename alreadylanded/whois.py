"""Which local process is behind a loopback connection. Connectors are allowed per Sprite, so nothing upstream knows."""
import os


def _inode(port):
    want = f"0100007F:{port:04X}"
    with open("/proc/net/tcp") as f:
        next(f)
        for line in f:
            p = line.split()
            if p[1] == want:
                return p[9], int(p[7])
    return None, None


def _cmd(pid):
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            argv = f.read().decode("utf-8", "replace").split("\0")
            return " ".join([os.path.basename(argv[0]), *argv[1:]]).strip()[:120]
    except OSError:
        return None


def caller(port):
    try:
        inode, uid = _inode(port)
    except OSError:
        return {"pid": None}
    if not inode:
        return {"pid": None}
    target = f"socket:[{inode}]"
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            for fd in os.listdir(f"/proc/{pid}/fd"):
                if os.readlink(f"/proc/{pid}/fd/{fd}") == target:
                    with open(f"/proc/{pid}/stat") as f:
                        ppid = int(f.read().rsplit(")", 1)[1].split()[1])
                    return {"pid": int(pid), "uid": uid, "cmd": _cmd(pid), "ppid": ppid, "parent": _cmd(ppid)}
        except OSError:
            continue                                        # gone, or another user's process
    return {"pid": None, "uid": uid}
