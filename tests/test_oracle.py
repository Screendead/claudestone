"""The differential harness offline: codes, pack text, readers, the diff and the shrinker.
What a server does with them is measured by `python -m scripts.oracle calibrate`."""

import hashlib
import json
import struct

import pytest

from redstone import fileformat, library
from redstone.oracle import cases, diff, generate, pack, region, shrink, snbt, states

CASE = {"origin": [140, 72, 140], "place": "strict", "ticks": 4,
        "blocks": [[0, 0, 0, "stone"], [1, 0, 0, "sticky_piston[facing=east,extended=false]"]],
        "inputs": [[2, 0, 1, 0, "redstone_block", False]], "box": [[-1, -1, 0], [3, 2, 0]]}


def test_state_codes_round_trip():
    for state in ("air", "stone", "repeater[delay=3,facing=west,locked=false,powered=true]",
                  "redstone_wire[east=side,north=none,power=11,south=up,west=none]", "piston[extended=true,facing=down]"):
        assert states.decode(states.encode(state)) == state
    assert states.decode(states.UNKNOWN) == "?"
    assert states.matches("piston[facing=down]", "piston[extended=true,facing=down]")
    assert not states.matches("piston[facing=up]", "piston[extended=true,facing=down]")


def test_snbt_reads_a_data_get_reply():
    text = ('Storage o:f has the following contents: [{be: [{blockState: {id: "minecraft:piston_head", properties: '
            '{facing: "east"}}, extending: 1b, progress: 0.5f, x: -3, id: "minecraft:piston"}], c: [1, 22, -1], e: 0b, i: 7, k: 12}]')
    (frame,) = snbt.reply(text)
    assert frame["c"] == [1, 22, -1] and frame["i"] == 7 and frame["e"] == 0
    assert frame["be"][0] == {"blockState": {"id": "minecraft:piston_head", "properties": {"facing": "east"}},
                              "extending": 1, "progress": 0.5, "x": -3, "id": "minecraft:piston"}
    assert snbt.reply("Found no elements matching fr") is None
    assert snbt.parse("[L; 5L, 6L]")[0] == [5, 6]


def test_pack_captures_every_cell_once_and_decodes_what_a_case_can_hold():
    fns = pack.functions([CASE], [[0]])
    cap = fns["c0_cap"].splitlines()
    assert sum("run function o:dec" in line for line in cap) == len(pack.cells(CASE)) == 20
    assert sum("unless blocks" in line for line in cap) == 6
    dec = fns["dec"].splitlines()
    assert dec[0].startswith("execute if block ~ ~ ~ minecraft:air run return")
    assert {"d_sticky_piston", "d_piston_head", "d_moving_piston"} <= set(fns)
    assert "w.be append from block" in fns["d_moving_piston"]
    assert fns["r0_in2"] == "setblock 140 73 140 redstone_block\n"
    assert fns["c0_place"].splitlines()[0] == "setblock ~0 ~0 ~0 minecraft:stone strict"


def test_pack_refuses_a_block_outside_its_box():
    with pytest.raises(ValueError, match="outside its box"):
        pack.functions([{**CASE, "blocks": [[9, 0, 0, "stone"]]}], [[0]])
    with pytest.raises(ValueError, match="below the surface"):
        pack.functions([{**CASE, "origin": [140, 56, 140]}], [[0]])


def volume(command: str) -> int:
    x0, y0, z0, x1, y1, z1 = map(int, command.split()[1:7])
    return (x1 - x0 + 1) * (y1 - y0 + 1) * (z1 - z0 + 1)


