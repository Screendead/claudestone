"""Design lab for a one-plane door drawn as a picture (tools/plane_door.py's format), on redsim.

    python sketches/door/v2/lab.py run PICTURE.txt             # unscripted: every piston event, ticks from each input edge
    python sketches/door/v2/lab.py probe PICTURE.txt SCHEDULE  # scripted: when an observer in each free cell would pulse
    python sketches/door/v2/lab.py seen PICTURE.txt SCHEDULE   # scripted: when each placed observer and note block is on

SCHEDULE is "x,y:t,t x,y:t+n ...": pulses of 2 gt (or n), piston cell in picture columns and rows (from the
bottom left), ticks after each input edge (the tick the fixture repeater flips). A piston another
one moves is named by the cell it fires from. `probe` places one observer at a time in each air
cell of the plane (the pistons are scripted, so it changes nothing) and prints when it turns on.
"""
import contextlib
import io
import os
import sys
import tempfile

sys.path.insert(0, os.getcwd())
from redstone import fileformat
from redstone import spec as spec_module
from scripts import timing
from tools import plane_door

OPS = 4          # open, close, open, close
SPAN = 70        # ticks run after each input edge
Y0 = 1           # plane_door builds picture row 0 at y=1


def parse(path):
    head, _, body = open(path).read().partition("\n\n")
    rows = [r for r in body.splitlines() if r.strip()]
    return head, rows


def spec_of(head, rows):
    with tempfile.TemporaryDirectory() as d:
        pic = os.path.join(d, "p.txt")
        open(pic, "w").write(head + "\n\n" + "\n".join(rows) + "\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            plane_door.main(pic)
        y = os.path.join(d, "p.redstone.yaml")
        open(y, "w").write(out.getvalue())
        return fileformat.load(y)


def schedule_of(text):
    out = []
    for word in text.split():
        cell, ticks = word.split(":")
        x, y = map(int, cell.split(","))
        for t in ticks.split(","):
            t, _, n = t.partition("+")
            out.append(((x, y + Y0, 1), int(t), int(n or 2)))
    return out


def play(spec, rel=None, watch=()):
    """Runs OPS input edges. Returns (events per op as (tick from edge, cell, kind), door state after
    each op, {cell: [ticks from edge at which it turned on] per op} for `watch`)."""
    size = tuple(max(a, b + 8) for a, b in zip(timing.MAIN.size if hasattr(timing, "MAIN") else (192, 24, 192), spec.build.bounds()[1]))
    rig = timing.TimingRig(spec, [] if rel is not None else None, size=size)
    d = spec.door
    rig.load(spec.build, probe=set(spec.named.values()), update=spec.update_pass)
    rig.step(spec_module.SETTLE)
    drive = spec.input_cells(d["input"])
    on, events, doors, seen = False, [], [], {p: [] for p in watch}
    for _ in range(OPS):
        on = not on
        for p in drive:
            rig.drive(p, on)
        edge = rig.run_.ticks + 2
        if rel is not None:
            evs = sorted([(edge + t, p, 0) for p, t, n in rel] + [(edge + t + n, p, 1) for p, t, n in rel], key=lambda e: e[0])
            rig.schedule[:] = [timing.Event(*e) for e in evs]
        n0 = len(rig.run_.events)
        was = {p: False for p in watch}
        marks = {p: [] for p in watch}
        for _ in range(SPAN):
            rig.tick1()
            for p in watch:
                now = "powered=true" in rig.sim.get(rig._at(p))
                if now and not was[p]:
                    marks[p].append(rig.run_.ticks - edge)
                was[p] = now
        for p in watch:
            seen[p].append(marks[p])
        events.append([(e.tick - edge, e.pos, e.kind) for e in rig.run_.events[n0:]])
        occ, closed = rig.run_.doorway[-1]
        doors.append("closed" if closed else "open" if not occ else f"{len(occ)} cells in the doorway")
    return events, doors, seen, rig


def show_events(events, doors):
    for k, (evs, door) in enumerate(zip(events, doors)):
        line = "  ".join(f"{t}:{'ERr'[kind]}@{x},{y - Y0}" for t, (x, y, _), kind in evs)
        print(f"{'open ' if k % 2 == 0 else 'close'} {k // 2 + 1} -> {door}: {line}")


def cmd_run(path):
    head, rows = parse(path)
    events, doors, _, _ = play(spec_of(head, rows))
    show_events(events, doors)
    want = ["open", "closed"] * (OPS // 2)
    print("PASS" if doors == want else "FAIL")
    return doors == want


def cmd_probe(path, sched):
    head, rows = parse(path)
    rel = schedule_of(sched)
    h = len(rows)
    for py in range(h - 1, -1, -1):
        for px, g in enumerate(rows[h - 1 - py]):
            if g != ".":
                continue
            found = []
            for face in "^v<>":
                new = list(rows)
                new[h - 1 - py] = new[h - 1 - py][:px] + face + new[h - 1 - py][px + 1:]
                cell = (px, py + Y0, 1)
                _, doors, seen, _ = play(spec_of(head, new), rel, [cell])
                if seen[cell][0] or seen[cell][1]:
                    found.append(f"{face} open {seen[cell][0]} close {seen[cell][1]}")
            if found:
                print(f"({px},{py}): " + "; ".join(found))


def cmd_seen(path, sched=None):
    head, rows = parse(path)
    h = len(rows)
    cells = [(px, h - 1 - r + Y0, 1) for r, row in enumerate(rows) for px, g in enumerate(row) if g in "^v<>INDK"]
    events, doors, seen, _ = play(spec_of(head, rows), schedule_of(sched) if sched else None, cells)
    show_events(events, doors)
    for (x, y, _), marks in sorted(seen.items(), key=lambda kv: (-kv[0][1], kv[0][0])):
        print(f"({x},{y - Y0}) {rows[h - 1 - (y - Y0)][x]}: open {marks[0]} close {marks[1]}" + ("" if marks[2:] == marks[:2] else f"  cycle 2: open {marks[2]} close {marks[3]}"))


if __name__ == "__main__":
    ok = {"run": cmd_run, "probe": cmd_probe, "seen": cmd_seen}[sys.argv[1]](*sys.argv[2:])
    sys.exit(0 if ok in (None, True) else 1)
