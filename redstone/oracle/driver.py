"""Runs a job on the server of the machine it is on (a Docker satellite's container): writes
the pack, then for each run places its cases, sprints, and reads the frames out every FLUSH
ticks. A job is {"cases": [case], "runs": [run], "subject": module or None}; a run is

    cases        indices into the job's cases, placed together
    capture      False runs the same ticks with the capture off
    inputs       "tick" (the tick function sets them after its capture), "early" (before its
                 capture) or "rcon" (commands between single steps, which is also before it)
    checkpoints  tick counts at which the world is saved and its region files read
    traces       False returns only verdicts
    readouts     time both ways of reading the first FLUSH frames out
    microscope   the server runs with the agent (microscope.py): it lists the pending block ticks
                 on every tick of the run, and each checkpoint carries its list as "agent_ticks".
                 "check" also has it log every update and event, and the result carries
                 "agent", the two lists checked against each other (microscope.run_order);
                 "events" adds the log itself by level tick, "events": {-1: placement, k: lines}
    repeat       run it this many times, for timing; the last result is kept
"""

import gzip
import importlib
import json
import shutil
import struct
import time
import zlib
from pathlib import Path

from ..harness import FLUSH_TICKS, WARP_RATE, Rig, checked
from ..servers import Server
from . import diff, microscope, pack, region, snbt

NS, STORE = pack.NS, pack.STORE
FLUSH = 25
GAMERULES = {"random_tick_speed": (0, 3), "block_drops": ("false", "true"),
             "max_command_sequence_length": (100_000_000, 65536)}
HIDDEN = ("x", "y", "z", "id", "keepPacked")
TOUCH_Y = 318
FILE_READ = 200_000


def canon(be: dict) -> str:
    """A block entity's state as text: the moved state (a bare id for a block's default
    state), half-steps of progress, extending, source and facing of a moving piston; a
    comparator's output; else its NBT."""
    if "blockState" in be:
        moved = be["blockState"]
        # A block in its default state is saved as its bare id.
        state = (moved.removeprefix("minecraft:") if isinstance(moved, str) else
                 pack.states.join(moved["id"].removeprefix("minecraft:"), moved.get("properties", {})))
        return f"{state};{round(be.get('progress', 0) * 2)};{be.get('extending', 0)};{be.get('source', 0)};{be.get('facing', 0)}"
    if be.get("id") == "minecraft:comparator":
        return str(be.get("OutputSignal", 0))
    return json.dumps({k: v for k, v in be.items() if k not in HIDDEN}, sort_keys=True)


class Traces:
    """Per case: frame 0 in full, then [tick, cell, value] for each change. A value is a
    state code, or [code, block entity text]."""

    def __init__(self, cases: list[dict], members: list[int]):
        self.index = {j: {p: i for i, p in enumerate(pack.cells(cases[j]))} for j in members}
        self.out = {j: {"first": None, "changes": [], "escaped": None, "frames": 0} for j in members}
        self.now: dict[int, list] = {}

    def add(self, frame: dict) -> None:
        j, k, values = frame["i"], frame["k"], frame["c"]
        for be in frame["be"]:
            i = self.index[j][(be["x"], be["y"], be["z"])]
            values[i] = [values[i], canon(be)]
        t = self.out[j]
        if k != t["frames"]:
            raise RuntimeError(f"case {j}: frame {k} after {t['frames']} frames")
        t["frames"] += 1
        if frame["e"] and t["escaped"] is None:
            t["escaped"] = k
        if t["first"] is None:
            t["first"] = values
        elif values != self.now[j]:
            t["changes"] += [[k, i, v] for i, (v, old) in enumerate(zip(values, self.now[j])) if v != old]
        self.now[j] = values