def test_a_case_on_the_ground_trips_on_it_and_leaves_it_whole():
    case = cases.boxed({"origin": [128, 56, 128], "place": "all", "ticks": 9, "inputs": [],
                        "blocks": [[x, 0, z, "stone"] for x in range(40) for z in range(40)]})
    assert case["box"] == [[-1, 0, -1], [40, 1, 40]]
    fns = pack.functions([case], [[0]])
    wires = [line.split()[3:13] for line in fns["c0_cap"].splitlines() if "unless blocks" in line]
    # The slab under the box against the ground 16 down, the other five against the air 128 up.
    assert sorted(int(w[7]) - int(w[1]) for w in wires) == [-16, 128, 128, 128, 128, 128]
    assert [w for w in wires if w[7] == "39"] == [["127", "55", "127", "168", "55", "168", "127", "39", "127", "all"]]
    assert all(int(line.split()[2]) >= 56 for line in fns["c0_clear"].splitlines())
    for name in ("sweep", "r0_sweep"):
        fills = [line for line in fns[name].splitlines() if line.startswith("fill")]
        clones = [line for line in fns[name].splitlines() if line.startswith("clone")]
        assert len(fills) + len(clones) == len(fns[name].splitlines()) and all(volume(line) <= 32768 for line in fills + clones)
        # 13 cells beyond the box on every side and above it, from the surface up, and the ground under all of it.
        assert sum(map(volume, fills)) == 68 * 68 * 15 and min(int(line.split()[2]) for line in fills) == 56
        assert sum(map(volume, clones)) == 68 * 68 and {(line.split()[2], line.split()[8]) for line in clones} == {("39", "55")}
    high = pack.functions([CASE], [[0]])
    assert "clone" not in high["sweep"] and sum(map(volume, high["sweep"].splitlines())) == 31 * 30 * 27


class Subject:
    """Agrees with the server except that it never shows a block in cell (2, 0, 0)."""
    AIR = ("air", ())

    @staticmethod
    def view(state, be):
        name, props = states.split(state)
        return (name, tuple(sorted(props.items())))

    @classmethod
    def run(cls, case):
        if any(b[3] == "tnt" for b in case["blocks"]):
            raise diff.Unsupported("tnt")
        frame = {tuple(b[:3]): cls.view(b[3], None) for b in case["blocks"]}
        return [frame] * (case["ticks"] + 1)


def trace_of(case, changes=()):
    where = [tuple(a - o for a, o in zip(p, case["origin"])) for p in pack.cells(case)]
    held = {tuple(b[:3]): b[3] for b in case["blocks"]}
    first = [states.encode(held.get(p, "air")) for p in where]
    return {"first": first, "escaped": None, "frames": case["ticks"] + 1,
            "changes": [[k, where.index(tuple(p)), states.encode(s)] for k, p, s in changes]}


def test_judge_names_the_first_cell_that_differs():
    case = {**CASE, "blocks": [[0, 0, 0, "stone"], [1, 0, 0, "sticky_piston[extended=false,facing=east]"]]}
    assert diff.judge(case, trace_of(case), Subject) == {"same": True}
    verdict = diff.judge(case, trace_of(case, [(3, (2, 0, 0), "stone"), (3, (0, 0, 0), "air")]), Subject)
    assert (verdict["tick"], verdict["signature"]) == (3, "air/stone") and verdict["cell"] == [0, 0, 0]
    verdict = diff.judge(case, trace_of(case, [(2, (1, 0, 0), "sticky_piston[extended=true,facing=east]")]), Subject)
    assert verdict["signature"] == "sticky_piston.extended"
    assert "escaped" in diff.judge(case, {**trace_of(case), "escaped": 1}, Subject)["skip"]
    assert "unsupported" in diff.judge({**case, "blocks": [[0, 0, 0, "tnt"]]}, trace_of(case), Subject)["skip"]
    # A block the server dropped as it placed it.
    dusty = {**case, "blocks": [*case["blocks"], [0, 1, 0, "redstone_wire[east=none,north=none,power=0,south=none,west=none]"]]}
    fallen = diff.judge(dusty, trace_of(case), Subject)
    assert (fallen["tick"], fallen["signature"], fallen["fell"]) == (0, "air/redstone_wire", [[0, 1, 0]])
    assert diff.buckets({"a": verdict, "b": {"same": True}, "c": verdict}) == {"sticky_piston.extended": ["a", "c"]}


