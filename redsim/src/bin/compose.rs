//! Door search in causal order on the simulator itself (scripts/compose, docs/research/door_compose.md).
//!
//! A design is the probe's case with some cells free. A node is a partial design: decided cells,
//! and for every other free cell the set of states it may still take (it stands as air meanwhile).
//! The node's run is exact, and it logs which free cells the game read and when. A state in a free
//! cell is an option when putting it there changes the run no later than the run's first failure
//! (a block that has not acted by then cannot repair it); any other state stays in the cell's set
//! and is tried again when the cell's surroundings change. A child takes one option. So a block
//! is only ever placed where the run so far has reached it and it does something, and every
//! placement is judged by the game's own tick, 0-tick and same-tick behaviour included.
//!
//! usage: compose CASE --refill K [--draw D] [--seed S]     empty K slots (the probe's draw) and refill them
//!        compose CASE --free                                every slot free: build the door from its pinned cells
//!        compose CASE --replay                              every slot free; follow the case's own states (admission)
//!   common: [--nodes N] [--threads T] [--order best|dfs] [--all] [--max-blocks N] [--quiet]
//!   --plan: [--max-sims N] stop before the next node once N runs are done; the JSON line's checksum sums every run's candidate and outcome

use redsim::commands::{setblock, BlockInput};
use redsim::core::BlockPos;
use redsim::level::{Level, TouchLog};
use redsim::state::{Block, BlockState};
use std::collections::BinaryHeap;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};
use std::sync::{Condvar, Mutex};
use std::time::Instant;

const NONE: u32 = u32::MAX;

#[derive(Clone)]
struct Placed {
    input: BlockInput,
    nbt: Option<redsim::nbt::Value>,
}

fn parse_placed(s: &str) -> Placed {
    let (block, nbt) = match s.find('{') {
        Some(i) => (&s[..i], Some(&s[i..])),
        None => (s, None),
    };
    let input = BlockInput::parse(block.trim_start_matches("minecraft:")).unwrap_or_else(|| panic!("unknown block state {block}"));
    let nbt = nbt.map(|n| redsim::nbt::parse(n).unwrap_or_else(|e| panic!("NBT not modelled: {n}: {e}")));
    Placed { input, nbt }
}

fn place(level: &mut Level, p: BlockPos, b: &Placed, strict: bool) {
    match &b.nbt {
        None => {
            setblock(level, p, &b.input, strict);
        }
        Some(v) => {
            redsim::commands::setblock_nbt(level, p, &b.input, strict, v).unwrap_or_else(|e| panic!("NBT not modelled: {e}"));
        }
    }
}

type P3 = (i32, i32, i32);

#[derive(Clone, Copy, PartialEq)]
enum Goal {
    /// The doorway's blocks equal the case's own door's on every tick (the probe's test).
    Reference,
    /// Open (doorway all air) from tick `open` of each on-half, closed again from tick `close` of
    /// each off-half, at rest when each half ends, each cycle ending as the first did, and
    /// nothing outside the box ever changed.
    Door { open: u32, close: u32 },
}

struct Case {
    origin: P3,
    floor: (Placed, [i32; 6]),
    flush: u32,
    cmds: Vec<(P3, Placed, bool, String)>,
    /// The door the reference goal compares with, when it is not `cmds` with every slot as it stands
    /// (a case cut smaller than its door).
    ref_cmds: Vec<(P3, Placed, bool)>,
    /// Cells that must hold air on every tick (outside a cut case's box): a run that fills one is rejected.
    forbid: Vec<P3>,
    input: P3,
    settle: u32,
    cycles: u32,
    half: u32,
    watch: Vec<P3>,
    slots: Vec<(P3, usize)>,
    alpha: Vec<(String, Placed)>,
    goal: Goal,
    /// Door goal: the cells that may change (x0 x1 y0 y1 z0 z1, inclusive), and cells outside it that may too.
    boxr: Option<[i32; 6]>,
    volatile: Vec<P3>,
}

fn rel(w: &[&str]) -> P3 {
    let n = |s: &str| s.trim_start_matches('~').parse::<i32>().unwrap_or(0);
    (n(w[0]), n(w[1]), n(w[2]))
}

fn s_full(s: &str) -> &str {
    s.trim_start_matches("minecraft:")
}

fn load_case(path: &str) -> Case {
    let text = std::fs::read_to_string(path).expect("case file");
    let mut c = Case {
        origin: (0, 0, 0),
        floor: (parse_placed("sandstone"), [0; 6]),
        flush: 0,
        cmds: vec![],
        ref_cmds: vec![],
        forbid: vec![],
        input: (0, 0, 0),
        settle: 0,
        cycles: 0,
        half: 0,
        watch: vec![],
        slots: vec![],
        alpha: vec![],
        goal: Goal::Reference,
        boxr: None,
        volatile: vec![],
    };
    let mut slots: Vec<(P3, String)> = vec![];
    for line in text.lines().filter(|l| !l.trim().is_empty() && !l.starts_with('#')) {
        let w: Vec<&str> = line.split_whitespace().collect();
        match w[0] {
            "origin" => c.origin = rel(&w[1..4]),
            "floor" => {
                let v: Vec<i32> = w[2..8].iter().map(|s| s.parse().unwrap()).collect();
                c.floor = (parse_placed(w[1]), [v[0], v[1], v[2], v[3], v[4], v[5]]);
            }
            "flush" => c.flush = w[1].parse().unwrap(),
            "cmd" => {
                assert_eq!(w[1], "setblock", "only setblock commands: {line}");
                c.cmds.push((rel(&w[2..5]), parse_placed(w[5]), w.get(6) == Some(&"strict"), w[5].trim_start_matches("minecraft:").to_string()));
            }
            "refcmd" => {
                assert_eq!(w[1], "setblock", "only setblock commands: {line}");
                c.ref_cmds.push((rel(&w[2..5]), parse_placed(w[5]), w.get(6) == Some(&"strict")));
            }
            "forbid" => c.forbid.push(rel(&w[1..4])),
            "input" => c.input = rel(&w[1..4]),
            "schedule" => {
                c.settle = w[1].parse().unwrap();
                c.cycles = w[2].parse().unwrap();
                c.half = w[3].parse().unwrap();
            }
            "watch" => c.watch.push(rel(&w[1..4])),
            "slot" => slots.push((rel(&w[1..4]), w[4].trim_start_matches("minecraft:").to_string())),
            "alpha" => {
                let s = w[1].split('{').next().unwrap();
                let ok = redsim::state::BlockState::parse(s.trim_start_matches("minecraft:")).is_some_and(redsim::blocks::supported);
                if !ok {
                    eprintln!("alphabet: {} is not ported, left out", w[1]);
                } else if !c.alpha.iter().any(|a| a.0 == s_full(w[1])) {
                    c.alpha.push((s_full(w[1]).to_string(), parse_placed(w[1])));
                }
            }
            "goal" => {
                c.goal = match w[1] {
                    "reference" => Goal::Reference,
                    "door" => Goal::Door { open: w[2].parse().unwrap(), close: w[3].parse().unwrap() },
                    _ => panic!("goal: {line}"),
                }
            }
            "box" => {
                let v: Vec<i32> = w[1..7].iter().map(|s| s.parse().unwrap()).collect();
                c.boxr = Some([v[0], v[1], v[2], v[3], v[4], v[5]]);
            }
            "volatile" => c.volatile.push(rel(&w[1..4])),
            _ => panic!("case line: {line}"),
        }
    }
    // A slot outside the build is an empty cell of it: placed (as air) where Build.to_commands
    // would place it, bottom-up, then x, then z.
    for (p, s) in &slots {
        if !c.cmds.iter().any(|x| x.0 == *p) {
            let key = |q: &P3| (q.1, q.0, q.2);
            let at = c.cmds.iter().position(|x| key(&x.0) > key(p)).unwrap_or(c.cmds.len());
            c.cmds.insert(at, (*p, parse_placed(s), true, s.clone()));
        }
    }
    for (p, s) in slots {
        let i = c.cmds.iter().position(|x| x.0 == p).unwrap();
        c.slots.push((p, i));
        if !c.alpha.iter().any(|a| a.0 == s) {
            c.alpha.push((s.clone(), parse_placed(&s)));
        }
    }
    c
}

