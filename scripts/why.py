"""Why does a cell have this state? Cause chains from the simulator's causal log.

    python -m scripts.why <spec> [<test>] "why is out on at t32"
    python -m scripts.why <spec> <test> --cell x,y,z|<name> [--tick T]      # why it is so at T
    python -m scripts.why <spec> <test> --cell <name> --why-not [--tick T]  # why it did not change
    python -m scripts.why <spec> <test> --first-diff <other spec> [--other-test NAME]
    options: --depth N (state changes shown, default 8), --full (no cap), --list (every change of the cell)

The test runs on redsim (seconds), never on a server; a spec the simulator does not model
(levers, buttons, entities, door probes) is refused with the reason. Coordinates are the spec's
own; `tN` is the test's tick, as in its trace (steps start after the settle, 20 ticks unless
the test says); placement is the build being placed.
"""

import argparse
import re
import sys

from redstone import causes
from redstone.causes import at, change, short, tick_text


def parse_cell(spec, text: str):
    if re.fullmatch(r"-?\d+,-?\d+,-?\d+", text):
        return tuple(int(v) for v in text.split(","))
    if text in spec.inputs:
        return tuple(spec.inputs[text])
    if text in spec.named:
        return tuple(spec.named[text])
    names = sorted({*spec.inputs, *spec.named})
    raise SystemExit(f"no cell {text!r} in {spec.name}; named cells: {', '.join(names)}")


def parse_question(spec, q: str):
    """(cell, tick, why_not) from a sentence: a cell name or x,y,z, 't12' or 'tick 12', and
    'not', "n't" or 'never' for a why-not."""
    cell = tick = None
    m = re.search(r"(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)", q)
    if m:
        cell = tuple(int(v) for v in m.groups())
        q = q[:m.start()] + q[m.end():]
    m = re.search(r"\b(?:t|tick\s*)(\d+)\b", q)
    if m:
        tick = int(m.group(1))
    if cell is None:
        words = re.findall(r"[A-Za-z_][\w]*", q)
        for w in words:
            if w in spec.inputs or w in spec.named:
                cell = parse_cell(spec, w)
                break
    if cell is None:
        names = sorted({*spec.inputs, *spec.named})
        raise SystemExit(f"which cell? name one of {', '.join(names)} or give x,y,z")
    why_not = bool(re.search(r"\bnot\b|n't\b|\bnever\b|\bfail", q))
    return cell, tick, why_not


def end_tick(log) -> int:
    return max((e.tick for e in log.events), default=0)


def why(log, cell, tick, depth) -> list[str]:
    t = end_tick(log) if tick is None else tick
    e = log.last_change(cell, t)
    head = f"{log.spec.name}::{log.test['name']} ({log.result}), {short(log.state_at(cell, t))} {at(cell)} at {tick_text(t)}: {log.state_at(cell, t)}"
    if e is None:
        return [head, "  never set: nothing is there in the build"]
    lines = [head]
    if e.tick < t:
        lines.append(f"  unchanged since {tick_text(e.tick)}; that change:")
    lines += ["  " + line for line in causes.render(log, causes.chain(log, e), depth)]
    return lines


def why_not(spec, test, cell, tick, depth) -> list[str]:
    """Whether it was powered, updated, refused, and when, tick by tick."""
    samples = {}

    def sample(sim, t):
        return [(s, v, p, n) for s, v, p, n in sim.power_sources(tuple(o + c for o, c in zip(origin, cell)))]

    plot = (causes.plot_for(spec.path) if spec.path else None) or causes.MAIN
    origin = plot.origin
    log = causes.run(spec, test, full=True, on_tick=sample)
    samples = log.samples
    last = end_tick(log) if tick is None else tick
    state = log.state_at(cell, last)
    lines = [f"{spec.name}::{test['name']} ({log.result}), {short(state)} {at(cell)} up to {tick_text(last)}: {state}"]
    changes = [e for e in log.changes(cell) if 0 <= e.tick <= last]
    if changes:
        lines.append("  it did change: " + "; ".join(f"{change(e.old, e.new)} at {tick_text(e.tick)}" for e in changes))
    powered = sorted(t for t, s in samples.items() if s and t <= last)
    updates = [e for e in log.events if e.kind in "NU" and e.pos == cell and 0 <= e.tick <= last]
    refused = [e for e in log.events if e.kind == "X" and e.pos == cell and e.tick <= last]
    for x in refused:
        what = short(log.state_at(x.other, x.tick))
        lines.append(f"  {tick_text(x.tick)}: piston refused, {x.text} at {what} {at(x.other)}")
        lines += ["    " + line for line in causes.render(log, causes.chain(log, x), depth, power=False)[1:]]
    if not powered:
        lines.append(f"  never powered up to {tick_text(last)}; it heard {len(updates)} update(s)")
        near = []
        for d in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)):
            n = tuple(c + o for c, o in zip(cell, d))
            st = log.state_at(n, last)
            ch = [e for e in log.changes(n) if 0 <= e.tick <= last]
            if short(st) != "air":
                near.append(f"{short(st)} {at(n)}" + (f" (changed {len(ch)}x, last {tick_text(ch[-1].tick)})" if ch else " (static)"))
        lines.append("  neighbours: " + ("; ".join(near) or "none"))
        return lines
    spans = []
    for t in powered:
        if spans and spans[-1][1] == t - 1:
            spans[-1][1] = t
        else:
            spans.append([t, t])
    lines.append("  powered at " + ", ".join(tick_text(a) + (f"..{tick_text(b)}" if b != a else "") for a, b in spans))
    t0 = spans[-1][0]
    local = log.local
    for s, v, p, n in samples[t0]:
        via = f" through {at(local(v))}" if v != s else ""
        lines.append(f"    at {tick_text(t0)}: {short(log.state_at(local(s), t0))} {at(local(s))} ({p}{via}, {n})")
    heard = [e for e in updates if e.tick >= t0]
    if not changes or changes[-1].tick < t0:
        if not heard and not refused:
            qc = all(p == "qc" for _, _, p, _ in samples[t0])
            lines.append(f"  no update reached it after the power came at {tick_text(t0)}"
                         + (": powered only by quasi-connectivity, which needs an update to act (a BUD)" if qc else ""))
        elif heard and not refused:
            lines.append(f"  it heard {len(heard)} update(s) from {tick_text(heard[0].tick)} and did not change: "
                         "the block's own rule kept it (a locked repeater, a pending tick, a burnt-out torch)")
    return lines


