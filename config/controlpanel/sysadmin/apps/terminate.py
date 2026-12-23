"""Stop an application: politely, then, only if asked, by force.

A signal reaches a process through a pidfd opened BEFORE the identity check. If the PID is
reused after the check, the pidfd still refers to the old (now dead) process and the signal
fails. Comparing start times alone would leave that window open.

Every target is re-judged by procs.is_protected() immediately before its signal. A list built
two seconds ago is a request, not a permission.
"""
import os
import signal
import subprocess
import time

from .. import procs
from .._run import env


def alive(target):
    pid, start = target
    p = procs.read_proc(pid)
    return p is not None and p.start == start and p.state not in ("Z", "X")


def check(target, tab=None):
    """None if `target` may be signalled right now, else the reason it may not."""
    pid, start = target
    tab = procs.table() if tab is None else tab
    p = tab.get(pid)
    if p is None:
        return "already gone"
    if p.start != start:
        return "PID was reused by another process"
    return procs.is_protected(p, tab)


def send(target, sig, tab=None):
    """Signal one process. Returns (sent, reason)."""
    pid, _ = target
    try:
        fd = os.pidfd_open(pid)
    except ProcessLookupError:
        return False, "already gone"
    except OSError as e:
        return False, e.strerror or str(e)
    try:
        why = check(target, tab)                 # the pidfd now pins the identity being checked
        if why:
            return False, why
        signal.pidfd_send_signal(fd, sig)
        return True, ""
    except ProcessLookupError:
        return False, "already gone"
    except PermissionError:
        return False, "not permitted"
    finally:
        os.close(fd)


def close_windows(wins, runner=None):
    """Ask Hyprland to close each window: the same as the user closing it, so the app can save
    its work or ask a question. Returns how many requests were accepted."""
    done = 0
    for w in wins:
        if not w.get("address"):
            continue
        argv = ["hyprctl", "dispatch", "closewindow", f"address:{w['address']}"]
        try:
            if runner:
                rc = runner(argv)
            else:
                rc = subprocess.run(argv, capture_output=True, timeout=3, env=env()).returncode
            done += rc == 0
        except (OSError, subprocess.TimeoutExpired):
            pass
    return done


def wait_gone(targets, timeout, tick=None, poll=0.1):
    """Wait until every target has exited. Returns the ones still alive."""
    end = time.monotonic() + timeout
    left = [t for t in targets if alive(t)]
    while left and time.monotonic() < end:
        time.sleep(poll)
        left = [t for t in left if alive(t)]
        if tick:
            tick(len(left))
    return left


def graceful(group, window_wait=4.0, term_wait=4.0, runner=None, tick=None):
    """Windows closed first, then SIGTERM to the app's top-level processes (children are the
    parent's to shut down). Returns dict(alive, refused, sent): `alive` is what the caller may
    offer to force-quit, `refused` lists (target, reason) that were never signalled."""
    if group.get("protected"):
        return {"alive": [], "refused": [(t, group["protected"]) for t in group["targets"]], "sent": 0}
    targets = [tuple(t) for t in group["targets"]]
    roots = [tuple(t) for t in group["roots"]]
    if group.get("windows") and close_windows(group["windows"], runner):
        wait_gone(targets, window_wait, tick)
    refused, sent = [], 0
    tab = procs.table()
    for t in roots:
        if not alive(t):
            continue
        ok, why = send(t, signal.SIGTERM, tab)
        sent += ok
        if not ok and why != "already gone":
            refused.append((t, why))
    left = wait_gone(targets, term_wait, tick)
    return {"alive": left, "refused": refused, "sent": sent}


def force(targets):
    """SIGKILL. The caller has shown a confirmation; the checks here still run for each target."""
    tab = procs.table()
    refused, sent = [], 0
    for t in [tuple(x) for x in targets]:
        ok, why = send(t, signal.SIGKILL, tab)
        sent += ok
        if not ok and why != "already gone":
            refused.append((t, why))
    left = wait_gone([tuple(x) for x in targets], 2.0)
    return {"alive": left, "refused": refused, "sent": sent}
