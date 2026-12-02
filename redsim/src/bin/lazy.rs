//! The lazy searcher (src/lazy.rs): free cells stay undecided until the game's code tells
//! their states apart, and the search walks the tree of those distinctions, depth first, by
//! replaying each tick from its start with a prefix of choices.
//!
//! usage: lazy CASE refill --k K [--draws D --first D0 --seed S] [--all] [--no-hooks] [--hold] [--probe LEAVES] [--limit SECONDS] [--shuffle S]
//!            the probe's draws (same slots for the same seed): refills whose doorway trace equals
//!            the original door's; stops at the first unless --all; --shuffle tries the states
//!            in a seeded random order instead of the case's; --hold also requires the block
//!            changes outside the slots to be the original run's, in its order, a wrong one
//!            ending the tick at once
//!            (a narrower problem: such a refill is a hit, a hit need not be such a refill);
//!            --probe first drops every state whose own subtree fails within that many leaves
//!        lazy CASE follow --k K --draws D [--random]
//!            a concrete refill (the original, or a random one) run plainly and through the lazy
//!            level with its own choices: every cell and queue compared on every tick
//!
//! One JSON line per draw.

use redsim::case::{load_case, place, Case, Rng};
use redsim::commands::{setblock, BlockInput};
use redsim::core::BlockPos;
use redsim::lazy::{Hold, HoldFail, Restart};
use redsim::level::Level;
use redsim::state::{Block, BlockState};
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::time::Instant;

fn arg(args: &[String], name: &str) -> Option<String> {
    args.iter().rposition(|a| a == name).map(|i| args[i + 1].clone())
}

#[derive(Clone, Copy, Debug)]
struct Choice {
    g: u8,
    n: u8,
    cell: u32,
    /// The cell ends this unit decided to an eager state (this alphabet index): it is placed
    /// before the unit instead, and none of its choices is asked.
    pre: Option<u8>,
}

enum Ran {
    Done(Level),
    Differs,
    Refused,
}

struct Search<'a> {
    case: &'a Case,
    reference: &'a [Vec<Block>],
    /// --hold: every build cell that is not lazy must also be in the original run's state on
    /// every tick (positions, then the states per row).
    held: Vec<BlockPos>,
    held_rows: Vec<Vec<BlockState>>,
    /// --hold: the original run's block changes outside the slots, in order, per row.
    writes: Option<std::sync::Arc<Vec<Vec<(BlockPos, BlockState)>>>>,
    on: BlockInput,
    off: BlockInput,
    all: bool,
    deadline: Option<Instant>,
    timed_out: bool,
    /// Leaves this run may still visit; at 0 it stops with `timed_out`.
    budget: Option<u64>,
    leaves: u64,
    units: u64,
    refused: u64,
    fail_tick: Vec<u64>,
    /// Passing leaves: each lazy cell's domain.
    hits: Vec<Vec<u128>>,
    hit_weight: f64,
}

