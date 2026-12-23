"""sysadmin — the read-only data layer behind the Software & System pages.

No GTK in here. Every function asks the real tool (pacman, pactree, systemctl, /proc,
pacman.log) and returns plain dicts/lists, so each can be checked from a shell:

    python3 -m sysadmin pkgs | pkg NAME | orphans | revdeps NAME | rmpreview NAME
                       | services [--user] | service NAME [--user] | procs | history
    python3 -m sysadmin apps [--kind K] [--source S] [--json] | app NAME [--json]
                       | storage [NAME] [--measure] | rmplan NAME [--json]
                       | cache [--refresh] | others
Reading never changes the system. The only changing calls are apps.removal.execute(),
apps.removal.trash_paths() and apps.terminate, which the CLI does not expose.
"""