struct Rng(u64);
impl Rng {
    fn next(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9E3779B97F4A7C15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58476D1CE4E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D049BB133111EB);
        z ^ (z >> 31)
    }
    fn below(&mut self, n: u64) -> u64 {
        (self.next() as u128 * n as u128 >> 64) as u64
    }
}

fn arg(args: &[String], name: &str) -> Option<String> {
    args.iter().rposition(|a| a == name).map(|i| args[i + 1].clone())
}

fn fmix(mut z: u64) -> u64 {
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58476D1CE4E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D049BB133111EB);
    z ^ (z >> 31)
}

/// One run's term of the checksum: the candidate and its outcome. Terms are summed, so the
/// checksum does not depend on the order runs finish in.
fn outcome_term(assign: &[u8], magic: &[Magic], r: &Run) -> u64 {
    let mut h = 0x243F6A8885A308D3u64;
    for &a in assign {
        h = fmix(h ^ a as u64);
    }
    for m in magic {
        h = fmix(h ^ ((m.j as u64) << 16 | m.cell as u64) ^ 1 << 40);
    }
    let mut o = fmix(r.reject as u64 ^ (r.fail as u64) << 8 ^ (r.partial as u64) << 40);
    for &t in &r.th {
        o = fmix(o ^ t);
    }
    fmix(h ^ o.rotate_left(17) ^ r.active as u64)
}

#[inline]
fn mix(i: usize, s: u16) -> u64 {
    let mut z = (i as u64).wrapping_mul(0x9E3779B97F4A7C15) ^ (s as u64 + 1).wrapping_mul(0xC2B2AE3D27D4EB4F);
    z = (z ^ (z >> 29)).wrapping_mul(0xBF58476D1CE4E5B9);
    z ^ (z >> 32)
}

/// The search problem: the case with `free` of its cells open.
struct Problem {
    case: Case,
    ground: Level,
    /// Free cell -> index in case.cmds.
    free: Vec<usize>,
    free_abs: Vec<BlockPos>,
    cmd_free: Vec<Option<usize>>,
    air: u8,
    /// Every cell compared between runs: the build's bounds grown by one.
    region: Vec<BlockPos>,
    region_lo: BlockPos,
    region_hi: BlockPos,
    /// Free cell -> its region index.
    free_region: Vec<usize>,
    /// Free cell -> region cells within two steps of it.
    near: Vec<Vec<usize>>,
    /// Region cells that must never change (door goal).
    fixed: Vec<usize>,
    watch_abs: Vec<BlockPos>,
    reference: Vec<Vec<Block>>,
    /// --guide: cells outside the free ones that start as in the reference door, and their states
    /// in the reference after every tick. A run's `partial` is then how far they follow it.
    guide: Vec<BlockPos>,
    ref_guide: Vec<Vec<BlockState>>,
    ticks: u32,
    conductor: u128,
}

/// Wiring still owed: the observer in a free cell turns on in tick `j` of every half, on and off
/// alike, by a scheduled tick of its own, as if the cell it watches had changed. (A network of
/// observers answers both edges of the input with the same pulses, so a poke is owed in both.)
/// The plan search first makes the door work with real blocks and such pokes, then makes each
/// poke unnecessary: something real must change in the watched cell two ticks before.
#[derive(Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord, Debug)]
struct Magic {
    j: u16,
    cell: u16,
}

#[derive(Default)]
struct Run {
    /// 0 ran, 1 not at rest when placed, 2 refused by the simulator.
    reject: u8,
    /// Per tick run: the hash of the region.
    th: Vec<u64>,
    /// First tick that fails the goal; NONE when the whole schedule passes.
    fail: u32,
    /// Base runs: per free cell the tick and order of its first touch.
    touch: Vec<(u32, u32)>,
    /// Base runs: per free cell a hash of its touches and of the traces around it.
    sig: Vec<u64>,
    /// Base runs: per free cell the first tick a conductor there would be strongly powered.
    hot: Vec<u32>,
    /// Base runs: the state of every free cell after every tick.
    states: Vec<u16>,
    /// The focus cell's state after the build and after every tick.
    placed: u16,
    fstates: Vec<u16>,
    /// Cells whose state changed (base runs: pinned cells only).
    active: u32,
    /// Door goal: how many doorway cells were right at the failing tick.
    partial: u32,
    /// Plain runs: per region cell, the first tick it changed.
    changed_at: Vec<u32>,
    /// The tick of the half by which whatever is missing has to have happened.
    due: u32,
}

impl Problem {
    fn abs(&self, p: P3) -> BlockPos {
        BlockPos::new(self.case.origin.0 + p.0, self.case.origin.1 + p.1, self.case.origin.2 + p.2)
    }

    fn new(case: Case, free_slots: &[usize]) -> Problem {
        assert!(case.alpha.len() <= 128, "alphabet over 128 states");
        let o = case.origin;
        let abs = |p: P3| BlockPos::new(o.0 + p.0, o.1 + p.1, o.2 + p.2);
        let mut ground = Level::new();
        let [x0, x1, z0, z1, y0, y1] = case.floor.1;
        for x in x0..=x1 {
            for z in z0..=z1 {
                for y in y0..=y1 {
                    place(&mut ground, BlockPos::new(x, y, z), &case.floor.0, true);
                }
            }
        }
        for _ in 0..case.flush {
            ground.tick();
        }
        let free: Vec<usize> = free_slots.iter().map(|&s| case.slots[s].1).collect();
        let free_abs: Vec<BlockPos> = free.iter().map(|&i| abs(case.cmds[i].0)).collect();
        let mut cmd_free = vec![None; case.cmds.len()];
        for (f, &i) in free.iter().enumerate() {
            cmd_free[i] = Some(f);
        }
        let air = case.alpha.iter().position(|a| a.0 == "air").expect("air in the alphabet") as u8;
        let mut lo = (i32::MAX, i32::MAX, i32::MAX);
        let mut hi = (i32::MIN, i32::MIN, i32::MIN);
        for p in case.cmds.iter().map(|c| c.0).chain([case.input]) {
            lo = (lo.0.min(p.0), lo.1.min(p.1), lo.2.min(p.2));
            hi = (hi.0.max(p.0), hi.1.max(p.1), hi.2.max(p.2));
        }
        let (lo, hi) = ((lo.0 - 1, lo.1.max(0) , lo.2 - 1), (hi.0 + 1, hi.1 + 1, hi.2 + 1));
        let mut region = vec![];
        let mut rel_of = vec![];
        for y in lo.1..=hi.1 {
            for z in lo.2..=hi.2 {
                for x in lo.0..=hi.0 {
                    region.push(abs((x, y, z)));
                    rel_of.push((x, y, z));
                }
            }
        }
        let index = |p: P3| rel_of.iter().position(|q| *q == p).unwrap();
        let free_region: Vec<usize> = free.iter().map(|&i| index(case.cmds[i].0)).collect();
        let near = free
            .iter()
            .map(|&i| {
                let p = case.cmds[i].0;
                (0..rel_of.len()).filter(|&j| {
                    let q = rel_of[j];
                    let d = (p.0 - q.0).abs() + (p.1 - q.1).abs() + (p.2 - q.2).abs();
                    d > 0 && d <= 2
                }).collect()
            })
            .collect();
        let fixed = match case.boxr {
            Some(b) => (0..rel_of.len())
                .filter(|&j| {
                    let q = rel_of[j];
                    let inside = q.0 >= b[0] && q.0 <= b[1] && q.1 >= b[2] && q.1 <= b[3] && q.2 >= b[4] && q.2 <= b[5];
                    !inside && !case.volatile.contains(&q) && q != case.input
                })
                .collect(),
            None => vec![],
        };
        let watch_abs = case.watch.iter().map(|&w| abs(w)).collect();
        let ticks = case.cycles * 2 * case.half;
        let mut conductor = 0u128;
        for (i, a) in case.alpha.iter().enumerate() {
            let s = a.0.split('{').next().unwrap().trim_start_matches("minecraft:");
            if redsim::state::BlockState::parse(s).is_some_and(|s| s.is_redstone_conductor()) {
                conductor |= 1 << i;
            }
        }
        let mut p = Problem {
            region_lo: abs(lo),
            region_hi: abs(hi),
            case,
            ground,
            free,
            free_abs,
            cmd_free,
            air,
            region,
            free_region,
            near,
            fixed,
            watch_abs,
            reference: vec![],
            guide: vec![],
            ref_guide: vec![],
            ticks,
            conductor,
        };
        if p.case.goal == Goal::Reference {
            p.reference = p.reference_run();
        }
        p
    }