def test_shrinker_keeps_only_what_the_difference_needs():
    blocks = [[x, 0, z, "stone"] for x in range(6) for z in range(6)] + [[2, 1, 2, "sticky_piston[facing=up,extended=false]"]]
    case = {"origin": [0, 64, 0], "place": "strict", "ticks": 30, "blocks": sorted(blocks),
            "inputs": [[1, 0, 1, 0, "redstone_block", False], [5, 4, 1, 4, "redstone_block", False], [20, 4, 1, 4, "air", False]],
            "box": [[-2, -2, -2], [8, 4, 8]]}
    asked = []

    def judge(candidates):
        """Differs while the piston, the stone under it and the input at tick 5 are there."""
        asked.append(len(candidates))
        return [{"signature": "x", "tick": 6, "cell": [2, 1, 2]}
                if {(2, 1, 2), (2, 0, 2)} <= {tuple(b[:3]) for b in c["blocks"]} and any(e[0] == 5 for e in c["inputs"]) else {"same": True}
                for c in candidates]

    s = shrink.Shrinker(case, {"signature": "x", "tick": 6, "cell": [2, 1, 2]}, judge)
    small, _ = s.run()
    assert [b[:3] for b in small["blocks"]] == [[2, 0, 2], [2, 1, 2]] and small["blocks"][1][3].startswith("piston")
    assert small["inputs"] == [[5, 4, 1, 4, "redstone_block", False]] and small["ticks"] == 8
    assert small["origin"] == case["origin"] and small["box"] == [[0, -2, 0], [6, 3, 6]]
    assert s.tested == sum(asked)


def test_shrinker_takes_what_the_server_left_of_a_candidate_that_did_not_stand():
    blocks = sorted([[x, 0, 0, "stone"] for x in range(4)] + [[x, 1, 0, "redstone_wire"] for x in range(4)])
    case = {"origin": [0, 64, 0], "place": "all", "ticks": 5, "blocks": blocks, "inputs": [], "box": [[-1, -1, -1], [4, 2, 1]]}
    asked = []

    def judge(candidates):
        """The server drops a dust with no stone under it; the case differs while the dust at x = 2 stands."""
        asked.append(candidates)
        out = []
        for c in candidates:
            held = {tuple(b[:3]) for b in c["blocks"]}
            fell = [[x, 1, 0] for x in range(4) if (x, 1, 0) in held and (x, 0, 0) not in held]
            verdict = ({"signature": "air/redstone_wire", "tick": 0, "cell": fell[0]} if fell else
                       {"signature": "x", "tick": 3, "cell": [2, 1, 0]} if (2, 1, 0) in held else {"same": True})
            out.append({**verdict, "fell": fell} if fell else verdict)
        return out

    s = shrink.Shrinker(case, {"signature": "x", "tick": 3, "cell": [2, 1, 0]}, judge)
    small, verdict = s.run()
    assert [b[:3] for b in small["blocks"]] == [[2, 0, 0], [2, 1, 0]] and "fell" not in verdict
    assert any(len(batch) == 1 for batch in asked[1:]) and s.tested == sum(map(len, asked))
    # A candidate that still does not stand after the server's cut is not kept.
    assert not s.keeps({"signature": "x", "tick": 3, "cell": [2, 1, 0], "fell": [[0, 1, 0]]})


def test_grown_cut_holds_its_blocks_in_its_box():
    case = cases.boxed({"origin": [128, 56, 128], "place": "all", "ticks": 9, "inputs": [[3, 0, 1, 0, "redstone_block", False]],
                        "blocks": [[x, 0, 0, "stone"] for x in range(6)] + [[1, 1, 0, "redstone_wire"]]})
    cut = {**case, "blocks": [[1, 1, 0, "redstone_wire"]], "inputs": [], "ticks": 5, "box": [[1, 1, 0], [1, 1, 0]]}
    grown = shrink.grown(case, cut, 1)
    assert [b[:3] for b in grown["blocks"]] == [[0, 0, 0], [1, 0, 0], [2, 0, 0], [1, 1, 0]] and len(grown["inputs"]) == 1
    pack.case_functions(0, grown)


def nbt_bytes(kind, name, payload):
    return bytes([kind]) + struct.pack(">H", len(name)) + name.encode() + payload


