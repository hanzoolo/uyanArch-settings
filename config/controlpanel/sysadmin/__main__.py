import json
import sys

from . import history, packages, procs, services


def _flag(a, name):
    if name in a:
        i = a.index(name)
        v = a[i + 1] if i + 1 < len(a) else None
        del a[i:i + 2]
        return v
    return None


def _apps(c, a):
    """The Application Manager's read-only commands. Imported here so the older commands
    keep working without GObject."""
    from .apps import catalog, removal, storage
    as_json = "--json" in a
    measure = "--measure" in a
    a[:] = [x for x in a if x not in ("--json", "--measure")]
    kind, source = _flag(a, "--kind"), _flag(a, "--source")
    cat = catalog.get()
    if c == "apps":
        rows = [r for r in cat.records if (not kind or r["kind"] == kind) and (not source or r["source"] == source)]
        if as_json:
            print(json.dumps(rows, indent=1))
            return 0
        for r in rows:
            print(f'{r["name"][:34]:34} {r["kind"]:9} {r["source"]:8} {storage.show(r["size"]):>10} '
                  f'{r["size"]["kind"]:8} {r["id"]}')
        print(f"\n{len(rows)} shown. {json.dumps(cat.stats())}")
        if cat.errors:
            print("errors:", cat.errors)
        return 0
    rec = cat.find(a[0]) if a else None
    if c == "storage" and rec is None and not a:
        print(json.dumps(storage.totals(cat, measure=measure), indent=1))
        print(json.dumps(storage.cleanup_info(), indent=1))
        return 0
    if rec is None:
        print("no such application:", a[0] if a else "(none given)", file=sys.stderr)
        return 1
    if c == "app":
        print(json.dumps(rec, indent=1))
    elif c == "storage":
        b = storage.breakdown(rec, cat, measure=measure)
        if as_json:
            print(json.dumps(b, indent=1))
            return 0
        print(rec["name"], f'({rec["source_label"]})')
        for k in ("install", "config", "data", "cache"):
            print(f"  {k:8} {storage.show(b[k]):>12}  {storage.KIND_LABELS[b[k]['kind']]:16} {b[k]['note']}")
        if b["shared"]:
            s = b["shared"]
            print(f'  {s["label"]}: {len(s["items"])} (not counted above) {storage.show(s["size"])}')
        for x in b["candidates"]:
            print(f'    {x["category"]:6} {x["confidence"]:8} {x.get("size")} {x["path"]}')
    elif c == "rmplan":
        p = removal.plan(rec, cat)
        if as_json:
            print(json.dumps(p, indent=1))
            return 0
        print(f'{p["name"]}: via {p["via"]}, recover {storage.human(p["recover"])} ({p["recover_kind"]})')
        for r in p["removes"]:
            print(f'  remove {r["name"]} {r.get("version") or ""}  {storage.human(r.get("size"))}')
        for k in p["keeps"]:
            print(f'  keep   {k["name"]} ({k["why"]})')
        for u in p["unused_after"]:
            print(f'  would become unused: {u["name"]} {storage.human(u.get("size"))}')
        for b in p["blocked"]:
            print("  BLOCKED:", b)
        for x in p["concerns"]:
            print("  note:", x)
        if p.get("guidance"):
            print("  guidance:", p["guidance"])
    return 0


def main(argv):
    if not argv:
        print(__doc__ or "usage: python3 -m sysadmin <cmd>")
        return 2
    c, a = argv[0], argv[1:]
    user = "--user" in a
    a = [x for x in a if x != "--user"]
    if c == "pkgs":
        ps = packages.all_packages()
        o = set(packages.orphans())
        print(json.dumps({"total": len(ps), "explicit": sum(p["explicit"] for p in ps),
                          "deps": sum(not p["explicit"] for p in ps),
                          "foreign": sum(p["source"] != "repo" for p in ps),
                          "orphans": sorted(o)}, indent=1))
    elif c == "pkg":
        p = next((x for x in packages.all_packages() if x["name"] == a[0]), None)
        if p:
            p["protected"] = packages.protected_reason(a[0])
            p["came_with"] = history.came_with(a[0])
        print(json.dumps(p, indent=1))
    elif c == "orphans":
        print(json.dumps({"strict": packages.orphans(), "with_optional": packages.orphans(False)}))
    elif c == "revdeps":
        print(packages.why(a[0]))
    elif c == "rmpreview":
        print(json.dumps(packages.removal_preview(a[0], "--deps" in sys.argv), indent=1))
    elif c == "sources":
        print(json.dumps(packages.other_sources(), indent=1))
    elif c == "services":
        for u in services.list_services(user):
            if u["active"] != "inactive" or u["enabled"] not in ("static", "n/a", "disabled", "masked", "indirect", "alias"):
                print(f'{u["unit"]:42} {u["active"]:9} {u["enabled"]:9} {u["desc"]}')
    elif c == "service":
        print(json.dumps(services.explain(a[0], user), indent=1))
    elif c == "procs":
        for g in procs.snapshot():
            print(f'{g["name"][:30]:30} {g["state"]:12} {g["cpu"] or 0:6.1f}% '
                  f'{(g["memory"]["value"] or 0)/2**20:8.0f} MiB {g["memory"]["kind"]:7} n={g["count"]:<3}'
                  f'{"  [protected: " + g["protected"][:40] + "]" if g["protected"] else ""}')
    elif c in ("apps", "app", "storage", "rmplan"):
        return _apps(c, a)
    elif c == "cache":
        if "--refresh" in a:
            packages.invalidate()
            packages.index()
        print(json.dumps(packages.cache_info(), indent=1))
    elif c == "cleanup":                  # read-only: what Storage & cleanup offers, and its size
        from . import cleanup
        from .apps import storage
        rows = cleanup.measure_all(fresh="--measure" in a)
        if "--json" in a:
            print(json.dumps(rows, indent=1))
            return 0
        for m in rows:
            it = cleanup.BY_ID[m["id"]]
            n = "?" if m["bytes"] is None else storage.human(m["bytes"])
            note = f"  [close {m['busy']} first]" if m["busy"] else ("" if m["available"] else "  [not present]")
            print(f'{it["tier"]:10} {n:>10}  {it["title"]}{note}')
        print("\nnot offered:")
        for path, why in cleanup.NOT_OFFERED:
            print(f"  {path}: {why}")
    elif c == "others":
        from .apps import others
        print(json.dumps(others.discover(), indent=1))
    elif c == "history":
        for t in history.transactions(8):
            print(t["time"], t["cmd"][:70], f'({len(t["events"])} events)')
    else:
        print("unknown command", c)
        return 2
    return 0


sys.exit(main(sys.argv[1:]))
