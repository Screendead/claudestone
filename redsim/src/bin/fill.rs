//! The screen of scripts.fill: every assignment of a sketch's holes, built as SimRig builds it
//! (Build.to_commands for the spec's update pass) and run on each test's fixed schedule of
//! drives and ticks, failing at the first check that does not hold.
//!
//! usage: fill CASE [--budget B] [--threads T] [--shard I/N] [--keep K] [--near K] [--grow-all]
//!        fill CASE --choices FILE      score the given fills (one per line, comma-separated
//!                                     state indices) with no early exit
//!
//! Case file (scripts/fill_screen.py writes it; one item per line, blank-separated):
//!     var N                         N unknowns
//!     state V STATE                 the next state of unknown V (cheapest first)
//!     grow N V...                   unknowns V... (state 0 air) of which at most N are not air
//!     test NAME                     the lines below, up to `end`, belong to this test
//!     origin X Y Z
//!     floor STATE X0 X1 Z0 Z1 Y0 Y1 absolute, inclusive; set strict, then `flush` ticks
//!     flush N
//!     update all|none|unobserved|strict
//!     cell x y z STATE              a fixed block, relative
//!     hole x y z V                  a cell of unknown V (air places nothing)
//!     drive I x y z 0|1             a redstone block set or removed between ticks
//!     tick I N
//!     want I x y z LO HI PRED:VAL...   the cell's value (the last PRED it matches gives VAL,
//!                                   none gives 0) must lie in LO..=HI
//!     end
//! Assignments are walked by the number of grown cells k (0, 1, ...; after the first k with a
//! passing fill the walk stops unless --grow-all), then in rising order of the sum of their
//! state indices (so cheap fills first), and a candidate stops at the first want that fails,
//! counted under its I. A panic (behaviour not ported) counts as refused. The near misses are
//! the --near fills that passed the most wants before failing (at most 2 per failing want).
//! One JSON line on stdout.

use redsim::commands::{clone_self, setblock, setblock_with, BlockInput};
use redsim::core::BlockPos;
use redsim::level::{Level, ITEM_BUCKET, ITEM_WATER_BUCKET};
use std::collections::HashMap;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{mpsc, Mutex};
use std::time::Instant;

type P = (i32, i32, i32);

#[derive(Clone)]
struct Placed {
    input: BlockInput,
    output: Option<i32>,
    item: Option<u8>,
    air: bool,
    /// The cell an observer faces, relative to it.
    watches: Option<P>,
}

fn parse_placed(s: &str) -> Placed {
    let (block, nbt) = match s.find('{') {
        Some(i) => (&s[..i], Some(&s[i..])),
        None => (s, None),
    };
    let input = BlockInput::parse(block.trim_start_matches("minecraft:")).unwrap_or_else(|| panic!("unknown block state {block}"));
    let (mut output, mut item) = (None, None);
    if let Some(n) = nbt {
        if let Some(v) = n.strip_prefix("{OutputSignal:").and_then(|r| r.strip_suffix('}')) {
            output = Some(v.parse().expect("OutputSignal"));
        } else if n == "{Items:[{Slot:0b,id:\"minecraft:water_bucket\",count:1}]}" {
            item = Some(ITEM_WATER_BUCKET);
        } else if n == "{Items:[{Slot:0b,id:\"minecraft:bucket\",count:1}]}" {
            item = Some(ITEM_BUCKET);
        } else {
            panic!("NBT not modelled: {n}");
        }
    }
    let name = input.state.block().name().trim_start_matches("minecraft:");
    let air = name == "air";
    let watches = if name == "observer" {
        // registerDefaultState: an observer faces south unless told otherwise.
        Some(match input.state.get("facing").unwrap_or("south") {
            "north" => (0, 0, -1),
            "south" => (0, 0, 1),
            "west" => (-1, 0, 0),
            "east" => (1, 0, 0),
            "up" => (0, 1, 0),
            _ => (0, -1, 0),
        })
    } else {
        None
    };
    Placed { input, output, item, air, watches }
}

fn place(level: &mut Level, p: BlockPos, b: &Placed, strict: bool) {
    if b.output.is_none() && b.item.is_none() {
        setblock(level, p, &b.input, strict);
    } else {
        let (o, it) = (b.output, b.item);
        setblock_with(level, p, &b.input, strict, |l, be| {
            if let Some(o) = o {
                l.be_arena[be].output = o;
            }
            if let Some(i) = it {
                l.be_arena[be].item = i;
            }
        });
    }
}

