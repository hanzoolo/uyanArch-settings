"""The Application Manager's data layer: no GTK in here.

    catalog.py    one record per installed application, across every source
    flatpak.py    libflatpak: installed refs, uninstall preview, what would become unused
    others.py     AppImages and tools installed outside any package manager
    storage.py    size model with accuracy labels; config / data / cache association
    removal.py    uninstall plans, re-verification, execution through a replaceable Runner
    terminate.py  graceful and forced stop, guarded against PID reuse and critical processes
    aur.py        opt-in AUR lookup (the only module that uses the network)

Process attribution lives in ../procs.py. Everything is checkable from a shell:
`python3 -m sysadmin apps | app | storage | rmplan | procs` (see ../__main__.py).
"""
