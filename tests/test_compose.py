"""scripts.compose cases: planar by default, whole (3D) with --3d, and cut one layer smaller with --cut."""
import argparse
import itertools

import pytest

from redstone.build import block_id
from scripts import compose
from scripts.probe import case as case_mod

SPEC = "door_3x3_plane"


def make(tmp_path, **kw):
    out = tmp_path / "d.case"
    compose.cmd_case(argparse.Namespace(**({"spec": SPEC, "out": str(out), "half": 40, "whole": False,
                                            "cut": None, "near": 2} | kw)))
    lines = [l.split() for l in out.read_text().splitlines()]
    pos = lambda w: tuple(int(v.replace("~", "") or 0) for v in w)
    return {
        "slots": {pos(l[1:4]) for l in lines if l[0] == "slot"},
        "cmds": {pos(l[2:5]) for l in lines if l[0] == "cmd"},
        "refcmds": {pos(l[2:5]) for l in lines if l[0] == "refcmd"},
        "forbid": {pos(l[1:4]) for l in lines if l[0] == "forbid"},
        "alpha": [l[1] for l in lines if l[0] == "alpha"],
    }


def test_default_case_is_the_doorways_plane(tmp_path):
    spec = case_mod.load_spec(SPEC)
    z = spec.door["doorway"]["origin"][2]
    c = make(tmp_path)
    assert c["slots"] and {p[2] for p in c["slots"]} == {z}
    assert not c["refcmds"] and not c["forbid"]


def test_3d_frees_cells_off_the_plane_and_adds_the_specs_states(tmp_path):
    flat, whole = make(tmp_path), make(tmp_path, whole=True)
    assert flat["slots"] < whole["slots"]
    assert len({p[2] for p in whole["slots"]}) > 1
    spec = case_mod.load_spec(SPEC)
    own = {spec.build.blocks[p].removeprefix("minecraft:") for p in whole["slots"]}
    assert own <= {a.removeprefix("minecraft:") for a in whole["alpha"]}


@pytest.mark.parametrize("cut", ["x-", "x+", "y-", "y+"])
def test_cut_removes_one_face_and_forbids_it(tmp_path, cut):
    spec = case_mod.load_spec(SPEC)
    occupied, axis, face, drop = compose.cut_face(spec, cut)
    c = make(tmp_path, cut=cut, near=2)
    inward = 1 if cut[1] == "-" else -1
    assert drop and not drop & c["cmds"]
    assert drop <= c["refcmds"]
    lo = [min(p[i] for p in occupied) for i in range(3)]
    hi = [max(p[i] for p in occupied) for i in range(3)]
    layer = {p for p in itertools.product(*(range(lo[i], hi[i] + 1) for i in range(3))) if p[axis] == face}
    (inp,) = spec.inputs.values()
    assert drop <= layer and layer - set(spec.fixtures) - {inp} <= c["forbid"]
    assert {p[axis] for p in c["slots"]} == {face + inward, face + 2 * inward}
    # Nothing the cut door places stands where it may never stand.
    placed = {p for p, s in spec.build.blocks.items() if block_id(s) != "minecraft:air"} - drop
    assert not c["forbid"] & placed
    doorway = set(case_mod.doorway_cells(spec))
    assert not c["slots"] & doorway


def test_apply_writes_an_answer_into_the_spec(tmp_path, capsys):
    spec = case_mod.load_spec(SPEC)
    occupied, axis, face, drop = compose.cut_face(spec, "y+")
    keep = next(p for p in occupied if p not in drop)
    compose.cmd_apply(argparse.Namespace(spec=SPEC, answer=f"{keep[0]},{keep[1]},{keep[2]}=air", name="t", cut="y+"))
    out = tmp_path / "door" / "t.redstone.yaml"
    out.parent.mkdir()
    out.write_text(capsys.readouterr().out)
    from redstone import fileformat
    got = fileformat.load(out)
    assert set(got.build.blocks) == set(spec.build.blocks) - drop - {keep}
    assert got.door == spec.door and got.update_pass == spec.update_pass
