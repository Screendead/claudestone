"""M0 gate: predict which piston wins in library/mechanics/dust_update_order_locational.

A minimal model of exactly what that spec exercises, ported from the 26.3 decompile
(~/development/redstone-ai-tools/mc-src-26.3): CollectingNeighborUpdater (stack + per-layer
list), the legacy DefaultRedstoneWireEvaluator (HashSet of the wire and its 6 neighbours),
RedstoneWireBlock signal rules, SignalGetter, PistonBaseBlock.checkIfExtend and the FIFO
block-event queue. Shape updates are not modelled: in this build they change no power.

    python m0_locational.py [spec.yaml]
"""

import sys
from pathlib import Path

import yaml

from javahash import hashset_order

SPEC = Path.home() / "development/redstone-ai/library/mechanics/dust_update_order_locational.redstone.yaml"
D, U, N, S, W, E = "D", "U", "N", "S", "W", "E"
VEC = {D: (0, -1, 0), U: (0, 1, 0), N: (0, 0, -1), S: (0, 0, 1), W: (-1, 0, 0), E: (1, 0, 0)}
OPP = {D: U, U: D, N: S, S: N, W: E, E: W}
VALUES = [D, U, N, S, W, E]          # Direction.values()
UPDATE_ORDER = [W, E, D, U, N, S]    # NeighborUpdater.UPDATE_ORDER
HORIZONTAL = [N, E, S, W]            # Direction.Plane.HORIZONTAL


def rel(p, d, n=1):
    v = VEC[d]
    return (p[0] + v[0] * n, p[1] + v[1] * n, p[2] + v[2] * n)


class World:
    def __init__(self, blocks):
        self.b = dict(blocks)  # pos -> dict(kind=..., power=, facing=, extended=)
        self.should_signal = True
        self.stack, self.added, self.count = [], [], 0
        self.events = []  # FIFO, deduped
        self.log = []

    def get(self, p):
        return self.b.get(p, {"kind": "air"})

    def conductor(self, p):
        return self.get(p)["kind"] in ("stone", "rblock_ground")

    # --- SignalGetter ---
    def own_signal(self, p, d):  # BlockState.getSignal(level, p, d)
        s = self.get(p)
        if s["kind"] == "rblock":
            return 15
        if s["kind"] == "dust":
            if not self.should_signal or d == D:
                return 0
            pw = s["power"]
            if pw == 0:
                return 0
            return pw if d == U or self.dust_connected(p, OPP[d]) else 0
        return 0

    def direct_signal(self, p, d):  # BlockState.getDirectSignal
        s = self.get(p)
        if s["kind"] == "dust":
            return self.own_signal(p, d) if self.should_signal else 0
        return 0

    def direct_signal_to(self, p):
        best = 0
        for d in [D, U, N, S, W, E]:
            best = max(best, self.direct_signal(rel(p, d), d))
            if best >= 15:
                return best
        return best

    def signal(self, p, d):  # SignalGetter.getSignal(pos, direction)
        sig = self.own_signal(p, d)
        return max(sig, self.direct_signal_to(p)) if self.conductor(p) else sig

    def best_neighbor_signal(self, p):
        best = 0
        for d in VALUES:
            s = self.signal(rel(p, d), d)
            if s >= 15:
                return 15
            best = max(best, s)
        return best

    # --- RedstoneWireBlock connection shape (fresh, as getSignal computes it) ---
    def connects_to(self, p):
        return self.get(p)["kind"] in ("dust", "rblock")

    def connecting_side(self, p, d):
        r = rel(p, d)
        can_up = not self.conductor(rel(p, U))
        if can_up and self.conductor(r) and self.get(rel(r, U))["kind"] == "dust":
            return True
        return self.connects_to(r) or (not self.conductor(r) and self.get(rel(r, D))["kind"] == "dust")

    def dust_connected(self, p, d):
        sides = {h: self.connecting_side(p, h) for h in HORIZONTAL}
        if not any(sides.values()):
            return False  # a dot (placed by command, never reshaped) stays a dot
        ns, ew = not (sides[N] or sides[S]), not (sides[E] or sides[W])
        if ns:
            sides[W] = sides[E] = True
        if ew:
            sides[N] = sides[S] = True
        return sides[d]

    # --- DefaultRedstoneWireEvaluator ---
    def incoming_wire(self, p):
        w = 0
        for d in HORIZONTAL:
            n = rel(p, d)
            ns = self.get(n)
            w = max(w, ns.get("power", 0) if ns["kind"] == "dust" else 0)
            if self.conductor(n) and not self.conductor(rel(p, U)):
                a = self.get(rel(n, U))
                w = max(w, a["power"] if a["kind"] == "dust" else 0)
            elif not self.conductor(n):
                b = self.get(rel(n, D))
                w = max(w, b["power"] if b["kind"] == "dust" else 0)
        return max(0, w - 1)

    def dust_update(self, p):
        self.should_signal = False
        block = self.best_neighbor_signal(p)
        self.should_signal = True
        target = block if block == 15 else max(block, self.incoming_wire(p))
        s = self.b[p]
        if s["power"] != target:
            s["power"] = target
            self.log.append(("dust", p, target))
            for q in hashset_order([p] + [rel(p, d) for d in VALUES]):
                self.update_neighbors_at(q)

    # --- PistonBaseBlock ---
    def piston_signal(self, p, facing):
        if any(d != facing and self.signal(rel(p, d), d) > 0 for d in VALUES):
            return True
        if self.signal(p, D) > 0:
            return True
        a = rel(p, U)
        return any(d != D and self.signal(rel(a, d), d) > 0 for d in VALUES)

    def piston_changed(self, p):
        s = self.b[p]
        if self.piston_signal(p, s["facing"]) and not s["extended"]:
            ev = (p, 0)
            if ev not in self.events:
                self.events.append(ev)
                self.log.append(("event", p))

    def neighbor_changed(self, p):
        k = self.get(p)["kind"]
        if k == "dust":
            self.dust_update(p)
        elif k == "piston":
            self.piston_changed(p)

    # --- CollectingNeighborUpdater ---
    def update_neighbors_at(self, p):
        self.add_and_run(["multi", p, 0])

    def add_and_run(self, upd):
        running = self.count > 0
        self.count += 1
        if running:
            self.added.append(upd)
        else:
            self.stack.append(upd)
            try:
                while self.stack or self.added:
                    self.stack.extend(reversed(self.added))
                    self.added.clear()
                    nxt = self.stack[-1]
                    while not self.added:
                        d = UPDATE_ORDER[nxt[2]]
                        nxt[2] += 1
                        self.neighbor_changed(rel(nxt[1], d))
                        if nxt[2] >= len(UPDATE_ORDER):
                            self.stack.pop()
                            break
            finally:
                self.stack.clear()
                self.added.clear()
                self.count = 0


