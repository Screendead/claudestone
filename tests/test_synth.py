"""The plane machine (redstone/synth): every cell of every tick against redsim, and the circuit
with variables against itself with bools. Small samples; `python -m scripts.synth admit` runs the wide ones."""

import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "redsim" / "py"))
pytest.importorskip("redsim", reason="redsim's Python module is not built")

from redstone import fileformat, library  # noqa: E402
from redstone.synth import plane, ref, rounds  # noqa: E402

REPO = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("path", ["library/door/door_3x3_plane.redstone.yaml", "sketches/door/door_2x2_plane_routed.redstone.yaml"])
def test_doors_are_admitted(path):
    verdict, detail, changes = ref.compare_spec(fileformat.load(REPO / path), [5, 85], 170)
    assert verdict == "admitted" and changes > 100, detail


@pytest.mark.parametrize("name", ["piston_zero_tick_chain_same_tick", "spat_piston_fires_same_tick", "piston_moved_source_zero_tick_depower",
                                  "head_on_pistons_same_tick", "piston_retract_cancel_same_tick", "observer_pulse_spits_sticky_piston"])
def test_in_tick_mechanics_are_admitted(name):
    spec = fileformat.load(library.path_of(name))
    for t in spec.tests:
        verdict, detail, ticks = ref.compare_test(spec, t)
        assert verdict == "admitted" and ticks > 0, (t["name"], detail)


@pytest.mark.parametrize("profile", ["mixed", "repeaters"])
def test_random_walls_never_mismatch(profile):
    verdicts = [ref.compare(ref.random_case(7_000_003 + i, 6, 6, 40, profile=profile))[0] for i in range(40)]
    assert "mismatch" not in verdicts and verdicts.count("admitted") > 20


@pytest.mark.parametrize("machine", [plane, rounds])
def test_variables_agree_with_bools(machine):
    for i in range(25):
        seed = 9_000_001 + i
        case = ref.random_case(seed, 5, 5, 20, margin=2, profile="pistons")
        rng = random.Random(seed)
        cells = sorted(p for p, k in case["cells"].items() if k != "OS")
        alts = rng.sample([k for k in machine.DESIGN_KINDS if k not in ("OS", "AIR")], 2) + ["AIR"]
        assert ref.symbolic_check(case, rng.sample(cells, min(3, len(cells))), alts, machine=machine) is None, seed