impl Search<'_> {
    fn rows(&self) -> usize {
        (self.case.cycles * 2 * self.case.half) as usize
    }

    /// One row: the input change if it is due, a tick, and whether the doorway matches the
    /// reference (read inside the unit: a lazy doorway cell is decided by that read).
    fn step(&self, level: &mut Level, row: usize) -> bool {
        let half = self.case.half as usize;
        if row % half == 0 {
            let drive = if (row / half) % 2 == 0 { &self.on } else { &self.off };
            setblock(level, self.case.abs(self.case.input), drive, false);
        }
        level.tick();
        let ok = (self.reference.is_empty() || self.row_ok(level, row))
            && (self.held.is_empty() || self.held.iter().zip(&self.held_rows[row]).all(|(p, s)| level.raw_state(*p) == *s));
        level.lazy_flush();
        ok
    }

    fn watch_decided(&self, level: &Level) -> bool {
        let poison = level.lazy.as_ref().unwrap().poison;
        self.case.watch.iter().all(|w| level.raw_state(self.case.abs(*w)) != poison)
    }

    /// Run row `row` from `base` with `choices` (extended by the first group at every new
    /// choice). An eager decision restarts the row with that cell placed.
    fn run_unit(&mut self, base: &Level, choices: &mut Vec<Choice>, row: usize) -> Ran {
        // Done carries the level only when the doorway matched.
        loop {
            self.units += 1;
            let mut l = base.clone();
            for (i, c) in choices.iter().enumerate() {
                if let Some(v) = c.pre {
                    if choices[..i].iter().any(|o| o.cell == c.cell) {
                        continue;
                    }
                    let p = l.lazy.as_ref().unwrap().pos[c.cell as usize];
                    l.lazy_restrict(p, 1u128 << v);
                    l.raw_set(p, BlockState::AIR);
                    place(&mut l, p, &self.case.alpha[v as usize].1, true);
                }
            }
            if let Some(w) = &self.writes {
                l.hold = Some(Box::new(Hold { rows: w.clone(), row, next: 0, record: None }));
            }
            {
                let lz = l.lazy.as_ref().unwrap();
                *lz.script.borrow_mut() = choices.iter().filter(|c| c.pre.is_none()).map(|c| (c.g, c.n, c.cell)).collect();
                lz.cursor.set(0);
                lz.restart.set(None);
            }
            let r = catch_unwind(AssertUnwindSafe(|| self.step(&mut l, row)));
            let r = match r {
                Ok(ok) => Ok(ok && l.hold.as_ref().is_none_or(|h| h.next == h.rows[row].len())),
                Err(e) if e.is::<HoldFail>() => Ok(false),
                e => e,
            };
            let lz = l.lazy.as_ref().unwrap();
            let log = lz.script.borrow().clone();
            // Merge the log back: replayed entries keep their place among the pre-placed ones
            // (a guided run decides afresh each time, so its pre-placed ones just go first).
            let guided = lz.guide.is_some();
            let mut merged = Vec::with_capacity(log.len() + choices.len());
            let mut it = log.iter();
            for c in choices.iter() {
                if c.pre.is_some() {
                    merged.push(*c);
                } else if !guided {
                    if let Some(&(g, n, cell)) = it.next() {
                        merged.push(Choice { g, n, cell, pre: None });
                    }
                }
            }
            merged.extend(it.map(|&(g, n, cell)| Choice { g, n, cell, pre: None }));
            *choices = merged;
            match r {
                Ok(true) => return Ran::Done(l),
                Ok(false) => return Ran::Differs,
                Err(e) if e.is::<Restart>() => {
                    let (cell, v) = lz.restart.get().expect("restart without a cell");
                    for c in choices.iter_mut().filter(|c| c.cell == cell) {
                        c.pre = Some(v);
                    }
                }
                Err(_) => return Ran::Refused,
            }
        }
    }

    /// The next sibling in depth-first order, or false when the row is exhausted.
    fn next(choices: &mut Vec<Choice>) -> bool {
        while let Some(c) = choices.pop() {
            // The cell's eager placement goes with its last choice: its earlier ones are asked again.
            if c.pre.is_some() {
                for o in choices.iter_mut().filter(|o| o.cell == c.cell) {
                    o.pre = None;
                }
            }
            if c.g + 1 < c.n {
                choices.push(Choice { g: c.g + 1, n: c.n, cell: c.cell, pre: None });
                return true;
            }
        }
        false
    }

    fn row_ok(&self, level: &Level, row: usize) -> bool {
        self.case.watch.iter().zip(&self.reference[row]).all(|(w, r)| level.get_block_state(self.case.abs(*w)).block() == *r)
    }

    fn stop(&mut self) -> bool {
        if self.timed_out || (!self.all && !self.hits.is_empty()) {
            return true;
        }
        if self.budget.is_some_and(|b| self.leaves >= b) {
            self.timed_out = true;
            return true;
        }
        if let Some(d) = self.deadline {
            if self.units % 512 == 0 && Instant::now() > d {
                self.timed_out = true;
                return true;
            }
        }
        false
    }

    fn dfs(&mut self, mut level: Level, mut row: usize) {
        let half = self.case.half as usize;
        loop {
            if row == self.rows() {
                self.leaves += 1;
                let dom = level.lazy.as_ref().unwrap().dom.borrow().clone();
                self.hit_weight += dom.iter().map(|d| d.count_ones() as f64).product::<f64>();
                self.hits.push(dom);
                return;
            }
            if row % half != 0 && level.quiescent() && self.watch_decided(&level) {
                if self.writes.as_ref().is_some_and(|w| !w[row].is_empty()) || !self.row_ok(&level, row) || !self.held.iter().zip(self.held_rows.get(row).into_iter().flatten()).all(|(p, s)| level.raw_state(*p) == *s) {
                    self.leaves += 1;
                    self.fail_tick[row] += 1;
                    return;
                }
                level.game_time += 1;
                row += 1;
                continue;
            }
            let base = level;
            let mut choices = vec![];
            let mut first = true;
            loop {
                if self.stop() {
                    return;
                }
                match self.run_unit(&base, &mut choices, row) {
                    Ran::Refused => {
                        self.leaves += 1;
                        self.refused += 1;
                    }
                    Ran::Differs => {
                        self.leaves += 1;
                        self.fail_tick[row] += 1;
                    }
                    Ran::Done(l) => {
                        if first && choices.is_empty() {
                            level = l;
                            row += 1;
                            break;
                        } else {
                            self.dfs(l, row + 1);
                        }
                    }
                }
                first = false;
                if !Self::next(&mut choices) {
                    return;
                }
            }
        }
    }
}