enum Op {
    Drive(P, bool),
    Tick(u32),
    Want(P, i32, i32, Vec<(BlockInput, i32)>),
}

struct Test {
    origin: P,
    floor: (Option<Placed>, [i32; 6]),
    flush: u32,
    update: String,
    cells: Vec<(P, Placed)>,
    holes: Vec<(P, usize)>,
    ops: Vec<(usize, Op)>,
    /// Shared prefixes: for each hole in placement order (and one past the last), the ground
    /// with the fixed blocks placed before it. A fill starts from the one at its first non-air
    /// hole, since an air hole places nothing.
    bases: Vec<((i32, i32, i32), Level)>,
}

/// Where a fill stopped: the want it failed, the wants it passed first (and those of the
/// failing want's tick that hold), and the ticks it ran.
#[derive(Clone, Copy)]
struct Fail {
    id: usize,
    passed: u32,
    tick: u32,
}

fn key(p: &P) -> (i32, i32, i32) {
    (p.1, p.0, p.2)
}

fn rel(w: &[&str]) -> P {
    (w[0].parse().unwrap(), w[1].parse().unwrap(), w[2].parse().unwrap())
}

impl Test {
    fn abs(&self, p: P) -> BlockPos {
        BlockPos::new(self.origin.0 + p.0, self.origin.1 + p.1, self.origin.2 + p.2)
    }

    fn ground(&self) -> Level {
        let mut level = Level::new();
        if let Some(f) = &self.floor.0 {
            let [x0, x1, z0, z1, y0, y1] = self.floor.1;
            for x in x0..=x1 {
                for z in z0..=z1 {
                    for y in y0..=y1 {
                        place(&mut level, BlockPos::new(x, y, z), f, true);
                    }
                }
            }
        }
        for _ in 0..self.flush {
            level.tick();
        }
        level
    }

    fn prepare(&mut self) {
        self.cells.sort_by_key(|c| key(&c.0));
        let ground = self.ground();
        // With `unobserved` the order depends on which holes hold observers: no shared prefix.
        let mut cuts: Vec<(i32, i32, i32)> = if self.update == "unobserved" {
            vec![]
        } else {
            let mut k: Vec<_> = self.holes.iter().map(|h| key(&h.0)).collect();
            k.sort();
            k.dedup();
            k
        };
        cuts.push((i32::MAX, i32::MAX, i32::MAX));
        let strict = self.update == "strict";
        let mut base = ground;
        let mut i = 0;
        for cut in cuts {
            if self.update != "unobserved" {
                while i < self.cells.len() && key(&self.cells[i].0) < cut {
                    let (p, b) = &self.cells[i];
                    if !b.air {
                        place(&mut base, self.abs(*p), b, strict);
                    }
                    i += 1;
                }
            }
            self.bases.push((cut, base.clone()));
        }
    }

