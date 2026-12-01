"""scripts.pulses: the order search is exhaustive and finds what a hand search found, and the
schedule it writes replays through scripts.timing to the doorway ticks it reported."""

import pytest

from redstone import fileformat, library

timing = pytest.importorskip("scripts.timing")
if timing.redsim is None:
    pytest.skip("redsim's Python module is not built", allow_module_level=True)
from scripts import pulses  # noqa: E402

SKETCH = timing.REPO / "sketches" / "door"


def plans(spec, toggle, holds=True):
    world = pulses.World(spec, (2,), True, holds)
    gs, found, stuck = pulses.search(world, toggle, 10, 20000, 3, 2, log=lambda *_: None)
    return world, gs, found, stuck


def test_recovers_the_3x3_centre_train_without_being_told():
    """door_3x3_words.py's hand model found b s a b a b t; the search must find it from the layout."""
    _, gs, found, stuck = plans(fileformat.load(SKETCH / "door_3x3_motion.redstone.yaml"), True, holds=False)
    assert not stuck and len(gs) == 7
    centre = next(v for g, v in found.items() if len(g) == 4)
    assert [(o.pos, o.kind) for o in centre[0].open] == [
        ((3, 1, 1), "P"), ((1, 2, 1), "P"), ((3, 0, 1), "P"), ((3, 2, 1), "P"), ((3, 0, 1), "P"), ((3, 1, 1), "P"), ((3, 7, 1), "P")]


def test_a_held_door_has_no_toggle_and_says_so():
    _, gs, found, _ = plans(fileformat.load(library.path_of("door_2x2_flush_harness_check")), True)
    assert len(gs) == 1 and found[gs[0].seeds] == []
    _, gs, found, _ = plans(fileformat.load(library.path_of("door_2x2_flush_harness_check")), False)
    assert all(len(v[0].open) == len(v[0].close) == 1 for v in found.values())


def test_the_written_schedule_replays_to_the_reported_ticks(tmp_path):
    out = tmp_path / "s.json"
    path = SKETCH / "door_2x2_pulse_motion.redstone.yaml"
    assert pulses.main([str(path), "--toggle", "--json", str(out)]) == 0
    import json
    data = json.loads(out.read_text())
    spec = fileformat.load(path)
    run = timing.simulate(spec, timing.pick_test(spec, None), timing.load_schedule(out))
    assert not run.unfired
    clear = data["doorway"]["clear"]
    assert not run.doorway[clear - 1][0] and run.doorway[clear - 2][0]
    assert run.doorway[data["doorway"]["closed"] - 1][1] and not run.doorway[data["doorway"]["closed"] - 2][1]
