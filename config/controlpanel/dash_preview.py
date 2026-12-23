#!/usr/bin/env python3
"""Off-screen renderer for the live preview on Settings > Dashboard (pages_dashboard.py).

Settings starts this as a child process while its Dashboard page is shown. It runs the real
dashboard window (taskbar/dashboard.py) on a private Xvfb display, so nothing appears on the
desktop, and answers render requests with a PNG plus where each setting's part of the dashboard
sits in it.

    stdin   one JSON object per line: {"seq": n, "config": {...}, "page": "overview",
            "view": "system" | "claude" | "apps"}
    stdout  one JSON object per line: {"seq": n, "ok": true, "png": path, "size": [w, h],
            "page": ..., "view": ..., "bounds": {setting_id: [x, y, w, h] | null}}
            null = that part is hidden (its section is switched off, or on another view).
    EOF on stdin, or Settings exiting, ends it (and its Xvfb, and its sandbox).

Sandboxed on purpose: XDG_DATA_HOME, XDG_STATE_HOME, XDG_RUNTIME_DIR, XDG_CACHE_HOME and
DASHBOARD_CONFIG are all replaced (unconditionally: XDG_DATA_HOME is already set in this
session) by a private directory holding *copies* of the task store, the Claude usage cache and
dashboard.json. So the preview shows your real tasks, and anything the dashboard writes (the
page it is on, a Pomodoro phase change) lands in the copy. Hyprland is unreachable (no
HYPRLAND_INSTANCE_SIGNATURE, and the runtime dir is the sandbox's), Pomodoro notifications are
stubbed out, and the app id is not the dashboard's, so the live dashboard is never driven.

AREAS is plain data (no GTK) so Settings can import it to know which page and view a setting
belongs to; tests/test_dash_layers.py checks it covers every Dashboard setting.
"""
from __future__ import annotations

import ctypes
import glob
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TASKBAR = os.path.join(os.path.dirname(HERE), "taskbar")
SIZE = (1920, 1032)            # the dashboard on a 1080p screen with the bar showing
PREFIX = "cp-dash-preview-"

# setting id -> (dashboard page, SYSTEM/CLAUDE/APPS view or None, Overview widget attributes).
# "*" = the whole window: settings that change every page, not one part.
WHOLE = ("overview", None, ("*",))
AREAS = {
    "dash_autostart": WHOLE, "dash_page": WHOLE, "dash_anim": WHOLE,
    "dash_text": WHOLE, "dash_density": WHOLE,
    "dash_top_size": WHOLE, "dash_split_sides": WHOLE,
    # Personal performance, left column, top to bottom
    "show_focus_rings": ("overview", None, ("focus", "focus_legend")),
    "show_consistency": ("overview", None, ("cal_col",)),
    "dash_cal_weeks": ("overview", None, ("cal_col",)),
    "show_task_progress": ("overview", None, ("progress",)),
    "show_tasks": ("overview", None, ("work_col",)),
    "show_routine": ("overview", None, ("routine",)),
    "dash_routine_autotick": ("overview", None, ("routine",)),
    "show_notes": ("overview", None, ("notes",)),
    "dash_split_tasks": ("overview", None, ("cols",)),
    "show_focus_charts": ("overview", None, ("daily_col", "weekly_col")),
    "dash_focus_days": ("overview", None, ("daily_col",)),
    "dash_focus_weeks": ("overview", None, ("weekly_col",)),
    "dash_split_focus": ("overview", None, ("daily_col", "weekly_col")),
    "dash_focus_extra": ("overview", None, ("daily_col", "weekly_col")),
    # System health, right column
    "show_hw_rings": ("overview", None, ("row_s",)),
    "dash_temp_warn": ("overview", None, ("row_s", "status")),
    "dash_temp_crit": ("overview", None, ("row_s", "status")),
    "dash_use_warn": ("overview", None, ("row_s", "status")),
    "dash_use_crit": ("overview", None, ("row_s", "status")),
    "show_cpu": ("overview", "system", ("h_cpu",)),
    "show_network": ("overview", "system", ("h_net",)),
    "dash_interval": ("overview", "system", ("h_cpu", "h_net")),
    "dash_history": ("overview", "system", ("h_cpu", "h_net")),
    "show_fans": ("overview", "system", ("fans_col",)),
    "show_power": ("overview", "system", ("power_col",)),
    "show_claude_rings": ("overview", "claude", ("claude_row",)),
    "dash_claude_budget": ("overview", "claude", ("claude_row", "bars_col")),
    "show_claude_week": ("overview", "claude", ("bars_col",)),
    "show_claude_calendar": ("overview", "claude", ("heat_col",)),
    "show_apps": ("overview", "apps", ("apps_page",)),
    # Note graph page: the page itself
    "dash_graph_recent": ("graph", None, ("*",)),
    "dash_graph_stale": ("graph", None, ("*",)),
    "dash_ask_model": ("graph", None, ("*",)),
}


