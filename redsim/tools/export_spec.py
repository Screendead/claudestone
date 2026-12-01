"""Write a library spec's load commands and input cells as a redsim test fixture.

    python3 tools/export_spec.py <spec name or path> <out>   (run with the repo's venv)

Lines: `cmd <command with ~ coordinates>` in Build.to_commands order (the spec's update_pass),
then `input <name> <x> <y> <z>` per input cell, then `test <name>` with `drive <name> <0|1>` and
`wait <n>` steps. Uses the repo's own loader, so the commands are the harness's."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path.home() / "development/redstone-ai"))
from redstone import fileformat, library  # noqa: E402

arg, out = sys.argv[1], sys.argv[2]
spec = fileformat.load(Path(arg) if Path(arg).is_file() else library.path_of(arg))
lines = [f"cmd {c}" for c in spec.build.to_commands(spec.update_pass)]
for name in spec.inputs:
    for x, y, z in spec.input_cells(name):
        lines.append(f"input {name} {x} {y} {z}")
for t in spec.tests:
    lines.append(f"test {t['name']}")
    for s in t.get("steps", []):
        if "drive" in s:
            lines += [f"drive {k} {int(v)}" for k, v in s["drive"].items()]
        elif "wait" in s:
            lines.append(f"wait {s['wait']}")
Path(out).write_text("\n".join(lines) + "\n")
print(f"{out}: {sum(l.startswith('cmd') for l in lines)} commands, {len(spec.tests)} tests")