    fn build(&self, assign: &[u8]) -> Level {
        let mut level = self.ground.clone();
        for (i, (p, b, strict, _)) in self.case.cmds.iter().enumerate() {
            let b = match self.cmd_free[i] {
                Some(f) => &self.case.alpha[assign[f] as usize].1,
                None => b,
            };
            place(&mut level, self.abs(*p), b, *strict);
        }
        level
    }

    /// The case's own door, cell for cell: the doorway's blocks after every tick.
    fn reference_run(&self) -> Vec<Vec<Block>> {
        let watch = self.reference_states(&self.watch_abs);
        watch.iter().map(|row| row.iter().map(|s| s.block()).collect()).collect()
    }

    fn reference_build(&self) -> Level {
        let mut level = self.ground.clone();
        let own: Vec<_> = self.case.cmds.iter().map(|(p, b, s, _)| (*p, b.clone(), *s)).collect();
        for (p, b, strict) in if self.case.ref_cmds.is_empty() { &own } else { &self.case.ref_cmds } {
            place(&mut level, self.abs(*p), b, *strict);
        }
        level
    }

    /// Mechanism progress, finer than the doorway: a step that brings no doorway tick nearer can still
    /// make the fixed part of the door follow the reference for longer (a piston's first of two pulses).
    fn take_guide(&mut self) {
        let theirs = self.reference_build();
        let ours = self.build(&vec![self.air; self.free.len()]);
        let free: std::collections::HashSet<usize> = self.free_region.iter().copied().collect();
        self.guide = (0..self.region.len())
            .filter(|i| !free.contains(i) && theirs.peek(self.region[*i]) == ours.peek(self.region[*i]) && !self.watch_abs.contains(&self.region[*i]))
            .map(|i| self.region[i])
            .collect();
        self.ref_guide = self.reference_states(&self.guide);
    }

    fn reference_states(&self, cells: &[BlockPos]) -> Vec<Vec<BlockState>> {
        let mut level = self.reference_build();
        for _ in 0..self.case.settle {
            level.tick();
        }
        let input = self.abs(self.case.input);
        let (on, off) = (BlockInput::parse("redstone_block").unwrap(), BlockInput::parse("air").unwrap());
        let mut rows = vec![];
        for _ in 0..self.case.cycles {
            for drive in [&on, &off] {
                setblock(&mut level, input, drive, false);
                for _ in 0..self.case.half {
                    level.tick();
                    rows.push(cells.iter().map(|w| level.peek(*w)).collect());
                }
            }
        }
        rows
    }

    fn region_hash(&self, level: &Level) -> u64 {
        let mut h = 0;
        for (i, p) in self.region.iter().enumerate() {
            h ^= mix(i, level.peek(*p).0);
        }
        h
    }

    fn quiet(&self, level: &Level) -> bool {
        level.block_ticks.is_empty() && level.block_events.is_empty() && level.block_entity_tickers.is_empty() && level.pending_block_entity_tickers.is_empty()
    }

    /// Run `assign` up to and including tick `horizon`. `base`: log touches, hot cells and every
    /// free cell's states. `focus`: a free cell whose states to keep; without one the run ends at
    /// its first failure.
    fn run(&self, assign: &[u8], horizon: u32, base: bool, focus: Option<usize>) -> Run {
        self.run_with(assign, horizon, base, focus, &[])
    }

    fn run_with(&self, assign: &[u8], horizon: u32, base: bool, focus: Option<usize>, magic: &[Magic]) -> Run {
        match catch_unwind(AssertUnwindSafe(|| self.run_inner(assign, horizon, base, focus, magic))) {
            Ok(r) => r,
            Err(_) => Run { reject: 2, fail: 0, ..Default::default() },
        }
    }