def first_diff(a_spec, a_test, b_spec, b_test, depth) -> list[str]:
    logs = [causes.run(a_spec, a_test), causes.run(b_spec, b_test)]
    by_tick = []
    for log in logs:
        d = {}
        for e in log.changes():
            if e.tick >= 0:
                d.setdefault(e.tick, {})[e.pos] = e
        by_tick.append(d)
    ticks = sorted(set(by_tick[0]) | set(by_tick[1]))
    head = [f"A {a_spec.name}::{a_test['name']} ({logs[0].result})", f"B {b_spec.name}::{b_test['name']} ({logs[1].result})"]
    for t in ticks:
        a, b = by_tick[0].get(t, {}), by_tick[1].get(t, {})
        diff = sorted(p for p in set(a) | set(b) if (a.get(p) and a[p].new) != (b.get(p) and b[p].new))
        if not diff:
            continue
        lines = head + [f"first divergence at {tick_text(t)}: {len(diff)} cell(s) changed differently"]
        for p in diff[:3]:
            for side, log, ev in (("A", logs[0], a.get(p)), ("B", logs[1], b.get(p))):
                if ev is None:
                    lines.append(f"  {side}: {short(log.state_at(p, t))} {at(p)} did not change (stays {log.state_at(p, t)})")
                    pending = [e for e in log.events if e.kind == "P" and e.pos == p and e.tick <= t
                               and not any(x.kind == "S" and x.parent == e.i and x.tick <= t for x in log.events)]
                    for e in pending:
                        lines.append(f"     a tick is pending: queued {tick_text(e.tick)}, delay {e.text.split()[1]}")
                    continue
                lines.append(f"  {side}:")
                lines += ["    " + line for line in causes.render(log, causes.chain(log, ev), depth)]
        if len(diff) > 3:
            lines.append(f"  and {len(diff) - 3} more: " + " ".join(at(p) for p in diff[3:12]))
        return lines
    return head + ["no divergence: every cell changed the same way on every tick"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m scripts.why", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("spec")
    ap.add_argument("test", nargs="?")
    ap.add_argument("question", nargs="?")
    ap.add_argument("--cell")
    ap.add_argument("--tick", type=int)
    ap.add_argument("--why-not", action="store_true")
    ap.add_argument("--first-diff", metavar="SPEC")
    ap.add_argument("--other-test")
    ap.add_argument("--depth", type=int, default=8)
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--list", action="store_true", help="every change of the cell, one line each")
    args = ap.parse_args(argv)
    spec = causes.find_spec(args.spec)
    if args.test is not None and args.question is None and args.test not in {t["name"] for t in spec.tests}:
        args.test, args.question = None, args.test  # `why <spec> "<question>"`: the first test
    test = causes.pick_test(spec, args.test)
    depth = None if args.full else args.depth
    if args.first_diff:
        other = causes.find_spec(args.first_diff)
        out = first_diff(spec, test, other, causes.pick_test(other, args.other_test or test["name"]), depth)
    else:
        if args.cell:
            cell, tick, wn = parse_cell(spec, args.cell), args.tick, args.why_not
        elif args.question:
            cell, tick, wn = parse_question(spec, args.question)
            tick = args.tick if args.tick is not None else tick
            wn = wn or args.why_not
        else:
            ap.error("give a question, --cell or --first-diff")
        if wn:
            out = why_not(spec, test, cell, tick, depth)
        elif args.list:
            log = causes.run(spec, test)
            out = [f"{e.tick:>4} {change(e.old, e.new)}" for e in log.changes(cell)]
        else:
            out = why(causes.run(spec, test), cell, tick, depth)
    print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