# ---------------------------------------------------------------------- sandbox
def _prctl_pdeathsig():
    """In a child about to exec: die with the parent (no orphaned Xvfb)."""
    try:
        ctypes.CDLL("libc.so.6").prctl(1, signal.SIGTERM)       # PR_SET_PDEATHSIG
    except (OSError, AttributeError):
        pass


def _sweep_stale(base: str) -> None:
    """Sandboxes left by a preview that was killed: the pid in the name is gone."""
    for d in glob.glob(os.path.join(base, PREFIX + "*")):
        try:
            pid = int(os.path.basename(d)[len(PREFIX):].split("-")[0])
        except ValueError:
            continue
        if pid != os.getpid() and not os.path.exists(f"/proc/{pid}"):
            shutil.rmtree(d, ignore_errors=True)


def make_sandbox() -> str:
    env = os.environ
    home = os.path.expanduser("~")
    real_data = os.path.join(env.get("XDG_DATA_HOME") or os.path.join(home, ".local/share"), "taskbar")
    real_state = os.path.join(env.get("XDG_STATE_HOME") or os.path.join(home, ".local/state"), "ai-usage")
    real_cfg = env.get("DASHBOARD_CONFIG") or os.path.join(TASKBAR, "dashboard.json")
    run = env.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    _sweep_stale(run)
    box = tempfile.mkdtemp(prefix=f"{PREFIX}{os.getpid()}-", dir=run)      # mode 0700
    paths = {"XDG_DATA_HOME": os.path.join(box, "data"), "XDG_STATE_HOME": os.path.join(box, "state"),
             "XDG_RUNTIME_DIR": os.path.join(box, "run"), "XDG_CACHE_HOME": os.path.join(box, "cache"),
             "DASHBOARD_CONFIG": os.path.join(box, "dashboard.json")}
    for key in ("XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR", "XDG_CACHE_HOME"):
        os.makedirs(paths[key], mode=0o700, exist_ok=True)
    for src_dir, dst_dir in ((real_data, os.path.join(paths["XDG_DATA_HOME"], "taskbar")),
                             (real_state, os.path.join(paths["XDG_STATE_HOME"], "ai-usage"))):
        os.makedirs(dst_dir, exist_ok=True)
        for f in glob.glob(os.path.join(src_dir, "*")):
            if os.path.isfile(f):
                shutil.copy2(f, dst_dir)
    if os.path.isfile(real_cfg):
        shutil.copy2(real_cfg, paths["DASHBOARD_CONFIG"])
    env.update(paths)
    # every path the dashboard can write to must now be inside the sandbox
    real_box = os.path.realpath(box)
    for key, p in paths.items():
        if not os.path.realpath(env[key]).startswith(real_box + os.sep):
            raise SystemExit(f"dash_preview: {key} is outside the sandbox, refusing to run")
    for p in (real_data, real_state, real_cfg):
        if os.path.realpath(p).startswith(real_box):
            raise SystemExit("dash_preview: a real path resolved into the sandbox, refusing to run")
    return box


def start_xvfb() -> subprocess.Popen:
    r, w = os.pipe()
    xvfb = subprocess.Popen(["Xvfb", "-displayfd", str(w), "-screen", "0",
                             f"{SIZE[0]}x{SIZE[1] + 48}x24", "-nolisten", "tcp", "-noreset"],
                            pass_fds=(w,), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            preexec_fn=_prctl_pdeathsig)
    os.close(w)
    num = b""
    while not num.endswith(b"\n"):
        chunk = os.read(r, 16)
        if not chunk:
            break
        num += chunk
    os.close(r)
    if not num.strip():
        xvfb.kill()
        raise SystemExit("dash_preview: Xvfb did not start")
    os.environ["DISPLAY"] = ":" + num.decode().strip()
    return xvfb


def isolate_env() -> None:
    for k in ("WAYLAND_DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE"):
        os.environ.pop(k, None)
    os.environ.update(GDK_BACKEND="x11", GSK_RENDERER="cairo", GTK_A11Y="none", NO_AT_BRIDGE="1",
                      GDK_DEBUG="no-portals", GSETTINGS_BACKEND="memory")


# ---------------------------------------------------------------------- renderer
def main() -> int:
    _prctl_pdeathsig()                       # Settings gone -> so are we
    box = make_sandbox()
    isolate_env()
    xvfb = start_xvfb()
    try:
        return run(box)
    finally:
        xvfb.terminate()
        try:
            xvfb.wait(timeout=3)
        except subprocess.TimeoutExpired:
            xvfb.kill()
        if os.path.basename(box).startswith(PREFIX):
            shutil.rmtree(box, ignore_errors=True)


