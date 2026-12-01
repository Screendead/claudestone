"""library/<building block>/<variant>.redstone.yaml. Spec names are unique across folders,
because test ids, traces and packaged data packs are keyed by name alone.

$REDSTONE_SPEC_PATH names more spec folders (separated by the OS path separator), searched
after library/ and laid out like it: a spec's plot comes from its folder's name, so
<dir>/door/x.redstone.yaml builds in bigdoor. They are left out of library/INDEX.md."""

import os
from pathlib import Path

LIBRARY = Path(__file__).resolve().parent.parent / "library"
SUFFIX = ".redstone.yaml"


def extra_dirs() -> list[Path]:
    return [Path(d).expanduser().resolve() for d in os.environ.get("REDSTONE_SPEC_PATH", "").split(os.pathsep) if d]


def paths(extra: bool = True) -> list[Path]:
    found = sorted(LIBRARY.rglob("*" + SUFFIX))
    for d in extra_dirs() if extra else []:
        found += sorted(d.rglob("*" + SUFFIX))
    return found


def name_of(path: Path) -> str:
    return path.name.removesuffix(SUFFIX)


def path_of(name: str) -> Path:
    """The file of a spec name; a path to an existing spec file is returned as it is."""
    if name.endswith(SUFFIX) and Path(name).is_file():
        return Path(name).resolve()
    found = [p for p in paths() if name_of(p) == name]
    if len(found) != 1:
        raise LookupError(f"{name}: {len(found)} spec files have this name")
    return found[0]
