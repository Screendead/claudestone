"""SimRig: the surface of redstone.harness.Rig that redstone.spec.run uses, on the simulator.

Like Rig it builds at an absolute origin (default: the main plot's), on the world's floor
(sandstone up to y=55 under the plot), after a clear and FLUSH_TICKS ticks, with the build's
own commands (Build.to_commands, so the spec's update pass). Inputs are redstone blocks set by
`setblock` between ticks; snapshots read the same block predicates as Rig's probe functions.
Levers and buttons are used as Rig.use does it (a setblock, then a clone of the block they hang
on, and a button's release set just before its tick). What the simulator does not port
(entities, data packs, most block-entity NBT) raises Unsupported instead of guessing.

Build the extension first: cargo build --release --features python, then
cp target/release/libredsim.dylib py/redsim.so
"""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import nbtpath  # noqa: E402
import redsim  # noqa: E402
from redstone.build import Build  # noqa: E402
from redstone.harness import BUTTON_TICKS, FLUSH_TICKS, PLAIN_SUPPORTS, _checks, attached_to, format_state, parse_state, signal  # noqa: E402
from redstone.plots import MAIN  # noqa: E402


class Unsupported(Exception):
    pass


def _snbt(text: str):
    """The SNBT subset the specs use: compounds, quoted strings, numbers with a b/s/i/l/f/d suffix."""
    i = 0

    def value():
        nonlocal i
        if text[i] == "{":
            i += 1
            out = {}
            while text[i] != "}":
                j = i
                while text[i] not in ":":
                    i += 1
                key = text[j:i].strip().strip('"')
                i += 1
                out[key] = value()
                if text[i] == ",":
                    i += 1
            i += 1
            return out
        if text[i] == '"':
            j = text.index('"', i + 1)
            s = text[i + 1:j]
            i = j + 1
            return ("s", s)
        j = i
        while i < len(text) and text[i] not in ",}":
            i += 1
        word = text[j:i]
        suffix = word[-1].lower()
        if suffix in "bslfd":
            return ({"b": "b", "s": "s16", "l": "l", "f": "f", "d": "d"}[suffix], float(word[:-1]) if suffix in "fd" else int(word[:-1]))
        if word in ("true", "false"):
            return ("b", int(word == "true"))
        return ("i", int(word))

    v = value()
    if i != len(text):
        raise Unsupported(f"NBT not modelled: {text}")
    return v


def _nbt_subset(want, have) -> bool:
    """NbtUtils.compareNbt with partial lists off: every key in `want` matches in `have`."""
    if isinstance(want, dict):
        return isinstance(have, dict) and all(k in have and _nbt_subset(v, have[k]) for k, v in want.items())
    if want[0] == "s" and want[0] == have[0]:
        return want[1] == have[1]
    if want[0] == "s" or have[0] == "s":
        return False
    return want[0] == have[0] and want[1] == have[1]


SENSORS = {"sculk_sensor", "calibrated_sculk_sensor"}
COMMAND_BLOCKS = ("command_block", "repeating_command_block", "chain_command_block")
COMMAND_KEYS = {"Command": "s", "auto": "b", "powered": "b", "conditionMet": "b", "SuccessCount": "i"}


def _command_block(nbt: str) -> dict:
    """A command block's NBT, as far as it is modelled: no command or "Searge", and its flags."""
    data = _snbt(nbt)
    if not isinstance(data, dict) or any(k not in COMMAND_KEYS or v[0] != COMMAND_KEYS[k] for k, v in data.items()):
        raise Unsupported(f"NBT not modelled: {nbt}")
    command = data.get("Command", ("s", ""))[1]
    if command.lower() not in ("", "searge"):
        raise Unsupported(f"command block commands are not modelled: {command}")
    return {"searge": command != "", "auto": bool(data.get("auto", ("b", 0))[1]),
            "powered": bool(data.get("powered", ("b", 0))[1]),
            "condition_met": bool(data.get("conditionMet", ("b", 0))[1]),
            "success_count": data.get("SuccessCount", ("i", 0))[1]}


FLOOR = "sandstone"  # the world's top layer (server.properties generator-settings), y <= 55
FLOOR_Y = 55
FLOOR_REACH = 12


