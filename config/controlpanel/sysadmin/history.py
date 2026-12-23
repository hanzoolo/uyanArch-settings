"""Change history from /var/log/pacman.log (world-readable; AUR installs go through
pacman, so it covers both). Events are grouped into transactions using the
[PACMAN] Running '...' / transaction completed markers, so 'what came with this
install' is a lookup rather than a guess."""
import re

LOG = "/var/log/pacman.log"
_EV = re.compile(r"^\[([^\]]+)\] \[ALPM\] (installed|removed|upgraded|downgraded|reinstalled) (\S+) \((.+)\)")
_CMD = re.compile(r"^\[([^\]]+)\] \[PACMAN\] Running '(.*)'")


def transactions(limit=None, path=LOG):
    txs, cur = [], None
    try:
        lines = open(path, errors="replace")
    except OSError:
        return []
    with lines:
        for ln in lines:
            m = _CMD.match(ln)
            if m:
                cur = {"time": m.group(1), "cmd": m.group(2), "events": []}
                txs.append(cur)
                continue
            m = _EV.match(ln)
            if m and cur is not None:
                cur["events"].append({"time": m.group(1), "action": m.group(2),
                                      "pkg": m.group(3), "ver": m.group(4)})
    txs = [t for t in txs if t["events"]]
    txs.reverse()                                # newest first
    return txs[:limit] if limit else txs


def package_story(name, path=LOG):
    """Every event for one package, oldest first, each with the command that caused it."""
    out = []
    for t in reversed(transactions(path=path)):
        for e in t["events"]:
            if e["pkg"] == name:
                out.append({**e, "cmd": t["cmd"]})
    return out


def came_with(name, path=LOG):
    """For the transaction that FIRST installed `name`: the other packages installed in it."""
    for t in reversed(transactions(path=path)):
        if any(e["pkg"] == name and e["action"] == "installed" for e in t["events"]):
            return {"cmd": t["cmd"], "time": t["time"],
                    "installed": [e["pkg"] for e in t["events"] if e["action"] == "installed"]}
    return None
