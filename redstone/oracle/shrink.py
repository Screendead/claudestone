"""Shrinks a case that diverges from a subject to a smaller one that diverges the same way.

`judge(cases)` gives a verdict per case (diff.judge, on a server); a candidate is kept only
if its first difference has the starting signature. A candidate has to stand: a cut that
takes the floor from under a dust makes the server drop the dust as it is placed, and a
subject that knows no support rule then differs in frame 0 over blocks the case was never
about. Such a candidate is replaced by what the server left of it and judged again
(`standing`). Candidates keep the case's origin: they are the same blocks at the same
coordinates, fewer of them. Each round's candidates go to `judge` together, and the first
that is kept, in a fixed order, is taken, so a shrink is repeatable.
"""

import time

from . import cases as cases_module
from . import states

RADII = (1, 2, 3, 4, 6, 8, 12)
# A simpler block to try in a block's place.
SIMPLER = [("sticky_piston", "piston"), ("slime_block", "stone"), ("honey_block", "stone"), ("smooth_stone", "stone"),
           ("cobblestone", "stone")]


def grown(case: dict, cut: dict, r: int) -> dict:
    """`cut` with the blocks of `case` within r cells of any of its blocks or inputs, and the
    inputs of `case` in its ticks, in a box that holds them all."""
    core = [b[:3] for b in cut["blocks"]] + [e[1:4] for e in cut["inputs"]]
    near = [b for b in case["blocks"] if any(max(abs(b[0] - x), abs(b[1] - y), abs(b[2] - z)) <= r for x, y, z in core)]
    inputs = [e for e in case["inputs"] if e[0] < cut["ticks"]]
    return cases_module.boxed({**cut, "blocks": near, "inputs": inputs}, 2)


def standing(judge, candidates: list[dict]) -> list[tuple[dict, dict]]:
    """Each candidate with its verdict; one of which the server dropped blocks in frame 0 is
    replaced by the candidate without those blocks, with that one's verdict."""
    candidates, verdicts = list(candidates), judge(candidates)
    fell = [i for i, verdict in enumerate(verdicts) if verdict.get("fell")]
    for i in fell:
        candidates[i] = {**candidates[i], "blocks": [b for b in candidates[i]["blocks"] if b[:3] not in verdicts[i]["fell"]]}
    if fell:
        for i, verdict in zip(fell, judge([candidates[i] for i in fell])):
            verdicts[i] = verdict
    return list(zip(candidates, verdicts))


class Shrinker:
    def __init__(self, case: dict, verdict: dict, judge, budget: float = 600, log=lambda text: None):
        self.case, self.verdict, self.log = case, verdict, log
        self.signature = verdict["signature"]
        self.deadline = time.time() + budget
        self.tested = 0

        def counted(cases: list[dict]) -> list[dict]:
            self.tested += len(cases)
            return judge(cases)

        self.judge = counted

    def take(self, candidates: list[dict]) -> bool:
        """Replace the case with the first candidate, as it stands, whose verdict is kept."""
        if not candidates or time.time() > self.deadline:
            return False
        for candidate, verdict in standing(self.judge, candidates):
            if self.keeps(verdict):
                self.case, self.verdict = candidate, verdict
                return True
        return False

    def keeps(self, verdict: dict) -> bool:
        """Whether a verdict is the difference being shrunk: its first difference has the
        signature, in a case the server left standing."""
        return verdict.get("signature") == self.signature and not verdict.get("fell")

    def with_blocks(self, blocks: list) -> dict:
        return {**self.case, "blocks": blocks}

    def truncate(self) -> None:
        ticks = min(self.case["ticks"], self.verdict["tick"] + 2)
        candidate = {**self.case, "ticks": ticks, "inputs": [e for e in self.case["inputs"] if e[0] < ticks]}
        if self.take([candidate]):
            self.log(f"truncated to {ticks} ticks")

    def near(self) -> None:
        """Keep only the blocks within a distance of the cell that differs, the least distance that works."""
        cx, cy, cz = self.verdict["cell"]
        candidates = [self.with_blocks([b for b in self.case["blocks"] if max(abs(b[0] - cx), abs(b[1] - cy), abs(b[2] - cz)) <= r])
                      for r in RADII]
        candidates = [c for c in candidates if len(c["blocks"]) < len(self.case["blocks"])]
        if self.take(candidates):
            self.log(f"kept the {len(self.case['blocks'])} blocks nearest the cell")

    def ddmin(self, key: str) -> None:
        """Delta debugging over the case's list `key`, removing complements of ever finer parts."""
        n = 2
        while len(self.case[key]) >= 2 and time.time() < self.deadline:
            items = self.case[key]
            n = min(n, len(items))
            size = len(items) / n
            parts = [items[round(i * size):round((i + 1) * size)] for i in range(n)]
            candidates = [{**self.case, key: [x for j, part in enumerate(parts) if j != i for x in part]} for i in range(n)]
            if self.take(candidates):
                n = max(n - 1, 2)
                self.log(f"{key}: {len(self.case[key])} left")
            elif n >= len(items):
                break
            else:
                n = min(n * 2, len(items))
        if len(self.case[key]) == 1 and self.take([{**self.case, key: []}]):
            self.log(f"{key}: none left")

    def simplify(self) -> None:
        """Swap blocks for simpler ones, one at a time, as long as any swap is kept."""
        while time.time() < self.deadline:
            candidates = []
            for i, (x, y, z, state) in enumerate(self.case["blocks"]):
                name, props = states.split(state)
                swaps = [states.join(new, props if new == "piston" else {}) for old, new in SIMPLER if old == name]
                if name == "repeater" and props.get("delay", "1") != "1":
                    swaps.append(states.join(name, {**props, "delay": "1"}))
                if name == "comparator":
                    swaps.append(states.join("repeater", {k: v for k, v in props.items() if k in ("facing", "powered")}))
                for new in swaps:
                    blocks = list(self.case["blocks"])
                    blocks[i] = [x, y, z, new]
                    candidates.append(self.with_blocks(blocks))
            if not self.take(candidates):
                break
            self.log("simplified one block")

    def crop(self) -> None:
        candidate = cases_module.boxed(self.case, 2)
        if candidate["box"] != self.case["box"] and self.take([candidate]):
            self.log(f"box cropped to {candidate['box']}")

    def run(self) -> tuple[dict, dict]:
        self.truncate()
        self.near()
        self.ddmin("blocks")
        self.ddmin("inputs")
        self.simplify()
        self.ddmin("blocks")
        self.crop()
        return self.case, self.verdict


def offline(case: dict, verdict: dict, subject, budget: float = 300) -> dict:
    """The case shrunk with the subject as the only judge: a candidate is kept while the subject
    still shows what it showed in the cell and frame of the verdict. No server is asked, so
    the result diverges only if the server says so afterwards; it is a cheap first cut."""
    tick, where, shown = verdict["tick"], tuple(verdict["cell"]), verdict["subject"]

    def judge(candidates: list[dict]) -> list[dict]:
        out = []
        for candidate in candidates:
            try:
                frames = subject.run({**candidate, "ticks": min(candidate["ticks"], tick)})
                same = repr(frames[tick].get(where, subject.AIR)) == shown
            except Exception:
                same = False
            out.append(verdict if same else {})
        return out

    return Shrinker(case, verdict, judge, budget).run()[0]