    /// Build.to_commands for this assignment, from the shared prefix on; then the ops. Ok(wants
    /// passed), or where it first failed. With `full` it runs on past failures and only counts.
    fn run(&self, alpha: &[Vec<(String, Placed)>], choice: &[usize], full: bool) -> Result<u32, Fail> {
        let first = self.holes.iter().filter(|&&(_, v)| !alpha[v][choice[v]].1.air).map(|h| key(&h.0)).min();
        let b = match (self.update.as_str(), first) {
            ("unobserved", _) | (_, None) => self.bases.len() - 1,
            (_, Some(k)) => self.bases.partition_point(|c| c.0 < k),
        };
        let b = if self.update == "unobserved" { 0 } else { b };
        let (cut, base) = &self.bases[b];
        let mut level = base.clone();
        let in_base = |p: &P| self.update != "unobserved" && key(p) < *cut;
        let mut all: Vec<(P, &Placed)> = self.cells.iter().map(|(p, b)| (*p, b)).collect();
        for &(p, v) in &self.holes {
            all.push((p, &alpha[v][choice[v]].1));
        }
        all.retain(|c| !c.1.air);
        all.sort_by_key(|c| key(&c.0));
        match self.update.as_str() {
            "strict" => {
                for (p, b) in &all {
                    if !in_base(p) {
                        place(&mut level, self.abs(*p), b, true);
                    }
                }
            }
            update => {
                let mut watched: Vec<P> = vec![];
                if update == "unobserved" {
                    let (obs, rest): (Vec<&(P, &Placed)>, Vec<_>) = all.iter().partition(|c| c.1.watches.is_some());
                    watched = obs.iter().map(|c| {
                        let d = c.1.watches.unwrap();
                        (c.0 .0 + d.0, c.0 .1 + d.1, c.0 .2 + d.2)
                    }).collect();
                    for (p, b) in rest.iter().chain(obs.iter()) {
                        place(&mut level, self.abs(*p), b, false);
                    }
                } else {
                    for (p, b) in &all {
                        if !in_base(p) {
                            place(&mut level, self.abs(*p), b, false);
                        }
                    }
                }
                if update != "none" {
                    for (p, _) in &all {
                        if !watched.contains(p) {
                            clone_self(&mut level, self.abs(*p));
                        }
                    }
                }
            }
        }
        let (on, off) = (BlockInput::parse("redstone_block").unwrap(), BlockInput::parse("air").unwrap());
        let (mut passed, mut tick, mut failed): (u32, u32, Option<Fail>) = (0, 0, None);
        for (id, op) in &self.ops {
            match op {
                Op::Drive(p, v) => {
                    if failed.is_some() && !full {
                        break;
                    }
                    setblock(&mut level, self.abs(*p), if *v { &on } else { &off }, false);
                }
                Op::Tick(n) => {
                    if failed.is_some() && !full {
                        break;
                    }
                    for _ in 0..*n {
                        level.tick();
                    }
                    tick += n;
                }
                Op::Want(p, lo, hi, preds) => {
                    let s = level.get_block_state(self.abs(*p));
                    let mut v = 0;
                    for (b, val) in preds.iter().rev() {
                        if s.block() == b.state.block() && b.defined.iter().all(|(k, x)| s.get(k) == Some(x.as_str())) {
                            v = *val;
                            break;
                        }
                    }
                    if v < *lo || v > *hi {
                        failed.get_or_insert(Fail { id: *id, passed, tick });
                    } else {
                        passed += 1;
                    }
                }
            }
        }
        match failed {
            None => Ok(passed),
            // Credit counts the wants that hold up to the end (full) or through the failing tick.
            Some(f) => Err(Fail { passed, ..f }),
        }
    }

    fn wants(&self) -> u32 {
        self.ops.iter().filter(|o| matches!(o.1, Op::Want(..))).count() as u32
    }
}

type Alpha = Vec<Vec<(String, Placed)>>;
/// A growing hole: at most `.0` of the unknowns `.1` are not air.
type Grow = (usize, Vec<usize>);

fn load_case(path: &str) -> (Alpha, Vec<Grow>, Vec<(String, Test)>) {
    let text = std::fs::read_to_string(path).expect("case file");
    let mut alpha: Alpha = vec![];
    let mut grows: Vec<Grow> = vec![];
    let mut tests: Vec<(String, Test)> = vec![];
    let mut cur: Option<(String, Test)> = None;
    for line in text.lines().filter(|l| !l.trim().is_empty()) {
        let w: Vec<&str> = line.split_whitespace().collect();
        if w[0] == "var" {
            alpha = (0..w[1].parse::<usize>().unwrap()).map(|_| vec![]).collect();
            continue;
        }
        if w[0] == "grow" {
            grows.push((w[1].parse().unwrap(), w[2..].iter().map(|v| v.parse().unwrap()).collect()));
            continue;
        }
        if w[0] == "state" {
            alpha[w[1].parse::<usize>().unwrap()].push((w[2].to_string(), parse_placed(w[2])));
            continue;
        }
        if w[0] == "test" {
            let t = Test { origin: (0, 0, 0), floor: (None, [0; 6]), flush: 0, update: "all".into(), cells: vec![], holes: vec![],
                           ops: vec![], bases: vec![] };
            cur = Some((w[1].to_string(), t));
            continue;
        }
        if w[0] == "end" {
            tests.push(cur.take().expect("end without test"));
            continue;
        }
        let t = &mut cur.as_mut().unwrap_or_else(|| panic!("outside a test: {line}")).1;
        match w[0] {
            "origin" => t.origin = rel(&w[1..4]),
            "floor" => {
                let v: Vec<i32> = w[2..8].iter().map(|s| s.parse().unwrap()).collect();
                t.floor = (Some(parse_placed(w[1])), [v[0], v[1], v[2], v[3], v[4], v[5]]);
            }
            "flush" => t.flush = w[1].parse().unwrap(),
            "update" => t.update = w[1].to_string(),
            "cell" => t.cells.push((rel(&w[1..4]), parse_placed(w[4]))),
            "hole" => t.holes.push((rel(&w[1..4]), w[4].parse().unwrap())),
            "drive" => t.ops.push((w[1].parse().unwrap(), Op::Drive(rel(&w[2..5]), w[5] == "1"))),
            "tick" => t.ops.push((w[1].parse().unwrap(), Op::Tick(w[2].parse().unwrap()))),
            "want" => {
                let preds = w[7..].iter().map(|pv| {
                    let (p, v) = pv.rsplit_once(':').expect("PRED:VAL");
                    (BlockInput::parse(p.trim_start_matches("minecraft:")).unwrap_or_else(|| panic!("predicate {p}")), v.parse().unwrap())
                }).collect();
                t.ops.push((w[1].parse().unwrap(), Op::Want(rel(&w[2..5]), w[5].parse().unwrap(), w[6].parse().unwrap(), preds)));
            }
            _ => panic!("case line: {line}"),
        }
    }
    (alpha, grows, tests)
}

