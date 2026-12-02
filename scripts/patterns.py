"""The pattern book (docs/PATTERNS.md) from the command line.

    python -m scripts.patterns                    # every idiom: name, principle
    python -m scripts.patterns <name>             # one entry
    python -m scripts.patterns --for <spec>       # the spec's one-job blocks, with idioms that give each a second job
    python -m scripts.patterns --score <spec>...  # jobs per block, job kinds per block, idle share, fill
    python -m scripts.patterns --check            # each entry's key block still does the jobs it claims (redsim)

`--for` and `--score` run the spec's tests on the simulator through scripts.duty, so they
refuse what it refuses. Kinds are duty's jobs with targets ignored: a block powering five
pistons has one kind.
"""

import argparse
import re
import sys
from pathlib import Path

BOOK = Path(__file__).resolve().parent.parent / "docs" / "PATTERNS.md"
FIELD = re.compile(r"^\*\*([^*]+):\*\* ?(.*)$")


def entries() -> list[dict]:
    """Each `### name` section under "## The idioms": its fields (joined lines) and whole text."""
    out, cur, field = [], None, None
    for line in BOOK.read_text().split("## The idioms", 1)[1].splitlines():
        if line.startswith("### "):
            cur = {"name": line[4:].strip(), "text": [], "fields": {}}
            out.append(cur)
            field = None
            continue
        if cur is None:
            continue
        cur["text"].append(line)
        m = FIELD.match(line)
        if m:
            field = m[1].lower()
            cur["fields"][field] = m[2]
        elif field and line.strip() and not line.startswith(("!", "`", " ", "$")):
            cur["fields"][field] += " " + line.strip()
        else:
            field = None
    for e in out:
        m = re.search(r"`(\w+)`, key block `([-\d,]+)` \((\w+)\): (.*)", e["fields"].get("spec", ""))
        e["spec"], e["key"], e["block"], e["claims"] = (
            (m[1], tuple(int(v) for v in m[2].split(",")), m[3], [w.strip() for w in m[4].split(",")]) if m
            else (None, None, None, []))
        e["second"] = [w.strip() for w in e["fields"].get("second job for", "").split(",") if w.strip()]
    return out


def duty_of(name: str) -> dict:
    from redstone import causes
    from scripts.duty import duties, simulated
    spec = causes.find_spec(name)
    return duties(spec, simulated(spec))


def kinds(row: dict) -> set:
    return {j["job"] for j in row["jobs"]}


def score(d: dict) -> dict:
    rows = d["blocks"]
    n = len(rows) or 1
    k = [len(kinds(r)) for r in rows]
    box = 1
    for a in range(3):
        v = [r["pos"][a] for r in rows] or [0]
        box *= max(v) - min(v) + 1
    return {"blocks": len(rows), "jobs": sum(r["count"] for r in rows) / n, "kinds": sum(k) / n,
            "multi": sum(x >= 2 for x in k) / n, "idle": sum(x == 0 for x in k) / n, "fill": len(rows) / box}


def check() -> list[str]:
    """What is wrong with the book: an entry whose spec is gone or whose key block lost a claimed job."""
    from redstone import library
    bad = []
    for e in entries():
        for cited in re.findall(r"`(\w+)`", e["fields"].get("rests on", "")):
            try:
                library.path_of(cited)
            except LookupError:
                bad.append(f"{e['name']}: rests on {cited}, which is not a spec")
        if not e["spec"]:
            bad.append(f"{e['name']}: no '**Spec:** `name`, key block `x,y,z` (block): jobs' line")
            continue
        if e["claims"] == ["server only"]:
            try:
                library.path_of(e["spec"])
            except LookupError:
                bad.append(f"{e['name']}: no spec {e['spec']}")
            continue
        d = duty_of(e["spec"])
        failed = [f"{t}: {r}" for t, r in d["tests"].items() if r != "passed"]
        row = next((r for r in d["blocks"] if tuple(r["pos"]) == e["key"]), None)
        if failed:
            bad.append(f"{e['name']}: {'; '.join(failed)}")
        elif row is None or row["block"] != e["block"]:
            bad.append(f"{e['name']}: no {e['block']} at {e['key']} in {e['spec']}")
        elif not set(e["claims"]) <= kinds(row):
            bad.append(f"{e['name']}: {e['block']} at {e['key']} does {sorted(kinds(row))}, the book says {e['claims']}")
    return bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m scripts.patterns", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name", nargs="?")
    ap.add_argument("--for", dest="spec", metavar="SPEC")
    ap.add_argument("--score", nargs="+", metavar="SPEC")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    book = entries()
    if a.check:
        bad = check()
        print("\n".join(bad) if bad else f"{len(book)} entries hold")
        return 1 if bad else 0
    if a.score:
        print(f"{'spec':40} {'blocks':>6} {'jobs/blk':>8} {'kinds/blk':>9} {'2+ kinds':>8} {'idle':>5} {'fill':>5}")
        for name in a.score:
            try:
                d = duty_of(name)
            except SystemExit as e:
                print(f"{Path(name).name.split('.')[0]:40} not simulated: {str(e)[-90:]}")
                continue
            s = score(d)
            print(f"{d['spec']:40} {s['blocks']:6} {s['jobs']:8.2f} {s['kinds']:9.2f} {s['multi']:8.0%} "
                  f"{s['idle']:5.0%} {s['fill']:5.0%}")
        return 0
    if a.spec:
        from redstone.causes import at
        d = duty_of(a.spec)
        s = score(d)
        print(f"{d['spec']}: {s['blocks']} blocks, {s['kinds']:.2f} job kinds per block, {s['multi']:.0%} with 2 or more, "
              f"{s['idle']:.0%} idle, fill {s['fill']:.0%}")
        groups: dict[str, list] = {}
        for r in d["blocks"]:
            if len(kinds(r)) == 1:
                groups.setdefault(next(iter(kinds(r))), []).append(r)
        if not groups:
            print("no one-job blocks")
        for job, rows in sorted(groups.items(), key=lambda kv: -len(kv[1])):
            cells = ", ".join(f"{r['block']} {at(r['pos'])}" for r in rows[:8]) + (f", ... {len(rows) - 8} more" if len(rows) > 8 else "")
            print(f"\n{len(rows)} block(s) that only '{job}': {cells}")
            fits = [e for e in book if job in e["second"]]
            for e in fits:
                print(f"  {e['name']}: {e['fields'].get('merges', '')}")
            if not fits:
                print("  no idiom in the book yet")
        idle = [r for r in d["blocks"] if not r["jobs"]]
        if idle:
            print(f"\n{len(idle)} idle block(s) (no job in these tests): remove them, or give them one")
        return 0
    if a.name:
        e = next((e for e in book if e["name"] == a.name or e["spec"] == a.name), None)
        if e is None:
            print(f"no idiom {a.name!r}; the book has: " + ", ".join(e["name"] for e in book))
            return 2
        print(f"### {e['name']}\n" + "\n".join(e["text"]).rstrip())
        return 0
    for e in book:
        print(f"{e['name']}\n    {e['fields'].get('principle', '')}\n    merges: {e['fields'].get('merges', '')}"
              f"\n    spec: {e['spec']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