    fn run_inner(&self, assign: &[u8], horizon: u32, base: bool, focus: Option<usize>, magic: &[Magic]) -> Run {
        let mut level = self.build(assign);
        let mut r = Run { fail: NONE, ..Default::default() };
        let placed: Vec<u16> = self.region.iter().map(|p| level.peek(*p).0).collect();
        let h0 = self.region_hash(&level);
        if let Some(f) = focus {
            r.placed = placed[self.free_region[f]];
        }
        for _ in 0..self.case.settle {
            level.tick();
        }
        if self.region_hash(&level) != h0 || !self.quiet(&level) {
            r.reject = 1;
            r.fail = 0;
            return r;
        }
        let nf = self.free.len();
        let ticks = self.ticks.min(horizon.saturating_add(1));
        // A cell's trace starts with what was placed: a static conductor beside a cell changes what the cell may do.
        let mut cellh: Vec<u64> = if base { placed.iter().enumerate().map(|(i, s)| mix(i, *s)).collect() } else { vec![] };
        let mut changed = if base { vec![false; self.region.len()] } else { vec![] };
        let mut last = if base { placed.clone() } else { vec![] };
        if base {
            level.touch = Some(Box::new(TouchLog::new(self.region_lo, self.region_hi, level.game_time)));
            r.hot = vec![NONE; nf];
            r.states = Vec::with_capacity(nf * ticks as usize);
        }
        let mut moved = if !base && focus.is_none() { vec![NONE; self.region.len()] } else { vec![] };
        let observer_block = Block::by_name("observer").unwrap();
        let input = self.abs(self.case.input);
        let (on, off) = (BlockInput::parse("redstone_block").unwrap(), BlockInput::parse("air").unwrap());
        let half = self.case.half;
        let mut ends: [Option<u64>; 2] = [None, None];
        let mut held = vec![true; self.watch_abs.len()];
        let mut writes = level.writes;
        let mut t = 0u32;
        'run: for _ in 0..self.case.cycles {
            for (phase, drive) in [&on, &off].into_iter().enumerate() {
                if t >= ticks {
                    break 'run;
                }
                setblock(&mut level, input, drive, false);
                for j in 1..=half {
                    if t >= ticks {
                        break 'run;
                    }
                    for m in magic {
                        let at = self.free_abs[m.cell as usize];
                        let lead = (m.j as u32).min(2) - 1;
                        if m.j as u32 == j + lead && level.peek(at).block() == observer_block {
                            level.schedule_tick(at, observer_block, lead as i32 + 1, redsim::ticks::TickPriority::Normal);
                        }
                    }
                    level.tick();
                    // A tick that wrote no block leaves every hash and check as it was.
                    let still = level.writes == writes && t > 0;
                    writes = level.writes;
                    let mut h = 0;
                    if still {
                        h = *r.th.last().unwrap();
                        if base {
                            for f in 0..nf {
                                r.states.push(last[self.free_region[f]]);
                            }
                        }
                    } else if base {
                        for (i, p) in self.region.iter().enumerate() {
                            let s = level.peek(*p).0;
                            h ^= mix(i, s);
                            if s != last[i] {
                                last[i] = s;
                                changed[i] = true;
                                cellh[i] = (cellh[i] ^ mix(t as usize, s)).wrapping_mul(0x100000001B3);
                            }
                        }
                        for f in 0..nf {
                            r.states.push(last[self.free_region[f]]);
                        }
                        let log = level.touch.take();
                        for f in 0..nf {
                            if r.hot[f] == NONE && level.get_direct_signal_to(self.free_abs[f]) > 0 {
                                r.hot[f] = t;
                            }
                        }
                        level.touch = log;
                    } else if focus.is_none() {
                        for (i, p) in self.region.iter().enumerate() {
                            let s = level.peek(*p).0;
                            h ^= mix(i, s);
                            if s != placed[i] && moved[i] == NONE {
                                moved[i] = t;
                            }
                        }
                    } else {
                        h = self.region_hash(&level);
                    }
                    r.th.push(h);
                    if !still && self.case.forbid.iter().any(|q| !level.peek(self.abs(*q)).is_air()) {
                        r.reject = 3;
                        r.fail = 0;
                        return r;
                    }
                    if let Some(f) = focus {
                        r.fstates.push(level.peek(self.free_abs[f]).0);
                    }
                    match self.case.goal {
                        Goal::Reference => {
                            if !self.guide.is_empty() && r.partial == 0 {
                                let bad = self.guide.iter().zip(&self.ref_guide[t as usize]).filter(|(p, s)| level.peek(**p) != **s).count();
                                if bad > 0 {
                                    r.partial = (t + 1) * 65536 + 65535 - bad.min(65535) as u32;
                                }
                            }
                            let row = &self.reference[t as usize];
                            if r.fail == NONE && self.watch_abs.iter().zip(row).any(|(w, b)| level.peek(*w).block() != *b) {
                                r.fail = t;
                                r.due = j;
                                if r.partial == 0 && !self.guide.is_empty() {
                                    r.partial = (t + 1) * 65536 + 65535;
                                }
                                if focus.is_none() {
                                    break 'run;
                                }
                            }
                        }
                        // Every check counts, so a run is scored on the whole schedule: each doorway
                        // cell open from `open` to the end of each on-half and back from `close` to
                        // the end of each off-half, each half ending at rest, each cycle as the first.
                        Goal::Door { open, close } => {
                            if !still && self.fixed.iter().any(|&i| level.peek(self.region[i]).0 != placed[i]) {
                                r.reject = 3;
                                r.fail = 0;
                                return r;
                            }
                            if j >= [open, close][phase] {
                                for (k, w) in self.watch_abs.iter().enumerate() {
                                    let right = if phase == 0 { level.peek(*w).is_air() } else { level.peek(*w) == self.ground_door(w, &placed) };
                                    held[k] &= right;
                                }
                            }
                            if j == half {
                                let mut good = held.iter().filter(|h| **h).count() as u32;
                                held.iter_mut().for_each(|h| *h = true);
                                good += self.quiet(&level) as u32;
                                good += match ends[phase] {
                                    None => {
                                        ends[phase] = Some(h);
                                        1
                                    }
                                    Some(e) => (e == h) as u32,
                                };
                                if good != self.watch_abs.len() as u32 + 2 && r.fail == NONE {
                                    r.fail = 0;
                                    r.due = [open, close][phase];
                                }
                                r.partial += good;
                            }
                        }
                    }
                    t += 1;
                }
            }
        }
        if !base {
            r.active = moved.iter().filter(|m| **m != NONE).count() as u32;
            r.changed_at = moved;
        }
        if base {
            let log = level.touch.take().unwrap();
            r.touch = self.free_abs.iter().map(|p| log.first(*p).map_or((NONE, NONE), |(tick, order)| (tick.saturating_sub(1), order))).collect();
            r.sig = (0..nf)
                .map(|f| {
                    let mut s = log.reads(self.free_abs[f]) ^ (r.hot[f] as u64).wrapping_mul(0x9E3779B97F4A7C15);
                    for &j in &self.near[f] {
                        s = (s ^ cellh[j]).wrapping_mul(0x100000001B3);
                    }
                    s
                })
                .collect();
            let frees: Vec<usize> = self.free_region.clone();
            r.active = (0..self.region.len()).filter(|i| changed[*i] && !frees.contains(i)).count() as u32;
        }
        r
    }

    fn ground_door(&self, w: &BlockPos, placed: &[u16]) -> redsim::state::BlockState {
        let i = self.region.iter().position(|p| p == w).unwrap();
        redsim::state::BlockState(placed[i])
    }
}

#[derive(Clone)]
struct Node {
    /// Per free cell: the state it holds (air until decided).
    assign: Vec<u8>,
    decided: Vec<bool>,
    /// Per free cell: the states it may still take.
    dom: Vec<u128>,
    /// Per free cell: Run::sig when its states were last tried (0: never).
    sig: Vec<u64>,
    /// Per free cell: states that were options at an ancestor and were not taken, to try again.
    again: Vec<u128>,
    blocks: u16,
    key: (u32, u32, u32),
    serial: u64,
}

impl PartialEq for Node {
    fn eq(&self, o: &Self) -> bool {
        self.serial == o.serial
    }
}
impl Eq for Node {}
impl PartialOrd for Node {
    fn partial_cmp(&self, o: &Self) -> Option<std::cmp::Ordering> {
        Some(self.cmp(o))
    }
}
impl Ord for Node {
    fn cmp(&self, o: &Self) -> std::cmp::Ordering {
        self.key.cmp(&o.key).then(o.serial.cmp(&self.serial))
    }
}

struct Option1 {
    cell: usize,
    state: u8,
    /// First tick its run differs from the node's.
    at: u32,
    /// First tick its run fails, and how many cells changed up to then.
    fail: u32,
    active: u32,
    same: u64,
}

#[derive(Default)]
struct Stats {
    nodes: AtomicU64,
    sims: AtomicU64,
    cells: AtomicU64,
    options: AtomicU64,
    rejected: AtomicU64,
    refused: AtomicU64,
    leaves: AtomicU64,
}

struct Expansion {
    base: Run,
    options: Vec<Option1>,
    /// The node with its sets narrowed by what this expansion learnt.
    node: Node,
}

/// Run the node, and every state of every free cell the run touched whose surroundings changed
/// since it was last tried.
fn expand(p: &Problem, mut node: Node, stats: &Stats) -> Expansion {
    let base = p.run(&node.assign, NONE, true, None);
    stats.sims.fetch_add(1, Ordering::Relaxed);
    let mut options = vec![];
    if base.reject != 0 || base.fail == NONE {
        return Expansion { base, options, node };
    }
    let horizon = base.fail;
    let nf = p.free.len();
    let mut order: Vec<usize> = (0..nf).filter(|&f| !node.decided[f] && base.touch[f].0 != NONE && base.touch[f].0 <= horizon).collect();
    order.sort_by_key(|&f| base.touch[f].1);
    let ticks = base.th.len().min(horizon as usize + 1);
    for f in order {
        let whole = node.sig[f] != base.sig[f] | 1;
        let tries = if whole { node.dom[f] } else { node.dom[f] & node.again[f] };
        node.sig[f] = base.sig[f] | 1;
        node.again[f] = 0;
        if tries & !(1 << p.air) == 0 {
            continue;
        }
        stats.cells.fetch_add(1, Ordering::Relaxed);
        let fr = p.free_region[f];
        let mut assign = node.assign.clone();
        for a in 0..p.case.alpha.len() as u8 {
            if a == p.air || tries >> a & 1 == 0 {
                continue;
            }
            assign[f] = a;
            let r = p.run(&assign, horizon, false, Some(f));
            stats.sims.fetch_add(1, Ordering::Relaxed);
            if r.reject != 0 {
                node.dom[f] &= !(1 << a);
                (if r.reject == 2 { &stats.refused } else { &stats.rejected }).fetch_add(1, Ordering::Relaxed);
                continue;
            }
            let mut at = NONE;
            for t in 0..ticks {
                let theirs = r.th[t] ^ mix(fr, r.fstates[t]);
                let ours = base.th[t] ^ mix(fr, base.states[t * nf + f]);
                if theirs != ours || r.fstates[t] != r.placed {
                    at = t as u32;
                    break;
                }
            }
            if at == NONE && p.conductor >> a & 1 == 1 && base.hot[f] <= horizon {
                at = base.hot[f];
            }
            if at != NONE {
                let whole = p.run(&assign, NONE, false, None);
                stats.sims.fetch_add(1, Ordering::Relaxed);
                // The region's trace without this cell: options that leave the same one are one choice so far.
                let mut same = 0u64;
                for t in 0..ticks.min(r.th.len()) {
                    same = (same ^ r.th[t] ^ mix(fr, r.fstates[t])).wrapping_mul(0x100000001B3);
                }
                options.push(Option1 { cell: f, state: a, at, fail: whole.fail, active: whole.active, same });
            }
        }
    }
    stats.options.fetch_add(options.len() as u64, Ordering::Relaxed);
    Expansion { base, options, node }
}

