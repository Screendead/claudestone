"""The differential harness offline: codes, pack text, readers, the diff and the shrinker.
What a server does with them is measured by `python -m scripts.oracle calibrate`."""

import struct

import pytest

from redstone.oracle import cases, diff, generate, pack, region, shrink, snbt, states

CASE = {"origin": [140, 72, 140], "place": "strict", "ticks": 4, "tripwire": True,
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
    assert diff.buckets({"a": verdict, "b": {"same": True}, "c": verdict}) == {"sticky_piston.extended": ["a", "c"]}


def test_shrinker_keeps_only_what_the_difference_needs():
    blocks = [[x, 0, z, "stone"] for x in range(6) for z in range(6)] + [[2, 1, 2, "sticky_piston[facing=up,extended=false]"]]
    case = {"origin": [0, 64, 0], "place": "strict", "ticks": 30, "tripwire": True, "blocks": sorted(blocks),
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