fn arg(args: &[String], name: &str) -> Option<String> {
    args.iter().rposition(|a| a == name).map(|i| args[i + 1].clone())
}

/// Every assignment with exactly `k` grown cells and digits summing to s, s rising; `emit`
/// returns false to stop. `grow[i]` is unknown i's growing hole, if any.
fn walk(sizes: &[usize], grow: &[Option<usize>], limits: &[usize], k: usize, emit: &mut dyn FnMut(&[usize]) -> bool) -> bool {
    struct W<'a> {
        sizes: &'a [usize],
        grow: &'a [Option<usize>],
        limits: &'a [usize],
        room: Vec<usize>,
        /// rest[i][g]: unknowns of growing hole g from i on.
        rest: Vec<Vec<usize>>,
        cur: Vec<usize>,
        used: Vec<usize>,
    }
    impl W<'_> {
        /// The most cells the unknowns from i on can still add.
        fn can_add(&self, i: usize) -> usize {
            (0..self.limits.len()).map(|g| (self.limits[g] - self.used[g]).min(self.rest[i][g])).sum()
        }
        fn rec(&mut self, i: usize, left: usize, need: usize, emit: &mut dyn FnMut(&[usize]) -> bool) -> bool {
            if i == self.sizes.len() {
                return left != 0 || need != 0 || emit(&self.cur);
            }
            if need > self.can_add(i) || left < need {
                return true;
            }
            let lo = left.saturating_sub(self.room[i + 1]);
            for d in lo..=left.min(self.sizes[i] - 1) {
                let mut need2 = need;
                if let Some(g) = self.grow[i] {
                    if d > 0 {
                        if need == 0 || self.used[g] == self.limits[g] {
                            continue;
                        }
                        need2 -= 1;
                        self.used[g] += 1;
                    }
                }
                self.cur[i] = d;
                let go = self.rec(i + 1, left - d, need2, emit);
                if let (Some(g), true) = (self.grow[i], d > 0) {
                    self.used[g] -= 1;
                }
                if !go {
                    return false;
                }
            }
            true
        }
    }
    let n = sizes.len();
    // room[i]: the most the digits from i on can add up to.
    let mut room = vec![0; n + 1];
    let mut rest = vec![vec![0; limits.len()]; n + 1];
    for i in (0..n).rev() {
        room[i] = room[i + 1] + sizes[i] - 1;
        rest[i] = rest[i + 1].clone();
        if let Some(g) = grow[i] {
            rest[i][g] += 1;
        }
    }
    let max = room[0];
    let mut w = W { sizes, grow, limits, room, rest, cur: vec![0; n], used: vec![0; limits.len()] };
    for s in 0..=max {
        if !w.rec(0, s, k, emit) {
            return false;
        }
    }
    true
}

fn list(c: &[usize]) -> String {
    format!("[{}]", c.iter().map(|x| x.to_string()).collect::<Vec<_>>().join(","))
}

/// Every test of the case on one fill: Ok(wants passed) or the first failure.
fn run_all(tests: &[(String, Test)], alpha: &Alpha, choice: &[usize], full: bool) -> Result<u32, Fail> {
    let (mut passed, mut ticks, mut first): (u32, u32, Option<Fail>) = (0, 0, None);
    for (_, t) in tests {
        match t.run(alpha, choice, full) {
            Ok(n) => passed += n,
            Err(f) => {
                first.get_or_insert(Fail { passed: passed + f.passed, tick: ticks + f.tick, ..f });
                if !full {
                    break;
                }
                passed += f.passed;
            }
        }
        ticks += t.ops.iter().map(|o| if let Op::Tick(n) = o.1 { n } else { 0 }).sum::<u32>();
    }
    match first {
        None => Ok(passed),
        Some(f) => Err(Fail { passed, ..f }),
    }
}

