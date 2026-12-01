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


def test_scripted_piston_fires_on_its_landing_tick():
    """Power fires a piston in the tick another piston's short retraction lands it; a scripted
    event on that tick must fire too, not be refused because the cell still held a moving block."""
    spec = fileformat.load(timing.REPO / "sketches/door/door_3x3_motion.redstone.yaml")
    test = timing.pick_test(spec, None)
    A, B = (3, 0, 1), (3, 2, 1)
    sched = [timing.Event(30, A, 0), timing.Event(32, A, 1), timing.Event(32, B, 0), timing.Event(34, B, 1)]
    run = timing.simulate(spec, test, sched)
    assert not run.unfired
    assert [(e.tick, e.pos, e.kind) for e in run.events if e.pos == B][0] == (32, B, 0)


def test_landing_fire_replays_as_power_fires_it():
    """A pushed piston that lands in a short retraction's tick beside a redstone block fires in
    that tick under power; its scripted replay must give the same world on every tick."""
    from redstone.build import Build
    blocks = {(1, 1, 1): "sticky_piston[facing=east,extended=false]", (2, 1, 1): "sticky_piston[facing=up,extended=false]",
              (3, 1, 2): "redstone_block", (6, 1, 1): "stone"}
    spec = fileformat.Spec(name="landing", build=Build(blocks))

    def run(schedule):
        rig = timing.TimingRig(spec, schedule, size=(16, 16, 16))
        rig.load(spec.build, update="strict")
        for t in range(1, 30):
            if t in (5, 7):
                rig.sim.setblock(rig._at((0, 1, 1)), "redstone_block" if t == 5 else "air")
            rig.tick1()
        return rig.run_
    base = run(None)
    lands = [e for e in base.events if e.pos == (3, 1, 1)]
    assert lands and lands[0].tick == [e for e in base.events if e.pos == (1, 1, 1)][1].tick
    again = run(list(base.events))
    assert not again.unfired and again.frames == base.frames
