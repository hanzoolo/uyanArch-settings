"""Running apps as a stream, for the dashboard's APPS view.

    cd ~/.config/controlpanel && python3 -m sysadmin.procwatch [--protect-pid PID] [--every S]

Why a separate process: the catalog and the sampler cost about 50 MiB and 2.4 s to load, and a
Python process almost never returns freed memory to the system. Loaded inside the dashboard, that
memory would stay for the whole session after one look at the tab. As a child process, it is
handed back the moment this exits. The dashboard starts it when APPS is shown and closes its stdin
a minute after APPS stops being shown.

stdout: one JSON object per line.
    {"t": "loading"}                                    once, before the catalog is built
    {"t": "sample", "apps": [...], "hidden": n, "mem": {"total": b, "used": b}}
    {"t": "reply", "id": n, "op": "close"|"force", "key": k, "name": s,
     "alive": n, "refused": [reason, ...], "gone": bool}   gone: it had already exited
    {"t": "error", "text": s}                           a failed catalog load also exits 1
stdin: one JSON object per line.
    {"op": "pause"} / {"op": "resume"}                  stop / restart sampling
    {"op": "close", "key": k, "id": n}                  terminate.graceful() on that app
    {"op": "force", "key": k, "id": n}                  terminate.force() on what survived
End of stdin (the dashboard closed it, or died) ends this process.

Attribution, protection and signalling are procs.py and apps/terminate.py, unchanged: the same
code the Applications window's Running page uses. Only your own apps are listed (the "window" and
"background" groups); session and system processes are counted, never offered.
"""
import json
import os
import select
import sys
import time

from . import procs
from .apps import catalog, terminate

LISTED = ("window", "background")
CATALOG_EVERY = 15                               # samples between catalog checks (cached by signature)


def _btime():
    with open("/proc/stat") as f:
        for line in f:
            if line.startswith("btime "):
                return int(line.split()[1])
    return None


def _meminfo():
    vals = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, _, v = line.partition(":")
            if k in ("MemTotal", "MemAvailable"):
                vals[k] = int(v.split()[0]) * 1024
    total = vals.get("MemTotal")
    used = total - vals["MemAvailable"] if total and "MemAvailable" in vals else None
    return {"total": total, "used": used}


def _emit(obj):
    try:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()
    except BrokenPipeError:                      # the reader is gone: nothing left to do
        os._exit(0)                              # sys.exit would complain on stderr at exit


class Watch:
    def __init__(self, every):
        self.every = every
        self.cat = None
        self.sampler = procs.Sampler()
        self.btime = _btime()
        self.latest = {}                         # key -> group dict from the last sample
        self.survivors = {}                      # key -> targets graceful() left alive
        self.paused = False
        self.next_at = 0.0
        self.n = 0

    def sample(self):
        self.n += 1
        if self.n % CATALOG_EVERY == 0:          # an app installed meanwhile gets its name
            self.cat = catalog.get()
        groups = self.sampler.sample(self.cat)
        self.latest = {g["key"]: g for g in groups}
        apps = []
        for g in groups:
            if g["state"] not in LISTED:
                continue
            starts = [s for _, s in g["roots"]] or [s for _, s in g["targets"]]
            rec = self.cat.by_id.get(g["id"]) if g["id"] else None
            apps.append({
                "key": g["key"], "id": g["id"], "name": g["name"], "icon": g["icon"],
                "state": g["state"], "why": g["why"], "cpu": g["cpu"], "memory": g["memory"],
                "count": g["count"], "windows": g["windows"], "protected": g["protected"],
                "own": g["own"], "terminal": g["terminal"], "exe": g["exe"],
                "started": self.btime + min(starts) / procs.CLK if starts and self.btime else None,
                "source": rec.get("source_label") or rec.get("source") if rec else None,
            })
        hidden = sum(1 for g in groups if g["state"] not in LISTED)
        _emit({"t": "sample", "apps": apps, "hidden": hidden, "mem": _meminfo()})

    def command(self, cmd):
        op = cmd.get("op")
        if op == "pause":
            self.paused = True
        elif op == "resume":
            self.paused = False
            self.next_at = 0.0
        elif op in ("close", "force"):
            key = cmd.get("key")
            reply = {"t": "reply", "id": cmd.get("id"), "op": op, "key": key,
                     "name": key, "alive": 0, "refused": [], "gone": False}
            try:
                self._act(op, key, reply)
            except Exception as e:               # noqa: BLE001 - answered, and the reader carries on
                reply["refused"] = [f"error: {e}"]
            _emit(reply)
            self.next_at = 0.0                   # show the result in the list right away

    def _act(self, op, key, reply):
        """The confirmation may come long after the last sample (or while paused): act on the
        app as it is now. A fresh grouping without PSS is enough to know its processes."""
        fresh = {g["key"]: g for g in self.sampler.sample(self.cat, pss=False)}
        g = fresh.get(key)
        survivors = self.survivors.pop(key, None)
        if g is None:
            reply["gone"] = True
            return
        reply["name"] = g["name"]
        if op == "close":
            res = terminate.graceful(g)
            self.survivors[key] = res["alive"]
        elif g.get("protected"):
            res = {"alive": [], "refused": [(None, g["protected"])]}
        else:
            res = terminate.force(survivors or [tuple(t) for t in g["targets"]])
        reply.update(alive=len(res["alive"]), refused=[why for _, why in res["refused"]])

    def run(self):
        _emit({"t": "loading"})
        try:
            self.cat = catalog.get()
        except Exception as e:                   # noqa: BLE001 - said, then a clean exit
            _emit({"t": "error", "text": f"could not read the app catalog: {e}"})
            return 1
        buf = b""
        while True:
            now = time.monotonic()
            timeout = None if self.paused else max(0.0, self.next_at - now)
            ready, _, _ = select.select([0], [], [], timeout)
            if ready:
                chunk = os.read(0, 4096)
                if not chunk:
                    return 0
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    try:
                        self.command(json.loads(line))
                    except (ValueError, AttributeError):
                        _emit({"t": "error", "text": "unreadable command"})
                continue
            if not self.paused and time.monotonic() >= self.next_at:
                try:
                    self.sample()
                except Exception as e:           # noqa: BLE001 - reported; the next tick retries
                    _emit({"t": "error", "text": f"could not read processes: {e}"})
                self.next_at = time.monotonic() + self.every


def main(argv):
    every, protect = 2.0, []
    it = iter(argv)
    for a in it:
        if a == "--protect-pid":
            protect.append(int(next(it)))
        elif a == "--every":
            every = max(0.5, float(next(it)))
        else:
            print(__doc__, file=sys.stderr)
            return 2
    procs.SELF_PIDS.update(protect)
    return Watch(every).run()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