/// The probe's draw: k slots (indices into case.slots), sorted by build order.
fn draw_slots(case: &Case, k: usize, seed: u64, draw: u64) -> (Vec<usize>, Rng) {
    let mut rng = Rng(seed ^ (k as u64) << 48 ^ draw.wrapping_mul(0x2545F4914F6CDD1D));
    let mut pool: Vec<usize> = (0..case.slots.len()).collect();
    let mut chosen = vec![];
    for _ in 0..k {
        let j = rng.below(pool.len() as u64) as usize;
        chosen.push(pool.swap_remove(j));
    }
    chosen.sort_by_key(|&s| case.slots[s].1);
    (chosen, rng)
}

/// The build with the chosen slots lazy over the whole alphabet.
fn lazy_build(case: &Case, ground: &Level, chosen: &[usize]) -> Level {
    let mut level = ground.clone();
    let skip: Vec<usize> = chosen.iter().map(|&s| case.slots[s].1).collect();
    for (i, (p, b, strict, _)) in case.cmds.iter().enumerate() {
        if !skip.contains(&i) {
            place(&mut level, case.abs(*p), b, *strict);
        }
    }
    let inputs = case.alpha.iter().map(|a| (a.1.input.clone(), a.1.nbt.clone())).collect();
    let cells: Vec<BlockPos> = chosen.iter().map(|&s| case.abs(case.slots[s].0)).collect();
    level.make_lazy(inputs, cells);
    for _ in 0..case.settle {
        level.tick();
    }
    assert!(level.quiescent(), "the build does not settle");
    level
}

/// The original door's run: every build cell that is not a chosen slot on every row, and
/// every block change outside the chosen slots, in order, per row.
#[allow(clippy::type_complexity)]
fn held_trace(case: &Case, ground: &Level, chosen: &[usize]) -> (Vec<BlockPos>, Vec<Vec<BlockState>>, Vec<Vec<(BlockPos, BlockState)>>) {
    let skip: Vec<usize> = chosen.iter().map(|&s| case.slots[s].1).collect();
    let cells: Vec<BlockPos> = case.cmds.iter().enumerate().filter(|(i, _)| !skip.contains(i)).map(|(_, c)| case.abs(c.0)).collect();
    let lazy: Vec<BlockPos> = chosen.iter().map(|&s| case.abs(case.slots[s].0)).collect();
    let mut level = ground.clone();
    for (p, b, strict, _) in &case.cmds {
        place(&mut level, case.abs(*p), b, *strict);
    }
    for _ in 0..case.settle {
        level.tick();
    }
    let (on, off) = (BlockInput::parse("redstone_block").unwrap(), BlockInput::parse("air").unwrap());
    let (mut rows, mut writes) = (vec![], vec![]);
    for row in 0..(case.cycles * 2 * case.half) as usize {
        level.hold = Some(Box::new(Hold { record: Some(vec![]), ..Hold::default() }));
        if row % case.half as usize == 0 {
            setblock(&mut level, case.abs(case.input), if (row / case.half as usize) % 2 == 0 { &on } else { &off }, false);
        }
        level.tick();
        rows.push(cells.iter().map(|&p| level.get_block_state(p)).collect());
        let w = level.hold.take().unwrap().record.unwrap();
        writes.push(w.into_iter().filter(|(p, _)| !lazy.contains(p)).collect());
    }
    (cells, rows, writes)
}

