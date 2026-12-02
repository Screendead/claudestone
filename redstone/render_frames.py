"""Frames of a test for redstone.render: from a recorded trace (static blocks, signal levels per
recorded tick) or from a redsim run (every block state each tick, so moving pistons and dust
strength are the simulator's own).

A frame is (tick, event, World). Only ticks where something changed are kept."""

import json
import re
import sys
import tempfile
from pathlib import Path

from redstone import fileformat
from redstone.harness import ANALOG, BOOL, INVERTED, parse_state, signal
from redstone.render import World, world_of_spec
from redstone.spec import TRACE_DIR

REPO = Path(__file__).resolve().parent.parent
FACING_NAMES = {0: "down", 1: "up", 2: "north", 3: "south", 4: "west", 5: "east"}


def with_signal(state: str, value: int) -> str:
    """The state with the property that says whether it carries signal set to `value`."""
    prop, kind = signal(state)
    block, props = parse_state(state)
    props = dict(props)
    props[prop] = str(value) if kind == ANALOG else ("true" if (value > 0) == (kind == BOOL) else "false")
    return block + "[" + ",".join(f"{k}={v}" for k, v in props.items()) + "]"


def trace_frames(spec, test: str):
    path = TRACE_DIR / spec.name / f"{test}.json"
    if not path.exists():
        raise SystemExit(f"no trace for {spec.name} / {test!r}: run python -m scripts.try {spec.name} --trace, or pass --sim")
    data = json.loads(path.read_text())
    base = world_of_spec(spec)
    sparse = data.get("sparse")
    watch = set(spec.named.values()) if sparse else None
    drive: dict[str, int] = {}
    out, prev = [], None
    for f in data["frames"]:
        if f["event"].startswith("drive"):
            for n, v in re.findall(r"(\w+)=([01])", f["event"]):
                drive[n] = int(v)
        values = {tuple(map(int, k.split(","))): v for k, v in f["signals"].items()}
        states = dict(base.states)
        for pos, st in base.states.items():
            if signal(st) and (watch is None or pos in watch):
                states[pos] = with_signal(st, values.get(pos, 0))
        on = {p for p, n in base.inputs.items() if drive.get(n)}
        key = (tuple(sorted(states.items())), tuple(sorted(on)))
        if key != prev:
            out.append((f["tick"], f["event"], base.with_states(states, on)))
        prev = key
    return out, ("sparse trace: only named cells carry signal; rerun with --trace or use --sim for every block" if sparse else "")


def _sim_modules():
    sys.path.insert(0, str(REPO / "redsim" / "py"))
    try:
        import redsim  # noqa: F401
        from simrig import SimRig
    except ImportError as e:
        raise SystemExit(f"--sim needs the redsim extension for this Python ({e}); build it per redsim/README.md "
                         "(cargo build --release --features python; cp target/release/libredsim.dylib py/redsim.so)")
    return SimRig


def sim_frames(spec, test: str, max_frames: int = 400):
    """Run the test on redsim, recording the build's box (one cell wider) after every tick."""
    from redstone import spec as spec_module
    from redstone.plots import MAIN, plot_for
    SimRig = _sim_modules()
    t = next((t for t in spec.tests if t["name"] == test), None)
    if t is None:
        raise SystemExit(f"{spec.name} has no test {test!r}: " + ", ".join(repr(t["name"]) for t in spec.tests))
    plot = (plot_for(spec.path) if spec.path else None) or MAIN
    base = world_of_spec(spec)
    lo, hi = base.bounds()
    cells = [(x, y, z) for x in range(lo[0] - 1, hi[0] + 2) for y in range(max(0, lo[1] - 1), hi[1] + 2)
             for z in range(lo[2] - 1, hi[2] + 2)]
    frames: list = []
    state = {"tick": 0, "event": "", "prev": None, "snap": None, "on": set()}

    class Recording(SimRig):
        def capture(self, event=""):
            snap = {}
            for p in cells:
                a = self._at(p)
                s = self.sim.get(a)
                if s == "air":
                    continue
                if s.startswith("moving_piston"):
                    pd = self.sim.piston_data(a)
                    if pd:
                        inner, extending, facing, _src, _x, progress = pd
                        s = f"moving:{inner}|{FACING_NAMES[facing]}|{progress}|{int(extending)}"
                snap[p] = s
            key = (tuple(sorted(snap.items())), tuple(sorted(state["on"])))
            if key != state["prev"] and len(frames) < max_frames:
                before = state["snap"]
                w = base.with_states(snap, set(state["on"]))
                w.changed = {p for p in set(snap) | set(before) if snap.get(p) != before.get(p)} if before else set()
                frames.append([state["tick"], event or state["event"], w])
            state["prev"], state["snap"] = key, snap

        def load(self, *a, **k):
            super().load(*a, **k)
            self.capture("loaded")

        def step(self, n=1):
            for _ in range(n):
                self.sim.tick(1)
                state["tick"] += 1
                self.capture()

        def drive(self, pos, on):
            super().drive(pos, on)
            (state["on"].add if on else state["on"].discard)(tuple(pos))
            self.capture(f"drive {pos} {'on' if on else 'off'}")

    rig = Recording(plot.origin, plot.size, plot.name)
    if "door_cycle" in t:
        door_cycle(rig, spec, t, state)
    else:
        spec_module.TRACE_DIR = Path(tempfile.mkdtemp(prefix="render-trace-"))
        events = {}
        orig = spec_module.Recorder.frame

        def frame(self, event=""):
            if event:
                state["event"] = event
                events[self.tick] = event
            return orig(self, event)

        spec_module.Recorder.frame = frame
        try:
            spec_module.run(rig, spec, t, trace=True)
        except AssertionError as e:
            frames.append([state["tick"], f"TEST FAILED: {str(e).splitlines()[0][:100]}", frames[-1][2] if frames else base])
        finally:
            spec_module.Recorder.frame = orig
        for f in frames:
            f[1] = events.get(f[0], f[1])
    return [tuple(f) for f in frames], ""


def door_cycle(rig, spec, test, state, quiet: int = 40, limit: int = 600):
    """What door_cycle does without its probes: the input on until nothing has moved for `quiet` ticks, then off."""
    door = spec.door
    if not door or door.get("lever"):
        raise SystemExit("a door_cycle replay needs a door: section driven by an input, not a lever")
    rig.load(spec.build, probe=set())
    rig.step(20)
    for on in (True, False):
        for pos in spec.input_cells(door["input"]):
            rig.drive(pos, on)
        still, n = 0, 0
        while still < quiet and n < limit:
            before = state["prev"]
            rig.step(1)
            still = still + 1 if state["prev"] == before else 0
            n += 1
