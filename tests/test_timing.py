"""scripts.timing's replay: a schedule read off a redsim run, replayed with the pistons scripted,
must rebuild that run tick for tick, or an edited replay's differences are the harness's own."""

import pytest

from redstone import fileformat, library

timing = pytest.importorskip("scripts.timing")
if timing.redsim is None:
    pytest.skip("redsim's Python module is not built", allow_module_level=True)


@pytest.mark.parametrize("name", ["door_2x2_flush_harness_check", "extender_up4_plain_drivers", "door16_band_kick"])
def test_unedited_replay_is_the_run(name):
    spec = fileformat.load(library.path_of(name))
    test = timing.pick_test(spec, None)
    base = timing.simulate(spec, test)
    assert base.events and not base.error.startswith("redsim cannot")
    again = timing.simulate(spec, test, list(base.events))
    assert not again.unfired
    assert timing._diff(base, again, spec) == "same world as the original run on every tick"


def test_edit_moves_one_event():
    spec = fileformat.load(library.path_of("door_2x2_flush_harness_check"))
    test = timing.pick_test(spec, None)
    base = timing.simulate(spec, test)
    first = base.events[0]
    text = f"{first.pos[0]},{first.pos[1]},{first.pos[2]}: {first.tick}->{first.tick + 2}#0"
    moved = timing.edit(base.events, text)
    assert [(e.tick, e.pos) for e in moved if e.pos == first.pos][0] == (first.tick + 2, first.pos)
    new = timing.simulate(spec, test, moved)
    assert f"tick {first.tick}," in timing._diff(base, new, spec)
