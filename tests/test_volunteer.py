"""The volunteer worker runs from a clone on a stranger's computer with a bare Python: standard library only, batches
committed in step with redsim's search revision, and only searches made from scratch in the public repo."""
import ast
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parent.parent / "tools" / "volunteer"
sys.path.insert(0, str(KIT))
import worker  # noqa: E402


def test_worker_imports_only_the_standard_library():
    tree = ast.parse((KIT / "worker.py").read_text())
    mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    mods |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert mods <= set(sys.stdlib_module_names), mods - set(sys.stdlib_module_names)


def test_output_without_timing_is_the_same_text():
    a, s = worker.normalise('{"result":"found","sims":3,"checksum":"00ff","seconds":1.5,"eval":"x"}')
    b, _ = worker.normalise('{"result":"found","sims":3,"checksum":"00ff","seconds":99.0,"eval":"x"}')
    assert a == b and s == 1.5 and "seconds" not in a


def test_selftest_lines_are_recorded_for_this_search_revision():
    expected = json.loads((KIT / "selftest" / "expected.json").read_text())
    assert expected["revision"] == worker.revision(), "redsim/SEARCH_REVISION was raised: python -m scripts.volunteer selftest-record"


@pytest.mark.parametrize("name", sorted(p.parent.name for p in (KIT / "batches").glob("*/batch.json")))
def test_public_batch(name, tmp_path):
    batch = worker.load_public(name, root=tmp_path)
    assert batch.info["source"]["kind"] == "box", "only searches whose cases are made from scratch are public"
    assert batch.needs <= worker.revision()
    assert len(batch.units) == batch.info["units"]
    parts = [worker.part_of(u["unit"], 2) for u in batch.units]
    assert set(parts) == {1, 2} and abs(parts.count(1) - parts.count(2)) < len(parts) / 10


def test_parts_are_fixed_by_name():
    assert [worker.part_of("a12_2x6_d0.0_r0.4", n) for n in (1, 2, 3, 7)] == [1, 1, 1, 3]


def test_old_build_refuses_a_newer_batch():
    st = worker.checkout()
    with pytest.raises(SystemExit, match="git pull"):
        worker.check_build(st, worker.Batch("future", {"needs_revision": st["revision"] + 1}, [], KIT))
    with pytest.raises(SystemExit, match="setup"):
        worker.check_build(st | {"tree": "0" * 40}, worker.Batch("now", {}, [], KIT))


def test_paste_round_trip(tmp_path, monkeypatch):
    monkeypatch.setattr(worker, "WORK", tmp_path)
    (tmp_path / "b" / "results" / "failed").mkdir(parents=True)
    (tmp_path / "b" / "results" / "u1.json").write_text(json.dumps({"unit": "u1", "checksum": "00"}))
    (tmp_path / "b" / "results" / "failed" / "u2.0.json").write_text(json.dumps({"unit": "u2", "chunk": 0}))
    worker.cmd_paste(type("A", (), {"batch": "b"}))
    (out,) = tmp_path.glob("results-b-*.txt")
    data = worker.read_paste(out.read_text())
    assert data["results"] == [{"unit": "u1", "checksum": "00"}] and data["failed"] == [{"unit": "u2", "chunk": 0}]


def test_every_tracked_path_checks_out_on_windows():
    paths = subprocess.check_output(["git", "ls-files", "-z"], cwd=KIT.parent.parent, text=True).split("\0")
    reserved = re.compile(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?")
    bad = [p for p in paths if p and any(re.search(r'[<>:"|?*\\]', part) or part.endswith((".", " "))
                                         or reserved.fullmatch(part) for part in p.split("/"))]
    lower = [p.lower() for p in paths if p]
    assert not bad, f"Windows cannot check these out, so volunteers cannot clone the repo: {bad[:5]}"
    assert len(set(lower)) == len(lower), "two tracked paths differ only in case"
