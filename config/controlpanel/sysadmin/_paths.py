"""Where things live, in one place, so tests can point the whole layer at a fixture.

SYSADMIN_HOME replaces $HOME *and* the XDG variables. XDG_DATA_HOME is already set on this
machine to the real directory, so a test that only changed HOME would still read live data.
"""
import os


def home():
    return os.environ.get("SYSADMIN_HOME") or os.path.expanduser("~")


def _xdg(var, rel):
    if os.environ.get("SYSADMIN_HOME"):
        return os.path.join(home(), rel)
    return os.environ.get(var) or os.path.join(home(), rel)


def config_home():
    return _xdg("XDG_CONFIG_HOME", ".config")


def data_home():
    return _xdg("XDG_DATA_HOME", ".local/share")


def state_home():
    return _xdg("XDG_STATE_HOME", ".local/state")


def cache_home():
    return _xdg("XDG_CACHE_HOME", ".cache")


def cache_dir():
    return os.environ.get("SYSADMIN_CACHE_DIR") or os.path.join(cache_home(), "controlpanel", "apps")
