"""Known answers for scripts.why and scripts.duty on tiny specs (tests/why/), run on redsim.
Skipped when the simulator's Python module is not built."""

from pathlib import Path

import pytest

from redstone import causes

try:
    causes._simrig()
except SystemExit:
    pytest.skip(causes.BUILD_HINT, allow_module_level=True)

from scripts import duty, why  # noqa: E402

HERE = Path(__file__).parent / "why"


def spec(name):
    return causes.find_spec(str(HERE / f"{name}.redstone.yaml"))


def text(name, cell, tick=None, why_not=False):
    s = spec(name)
    t = s.tests[0]
    c = why.parse_cell(s, cell)
    lines = why.why_not(s, t, c, tick, 8) if why_not else why.why(causes.run(s, t), c, tick, 8)
    return "\n".join(lines)


def jobs(name):
    d = duty.duties(spec(name), spec(name).tests)
    return {tuple(r["pos"]): {duty.job_text(j) for j in r["jobs"]} for r in d["blocks"]}, d["totals"]


def test_dust_and_repeater_chain():
    out = text("why_dust_repeater", "out", 22)
    assert "redstone_lamp @5,1,0 (out) lit=true at t22" in out
    assert "powered by repeater @4,1,0 (direct, 15)" in out
    assert "repeater @4,1,0 powered=true at t22" in out and "scheduled tick (queued t20, delay 2)" in out
    assert "dust x3 @3,1,0 .. @1,1,0" in out
    assert out.rstrip().endswith("harness: drive 0 1 0 on (input a) at t20")
    assert "lit=false" in text("why_dust_repeater", "out", 21)


def test_torch_inverter_goes_through_the_block():
    out = text("why_torch", "out", 24)
    assert "redstone_wall_torch @3,1,0 lit=false at t24" in out
    assert "update through white_concrete @2,1,0" in out
    assert "repeater @1,1,0 powered=true at t22" in out


def test_slime_carries_the_stone_both_ways():
    out = text("why_slime", "3,2,0", 23)
    assert "stone @2,2,0 starts moving to @3,2,0 (carried by glue from @2,1,0) at t21" in out
    assert "extend of sticky_piston @1,1,0" in out
    back = text("why_slime", "cargo", 26)
    assert "carried by glue from @3,1,0" in back and "retract of sticky_piston @1,1,0" in back
    j, _ = jobs("why_slime")
    assert j[(2, 2, 0)] == {"carried @2,1,0"}
    assert j[(2, 1, 0)] == {"carries @2,2,0", "moved"}
    assert j[(1, 1, 0)] == {"moves"}


def test_quasi_connectivity_without_an_update_is_a_bud():
    out = text("why_qc_bud", "piston", why_not=True)
    assert "redstone_block @1,3,0 (qc, 15)" in out
    assert "no update reached it" in out and "quasi-connectivity" in out


def test_push_limit_names_the_thirteenth_block():
    out = text("why_push_limit", "piston", why_not=True)
    assert "piston refused, extend blocked: push limit 12 at stone @14,1,0" in out
    j, totals = jobs("why_push_limit")
    assert j[(14, 1, 0)] == {"stops @1,1,0"}
    assert totals["single_job"] == 1


def test_duty_of_the_dust_line():
    j, totals = jobs("why_dust_repeater")
    assert j[(1, 1, 0)] == {"conducts @2,1,0"}
    assert j[(4, 1, 0)] == {"delays", "powers @5,1,0"}
    assert j[(1, 0, 0)] == {"supports @1,1,0"}
    assert j[(5, 1, 0)] == {"output"}
    assert j[(5, 0, 0)] == set()  # the lamp needs no floor
    assert totals["blocks"] == 10 and totals["no_job"] == 1