fn cube_list(hits: &[Vec<u128>], cap: usize) -> Vec<Vec<usize>> {
    let mut out = vec![];
    for h in hits {
        let mut cur: Vec<Vec<usize>> = vec![vec![]];
        for d in h {
            let vals: Vec<usize> = (0..128).filter(|v| d >> v & 1 == 1).collect();
            cur = cur.iter().flat_map(|c| vals.iter().map(move |&v| [c.clone(), vec![v]].concat())).collect();
            if cur.len() > cap {
                return out;
            }
        }
        out.extend(cur);
        if out.len() > cap {
            break;
        }
    }
    out.sort();
    out
}

fn list_json(l: &[Vec<usize>]) -> String {
    l.iter().map(|h| format!("[{}]", h.iter().map(|x| x.to_string()).collect::<Vec<_>>().join(","))).collect::<Vec<_>>().join(",")
}

fn refill(case: &Case, args: &[String]) {
    let k: usize = arg(args, "--k").expect("--k").parse().unwrap();
    let draws: u64 = arg(args, "--draws").map_or(1, |v| v.parse().unwrap());
    let first_draw: u64 = arg(args, "--first").map_or(0, |v| v.parse().unwrap());
    let seed: u64 = arg(args, "--seed").map_or(1, |v| v.parse().unwrap());
    let all = args.iter().any(|a| a == "--all");
    let hooks = !args.iter().any(|a| a == "--no-hooks");
    let limit: Option<f64> = arg(args, "--limit").map(|v| v.parse().unwrap());
    let hold = args.iter().any(|a| a == "--hold");
    let probe: Option<u64> = arg(args, "--probe").map(|v| v.parse().unwrap());
    let shuffle: Option<u64> = arg(args, "--shuffle").map(|v| v.parse().unwrap());
    let keep: usize = arg(args, "--keep-hits").map_or(200, |v| v.parse().unwrap());
    let ground = case.ground();
    let reference = case.run(ground.clone(), 0, &[], None).expect("reference run");
    for draw in first_draw..first_draw + draws {
        let started = Instant::now();
        let (chosen, _) = draw_slots(case, k, seed, draw);
        let mut level = lazy_build(case, &ground, &chosen);
        level.lazy.as_mut().unwrap().hooks = hooks;
        if let Some(sh) = shuffle {
            // Fisher-Yates on the alphabet order, so the first hit does not lean on the case's order.
            let mut r = Rng(sh ^ 0x5DEECE66D);
            let order = &mut level.lazy.as_mut().unwrap().order;
            for i in (1..order.len()).rev() {
                order.swap(i, r.below(i as u64 + 1) as usize);
            }
        }
        let (held, held_rows, writes) = if hold {
            let (a, b, c) = held_trace(case, &ground, &chosen);
            (a, b, Some(std::sync::Arc::new(c)))
        } else {
            (vec![], vec![], None)
        };
        let mut s = Search {
            case,
            held,
            held_rows,
            writes,
            reference: &reference,
            on: BlockInput::parse("redstone_block").unwrap(),
            off: BlockInput::parse("air").unwrap(),
            all,
            deadline: limit.map(|l| started + std::time::Duration::from_secs_f64(l)),
            timed_out: false,
            budget: None,
            leaves: 0,
            units: 0,
            refused: 0,
            fail_tick: vec![0; reference.len() + 1],
            hits: vec![],
            hit_weight: 0.0,
        };
        let mut probes = 0u64;
        let mut removed = 0u64;
        if let Some(b0) = probe {
            // Singleton refutation: a state whose whole subtree fails (within the leaf budget)
            // leaves its cell's domain for good; rounds repeat, the budget growing, until
            // nothing changes. A probe that finds a hit ends the search.
            let n = case.alpha.len();
            let mut budget = b0;
            'rounds: loop {
                let mut changed = false;
                for c in 0..chosen.len() {
                    let p = level.lazy.as_ref().unwrap().pos[c];
                    for v in 0..n {
                        if level.lazy.as_ref().unwrap().dom.borrow()[c] >> v & 1 == 0 {
                            continue;
                        }
                        let mut pinned = level.clone();
                        pinned.lazy_restrict(p, 1u128 << v);
                        let (h0, l0) = (s.hits.len(), s.leaves);
                        s.budget = Some(s.leaves + budget);
                        s.timed_out = false;
                        s.dfs(pinned, 0);
                        probes += 1;
                        if s.hits.len() > h0 {
                            break 'rounds;
                        }
                        let over = s.timed_out;
                        s.timed_out = false;
                        if s.deadline.is_some_and(|d| Instant::now() > d) {
                            s.timed_out = true;
                            break 'rounds;
                        }
                        if !over && s.leaves >= l0 {
                            level.lazy.as_ref().unwrap().dom.borrow_mut()[c] &= !(1u128 << v);
                            removed += 1;
                            changed = true;
                            if level.lazy.as_ref().unwrap().dom.borrow()[c] == 0 {
                                break 'rounds; // no state fits this cell: no refill
                            }
                        }
                    }
                }
                if !changed {
                    if budget >= b0 * 64 {
                        break;
                    }
                    budget *= 4;
                }
            }
            s.budget = None;
        }
        let empty = level.lazy.as_ref().unwrap().dom.borrow().iter().any(|&d| d == 0);
        if s.hits.is_empty() && !s.timed_out && !empty {
            s.dfs(level, 0);
        }
        let slots: Vec<String> = chosen.iter().map(|&c| format!("[{},{},{}]", case.slots[c].0 .0, case.slots[c].0 .1, case.slots[c].0 .2)).collect();
        let original: Vec<String> =
            chosen.iter().map(|&c| case.alpha.iter().position(|x| x.0 == case.cmds[case.slots[c].1].3).unwrap().to_string()).collect();
        let list = cube_list(&s.hits, keep.max(1));
        let first_fail = s.fail_tick.iter().position(|&x| x > 0);
        println!(
            "{{\"k\":{k},\"draw\":{draw},\"seed\":{seed},\"alphabet\":{},\"hooks\":{hooks},\"hold\":{hold},\"slots\":[{}],\"original\":[{}],\"complete\":{},\"hits\":{},\"hit_cubes\":{},\
             \"probes\":{probes},\"removed\":{removed},\"leaves\":{},\"units\":{},\"refused_leaves\":{},\"fail_ticks\":\"{}\",\"first_fail_tick\":{},\"hit_list\":[{}],\"seconds\":{:.3}}}",
            case.alpha.len(),
            slots.join(","),
            original.join(","),
            all && !s.timed_out,
            s.hit_weight,
            s.hits.len(),
            s.leaves,
            s.units,
            s.refused,
            s.fail_tick.iter().enumerate().filter(|x| *x.1 > 0).map(|(t, n)| format!("{t}:{n}")).collect::<Vec<_>>().join(" "),
            first_fail.map_or("null".into(), |t| t.to_string()),
            list_json(&list[..list.len().min(keep)]),
            started.elapsed().as_secs_f64()
        );
    }
}