def run(box: str) -> int:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Graphene", "1.0")
    from gi.repository import Gio, GLib, Graphene, Gtk

    Gtk.init()
    Gtk.Settings.get_default().set_property("gtk-enable-animations", False)
    sys.path.insert(0, TASKBAR)
    import pomodoro_core
    pomodoro_core.notify = lambda *_a, **_k: None          # the live Waybar timer notifies, not us
    import dashboard_config as DC
    import dashboard as D

    state = {"dash": None, "busy": False, "queue": [], "n": 0}

    def reply(obj):
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()

    def write_cfg(cfg: dict):
        cfg = dict(cfg, animations=False)    # a still must not catch a ring mid-sweep
        tmp = DC.PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)
        os.replace(tmp, DC.PATH)

    def bounds(dash, page, view):
        root = dash.get_child()
        out = {}
        for sid, (p, v, attrs) in AREAS.items():
            if p != page or (v is not None and v != view):
                out[sid] = None
                continue
            rects = []
            for a in attrs:
                w = root if a == "*" else getattr(dash.overview, a, None)
                if w is None or not w.get_mapped() or w.get_width() <= 1:
                    continue
                ok, r = w.compute_bounds(root)
                if ok and r.get_width() > 1 and r.get_height() > 1:
                    rects.append((r.get_x(), r.get_y(), r.get_x() + r.get_width(),
                                  r.get_y() + r.get_height()))
            if rects:
                x0 = min(r[0] for r in rects); y0 = min(r[1] for r in rects)
                x1 = max(r[2] for r in rects); y1 = max(r[3] for r in rects)
                out[sid] = [round(x0), round(y0), round(x1 - x0), round(y1 - y0)]
            else:
                out[sid] = None
        return out

    def snapshot(req):
        dash = state["dash"]
        root = dash.get_child()
        w, h = root.get_width(), root.get_height()
        snap = Gtk.Snapshot()
        dash.snapshot_child(root, snap)
        node = snap.to_node()
        if node is None:
            return None
        tex = dash.get_renderer().render_texture(node, Graphene.Rect().init(0, 0, w, h))
        state["n"] += 1
        path = os.path.join(box, f"shot-{state['n'] % 4}.png")    # a few, reused
        tex.save_to_png(path)
        page = dash.page
        view = dash.overview.analytics.get_visible_child_name() if page == "overview" else None
        return {"seq": req.get("seq"), "ok": True, "png": path, "size": [w, h], "page": page,
                "view": view, "bounds": bounds(dash, page, view)}

    def handle(req):
        dash = state["dash"]
        try:
            if "config" in req:
                write_cfg(req["config"])
                dash._cfg_stamp = DC.stamp()
                dash.apply_config(DC.load())
            page = req.get("page") or "overview"
            if page != dash.page:
                dash.goto(page)
            view = req.get("view")
            ov = dash.overview
            if page == "overview" and view and ov._view_tabs.get(view) is not None \
                    and ov._view_tabs[view].get_visible():
                ov._select_view(view, chosen=False)
            dash._render(force=True)
        except Exception as e:                                  # noqa: BLE001
            import traceback
            traceback.print_exc()
            reply({"seq": req.get("seq"), "ok": False, "error": f"{type(e).__name__}: {e}"})
            done()
            return
        # let layout and a few frames run (the Note graph needs longer: it scans and settles)
        tries = {"n": 0}
        wait = 1500 if page == "graph" else 350

        def shoot():
            out = None
            try:
                out = snapshot(req)
            except Exception as e:                              # noqa: BLE001
                import traceback
                traceback.print_exc()
                reply({"seq": req.get("seq"), "ok": False, "error": f"{type(e).__name__}: {e}"})
                done()
                return False
            if out is None and tries["n"] < 10:
                tries["n"] += 1
                return True
            reply(out or {"seq": req.get("seq"), "ok": False, "error": "nothing drawn yet"})
            done()
            return False
        GLib.timeout_add(wait, shoot)

    def done():
        state["busy"] = False
        if state["queue"]:
            nxt = state["queue"].pop()          # only the newest request matters
            state["queue"].clear()
            state["busy"] = True
            handle(nxt)

    def on_stdin(_fd, cond):
        if cond & GLib.IOCondition.IN:
            line = sys.stdin.readline()
            if line:
                try:
                    req = json.loads(line)
                except ValueError:
                    return True
                if state["dash"] is None or state["busy"]:
                    state["queue"].append(req)
                else:
                    state["busy"] = True
                    handle(req)
                return True
        app.quit()                               # EOF / hang-up: Settings is done with us
        return False

    app = Gtk.Application(application_id="dev.controlpanel.DashPreview",
                          flags=Gio.ApplicationFlags.NON_UNIQUE)
    assert app.get_application_id() != "dev.taskbar.Dashboard"

    def activate(_a):
        cfg = DC.load()
        cfg["animations"] = False
        dash = D.Dashboard(app, "overview", cfg)
        dash.set_default_size(*SIZE)
        dash.present()
        state["dash"] = dash
        app.hold()
        GLib.io_add_watch(sys.stdin.fileno(), GLib.PRIORITY_DEFAULT,
                          GLib.IOCondition.IN | GLib.IOCondition.HUP, on_stdin)

        def first():
            reply({"ready": True})
            if state["queue"] and not state["busy"]:
                done()
            return False
        GLib.timeout_add(300, first)

    app.connect("activate", activate)
    return app.run([sys.argv[0]])


if __name__ == "__main__":
    sys.exit(main())