fn show(p: &Problem, node: &Node) -> String {
    (0..p.free.len())
        .filter(|&f| node.decided[f])
        .map(|f| {
            let q = p.case.cmds[p.free[f]].0;
            format!("{},{},{}={}", q.0, q.1, q.2, p.case.alpha[node.assign[f] as usize].0)
        })
        .collect::<Vec<_>>()
        .join(";")
}

/// A node of the plan search: real blocks, and stand-ins for wiring still owed.
#[derive(Clone)]
struct Plan {
    assign: Vec<u8>,
    magic: Vec<Magic>,
    blocks: u32,
    key: (u32, u32, u32, i64),
    serial: u64,
}

impl PartialEq for Plan {
    fn eq(&self, o: &Self) -> bool {
        self.serial == o.serial
    }
}
impl Eq for Plan {}
impl PartialOrd for Plan {
    fn partial_cmp(&self, o: &Self) -> Option<std::cmp::Ordering> {
        Some(self.cmp(o))
    }
}
impl Ord for Plan {
    fn cmp(&self, o: &Self) -> std::cmp::Ordering {
        self.key.cmp(&o.key).then(o.serial.cmp(&self.serial))
    }
}

fn dist(a: P3, b: P3) -> i32 {
    (a.0 - b.0).abs() + (a.1 - b.1).abs() + (a.2 - b.2).abs()
}

struct Planner<'a> {
    p: &'a Problem,
    rel: Vec<P3>,
    region_rel: Vec<P3>,
    sims: AtomicU64,
    checksum: AtomicU64,
    wide: bool,
    threads: usize,
    /// How many ticks before the poke it replaces a new one may come.
    back: u32,
    /// Free cell -> the free cells within `reach` steps (a conductor or quasi-connectivity carries power two).
    beside: Vec<Vec<u16>>,
    /// The alphabet's observers.
    observers: Vec<u8>,
}