def test_region_reader_decodes_nbt_and_section_states():
    ticks = nbt_bytes(region.LIST, "block_ticks", bytes([region.COMPOUND]) + struct.pack(">i", 1)
                      + nbt_bytes(region.INT, "t", struct.pack(">i", 5)) + nbt_bytes(region.STRING, "i", struct.pack(">H", 2) + b"ab")
                      + bytes([region.END]))
    longs = nbt_bytes(region.LONGS, "d", struct.pack(">iq", 1, -1))
    root = nbt_bytes(region.COMPOUND, "", ticks + longs + bytes([region.END]))
    assert region.nbt(root) == {"block_ticks": [{"t": 5, "i": "ab"}], "d": [-1]}
    palette = [{"Name": "air"}, {"Name": "stone"}]
    # 16 four-bit indices to a long: cell 1 of each long is stone.
    section = {"block_states": {"palette": palette, "data": [0x10] * 256}}
    found = region.section_states(section)
    assert len(found) == 4096 and found[1] == found[17] != found[0] and found.count(found[1]) == 256
    assert region.section_states({"block_states": {"palette": palette[:1]}}) == ['{"Name": "air"}'] * 4096


def test_generated_batches_repeat_and_stand_apart():
    a, b = generate.batch(3, 120), generate.batch(3, 120)
    assert a == b != generate.batch(4, 120)
    boxes = [pack.world_box(c, 1) for c in a]
    (ox, oy, oz), (sx, sy, sz) = generate.ARENA
    for i, (lo, hi) in enumerate(boxes):
        assert ox <= lo[0] and oy <= lo[1] and oz <= lo[2] and hi[0] < ox + sx and hi[1] < oy + sy and hi[2] < oz + sz
        pack.case_functions(i, a[i])
        for lo2, hi2 in boxes[:i]:
            # Each box, with its signals' reach beyond the shell, clear of the next one's.
            assert any(lo[k] - hi2[k] > generate.GAP - 2 or lo2[k] - hi[k] > generate.GAP - 2 for k in range(3))
    assert {c["wall"] for c in a} == {"x", "z"} and {c["place"] for c in a} == {"strict", "all"}


def test_agent_lists_read_as_a_region_file_and_checked_against_each_other(tmp_path, monkeypatch):
    from redstone.oracle import microscope

    monkeypatch.setattr(microscope, "DIR", tmp_path / "none")
    with pytest.raises(RuntimeError, match="without the agent"):
        microscope.arm(True)
    monkeypatch.setattr(microscope, "DIR", tmp_path)
    tick = lambda x, z, o, t: {"i": "minecraft:repeater", "x": x, "y": 73, "z": z, "t": t, "p": -1, "o": o}
    # The agent lists ticks in the order they will run; a region file chunk by chunk, each in sub-tick order.
    (tmp_path / "ticks.jsonl").write_text('{"g":7,"block_ticks":[]}\n' + json.dumps(
        {"g": 8, "block_ticks": [tick(141, 140, 9, 1), tick(130, 140, 12, 2), tick(142, 140, 4, 3), tick(500, 0, 1, 1)]}) + "\n")
    found = microscope.pending(8, [(8, 8)])
    assert [(t["x"], t["t"]) for t in found] == [(142, 3), (141, 1), (130, 2)] and "o" not in found[0]
    assert microscope.pending(7, [(8, 8)]) == []
    with pytest.raises(RuntimeError, match="nothing for game time 9"):
        microscope.pending(9, [(8, 8)])

    # Armed at game time 7: the placement, then level ticks 0 and 1, then a command before tick 2.
    (tmp_path / "events.log").write_text("\n".join([
        "T 7", "N 141 73 140 minecraft:repeater minecraft:stone", "P 141 73 140 minecraft:repeater 2 -1 9", "T 7",
        "L", "U 141 73 140 east 142 73 140 minecraft:air", "T 8",
        "P 9 9 9 minecraft:oak_leaves 1 0 15", "L", "S 500 73 0 minecraft:repeater", "S 141 73 140 minecraft:repeater", "S 9 9 9 minecraft:oak_leaves",
        "Q 3 4 5 minecraft:piston 0 2", "E 3 4 5 minecraft:piston 0 2", "P 3 4 6 minecraft:oak_leaves 1 0 16", "T 9",
        "P 1 2 3 minecraft:observer 1 -3 20", "T 9", "L", "S 1 2 3 minecraft:observer", "S 3 4 6 minecraft:oak_leaves", "T 10"]) + "\n")
    seen = microscope.events(7)
    assert sorted(seen) == [-1, 0, 1, 2] and seen[-1][0] == seen[-1][-1] == "T 7" and seen[0] == ["L", "U 141 73 140 east 142 73 140 minecraft:air", "T 8"]
    assert seen[1][-3:] == ["T 9", "P 1 2 3 minecraft:observer 1 -3 20", "T 9"]
    leaves = {"i": "minecraft:oak_leaves", "x": 3, "y": 4, "z": 6, "t": 1, "p": 0, "o": 16}
    due = {**microscope.listed(), 9: [leaves], 10: []}
    # Tick 0 ran nothing and none was due. Tick 1 ran the two listed a tick from due, the older first, then the one an input
    # scheduled before the level tick began. Tick 2 ran the one a command scheduled, of a higher priority, first.
    assert microscope.run_order(7, 2, due, seen) == {"ticks_checked": 3, "ticks_skipped": 0, "ticks_out_of_order": 0,
                                                     "scheduled_ticks_run": 5, "events": 13}
    swapped = {**seen, 2: ["L", "S 3 4 6 minecraft:oak_leaves", "S 1 2 3 minecraft:observer", "T 10"]}
    assert microscope.run_order(7, 2, due, swapped)["ticks_out_of_order"] == 1
    assert microscope.run_order(7, 2, {**due, 9: [{**leaves, "t": 0}]}, seen)["ticks_skipped"] == 1