def load(spec_path, origin):
    spec = yaml.safe_load(Path(spec_path).read_text())
    pal = spec["palette"]
    blocks, inputs = {}, {}
    for y, grid in spec["layers"].items():
        for z, row in enumerate(grid.rstrip("\n").split("\n")):
            for x, ch in enumerate(row):
                g = pal[ch]
                p = (origin[0] + x, origin[1] + int(y), origin[2] + z)
                if isinstance(g, dict):
                    inputs[g["input"]] = p
                    continue
                name, _, props = g.partition("[")
                props = dict(kv.split("=") for kv in props.rstrip("]").split(",")) if props else {}
                if name in ("smooth_stone", "stone", "cobblestone"):
                    blocks[p] = {"kind": "stone", "name": name}
                elif name == "redstone_wire":
                    blocks[p] = {"kind": "dust", "power": 0}
                elif name == "piston":
                    blocks[p] = {"kind": "piston", "facing": props["facing"][0].upper(), "extended": False}
                elif name == "repeater":
                    blocks[p] = {"kind": "repeater"}
                elif name != "air":
                    raise ValueError(name)
    return spec, blocks, inputs


def predict(spec_path, origin, test):
    """The piston whose block event runs first, as a build-relative position."""
    spec, blocks, inputs = load(spec_path, origin)
    world = World(blocks)
    drive = next(s["drive"] for s in test["steps"] if "drive" in s)
    (name, _), = drive.items()
    p = inputs[name]
    world.b[p] = {"kind": "rblock"}
    world.update_neighbors_at(p)  # SetBlockCommand -> updateNeighboursOnBlockSet
    first = world.events[0][0] if world.events else None
    return tuple(a - o for a, o in zip(first, origin)) if first else None, world


def expected(test):
    """From the spec's checks: the piston that must end extended."""
    for s in test["steps"]:
        c = s.get("check", "")
        if "extended=true" in c:
            x, y, z = (int(t.lstrip("~") or 0) for t in c.split()[2:5])
            return (x, y, z)


# Observed runs: plot origin -> {test name prefix: whether the spec's named piston won}.
# main, 2026-11-21 on sat3 (server/watch/events.jsonl): all passed. The mux plot, which stood
# at (240, 56, -96) on 2026-09-30 (redstone/plots.py at a2e4fb3..e774e7f), 20:31 run
# (traces/dust_update_order_locational, server/showroom.log): the four rotations failed, far0 passed.
# mechanics_4 (370, 56, -270), 2026-12-01 on dsat2: predicted blind (py/predictions/mechanics_4.txt,
# committed before the run), then run: d0 and d90 failed, the rest passed (py/runs/).
OBSERVED = {(128, 56, 128): {"d0:": True, "d90:": True, "d180:": True, "d270:": True, "far0:": True},
            (370, 56, -270): {"d0:": False, "d90:": False, "d180:": True, "d270:": True, "far0:": True},
            (240, 56, -96): {"d0:": False, "d90:": False, "d180:": False, "d270:": False, "far0:": True}}


def gate(path=SPEC) -> int:
    spec = yaml.safe_load(Path(path).read_text())
    bad = 0
    for origin, outcomes in OBSERVED.items():
        for t in spec["tests"]:
            want = next((v for k, v in outcomes.items() if t["name"].startswith(k)), None)
            if want is None:
                continue
            got, _ = predict(path, origin, t)
            ok = (got == expected(t)) == want
            bad += not ok
            print(f"{'ok  ' if ok else 'MISS'} {origin} {t['name'][:44]:44} first event {got}, observed "
                  f"{'named piston won' if want else 'other piston won'}")
    print("gate", "passed" if not bad else f"FAILED ({bad})")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(gate(*sys.argv[1:]))
