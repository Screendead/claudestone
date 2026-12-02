"""Seeded oracle cases: the server's traces from Docker satellites, judged here against the game.

    python game/fuzz.py --profile P --seed N --count N [--sats dsat1,...] [--rejudge]

The traces are kept in game/target/oracle/ (the server's part is the slow one); the summary
(same, refused by reason, differing by signature with case indices) goes to stdout and to
game/target/oracle/<profile>_<seed>_<count>.summary.json. The generator, pack and decoders are
the ones on sys.path, so a detached worktree of another branch can be put first
(PYTHONPATH=<worktree>) to fuzz its profiles. Without --sats the idle Docker satellites are used."""

import argparse
import collections
import fcntl
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if sys.path and Path(sys.path[0]).resolve() == HERE:
    # Run as a script: game/ itself must not shadow the game package, and another checkout's
    # redstone (PYTHONPATH) must come before this one's.
    sys.path.pop(0)
    sys.path.append(str(HERE.parent))

from redstone.oracle import diff, generate  # noqa: E402

TARGET = HERE / "target" / "oracle"


def idle_sats(want: int = 4) -> list[str]:
    """Docker satellites whose rig.lock is free now (pytest's own test of idleness), running ones
    first; client.run starts one that is down, as pytest starts a spare."""
    from redstone import docker_sats
    out = []
    up = docker_sats.running()
    for name in sorted(docker_sats.BY_NAME, key=lambda n: (n not in up, n)):
        sat = docker_sats.BY_NAME[name]
        with open(sat.lock, "a") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            fcntl.flock(f, fcntl.LOCK_UN)
        out.append(name)
    return out[:want]


def traces(profile: str, seed: int, count: int, sats: list[str] | None, per: int = 250) -> tuple[list[dict], list[dict]]:
    cases = generate.batch(seed, count, profile)
    saved = TARGET / f"{profile}_{seed}_{count}.json"
    if saved.exists():
        return cases, json.loads(saved.read_text())
    from scripts import oracle
    sats = sats or idle_sats()
    if not sats:
        raise SystemExit("no idle Docker satellite")
    began = time.time()
    results = oracle.packed(cases, sats, None, per=per, traces=True)
    out = [r["trace"] for r in results]
    TARGET.mkdir(parents=True, exist_ok=True)
    saved.write_text(json.dumps(out))
    print(f"{count} {profile} traces from {sats} in {time.time() - began:.0f} s", file=sys.stderr)
    return cases, out


def judge(cases: list[dict], found: list[dict]) -> dict:
    from game import subject
    began = time.time()
    verdicts = {i: diff.judge(c, t, subject) for i, (c, t) in enumerate(zip(cases, found))}
    took = time.time() - began
    skips = collections.Counter(v["skip"][:90] for v in verdicts.values() if "skip" in v)
    buckets = diff.buckets(verdicts)
    return {"same": sum(1 for v in verdicts.values() if v.get("same")), "refused": sum(skips.values()),
            "refusals": dict(skips.most_common()), "differ": sum(len(m) for m in buckets.values()),
            "buckets": {sig: members[:20] for sig, members in buckets.items()},
            "first": {sig: verdicts[m[0]] for sig, m in list(buckets.items())[:10]},
            "judge_s": round(took, 1), "frames": sum(t["frames"] for t in found)}


def main(argv) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default="full")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--count", type=int, default=500)
    ap.add_argument("--sats", default=None)
    ap.add_argument("--per", type=int, default=250)
    ap.add_argument("--traces-only", action="store_true")
    a = ap.parse_args(argv)
    cases, found = traces(a.profile, a.seed, a.count, a.sats.split(",") if a.sats else None, a.per)
    if a.traces_only:
        return 0
    summary = {"profile": a.profile, "seed": a.seed, "count": a.count, **judge(cases, found)}
    (TARGET / f"{a.profile}_{a.seed}_{a.count}.summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if k not in ("buckets", "first")}
                     | {"buckets": {s: len(m) for s, m in summary["buckets"].items()}}))
    for sig, v in summary["first"].items():
        print(sig, v)
    return 1 if summary["differ"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