/// Scores of the fills in FILE, in order, each run to the end.
fn score(tests: &[(String, Test)], alpha: &Alpha, file: &str, total: u32) {
    let text = std::fs::read_to_string(file).expect("choices file");
    let mut out = vec![];
    for line in text.lines().filter(|l| !l.trim().is_empty()) {
        let choice: Vec<usize> = line.split(',').map(|x| x.trim().parse().expect("state index")).collect();
        let r = catch_unwind(AssertUnwindSafe(|| run_all(tests, alpha, &choice, true)));
        out.push(match r {
            Ok(Ok(n)) => format!("{{\"pass\":true,\"passed\":{n}}}"),
            Ok(Err(f)) => format!("{{\"pass\":false,\"passed\":{},\"first\":{},\"tick\":{}}}", f.passed, f.id, f.tick),
            Err(_) => "{\"refused\":true}".to_string(),
        });
    }
    println!("{{\"wants\":{total},\"scores\":[{}]}}", out.join(","));
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let (alpha, grows, mut tests) = load_case(&args[1]);
    std::panic::set_hook(Box::new(|_| {}));
    for (_, t) in tests.iter_mut() {
        t.prepare();
    }
    let total: u32 = tests.iter().map(|t| t.1.wants()).sum();
    if let Some(f) = arg(&args, "--choices") {
        score(&tests, &alpha, &f, total);
        return;
    }
    let budget: Option<u64> = arg(&args, "--budget").map(|v| v.parse::<f64>().unwrap() as u64);
    let threads: usize = arg(&args, "--threads").map_or(1, |v| v.parse().unwrap());
    let keep: usize = arg(&args, "--keep").map_or(100_000, |v| v.parse().unwrap());
    let near_keep: usize = arg(&args, "--near").map_or(8, |v| v.parse().unwrap());
    let grow_all = args.iter().any(|a| a == "--grow-all");
    let (shard, shards): (u64, u64) = arg(&args, "--shard").map_or((0, 1), |v| {
        let (i, n) = v.split_once('/').expect("--shard I/N");
        (i.parse().unwrap(), n.parse().unwrap())
    });
    let sizes: Vec<usize> = alpha.iter().map(|a| a.len()).collect();
    let mut grow: Vec<Option<usize>> = vec![None; sizes.len()];
    for (g, (_, vs)) in grows.iter().enumerate() {
        for &v in vs {
            grow[v] = Some(g);
        }
    }
    let limits: Vec<usize> = grows.iter().map(|(n, vs)| (*n).min(vs.len())).collect();
    let fixed: u128 = sizes.iter().zip(&grow).filter(|(_, g)| g.is_none()).map(|(&n, _)| n as u128).product();
    let comb = |n: u128, k: u128| (0..k).fold(1u128, |a, i| a * (n - i) / (i + 1));
    let space: u128 = fixed
        * grows.iter().zip(&limits).map(|((_, vs), &l)| {
            let a = sizes[vs[0]] as u128 - 1;
            (0..=l as u128).map(|k| comb(vs.len() as u128, k) * a.pow(k as u32)).sum::<u128>()
        }).product::<u128>();
    let started = Instant::now();

    const CHUNK: usize = 64;
    // At most this many near misses share one failing want.
    const NEAR_EACH: usize = 2;
    let hits: Mutex<Vec<Vec<usize>>> = Mutex::new(vec![]);
    let fails: Mutex<HashMap<usize, u64>> = Mutex::new(HashMap::new());
    // (wants passed, walk index, failure, fill): the best near_keep, most wants first.
    type Near = Vec<(u32, u64, Fail, Vec<usize>)>;
    fn keep_near(n: &mut Near, item: (u32, u64, Fail, Vec<usize>), most: usize) {
        if n.len() >= most && n.last().is_some_and(|l| (l.0, std::cmp::Reverse(l.1)) >= (item.0, std::cmp::Reverse(item.1))) {
            return;
        }
        let same: Vec<usize> = (0..n.len()).filter(|&i| n[i].2.id == item.2.id).collect();
        if same.len() >= NEAR_EACH {
            let worst = *same.last().unwrap();
            if (n[worst].0, std::cmp::Reverse(n[worst].1)) >= (item.0, std::cmp::Reverse(item.1)) {
                return;
            }
            n.remove(worst);
        }
        let at = n.partition_point(|l| (l.0, std::cmp::Reverse(l.1)) >= (item.0, std::cmp::Reverse(item.1)));
        n.insert(at, item);
        n.truncate(most);
    }
    let near: Mutex<Near> = Mutex::new(vec![]);
    let refused = AtomicU64::new(0);
    let evaluated = AtomicU64::new(0);
    let mut walked: u64 = 0;
    let mut index: u64 = 0;
    // Per number of grown cells: (k, fills walked, passes).
    let mut levels: Vec<(usize, u64, usize)> = vec![];
    let mut stopped = false;
    for k in 0..=limits.iter().sum::<usize>() {
        let (walked0, hits0) = (walked, hits.lock().unwrap().len());
        let (tx, rx) = mpsc::sync_channel::<Vec<(u64, Vec<usize>)>>(threads * 4);
        let rx = Mutex::new(rx);
        std::thread::scope(|s| {
            for _ in 0..threads {
                s.spawn(|| {
                    let mut local: HashMap<usize, u64> = HashMap::new();
                    let mut local_near: Near = vec![];
                    loop {
                        let Ok(chunk) = rx.lock().unwrap().recv() else { break };
                        evaluated.fetch_add(chunk.len() as u64, Ordering::Relaxed);
                        for (i, choice) in chunk {
                            match catch_unwind(AssertUnwindSafe(|| run_all(&tests, &alpha, &choice, false))) {
                                Ok(Ok(_)) => {
                                    let mut h = hits.lock().unwrap();
                                    if h.len() < keep {
                                        h.push(choice);
                                    }
                                }
                                Ok(Err(f)) => {
                                    *local.entry(f.id).or_default() += 1;
                                    keep_near(&mut local_near, (f.passed, i, f, choice), near_keep);
                                }
                                Err(_) => {
                                    refused.fetch_add(1, Ordering::Relaxed);
                                }
                            }
                        }
                    }
                    let mut f = fails.lock().unwrap();
                    for (k, v) in local {
                        *f.entry(k).or_default() += v;
                    }
                    let mut n = near.lock().unwrap();
                    for item in local_near {
                        keep_near(&mut n, item, near_keep);
                    }
                });
            }
            let mut buf = Vec::with_capacity(CHUNK);
            let done = walk(&sizes, &grow, &limits, k, &mut |c| {
                if budget.is_some_and(|b| walked >= b) {
                    return false;
                }
                walked += 1;
                if (index / CHUNK as u64) % shards == shard {
                    buf.push((index, c.to_vec()));
                }
                index += 1;
                if buf.len() == CHUNK {
                    tx.send(std::mem::take(&mut buf)).unwrap();
                }
                true
            });
            if !buf.is_empty() {
                tx.send(buf).unwrap();
            }
            drop(tx);
            stopped = !done;
        });
        levels.push((k, walked - walked0, hits.lock().unwrap().len() - hits0));
        if stopped || (!grow_all && hits.lock().unwrap().len() > hits0) {
            break;
        }
    }
    let hits = hits.into_inner().unwrap();
    let fails = fails.into_inner().unwrap();
    let hit_list: Vec<String> = hits.iter().map(|h| list(h)).collect();
    let fail_list: Vec<String> = fails.iter().map(|(k, v)| format!("\"{k}\":{v}")).collect();
    let near_list: Vec<String> = near
        .into_inner()
        .unwrap()
        .iter()
        .map(|(p, _, f, c)| format!("{{\"passed\":{p},\"first\":{},\"tick\":{},\"fill\":{}}}", f.id, f.tick, list(c)))
        .collect();
    let level_list: Vec<String> = levels.iter().map(|(k, w, h)| format!("[{k},{w},{h}]")).collect();
    println!(
        "{{\"space\":{space},\"walked\":{walked},\"evaluated\":{},\"complete\":{},\"shard\":{shard},\"shards\":{shards},\"wants\":{total},\"levels\":[{}],\"hits\":[{}],\"hits_all\":{},\"fails\":{{{}}},\"near\":[{}],\"refused\":{},\"seconds\":{:.3}}}",
        evaluated.load(Ordering::Relaxed),
        walked as u128 == space,
        level_list.join(","),
        hit_list.join(","),
        hits.len() < keep,
        fail_list.join(","),
        near_list.join(","),
        refused.load(Ordering::Relaxed),
        started.elapsed().as_secs_f64()
    );
}