class SimRig:
    server = None  # not on a server: spec.run reports to no watch director
    owner = None
    # The causal log (redsim/src/cause.rs), from placement on: None, "lazy" or "full".
    cause = None
    # Called with the rig after every tick, so steps run one tick at a time.
    on_tick = None
    # The game time when the build is placed: test tick 0.
    base = 0
    # Whether a sculk sensor is in the build, so every block's game events must be ported.
    listening = False

    def __init__(self, origin=MAIN.origin, size=MAIN.size, plot=MAIN.name):
        self.origin, self.size, self.plot = tuple(origin), tuple(size), plot
        self.heading, self.levels, self.pending = [], {}, []
        self.loaded = Build({})
        self.sim = redsim.Sim()

    def abs(self, pos) -> str:
        return " ".join(str(o + p) for o, p in zip(self.origin, pos))

    def _at(self, pos):
        return tuple(o + p for o, p in zip(self.origin, pos))

    def load(self, build, probe=None, drivers=frozenset(), update="all", functions=None, tags=None):
        if functions or tags:
            raise Unsupported("data-pack functions (door probes) are not modelled")
        if build.entities:
            raise Unsupported("entities are not modelled")
        bad = sorted({parse_state(s)[0] for s in build.blocks.values() if not redsim.Sim.supported(s.split("{", 1)[0])})
        if bad:
            raise Unsupported("blocks not ported: " + ", ".join(bad))
        names = {parse_state(s)[0].removeprefix("minecraft:") for s in build.blocks.values()}
        self.listening = bool(names & SENSORS)
        if self.listening:
            mute = sorted(n for n in names if not redsim.Sim.events_modelled(n))
            if mute:
                raise Unsupported("game events not ported beside a sculk sensor: " + ", ".join(mute))
        (lo, hi) = build.bounds()
        for a, b, s in zip(lo, hi, self.size):
            if a < 0 or b >= s:
                raise ValueError(f"build bounds {lo}..{hi} exceed rig size {self.size}")
        self.sim = redsim.Sim()
        ox, oy, oz = self.origin
        # Water spreads 7 cells and looks 4 further for a way down, all over the world's floor.
        for x in range(lo[0] - FLOOR_REACH, hi[0] + FLOOR_REACH + 1):
            for z in range(lo[2] - FLOOR_REACH, hi[2] + FLOOR_REACH + 1):
                for y in range(min(FLOOR_Y, oy - 1) - 1, FLOOR_Y + 1):
                    self.sim.setblock((ox + x, y, oz + z), FLOOR, True)
        self.sim.tick(FLUSH_TICKS)  # Rig.clear waits FLUSH_TICKS after clearing
        if self.cause:
            self.sim.cause_on(self.cause == "full")
        design = {p: b for p, b in build.blocks.items() if p not in drivers}
        self.loaded = Build(design, list(build.entities))
        self.build = Build(dict(design))
        self.pending = []
        self.probed = [p for p in sorted(self.build.blocks) if signal(self.build.blocks[p]) and (probe is None or p in probe)]
        for c in build.to_commands(update):
            self._local(c)
        self.base = self.sim.game_time
        self.placed = len(self.sim.causes()) if self.cause else 0

    def _local(self, command: str) -> tuple[bool, str]:
        """A command with `~` at the build origin."""
        if not self.cause or getattr(self, "_in_command", False):
            return self._command(command)
        self._in_command = True
        self.sim.cause_command(command)
        try:
            return self._command(command)
        finally:
            self.sim.cause_end()
            self._in_command = False

    def _command(self, command: str) -> tuple[bool, str]:
        t = command.split()
        if t[0] == "execute":
            t = t[1:]

        def rel(i):
            if not all(v.startswith("~") for v in t[i:i + 3]):
                raise Unsupported(f"absolute coordinates: {command}")
            return tuple(o + int(v[1:] or 0) for o, v in zip(self.origin, t[i:i + 3]))

        if t[0] == "setblock":
            block, _, nbt = t[4].partition("{")
            if not redsim.Sim.supported(block):
                raise Unsupported(f"block not ported: {t[4]}")
            if block.removeprefix("minecraft:").split("[")[0] in SENSORS:
                self.listening = True
            if self.listening and not redsim.Sim.events_modelled(block):
                raise Unsupported(f"game events not ported beside a sculk sensor: {t[4]}")
            strict = len(t) > 5 and t[5] == "strict"
            if nbt and parse_state(block)[0].removeprefix("minecraft:") in COMMAND_BLOCKS:
                ok = self.sim.setblock_command(rel(1), block, strict, **_command_block("{" + nbt))
            elif nbt:
                try:
                    ok = self.sim.setblock_nbt(rel(1), block, "{" + nbt, strict)
                except ValueError as e:
                    raise Unsupported(str(e)) from None
            else:
                ok = self.sim.setblock(rel(1), block, strict)
            return ok, "Changed the block" if ok else "Could not set the block"
        if t[0] == "clone":
            words = t[10:]
            masked = bool(words) and words[0] == "masked"
            if words and words[0] in ("replace", "masked"):
                words = words[1:]
            mode = words[0] if words and words[0] in ("force", "move", "normal") else "normal"
            strict = "strict" in words
            if words and words[0] == "filtered":
                raise Unsupported(f"command not modelled: {command}")
            n = self.sim.clone(rel(1), rel(4), rel(7), masked, mode, strict)
            return (n is not None), f"Successfully cloned {n} block(s)" if n else "No blocks were cloned"
        if t[:3] == ["item", "replace", "block"] and t[6].startswith("container.") and t[7] == "with" and len(t) <= 10:
            if "{" in t[8] or "[" in t[8]:
                raise Unsupported(f"command not modelled: {command}")
            x, y, z = rel(3)
            try:
                self.sim.item_replace((x, y, z), int(t[6].split(".")[1]), t[8], int(t[9]) if len(t) == 10 else 1)
            except ValueError as e:
                if str(e) == "not a container":
                    return False, f"Target position {x}, {y}, {z} is not a container"
                raise Unsupported(str(e)) from None
            return True, f"Replaced a slot at {x}, {y}, {z}"
        if t[0] == "data" and t[2] == "block" and not (t[1] == "get" and t[6:] == ["progress"]):
            return self._data(rel(3), t[1], " ".join(t[6:]), command)
        if t[:2] == ["data", "get"] and t[2] == "block" and t[6:] == ["progress"]:
            x, y, z = rel(3)
            v = self.sim.piston_progress((x, y, z))
            if v is None:
                return False, "The target block is not a block entity"
            return True, f"{x}, {y}, {z} has the following block data: {v!r}f"
        if t[0] == "positioned" and len(t) > 5 and t[4] in ("if", "unless") and t[5] == "entity":
            t = t[4:]  # only an item selector follows, which needs no position
        if t[0] in ("if", "unless") and t[1] == "entity" and re.search(r"\btype=(minecraft:)?item\b", t[2]):
            # No item entity exists unless a block dropped one: whatever else would spawn one is refused.
            if self.sim.items_dropped():
                raise Unsupported(f"command not modelled: {command}")
            if t[0] == "if":
                return False, "Test failed"
            if len(t) == 3:
                return True, "Test passed"
            if t[3] == "run":
                return self._local(" ".join(t[4:]))
            raise Unsupported(f"command not modelled: {command}")
        if t[0] in ("if", "unless"):
            # A chain of `if|unless block <x y z> <predicate>` clauses, optionally then `run ...`.
            i = 0
            count = None
            while i < len(t) and t[i] in ("if", "unless"):
                if t[i + 1:i + 3] == ["data", "block"]:
                    pos = rel(i + 3)
                    found = (int(self._data_matches(pos, t[i + 6])) if self.sim.sculk_frequency(pos) is not None
                             else self._data_count(pos, t[i + 6]))
                    if (found > 0) != (t[i] == "if"):
                        return False, "Test failed"
                    count = found if t[i] == "if" else 1
                    i += 7
                    continue
                if t[i + 1] != "block":
                    raise Unsupported(f"command not modelled: {command}")
                if self._matches(rel(i + 2), t[i + 5]) != (t[i] == "if"):
                    return False, "Test failed"
                count = None
                i += 6
            if i == len(t) and count is not None:
                return True, f"Test passed. Count: {count}"
            if i == len(t):
                return True, "Test passed"
            if t[i] == "run":
                return self._local(" ".join(t[i + 1:]))
        raise Unsupported(f"command not modelled: {command}")

    def _be(self, pos):
        """The block entity's data as a tag, or None when there is none."""
        try:
            text = self.sim.be_nbt(pos)
        except ValueError as e:
            raise Unsupported(str(e)) from None
        return None if text is None else nbtpath.parse(text)

    def _data_count(self, pos, path: str) -> int:
        """ExecuteCommand's `if data block`: how many tags the path selects."""
        tag = self._be(pos)
        if tag is None:
            return 0
        try:
            return len(nbtpath.select(nbtpath.path(path), tag))
        except nbtpath.PathError as e:
            raise Unsupported(str(e)) from None

    def _data(self, pos, op: str, rest: str, command: str) -> tuple[bool, str]:
        """`data get|merge|remove|modify block <pos> ...` (DataCommands, BlockDataAccessor)."""
        tag = self._be(pos)
        if tag is None:
            return False, "The target block is not a block entity"
        where = ", ".join(map(str, pos))
        modified = f"Modified block data of {where}"
        try:
            if op == "get":
                if not rest:
                    raise Unsupported(f"command not modelled: {command}")  # needs the metadata keys
                found = nbtpath.select(nbtpath.path(rest), tag)
                if not found:
                    return False, f"Found no elements matching {rest}"
                if len(found) > 1:
                    return False, "Only one NBT element allowed, but found multiple"
                return True, f"{where} has the following block data: {nbtpath.pretty(found[0][2])}"
            new = nbtpath.copy(tag)
            if op == "merge":
                nbtpath.merge(new, nbtpath.parse(rest))
                if nbtpath.same(new, tag):
                    return False, "Nothing changed. The specified properties already have these values"
            elif op == "remove":
                if nbtpath.remove(nbtpath.path(rest), new) == 0:
                    return False, f"Found no elements matching {rest}"
            elif op == "modify":
                m = re.fullmatch(r"(\S+) (append|set) value (.+)", rest)
                if not m:
                    raise Unsupported(f"command not modelled: {command}")
                value = nbtpath.parse(m.group(3))
                found = nbtpath.select(nbtpath.path(m.group(1)), new)
                if not found:
                    return False, f"Found no elements matching {m.group(1)}"
                for parent, key, t in found:
                    if m.group(2) == "append":
                        if isinstance(t, dict) or t[0] != "list":
                            raise Unsupported(f"command not modelled: {command}")
                        t[1].append(value)
                    elif isinstance(parent, dict) or (parent is not None and parent[0] == "list"):
                        (parent if isinstance(parent, dict) else parent[1])[key] = value
                    else:
                        raise Unsupported(f"command not modelled: {command}")
                if nbtpath.same(new, tag):
                    return False, "Nothing changed. The specified properties already have these values"
            else:
                raise Unsupported(f"command not modelled: {command}")
        except nbtpath.PathError as e:
            raise Unsupported(str(e)) from None
        try:
            self.sim.be_load(pos, nbtpath.to_snbt(new))
        except ValueError as e:
            raise Unsupported(str(e)) from None
        return True, modified

    def _data_matches(self, pos, nbt: str) -> bool:
        """`if data block <pos> <nbt>`: the block-entity NBT redsim models, a sculk sensor's frequency."""
        frequency = self.sim.sculk_frequency(pos)
        want = _snbt(nbt)
        if frequency is None or set(want) != {"last_vibration_frequency"}:
            raise Unsupported(f"block entity data not modelled: {nbt}")
        return _nbt_subset(want, {"last_vibration_frequency": ("i", frequency)})

    def _matches(self, pos, predicate: str) -> bool:
        """A block predicate, with an NBT part read from a moving piston's block entity."""
        if "{" not in predicate:
            return self.sim.matches(pos, predicate)
        block, nbt = predicate[:predicate.index("{")], predicate[predicate.index("{"):]
        if not self.sim.matches(pos, block):
            return False
        data = self.sim.piston_data(pos)
        if data is None:
            if parse_state(block)[0].removeprefix("minecraft:") == "moving_piston":
                return False
            tag = self._be(pos)  # BlockPredicateArgument: compareNbt against the entity's data
            if tag is None:
                return False
            try:
                return nbtpath.subset(nbtpath.parse(nbt), tag)
            except (nbtpath.PathError, AssertionError, IndexError) as e:
                raise Unsupported(f"NBT not modelled: {nbt}: {e}") from None
        moved, default, facing, extending, source, progress = data
        name, props = parse_state(moved)
        name = "minecraft:" + name.removeprefix("minecraft:")
        # BlockState.CODEC: a bare id for the default state, else FULL_CODEC's id and properties.
        state = ("s", name) if default else {"id": ("s", name), "properties": {k: ("s", v) for k, v in props.items()}}
        actual = {"blockState": state, "facing": ("i", facing), "extending": ("b", int(extending)),
                  "source": ("b", int(source)), "progress": ("f", progress)}
        return _nbt_subset(_snbt(nbt), actual)

    def step(self, n: int = 1) -> None:
        """As Rig.step: a pending button release is set just before the tick it is due in."""
        target = self.sim.game_time + n
        for due, pos in sorted(self.pending):
            if due <= target:
                self._advance(due - 1 - self.sim.game_time)
                self._set_powered(pos, False)
                self.pending.remove((due, pos))
        self._advance(target - self.sim.game_time)

    def _advance(self, n: int) -> None:
        if n <= 0:
            return
        if self.on_tick is None:
            self.sim.tick(n)
            return
        for _ in range(n):
            self.sim.tick(1)
            self.on_tick(self)

    def _value(self, pos) -> int:
        state = self.build.blocks[pos]
        block = parse_state(state)[0]
        for predicate, value in reversed(_checks(*signal(state))):
            if self.sim.matches(self._at(pos), f"{block}[{predicate}]"):
                return value  # the probe's last matching write wins; the checks are exclusive
        return 0

    def snapshot(self) -> dict:
        self.levels = {}
        return {p: self._value(p) for p in self.probed}

    def level(self, pos) -> int:
        state = self.build.blocks.get(pos, "")
        if state and parse_state(state)[0].removeprefix("minecraft:") == "comparator":
            out = self.sim.comparator_output(self._at(pos))
            if out is None:
                raise Unsupported(f"no comparator at {pos} to read")
            return out
        sig = signal(state) if state else None
        if not sig or sig[1] != "analog":
            raise Unsupported(f"level of {state or 'air'} is not modelled")
        return self._value(pos)

    def drive(self, pos, on: bool) -> None:
        if any(p < 0 or p >= s for p, s in zip(pos, self.size)):
            raise ValueError(f"driver {pos} outside rig")
        if pos in self.build.blocks:
            raise ValueError(f"driver {pos} overlaps the build")
        if self.cause:
            self.sim.cause_command(f"drive {' '.join(map(str, pos))} {'on' if on else 'off'}")
        self.sim.setblock(self._at(pos), "redstone_block" if on else "air", False)
        if self.cause:
            self.sim.cause_end()

    def use(self, pos) -> None:
        """Rig.use: flip a lever or press a button with a setblock and a clone of its support."""
        state = self.build.blocks[pos]
        block, props = parse_state(state)
        if block.removeprefix("minecraft:") != "lever" and not block.endswith("_button"):
            raise ValueError(f"{pos} is {state}, not a lever or button")
        powered = props.get("powered") == "true"
        if block.endswith("_button"):
            if powered:
                return
            name = "minecraft:" + block.removeprefix("minecraft:")
            self.pending.append((self.sim.game_time + BUTTON_TICKS.get(name, 30), pos))
        self._set_powered(pos, not powered)

    def _set_powered(self, pos, on: bool) -> None:
        block, props = parse_state(self.build.blocks[pos])
        props["powered"] = "true" if on else "false"
        state = format_state(block, props)
        self.build.blocks[pos] = state
        attached = attached_to(pos, props)
        support = self.build.blocks.get(attached, "")
        if parse_state(support)[0].removeprefix("minecraft:") not in PLAIN_SUPPORTS:
            raise ValueError(f"{pos} is attached to {support or 'nothing'}; only plain full blocks are emulated faithfully")
        if self.cause:
            self.sim.cause_command(f"use {' '.join(map(str, pos))} {'on' if on else 'off'}")
        self.sim.setblock(self._at(pos), state, False)
        self.sim.clone_self(self._at(attached))
        if self.cause:
            self.sim.cause_end()

    def run(self, command: str) -> str:
        m = re.match(r"execute positioned (-?\d+) (-?\d+) (-?\d+) (.*)$", command)
        if m and tuple(map(int, m.groups()[:3])) == self.origin:
            return self._local(m.group(4))[1]
        if command.startswith("title") or command.startswith("data merge entity"):
            return ""
        raise Unsupported(f"command not modelled: {command}")

    def command(self, command: str) -> tuple[bool, str]:
        return self._local(command)

    @property
    def display(self):
        """Where spec.run sends a plot's status-sign text: nowhere."""
        return self

    def cmd(self, command: str) -> str:
        if command.startswith("data merge entity") or command.startswith("title"):
            return ""
        raise Unsupported(f"command not modelled: {command}")
