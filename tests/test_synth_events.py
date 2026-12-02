"""The event encoding against the plane machine (docs/research/door_synthesis.md): with every
cell of the routed 2x2 pinned and two spare entries a cell, its one run is the machine's."""

from pathlib import Path

import pytest

pytest.importorskip("ortools")

from redstone.synth import door, events, trace  # noqa: E402
from scripts import synth_events  # noqa: E402

SPEC = Path(__file__).resolve().parents[1] / "sketches" / "door" / "door_2x2_plane_routed.redstone.yaml"


def model(other):
    d, sch, actions, ends = synth_events.witness(str(SPEC))
    recs = trace.entries(actions)
    K = {p: len(recs.get(p, [])) + 2 for p in d["cells"]}
    m = events.Model(d["W"], d["H"], {p: (k,) for p, k in d["cells"].items()}, K, sch["rise"], sch["fall"], sch["closed"])
    m.build(door.doorway_cells(d["doorway"]))
    if other:
        m.differs(recs, actions)
    return m, d, sch, actions, ends


def test_the_pinned_door_runs_as_on_the_machine():
    m, d, sch, actions, ends = model(False)
    assert m.solve(seconds=120) == "OPTIMAL"
    assert synth_events.compare(m, d, sch, actions, ends) is None


def test_the_pinned_door_has_no_other_run():
    m, *_ = model(True)
    assert m.solve(seconds=120) == "INFEASIBLE"
