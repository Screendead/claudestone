"""The volunteer worker runs on a stranger's computer with a bare Python: standard library only."""
import ast
import sys
from pathlib import Path

WORKER = Path(__file__).resolve().parent.parent / "tools" / "volunteer" / "worker.py"


def test_worker_imports_only_the_standard_library():
    tree = ast.parse(WORKER.read_text())
    mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    mods |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert mods <= set(sys.stdlib_module_names), mods - set(sys.stdlib_module_names)


def test_output_without_timing_is_the_same_text():
    sys.path.insert(0, str(WORKER.parent))
    import worker
    a, s = worker.normalise('{"result":"found","sims":3,"checksum":"00ff","seconds":1.5,"eval":"x"}')
    b, _ = worker.normalise('{"result":"found","sims":3,"checksum":"00ff","seconds":99.0,"eval":"x"}')
    assert a == b and s == 1.5 and "seconds" not in a