def test_a_subject_that_crashes_is_a_difference_bucketed_by_its_reason():
    class Crashing:
        AIR = Subject.AIR

        @staticmethod
        def run(case):
            raise diff.Crashed("index out of bounds: the len is 4 but the index is 17")

    verdict = diff.judge(CASE, trace_of(CASE), Crashing)
    assert verdict["signature"] == "crash: index out of bounds: the len is N but the index is N"


def test_calibration_profiles_draw_what_they_drew_and_the_tiers_stand_apart():
    # oracle/results/calibration.json and microscope.json were measured on these cases.
    drawn = {p: hashlib.sha256(json.dumps(generate.batch(3, 120, p), sort_keys=True).encode()).hexdigest()[:16]
             for p in ("full", "basic")}
    assert drawn == {"full": "affa1d28832b991a", "basic": "97ed264435b8a50a"}
    for tier in generate.TIERS:
        cases = generate.batch(5, 1000, tier)
        boxes = [pack.world_box(c, 1) for c in cases]
        for wall in "xz":
            mine = sorted(b for b, c in zip(boxes, cases) if c["wall"] == wall)
            assert all(any(b[0][k] - a[1][k] > generate.GAP - 2 or a[0][k] - b[1][k] > generate.GAP - 2 for k in range(3))
                       for a, b in zip(mine, mine[1:]))
        for i, case in enumerate(cases[:40]):
            pack.case_functions(i, case)
        assert tier == "logic" or any(len(c["blocks"]) > 13 and "piston" in c["blocks"][0][3] for c in cases)


def test_a_door_cycle_and_a_repeat_become_an_input_schedule():
    spec = fileformat.load(library.path_of("door_2x2_flush_harness_check"))
    inputs, ticks = cases.schedule(spec, spec.tests[0])
    cell = list(spec.input_cells("door_in")[0])
    assert [e[0] for e in inputs] == [20, 100, 180, 260] and all(e[1:4] == cell for e in inputs)
    assert [e[4] for e in inputs] == ["minecraft:redstone_block", "minecraft:air"] * 2 and ticks == 350
    inputs, ticks = cases.schedule(spec, {"settle": 2, "steps": [{"repeat": {"times": 2, "steps": [{"drive": {"door_in": 1}}, {"wait": 3},
                                                                                              {"drive": {"door_in": 0}}, {"wait": 1}]}}]})
    assert [e[0] for e in inputs] == [2, 5, 6, 9] and ticks == 20


def test_a_dispenser_is_in_a_case_only_with_one_bucket():
    bucket = 'minecraft:dispenser[facing=up]{Items:[{Slot:0b,id:"minecraft:water_bucket",count:1}]}'
    assert cases.excluded([bucket, "stone"]) == []
    assert cases.excluded(["minecraft:dispenser[facing=up]", bucket]) == ["dispenser"]
    assert cases.excluded(['dispenser[facing=up]{Items:[{Slot:0b,id:"minecraft:arrow",count:2}]}', "tnt"]) == ["dispenser", "tnt"]
