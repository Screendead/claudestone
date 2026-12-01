"""scripts.fill on a two-hole wire: the screen never rejects a fill spec.run passes, and an
alphabet with no working fill is reported proved empty. Needs redsim built (redsim/README.md)."""

import sys
from pathlib import Path

import pytest

from redstone import fileformat, holes

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "redsim" / "py"))
pytest.importorskip("redsim")

WIRE = """\
name: wire_sketch
palette:
  .: air
  '=': smooth_stone
  '-': redstone_wire
  a: {input: a}
  o: {output: out, block: redstone_lamp}
  x: {hole: link}
layers:
  0: |
    =====
  1: |
    a-xxo
holes:
  link: {states: %s}
tests:
- name: logic
  truth_table: |
    a | out
    0 | 0
    1 | 1
"""


def sketch(tmp_path, states: str) -> Path:
    p = tmp_path / "sketch" / "wire_sketch.redstone.yaml"
    p.parent.mkdir(exist_ok=True)
    p.write_text(WIRE % states)
    return p


def test_holes_round_trip(tmp_path):
    spec = fileformat.load(sketch(tmp_path, "[air, '@dust', 'repeater[facing=*,delay=1]', '@solid']"))
    again = tmp_path / "again.redstone.yaml"
    again.write_text(fileformat.dump(spec))
    back = fileformat.load(again)
    assert back.holes == spec.holes and back.hole_cells == spec.hole_cells == {(2, 1, 0): "link", (3, 1, 0): "link"}
    assert back.build.blocks == spec.build.blocks


def test_screen_keeps_every_passing_fill(tmp_path):
    from scripts import fill, fill_screen
    path = sketch(tmp_path, "[air, '@dust', 'repeater[facing=*,delay=1]', '@solid']")
    spec = fileformat.load(path)
    vs = holes.variables(spec)
    plot = fill.plot_of(path)
    tests, _ = fill._tests_simulated(spec, vs, plot, __import__("simrig"))
    every = list(holes.cheapest_first(vs))
    assert len(every) == holes.space(vs) == 49
    exact, _, refused, _ = fill.search_python(path, spec, vs, tests, None, 1, every)
    screened = fill_screen.run(path, spec, vs, plot, budget=None, remote=False, local=True, jobs=2)
    assert not refused and screened.complete and screened.evaluated == 49
    assert set(exact) <= set(screened.hits)
    dust = vs[0].states.index("redstone_wire")
    assert (dust, dust) in exact


def test_proved_empty(tmp_path, capsys):
    from scripts import fill
    assert fill.main([str(sketch(tmp_path, "[air, '@solid', glass]")), "--engine", "python", "--jobs", "1"]) == 1
    assert "proved empty" in capsys.readouterr().out


def test_grow_adds_the_missing_link(tmp_path):
    """A wire with one hole and a gap: the screen walks the region by added cells, counts the
    constrained space exactly, and keeps every fill spec.run passes; with no --grow-all it stops
    at the first count that passes."""
    from scripts import fill, fill_screen
    p = tmp_path / "sketch" / "wire_grow_sketch.redstone.yaml"
    p.parent.mkdir()
    p.write_text((WIRE % "[air, '@dust', '@solid']").replace("a-xxo", "a-x.o").replace(
        "link: {states", "link: {grow: 2, region: {box: [[1, 1, 0], [3, 2, 0]]}, states"))
    spec = fileformat.load(p)
    vs = holes.variables(spec)
    assert [v.cells[0] for v in vs if v.limit] == [(1, 2, 0), (2, 2, 0), (3, 1, 0), (3, 2, 0)]
    every = list(holes.cheapest_first(vs))
    assert len(every) == len(set(every)) == holes.space(vs) == 3 * (1 + 4 * 2 + 6 * 4)
    assert [holes.added(vs, c) for c in every] == sorted(holes.added(vs, c) for c in every)
    plot = fill.plot_of(p)
    tests, _ = fill._tests_simulated(spec, vs, plot, __import__("simrig"))
    exact, _, _, _ = fill.search_python(p, spec, vs, tests, None, 1, every)
    screened = fill_screen.run(p, spec, vs, plot, budget=None, remote=False, local=True, jobs=2, grow_all=True)
    assert screened.evaluated == len(every) and len(set(screened.hits)) == len(screened.hits)
    assert set(exact) <= set(screened.hits)
    dust, gap = vs[0].states.index("redstone_wire"), [v.cells[0] for v in vs].index((3, 1, 0))
    assert any(c[0] == dust and c[gap] and holes.added(vs, c) == 1 for c in exact)
    first = fill_screen.run(p, spec, vs, plot, budget=None, remote=False, local=True, jobs=2)
    assert list(first.levels) == [0, 1] and first.levels[0][1] == 0 and first.levels[1][1] > 0


def test_score_counts_checks_held(tmp_path):
    from scripts import fill, fill_screen
    spec = fileformat.load(sketch(tmp_path, "[air, '@dust']"))
    vs = holes.variables(spec)
    dust = vs[0].states.index("redstone_wire")
    gap, wire = fill_screen.score(spec, vs, fill.plot_of(sketch(tmp_path, "[air, '@dust']")), [(0, 0), (dust, dust)])
    assert wire.value == 1 and gap.what and 0 < gap.passed < gap.wants