impl<'a> Planner<'a> {
    fn new(p: &'a Problem, wide: bool, threads: usize, back: u32, reach: i32) -> Planner<'a> {
        let rel: Vec<P3> = p.free.iter().map(|&i| p.case.cmds[i].0).collect();
        let o = p.case.origin;
        let region_rel = p.region.iter().map(|q| (q.x - o.0, q.y - o.1, q.z - o.2)).collect();
        let beside = rel.iter().map(|a| (0..rel.len()).filter(|&g| { let d = dist(*a, rel[g]); d > 0 && d <= reach }).map(|g| g as u16).collect()).collect();
        let observers = (0..p.case.alpha.len() as u8).filter(|a| p.case.alpha[*a as usize].0.starts_with("observer[")).collect();
        Planner { p, rel, region_rel, sims: AtomicU64::new(0), checksum: AtomicU64::new(0), wide, threads, back, beside, observers }
    }

    fn value(&self, assign: &[u8], magic: &[Magic]) -> Run {
        self.sims.fetch_add(1, Ordering::Relaxed);
        let r = self.p.run_with(assign, NONE, false, None, magic);
        self.checksum.fetch_add(outcome_term(assign, magic, &r), Ordering::Relaxed);
        r
    }

    /// How late a poke is for the activity nearest to it in the run: 0 or more when an
    /// observer line from something that already changes could reach it in time.
    fn slack(&self, run: &Run, m: Magic) -> i64 {
        let c = self.rel[m.cell as usize];
        let mut best = i64::MIN;
        for (i, &t) in run.changed_at.iter().enumerate() {
            if t != NONE && (t as i64) < m.j as i64 {
                best = best.max(m.j as i64 - t as i64 - 2 * dist(c, self.region_rel[i]) as i64);
            }
        }
        best
    }

    /// Run every candidate, on `threads` threads.
    fn runs(&self, cands: &[(Vec<u8>, Vec<Magic>)]) -> Vec<Run> {
        let next = AtomicUsize::new(0);
        let out: Vec<Mutex<Option<Run>>> = cands.iter().map(|_| Mutex::new(None)).collect();
        std::thread::scope(|s| {
            for _ in 0..self.threads.min(cands.len()).max(1) {
                s.spawn(|| loop {
                    let i = next.fetch_add(1, Ordering::Relaxed);
                    if i >= cands.len() {
                        break;
                    }
                    *out[i].lock().unwrap() = Some(self.value(&cands[i].0, &cands[i].1));
                });
            }
        });
        out.into_iter().map(|m| m.into_inner().unwrap().unwrap()).collect()
    }

    /// A real observer in a free cell with a poke: every one that may be added in `cells` at ticks `from..=to`.
    fn poked(&self, node_magic: &[Magic], assign: &[u8], cells: &[u16], from: u32, to: u32) -> Vec<(Vec<u8>, Vec<Magic>)> {
        let half = self.p.case.half;
        let mut v = vec![];
        for &g in cells {
            if assign[g as usize] != self.p.air {
                continue;
            }
            for &o in &self.observers {
                if !self.feedable(g, o) {
                    continue;
                }
                let mut with = assign.to_vec();
                with[g as usize] = o;
                for j in from.max(1)..=to.min(half - 5) {
                    let mut magic = node_magic.to_vec();
                    magic.push(Magic { j: j as u16, cell: g });
                    v.push((with.clone(), magic));
                }
            }
        }
        v
    }

    fn watched(&self, cell: u16, observer: u8) -> P3 {
        let name = &self.p.case.alpha[observer as usize].0;
        let step = match redsim::state::BlockState::parse(name).unwrap().get("facing").unwrap() {
            "north" => (0, 0, -1),
            "south" => (0, 0, 1),
            "west" => (-1, 0, 0),
            "east" => (1, 0, 0),
            "down" => (0, -1, 0),
            _ => (0, 1, 0),
        };
        let c = self.rel[cell as usize];
        (c.0 + step.0, c.1 + step.1, c.2 + step.2)
    }

    /// Could the cell this observer watches ever change: a free cell, or one of the build's blocks.
    fn feedable(&self, cell: u16, observer: u8) -> bool {
        let w = self.watched(cell, observer);
        self.rel.contains(&w) || self.p.case.cmds.iter().any(|c| c.0 == w && c.3 != "air")
    }

    fn child(&self, node: &Plan, c: (Vec<u8>, Vec<Magic>)) -> Plan {
        let blocks = c.0.iter().filter(|a| **a != self.p.air).count() as u32;
        Plan { assign: c.0, magic: c.1, blocks, ..node.clone() }
    }

    /// The moves from a node, each a (plan, run) that does better than `base` did.
    fn moves(&self, node: &Plan, base: &Run) -> Vec<(Plan, Run, i64)> {
        let p = self.p;
        let nf = p.free.len();
        let all: Vec<u16> = (0..nf as u16).collect();
        let mut out = vec![];
        let members = |assign: &[u8], cells: &[u16]| {
            let mut v = vec![];
            for &f in cells {
                if assign[f as usize] != p.air {
                    continue;
                }
                for a in (0..p.case.alpha.len() as u8).filter(|a| *a != p.air) {
                    let mut with = assign.to_vec();
                    with[f as usize] = a;
                    v.push((f, with));
                }
            }
            v
        };
        if base.fail != NONE {
            // The door stops short. A real block that gets it further by itself, or a poked observer
            // in a free cell before the failure; if neither, a real block with a poked observer near it.
            let jf = base.due;
            let now = (base.fail, base.partial);
            let better = |r: &Run| r.reject == 0 && (r.fail, r.partial) > now;
            let singles = members(&node.assign, &all);
            let cands: Vec<_> = singles.iter().map(|(_, a)| (a.clone(), node.magic.clone())).collect();
            let alone = self.runs(&cands);
            let mut pairs = vec![];
            for ((f, assign), r) in singles.into_iter().zip(alone) {
                if r.reject != 0 {
                    continue;
                }
                if better(&r) {
                    out.push((self.child(node, (assign, node.magic.clone())), r, 0));
                } else {
                    pairs.push((f, assign));
                }
            }
            let cands = self.poked(&node.magic, &node.assign, &all, 1, jf);
            let runs = self.runs(&cands);
            for (c, r) in cands.into_iter().zip(runs) {
                if better(&r) {
                    let s = self.slack(base, *c.1.last().unwrap());
                    out.push((self.child(node, c), r, s));
                }
            }
            if !out.is_empty() {
                return out;
            }
            let singles = pairs;
            let pairs: Vec<_> = singles.iter().flat_map(|(f, assign)| self.poked(&node.magic, assign, &self.beside[*f as usize], jf.saturating_sub(self.back), jf)).collect();
            let runs = self.runs(&pairs);
            for (c, r) in pairs.into_iter().zip(runs) {
                if better(&r) {
                    let s = self.slack(base, *c.1.last().unwrap());
                    out.push((self.child(node, c), r, s));
                }
            }
            if !out.is_empty() {
                return out;
            }
            // Still nothing: two real blocks near each other (a conductor and the piston it powers, say).
            let mut twos = vec![];
            for (f, assign) in &singles {
                for &g in self.beside[*f as usize].iter().filter(|g| **g > *f && assign[**g as usize] == p.air) {
                    for a in (0..p.case.alpha.len() as u8).filter(|a| *a != p.air) {
                        let mut with = assign.clone();
                        with[g as usize] = a;
                        twos.push((with, node.magic.clone()));
                    }
                }
            }
            let runs = self.runs(&twos);
            for (c, r) in twos.into_iter().zip(runs) {
                if better(&r) {
                    out.push((self.child(node, c), r, 0));
                }
            }
            // Or a poked observer is the wrong block for its cell: another block there (or none) and
            // a poked observer near it on the same schedule, if the door does no worse for it.
            let mut swaps = vec![];
            let mut cells: Vec<u16> = node.magic.iter().map(|m| m.cell).collect();
            cells.dedup();
            for c in cells {
                let own: Vec<Magic> = node.magic.iter().copied().filter(|x| x.cell == c).collect();
                let rest: Vec<Magic> = node.magic.iter().copied().filter(|x| x.cell != c).collect();
                for a in (0..p.case.alpha.len() as u8).filter(|a| *a != node.assign[c as usize]) {
                    let mut assign = node.assign.clone();
                    assign[c as usize] = a;
                    for &g in self.beside[c as usize].iter().filter(|g| assign[**g as usize] == p.air) {
                        for &o in self.observers.iter().filter(|o| self.feedable(g, **o)) {
                            let mut with = assign.clone();
                            with[g as usize] = o;
                            for by in 0..=self.back.min(own[0].j as u32 - 1) {
                                let mut magic = rest.clone();
                                magic.extend(own.iter().map(|x| Magic { j: x.j - by as u16, cell: g }));
                                swaps.push((with.clone(), magic));
                            }
                        }
                    }
                }
            }
            let runs = self.runs(&swaps);
            let blocks = node.assign.iter().filter(|a| **a != p.air).count();
            for (c, r) in swaps.into_iter().zip(runs) {
                // Sideways only if it adds no block.
                let sideways = (r.fail, r.partial) == now && c.0.iter().filter(|a| **a != p.air).count() <= blocks;
                if r.reject == 0 && ((r.fail, r.partial) > now || sideways) {
                    let s = self.slack(base, *c.1.last().unwrap());
                    out.push((self.child(node, c), r, s));
                }
            }
            return out;
        }
        // The door works on pokes. Make the earliest unnecessary: a real block near the cell its
        // observer watches, alone or with a poked observer against it, so that the watched cell
        // changes by itself.
        let Some(&m) = node.magic.iter().min() else { return out };
        // Every poke of that observer moves with it: the block that feeds it is poked as much earlier.
        let own: Vec<Magic> = node.magic.iter().copied().filter(|x| x.cell == m.cell).collect();
        let rest: Vec<Magic> = node.magic.iter().copied().filter(|x| x.cell != m.cell).collect();
        let shifted = |cell: u16, by: u32| -> Option<Vec<Magic>> {
            let mut magic = rest.clone();
            for x in &own {
                if (x.j as u32) <= by {
                    return None;
                }
                magic.push(Magic { j: x.j - by as u16, cell });
            }
            Some(magic)
        };
        let ok = |r: &Run| r.reject == 0 && r.fail == NONE;
        let cells: Vec<u16> = if self.wide { all.clone() } else { self.around_watched(node, m) };
        let mut singles = members(&node.assign, &cells);
        // The watched cell may hold a block that never changes (stone where a note block would do).
        let w = self.watched(m.cell, node.assign[m.cell as usize]);
        if let Some(w) = self.rel.iter().position(|q| *q == w).filter(|w| node.assign[*w] != p.air) {
            for a in (0..p.case.alpha.len() as u8).filter(|a| *a != p.air && *a != node.assign[w]) {
                let mut with = node.assign.clone();
                with[w] = a;
                singles.push((w as u16, with));
            }
        }
        let cands: Vec<_> = singles.iter().map(|(_, a)| (a.clone(), rest.clone())).collect();
        let alone = self.runs(&cands);
        let mut pairs = vec![];
        for ((f, assign), r) in singles.into_iter().zip(alone) {
            if r.reject != 0 {
                continue;
            }
            if ok(&r) {
                out.push((self.child(node, (assign, rest.clone())), r, i64::MAX));
                continue;
            }
            // The block itself may be an observer, poked earlier.
            if self.observers.contains(&assign[f as usize]) {
                for by in 1..=self.back {
                    if let Some(magic) = shifted(f, by) {
                        pairs.push((assign.clone(), magic));
                    }
                }
            }
            for &g in &self.beside[f as usize] {
                if assign[g as usize] != p.air {
                    continue;
                }
                for &o in &self.observers {
                    let mut with = assign.clone();
                    with[g as usize] = o;
                    for by in 0..=self.back + 2 {
                        if let Some(magic) = shifted(g, by) {
                            pairs.push((with.clone(), magic));
                        }
                    }
                }
            }
        }
        // Or the poked observer was the wrong block for its cell: any other block there (or none),
        // with a poked observer near it.
        for a in (0..p.case.alpha.len() as u8).filter(|a| *a != node.assign[m.cell as usize]) {
            let mut assign = node.assign.clone();
            assign[m.cell as usize] = a;
            for &g in &self.beside[m.cell as usize] {
                if assign[g as usize] != p.air {
                    continue;
                }
                for &o in self.observers.iter().filter(|o| self.feedable(g, **o)) {
                    let mut with = assign.clone();
                    with[g as usize] = o;
                    for by in 0..=self.back {
                        if let Some(magic) = shifted(g, by) {
                            pairs.push((with.clone(), magic));
                        }
                    }
                }
            }
        }
        let runs = self.runs(&pairs);
        for (c, r) in pairs.into_iter().zip(runs) {
            if ok(&r) {
                let s = self.slack(base, *c.1.iter().max().unwrap());
                out.push((self.child(node, c), r, s));
            }
        }
        out
    }

    /// Free cells within two steps of the cell the poked observer watches (that cell included).
    fn around_watched(&self, node: &Plan, m: Magic) -> Vec<u16> {
        let w = self.watched(m.cell, node.assign[m.cell as usize]);
        (0..self.rel.len() as u16).filter(|g| dist(self.rel[*g as usize], w) <= 2 && *g != m.cell).collect()
    }

    /// Pokes the run no longer needs.
    fn prune(&self, plan: &mut Plan, run: &mut Run) {
        let mut i = 0;
        while i < plan.magic.len() {
            let mut magic = plan.magic.clone();
            magic.remove(i);
            let r = self.value(&plan.assign, &magic);
            if r.reject == 0 && (r.fail, r.partial) >= (run.fail, run.partial) {
                plan.magic = magic;
                *run = r;
            } else {
                i += 1;
            }
        }
    }

    fn show(&self, plan: &Plan) -> String {
        let p = self.p;
        let blocks: Vec<String> = (0..p.free.len())
            .filter(|&f| plan.assign[f] != p.air)
            .map(|f| format!("{},{},{}={}", self.rel[f].0, self.rel[f].1, self.rel[f].2, p.case.alpha[plan.assign[f] as usize].0))
            .collect();
        blocks.join(";")
    }

    fn show_magic(&self, plan: &Plan) -> String {
        let v: Vec<String> = plan.magic.iter().map(|m| { let c = self.rel[m.cell as usize]; format!("{}@{},{},{}", m.j, c.0, c.1, c.2) }).collect();
        v.join(" ")
    }
}

fn plan_search(p: &Problem, args: &[String]) {
    let has = |n: &str| args.iter().any(|a| a == n);
    let quiet = has("--quiet");
    let nodes_max: u64 = arg(args, "--nodes").map_or(u64::MAX, |v| v.parse::<f64>().unwrap() as u64);
    // Checked between nodes, so a run stopped by it is the same on every machine (a time limit is not).
    let sims_max: u64 = arg(args, "--max-sims").map_or(u64::MAX, |v| v.parse::<f64>().unwrap() as u64);
    let threads: usize = arg(args, "--threads").map_or(1, |v| v.parse().unwrap());
    let fan: usize = arg(args, "--fan").map_or(6, |v| v.parse().unwrap());
    let back: u32 = arg(args, "--back").map_or(4, |v| v.parse().unwrap());
    let reach: i32 = arg(args, "--reach").map_or(2, |v| v.parse().unwrap());
    let pl = Planner::new(p, has("--wide"), threads, back, reach);
    let nf = p.free.len();
    let started = Instant::now();
    let mut heap = BinaryHeap::from([Plan { assign: vec![p.air; nf], magic: vec![], blocks: 0, key: (0, 0, 0, 0), serial: 0 }]);
    let mut seen: std::collections::HashSet<(Vec<u8>, Vec<Magic>)> = Default::default();
    let mut serial = 1;
    let mut nodes = 0u64;
    let mut sol = None;
    let mut out_of_sims = false;
    while let Some(node) = heap.pop() {
        if nodes >= nodes_max {
            break;
        }
        if pl.sims.load(Ordering::Relaxed) >= sims_max {
            out_of_sims = true;
            break;
        }
        nodes += 1;
        let base = pl.value(&node.assign, &node.magic);
        if base.reject != 0 {
            continue;
        }
        if base.fail == NONE && node.magic.is_empty() {
            // Blocks the finished door does not need go again.
            let mut node = node;
            for f in 0..nf {
                let was = std::mem::replace(&mut node.assign[f], p.air);
                if was != p.air {
                    let r = pl.value(&node.assign, &[]);
                    if r.reject != 0 || r.fail != NONE {
                        node.assign[f] = was;
                    }
                }
            }
            sol = Some(node);
            break;
        }
        let mut moves = pl.moves(&node, &base);
        for (c, r, _) in moves.iter_mut() {
            pl.prune(c, r);
            c.magic.sort();
        }
        // Best first: furthest, then fewest stand-ins owed, then the one an observer line could feed most tightly.
        moves.sort_by_key(|(c, r, slack)| (std::cmp::Reverse((r.fail, r.partial)), c.magic.len(), if *slack < 0 { i64::MAX } else { *slack }));
        let found = moves.len();
        let mut kept = 0;
        for (rank, (mut c, r, _)) in moves.into_iter().enumerate() {
            if kept == fan {
                break;
            }
            if !seen.insert((c.assign.clone(), c.magic.clone())) {
                continue;
            }
            c.serial = serial;
            serial += 1;
            // Furthest first; then fewest and earliest pokes owed; then fewest blocks.
            let owed: u32 = c.magic.iter().map(|m| 1000 + m.j as u32).sum();
            c.key = (r.fail, r.partial, NONE - owed, -(c.blocks as i64) * 1000 - rank as i64);
            heap.push(c);
            kept += 1;
        }
        if !quiet {
            eprintln!("blocks {:2} fail {:4} part {} owed {:2} -> {found} moves | {} | {}", node.blocks, base.fail as i32, base.partial, node.magic.len(), pl.show_magic(&node), pl.show(&node));
        }
    }
    let cells: Vec<String> = pl.rel.iter().map(|q| format!("[{},{},{}]", q.0, q.1, q.2)).collect();
    println!(
        "{{\"result\":\"{}\",\"free\":{nf},\"alphabet\":{},\"nodes\":{},\"sims\":{},\"checksum\":\"{:016x}\",\"seconds\":{:.3},\"slots\":[{}],\"solution\":\"{}\",\"eval\":\"{}\"}}",
        if sol.is_some() { "found" } else if out_of_sims { "out of sims" } else if nodes >= nodes_max { "out of nodes" } else { "exhausted" },
        p.case.alpha.len(),
        nodes,
        pl.sims.load(Ordering::Relaxed),
        pl.checksum.load(Ordering::Relaxed),
        started.elapsed().as_secs_f64(),
        cells.join(","),
        sol.as_ref().map_or(String::new(), |s| pl.show(s)),
        // Every free cell, air included: the probe's --eval argument, for the game.
        sol.as_ref().map_or(String::new(), |s| (0..nf).map(|f| format!("{},{},{}={}", pl.rel[f].0, pl.rel[f].1, pl.rel[f].2, p.case.alpha[s.assign[f] as usize].0)).collect::<Vec<_>>().join(";"))
    );
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let case = load_case(&args[1]);
    let has = |n: &str| args.iter().any(|a| a == n);
    let quiet = has("--quiet");
    let nodes_max: u64 = arg(&args, "--nodes").map_or(u64::MAX, |v| v.parse::<f64>().unwrap() as u64);
    let threads: usize = arg(&args, "--threads").map_or(1, |v| v.parse().unwrap());
    let max_blocks: u16 = arg(&args, "--max-blocks").map_or(u16::MAX, |v| v.parse().unwrap());
    let dfs = arg(&args, "--order").as_deref() == Some("dfs");
    let all = has("--all");
    // --merge: of the states that leave the same trace everywhere else when placed in a cell, follow one.
    let merge = has("--merge");

    let free_slots: Vec<usize> = if let Some(k) = arg(&args, "--refill") {
        // The probe's draw: same generator, same choice of slots.
        let k: usize = k.parse().unwrap();
        let draw: u64 = arg(&args, "--draw").map_or(0, |v| v.parse().unwrap());
        let seed: u64 = arg(&args, "--seed").map_or(1, |v| v.parse().unwrap());
        let mut rng = Rng(seed ^ (k as u64) << 48 ^ draw.wrapping_mul(0x2545F4914F6CDD1D));
        let mut pool: Vec<usize> = (0..case.slots.len()).collect();
        let mut chosen = vec![];
        for _ in 0..k {
            let j = rng.below(pool.len() as u64) as usize;
            chosen.push(pool.swap_remove(j));
        }
        chosen.sort_by_key(|&s| case.slots[s].1);
        chosen
    } else {
        (0..case.slots.len()).collect()
    };
    let original: Vec<String> = free_slots.iter().map(|&s| case.cmds[case.slots[s].1].3.clone()).collect();
    let mut p = Problem::new(case, &free_slots);
    if has("--guide") {
        p.take_guide();
        eprintln!("guide: {} cells", p.guide.len());
    }
    let p = p;
    // From here a panic is the simulator refusing a candidate.
    std::panic::set_hook(Box::new(|_| {}));
    let nf = p.free.len();
    let target: Vec<u8> = original.iter().map(|s| p.case.alpha.iter().position(|a| a.0 == *s).unwrap() as u8).collect();
    let full: u128 = if p.case.alpha.len() == 128 { u128::MAX } else { (1 << p.case.alpha.len()) - 1 };
    let root = Node { assign: vec![p.air; nf], decided: vec![false; nf], dom: vec![full; nf], sig: vec![0; nf], again: vec![0; nf], blocks: 0, key: (0, 0, 0), serial: 0 };
    let stats = Stats::default();
    let started = Instant::now();
    let report = |what: &str, extra: String| {
        println!(
            "{{\"result\":\"{what}\",\"free\":{nf},\"alphabet\":{},\"nodes\":{},\"sims\":{},\"cells_tried\":{},\"options\":{},\"rejected\":{},\"refused\":{},\"leaves\":{},\"seconds\":{:.3}{extra}}}",
            p.case.alpha.len(),
            stats.nodes.load(Ordering::Relaxed),
            stats.sims.load(Ordering::Relaxed),
            stats.cells.load(Ordering::Relaxed),
            stats.options.load(Ordering::Relaxed),
            stats.rejected.load(Ordering::Relaxed),
            stats.refused.load(Ordering::Relaxed),
            stats.leaves.load(Ordering::Relaxed),
            started.elapsed().as_secs_f64()
        );
    };

    if has("--plan") {
        plan_search(&p, &args);
        return;
    }
    if has("--replay") {
        // Admission: follow the case's own door through the search. At every node the door's
        // block must be offered wherever the door has one that acts, and none may be refused.
        let mut node = root;
        loop {
            stats.nodes.fetch_add(1, Ordering::Relaxed);
            let e = expand(&p, node, &stats);
            node = e.node;
            for f in 0..nf {
                if !node.decided[f] && node.dom[f] >> target[f] & 1 == 0 {
                    let q = p.case.cmds[p.free[f]].0;
                    report("not admitted", format!(",\"why\":\"the door's block at {},{},{} was rejected\",\"placed\":\"{}\"", q.0, q.1, q.2, show(&p, &node)));
                    return;
                }
            }
            if e.base.reject != 0 {
                report("not admitted", format!(",\"why\":\"run rejected ({})\"", e.base.reject));
                return;
            }
            if e.base.fail == NONE {
                let idle: Vec<String> = (0..nf)
                    .filter(|&f| !node.decided[f] && target[f] != p.air)
                    .map(|f| {
                        let q = p.case.cmds[p.free[f]].0;
                        format!("\"{},{},{}={}\"", q.0, q.1, q.2, original[f])
                    })
                    .collect();
                report("admitted", format!(",\"placed\":{},\"never_acted\":[{}]", node.blocks, idle.join(",")));
                return;
            }
            match e.options.iter().find(|o| target[o.cell] == o.state) {
                Some(o) => {
                    if !quiet {
                        let q = p.case.cmds[p.free[o.cell]].0;
                        let better = e.options.iter().filter(|x| (x.fail, x.active) > (o.fail, o.active)).count();
                        eprintln!("fail {:4}  place {},{},{} = {} (acts at {}; then fail {} active {}; {} options, {} score higher)", e.base.fail, q.0, q.1, q.2, original[o.cell], o.at, o.fail as i64, o.active, e.options.len(), better);
                    }
                    for other in &e.options {
                        node.again[other.cell] |= 1 << other.state;
                    }
                    node.assign[o.cell] = o.state;
                    node.decided[o.cell] = true;
                    node.blocks += 1;
                }
                None => {
                    let left: Vec<String> = (0..nf)
                        .filter(|&f| !node.decided[f] && target[f] != p.air)
                        .map(|f| {
                            let q = p.case.cmds[p.free[f]].0;
                            format!("\"{},{},{}={} touched {}\"", q.0, q.1, q.2, original[f], e.base.touch[f].0 as i64)
                        })
                        .collect();
                    report("not admitted", format!(",\"why\":\"fails at tick {} and none of the door's remaining blocks is an option\",\"placed\":{},\"left\":[{}]", e.base.fail, node.blocks, left.join(",")));
                    return;
                }
            }
        }
    }

    let heap: Mutex<(BinaryHeap<Node>, usize)> = Mutex::new((BinaryHeap::from([root]), 0));
    let wake = Condvar::new();
    let serial = AtomicU64::new(1);
    let found = AtomicUsize::new(0);
    let solutions: Mutex<Vec<String>> = Mutex::new(vec![]);
    std::thread::scope(|s| {
        for _ in 0..threads {
            s.spawn(|| loop {
                let node = {
                    let mut g = heap.lock().unwrap();
                    loop {
                        if (found.load(Ordering::Relaxed) > 0 && !all) || stats.nodes.load(Ordering::Relaxed) >= nodes_max {
                            wake.notify_all();
                            return;
                        }
                        if let Some(n) = g.0.pop() {
                            g.1 += 1;
                            break n;
                        }
                        if g.1 == 0 {
                            wake.notify_all();
                            return;
                        }
                        g = wake.wait(g).unwrap();
                    }
                };
                stats.nodes.fetch_add(1, Ordering::Relaxed);
                let e = expand(&p, node, &stats);
                let mut children = vec![];
                if e.base.reject == 0 && e.base.fail == NONE {
                    found.fetch_add(1, Ordering::Relaxed);
                    let line = show(&p, &e.node);
                    if !quiet {
                        eprintln!("found ({} blocks): {line}", e.node.blocks);
                    }
                    solutions.lock().unwrap().push(line);
                } else if e.base.reject == 0 && e.node.blocks < max_blocks {
                    if e.options.is_empty() {
                        stats.leaves.fetch_add(1, Ordering::Relaxed);
                    }
                    // A child takes option i and may never take those before it: each design is reached once.
                    let mut dom = e.node.dom.clone();
                    let mut again = vec![0u128; e.node.dom.len()];
                    for o in &e.options {
                        again[o.cell] |= 1 << o.state;
                    }
                    let mut seen: Vec<(usize, u64)> = vec![];
                    for o in &e.options {
                        if merge {
                            if seen.contains(&(o.cell, o.same)) {
                                continue;
                            }
                            seen.push((o.cell, o.same));
                        }
                        let mut c = e.node.clone();
                        c.dom = dom.clone();
                        again[o.cell] &= !(1 << o.state);
                        c.again = again.clone();
                        c.assign[o.cell] = o.state;
                        c.decided[o.cell] = true;
                        c.blocks += 1;
                        c.serial = serial.fetch_add(1, Ordering::Relaxed);
                        c.key = if dfs { (c.blocks as u32, o.fail, o.active) } else { (o.fail, o.active, NONE - o.at) };
                        children.push(c);
                        dom[o.cell] &= !(1 << o.state);
                    }
                }
                let mut g = heap.lock().unwrap();
                g.1 -= 1;
                g.0.extend(children);
                wake.notify_all();
            });
        }
    });
    let sols = solutions.into_inner().unwrap();
    let list: Vec<String> = sols.iter().map(|s| format!("\"{s}\"")).collect();
    let what = if !sols.is_empty() {
        "found"
    } else if stats.nodes.load(Ordering::Relaxed) >= nodes_max {
        "out of nodes"
    } else {
        "exhausted"
    };
    let cells: Vec<String> = p.free.iter().map(|&i| { let q = p.case.cmds[i].0; format!("[{},{},{}]", q.0, q.1, q.2) }).collect();
    report(what, format!(",\"slots\":[{}],\"solutions\":[{}]", cells.join(","), list.join(",")));
}
