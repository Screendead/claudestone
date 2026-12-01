"""scripts.route: the router's abstract model must agree with redsim on a known wiring, or its
searches chase the wrong timings; and a small door must route to a build redsim passes."""

import json
from pathlib import Path

import pytest

timing = pytest.importorskip("scripts.timing")
if timing.redsim is None:
    pytest.skip("redsim's Python module is not built", allow_module_level=True)

from redstone import library, pulse_route as pr  # noqa: E402

DOOR = Path(__file__).resolve().parents[1] / "sketches" / "door"


def test_model_and_redsim_agree_on_the_3x3_wiring():
    schedule = json.loads((DOOR / "door_3x3_plane.schedule.json").read_text())["events"]
    prob = pr.load_problem(library.path_of("door_3x3_plane"), schedule, seeded=True)
    assert len(prob.seeds) == 39
    out = pr.Model(prob).run(prob.seeds)
    assert out.served == set(range(len(prob.targets))) and not out.faults
    run, _ = pr.verify(prob, prob.seeds)
    assert pr.score(prob, prob.seeds, run) == (0, 39)
    assert run.powered == {e: out.changes[e] for e in prob.seeds if e.kind != "stone"}


def test_routes_the_2x2_plane_door():
    path = DOOR / "door_2x2_plane.redstone.yaml"
    schedule = pr.read_schedule(path, json.loads((DOOR / "door_2x2_plane.pulses.json").read_text()))
    prob = pr.load_problem(path, schedule)
    els, out, run = pr.solve(prob, seconds=20, first=True)
    assert pr.score(prob, els, run)[0] == 0


def test_seeded_route_rebuilds_the_3x3s_right_column(tmp_path, capsys):
    """The right column holds the trapdoor that merges two pulse trains (the stack's second
    pulses, and the landing that fires the stack piston as it comes down): rebuilt from the rest."""
    import copy

    from redstone import fileformat
    from scripts import route
    spec = copy.deepcopy(fileformat.load(library.path_of("door_3x3_plane")))
    _, wiring = pr.strip(spec)
    for e in wiring:
        if e.pos[0] >= 7:
            del spec.build.blocks[e.pos]
    path = tmp_path / "door_3x3_plane_no_right.redstone.yaml"
    path.write_text(fileformat.dump(spec))
    code = route.main([str(path), "--schedule", str(DOOR / "door_3x3_plane.schedule.json"), "--seeded",
                       "--jobs", "1", "--seconds", "30", "--first"])
    assert code == 0, capsys.readouterr().out