/// Every cell of the build's box (grown by 2) and the queues, as text, with lazy cells read
/// from `placed` where still undecided.
fn snapshot(case: &Case, level: &Level, lo: (i32, i32, i32), hi: (i32, i32, i32), placed: &dyn Fn(BlockPos) -> Option<BlockState>) -> Vec<String> {
    let mut out = vec![];
    for x in lo.0..=hi.0 {
        for y in lo.1..=hi.1 {
            for z in lo.2..=hi.2 {
                let p = case.abs((x, y, z));
                let raw = level.raw_state(p);
                let poison = level.lazy.as_ref().map(|l| l.poison);
                let s = if Some(raw) == poison { placed(p).unwrap() } else { raw };
                if !s.is_air() {
                    out.push(format!("{x},{y},{z} {}", s.to_string_full()));
                }
            }
        }
    }
    out.push(format!("ticks {:?}", level.block_ticks.pending().iter().map(|t| (t.0 - level.game_time, t.1, t.2, t.3.name())).collect::<Vec<_>>()));
    out.push(format!("events {:?}", level.block_events));
    out.push(format!("ticker {}", level.any_ticker()));
    out
}

fn follow(case: &Case, args: &[String]) {
    let k: usize = arg(args, "--k").expect("--k").parse().unwrap();
    let draws: u64 = arg(args, "--draws").map_or(1, |v| v.parse().unwrap());
    let seed: u64 = arg(args, "--seed").map_or(1, |v| v.parse().unwrap());
    let random = args.iter().any(|a| a == "--random");
    let ground = case.ground();
    let lo = case.cmds.iter().fold((i32::MAX, i32::MAX, i32::MAX), |m, c| (m.0.min(c.0 .0 - 2), m.1.min(c.0 .1), m.2.min(c.0 .2 - 2)));
    let hi = case.cmds.iter().fold((i32::MIN, i32::MIN, i32::MIN), |m, c| (m.0.max(c.0 .0 + 2), m.1.max(c.0 .1 + 2), m.2.max(c.0 .2 + 2)));
    let (on, off) = (BlockInput::parse("redstone_block").unwrap(), BlockInput::parse("air").unwrap());
    let rows = (case.cycles * 2 * case.half) as usize;
    let (mut same, mut differ, mut refused, mut undecided) = (0u64, 0u64, 0u64, 0u64);
    let first_draw: u64 = arg(args, "--first").map_or(0, |v| v.parse().unwrap());
    for draw in first_draw..first_draw + draws {
        let (chosen, mut rng) = draw_slots(case, k, seed, draw);
        let target: Vec<u8> = chosen
            .iter()
            .map(|&c| {
                if random {
                    rng.below(case.alpha.len() as u64) as u8
                } else {
                    case.alpha.iter().position(|x| x.0 == case.cmds[case.slots[c].1].3).unwrap() as u8
                }
            })
            .collect();
        let run = catch_unwind(AssertUnwindSafe(|| {
            // The plain run.
            let mut plain = ground.clone();
            for (i, (p, b, strict, _)) in case.cmds.iter().enumerate() {
                let b = chosen.iter().position(|&c| case.slots[c].1 == i).map(|j| &case.alpha[target[j] as usize].1).unwrap_or(b);
                place(&mut plain, case.abs(*p), b, *strict);
            }
            for _ in 0..case.settle {
                plain.tick();
            }
            let mut lazy = lazy_build(case, &ground, &chosen);
            lazy.lazy.as_mut().unwrap().guide = Some(target.clone());
            let cells: Vec<BlockPos> = lazy.lazy.as_ref().unwrap().pos.clone();
            let placed = |p: BlockPos| cells.iter().position(|&c| c == p).map(|j| case.alpha[target[j] as usize].1.input.state);
            let mut s = Search {
                case,
                held: vec![],
                held_rows: vec![],
                writes: None,
                reference: &[],
                on: on.clone(),
                off: off.clone(),
                all: true,
                deadline: None,
                timed_out: false,
                budget: None,
                leaves: 0,
                units: 0,
                refused: 0,
                fail_tick: vec![],
                hits: vec![],
                hit_weight: 0.0,
            };
            for row in 0..rows {
                s.step(&mut plain, row);
                let mut choices = vec![];
                lazy = match s.run_unit(&lazy, &mut choices, row) {
                    Ran::Done(l) => l,
                    _ => return Err(format!("draw {draw} row {row}: the lazy run refused what the plain run did not")),
                };
                let (a, b) = (snapshot(case, &plain, lo, hi, &placed), snapshot(case, &lazy, lo, hi, &placed));
                if a != b {
                    let d: Vec<_> = a.iter().filter(|x| !b.contains(x)).chain(b.iter().filter(|x| !a.contains(x))).take(6).collect();
                    return Err(format!("draw {draw} row {row}: {d:?}"));
                }
            }
            let open = lazy.lazy.as_ref().unwrap().dom.borrow().iter().filter(|d| d.count_ones() > 1).count() as u64;
            Ok(open)
        }));
        match run {
            Ok(Ok(u)) => {
                same += 1;
                undecided += u;
            }
            Ok(Err(e)) => {
                differ += 1;
                println!("{e}");
            }
            Err(_) => refused += 1,
        }
    }
    println!("{{\"k\":{k},\"draws\":{draws},\"random\":{random},\"same\":{same},\"differ\":{differ},\"refused\":{refused},\"undecided_cells\":{undecided}}}");
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let case = load_case(&args[1]);
    let loud = std::env::var_os("LAZY_DEBUG").is_some();
    std::panic::set_hook(Box::new(move |info| {
        if loud && !info.payload().is::<Restart>() {
            eprintln!("panic: {info}");
        }
    }));
    match args[2].as_str() {
        "refill" => refill(&case, &args),
        "follow" => follow(&case, &args),
        m => panic!("mode {m}"),
    }
}
