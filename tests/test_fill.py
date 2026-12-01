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
