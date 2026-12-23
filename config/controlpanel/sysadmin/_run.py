import os
import subprocess



def env():
    """C locale so output is parseable. Built per call, not at import: a snapshot here would
    silently ignore the environment of a test or sandbox (it once sent a test's `gio trash`
    to the real Trash)."""
    return dict(os.environ, LC_ALL="C")


def run(cmd, timeout=30):
    """(returncode, stdout, stderr); never raises. C locale so output is parseable."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env())
        return r.returncode, r.stdout, r.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return -1, "", str(e)