class Driver:
    def __init__(self, rcon, root: Path, job: dict):
        self.r, self.root, self.job = rcon, root, job
        self.cases, self.runs = job["cases"], job["runs"]
        boxes = [pack.world_box(c, 2) for c in self.cases]
        lo = [min(b[0][a] for b in boxes) for a in range(3)]
        hi = [max(b[1][a] for b in boxes) for a in range(3)]
        # Loaded as far as a sweep fills: a fill into a chunk that is not loaded does nothing.
        reach = pack.REACH - 2
        self.rig = Rig(rcon, tuple(v - reach for v in lo), tuple(h - l + 1 + 2 * reach for l, h in zip(lo, hi)), "oracle",
                       server=Server("oracle", root, 25565, 25575, "1G"))
        self.level = self.rig.datapacks.parent
        self.chunks = [(x, z) for x in range(lo[0] >> 4, (hi[0] >> 4) + 1) for z in range(lo[2] >> 4, (hi[2] >> 4) + 1)]
        self.ys = (lo[1], hi[1])
        self.reads = 0
        self.subject = importlib.import_module(job["subject"]) if job.get("subject") else None

    def cmd(self, command: str) -> str:
        return checked(self.r, command)

    def score(self, **values: int) -> None:
        for name, value in values.items():
            self.cmd(f"scoreboard players set #{name} {NS} {value}")

    def call(self, name: str) -> None:
        out = self.cmd(f"function {NS}:{name}")
        if "Running function" not in out and "Executed" not in out:
            raise RuntimeError(f"function {name}: {out}")

    def gametime(self) -> int:
        return self.rig.gametime()

    def advance(self, n: int) -> None:
        """n ticks, sprinted. `tick sprint m` runs m + 1 ticks, or m just after a running
        world was frozen; whatever is missing is stepped."""
        target = self.gametime() + n
        if n >= 3:
            out = self.cmd(f"tick sprint {n - 1}")
            if not out.startswith("The game is sprinting"):
                raise RuntimeError(f"tick sprint {n - 1}: {out}")
            while not self.r.cmd("tick query").startswith("The game is frozen"):
                time.sleep(0.0005)
        while (now := self.gametime()) < target:
            if self.r.cmd(f"tick step {target - now}").startswith("Stepping"):
                while self.gametime() < target:
                    time.sleep(0.0005)
        if now != target:
            raise RuntimeError(f"advanced to game time {now}, not {target}")

    def setup(self) -> None:
        for rule, (value, _) in GAMERULES.items():
            self.cmd(f"gamerule {rule} {value}")
        self.rig._rate(WARP_RATE)
        pack.write(self.rig.datapacks, pack.functions(self.cases, [run["cases"] for run in self.runs]))
        self.cmd("reload")
        if f"file/{pack.NAME}" not in self.cmd("datapack list enabled"):
            self.cmd(f'datapack enable "file/{pack.NAME}"')
        self.r.cmd(f"scoreboard objectives add {NS} dummy")
        self.score(on=0, c1=0, cap=1, last=-1, k=-1, end=0)
        self.cmd(f"data modify storage {STORE} fr set value []")
        self.sweep("sweep")
        self.advance(FLUSH_TICKS)

    def sweep(self, name: str) -> None:
        self.call(name)
        self.r.cmd("kill @e[type=item]")

    def clear(self, members) -> None:
        for j in members:
            self.call(f"c{j}_clear")
        self.r.cmd("kill @e[type=item]")

    def teardown(self) -> None:
        for flag in ("on", "log"):
            (microscope.DIR / flag).unlink(missing_ok=True)
        self.r.cmd(f"scoreboard players set #on {NS} 0")
        self.r.cmd(f"function {NS}:sweep")
        self.r.cmd(f'datapack disable "file/{pack.NAME}"')
        shutil.rmtree(self.rig.datapacks / pack.NAME, ignore_errors=True)
        self.r.cmd(f"data remove storage {STORE} fr")
        self.r.cmd(f"data remove storage {STORE} w")
        self.r.cmd(f"data remove storage {STORE} calls")
        for rule, (_, value) in GAMERULES.items():
            self.r.cmd(f"gamerule {rule} {value}")
        self.rig.release()

    def read(self, values: int) -> list[dict]:
        """The waiting frames, holding about `values` cell values. A save and the storage's file
        is the faster way for many (measured: 6250 frames of 144 cells, 0.6 s against 2.7 s),
        `data get` for few, where the save itself is the cost."""
        with self.r.sequence():
            frames = self.saved_frames() if values >= FILE_READ else None
            if frames is None:
                frames = snbt.reply(self.cmd(f"data get storage {STORE} fr")) or []
            self.cmd(f"data modify storage {STORE} fr set value []")
        return frames

    def saved_frames(self) -> list[dict] | None:
        """The frames from the storage's file after a save, or None if the file does not show
        this save within a few seconds: the server writes it after `save-all flush` returns,
        so a mark set just before the save says which write a file is."""
        self.reads += 1
        self.cmd(f"data modify storage {STORE} mark set value {self.reads}")
        self.cmd("save-all flush")
        deadline = time.time() + 5
        while time.time() < deadline:
            try:
                held = region.nbt(gzip.decompress((self.level / "data" / NS / "command_storage.dat").read_bytes()))
                if held["data"]["contents"]["f"].get("mark") == self.reads:
                    return held["data"]["contents"]["f"]["fr"]
            except (OSError, EOFError, ValueError, KeyError, IndexError, struct.error, zlib.error):
                pass
            time.sleep(0.01)
        return None

    def readouts(self) -> dict:
        """Seconds to get the waiting frames each way: `data get storage` and its parsing, or
        a save and the storage's file."""
        a = time.time()
        text = self.cmd(f"data get storage {STORE} fr")
        b = time.time()
        frames = snbt.reply(text) or []
        c = time.time()
        d = c
        saved = self.saved_frames()
        e = time.time()
        same = saved == frames
        return {"frames": len(frames), "chars": len(text), "get_s": b - a, "parse_s": c - b, "save_s": 0.0,
                "file_s": e - d, "same": same}

    def checkpoint(self, agent: bool = False) -> dict:
        began = time.time()
        seen = {"agent_ticks": microscope.pending(self.gametime(), self.chunks)} if agent else {}
        # A chunk in which only time has passed is not written again, and its file keeps the old
        # delays: change and restore a block far above everything, without updates.
        for cx, cz in self.chunks:
            self.cmd(f"setblock {cx * 16} {TOUCH_Y} {cz * 16} barrier strict")
            self.cmd(f"setblock {cx * 16} {TOUCH_Y} {cz * 16} air strict")
        self.cmd("save-all flush")
        saved = time.time()
        found = region.summary(self.level, self.chunks, self.ys)
        return {**found, **seen, "save_s": saved - began, "read_s": time.time() - saved}

    def run(self, i: int, run: dict) -> dict:
        members = run["cases"]
        ticks = run.get("ticks", max(self.cases[j]["ticks"] for j in members))
        mode = run.get("inputs", "tick")
        self.score(on=0)
        self.clear(members)
        self.advance(FLUSH_TICKS)
        self.cmd(f"data modify storage {STORE} ctl set value {{r:{i}}}")
        self.cmd(f"data modify storage {STORE} fr set value []")
        self.score(k=-1, end=ticks, last=-1, cap=int(run.get("capture", True)), **{"in": {"tick": 1, "early": 2, "rcon": 0}[mode]})
        agent = bool(run.get("microscope"))
        logged = run.get("microscope") in ("check", "events")
        if agent:
            microscope.arm(True, logged)
            armed = self.gametime()
        began = time.time()
        self.call(f"r{i}_place")
        placed = time.time()
        self.score(on=1)
        traces = Traces(self.cases, members)
        inputs: dict[int, list[str]] = {}
        if mode == "rcon":
            for j in members:
                ox, oy, oz = self.cases[j]["origin"]
                for tick, x, y, z, state, strict in self.cases[j]["inputs"]:
                    inputs.setdefault(tick, []).append(f"setblock {ox + x} {oy + y} {oz + z} {state}{' strict' if strict else ''}")
        stops = sorted({*run.get("checkpoints", []), ticks + 1})
        done, got, sprint_s, read_s, points = 0, 0, 0.0, 0.0, {}
        cells = sum(len(traces.index[j]) for j in members) if run.get("capture", True) else 0
        while done <= ticks:
            if done in run.get("checkpoints", []):
                points[done] = self.checkpoint(agent)
            n = 1 if mode == "rcon" else min(FLUSH, next(s for s in stops if s > done) - done)
            for command in inputs.get(done, []):
                self.cmd(command)
            a = time.time()
            self.advance(n)
            b = time.time()
            done += n
            if run.get("readouts") and done == FLUSH:
                out_readouts = self.readouts()
            if done % FLUSH == 0 or done > ticks or done in stops:
                for frame in self.read(cells * (done - got)):
                    traces.add(frame)
                got = done
                read_s += time.time() - b
            sprint_s += b - a
        if ticks + 1 in run.get("checkpoints", []):
            points[ticks + 1] = self.checkpoint(agent)
        if agent:
            microscope.arm(False)
        self.score(on=0)
        self.clear(members)
        if any(traces.out[j]["escaped"] is not None for j in members):
            self.sweep(f"r{i}_sweep")
        out = {"timing": {"place_s": placed - began, "sprint_s": sprint_s, "read_s": read_s, "ticks": ticks + 1,
                          "cells": sum(len(traces.index[j]) for j in members)},
               "checkpoints": points}
        if run.get("readouts"):
            out["readouts"] = out_readouts
        if logged:
            seen = microscope.events(armed)
            out["agent"] = microscope.run_order(armed, ticks, microscope.listed(), seen)
            if run["microscope"] == "events":
                out["events"] = seen
        if run.get("capture", True):
            short = [j for j in members if traces.out[j]["frames"] != ticks + 1]
            if short:
                raise RuntimeError(f"run {i}: cases {short[:5]} have fewer than {ticks + 1} frames")
            if self.subject is not None:
                out["verdicts"] = {j: diff.judge(self.cases[j], traces.out[j], self.subject) for j in members}
            if run.get("traces", True):
                out["traces"] = traces.out
        return out

    def calls(self, steps: list) -> list:
        """What the tick tag does under each of `steps` (["freeze"], ["step", n], ["sprint", n],
        ["wait", seconds]): the game times of the calls it made, and the game time after."""
        out = []
        self.score(c1=1)
        try:
            for kind, *arg in steps:
                self.cmd(f"data modify storage {STORE} calls set value []")
                before = self.gametime()
                if kind == "wait":
                    time.sleep(arg[0])
                elif kind == "freeze":
                    self.cmd("tick freeze")
                else:
                    self.cmd(f"tick {kind} {arg[0]}")
                    seen = -1
                    while (now := self.gametime()) != seen:
                        seen = now
                        time.sleep(0.2)
                out.append({"step": [kind, *arg], "before": before, "after": self.gametime(),
                            "calls": snbt.reply(self.cmd(f"data get storage {STORE} calls")) or []})
        finally:
            self.score(c1=0)
        return out


def execute(job: dict, rcon, root: Path) -> dict:
    driver = Driver(rcon, root, job)
    began = time.time()
    try:
        driver.setup()
        ready = time.time()
        report = {"calls": driver.calls(job["calls"])} if job.get("calls") else {}
        results = []
        for i, run in enumerate(driver.runs):
            for _ in range(run.get("repeat", 1)):
                result = driver.run(i, run)
            results.append(result)
        return {**report, "runs": results, "setup_s": ready - began, "total_s": time.time() - began}
    finally:
        driver.teardown()
