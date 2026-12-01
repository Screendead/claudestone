//! The screen of scripts.fill: every assignment of a sketch's holes, built as SimRig builds it
//! (Build.to_commands for the spec's update pass) and run on each test's fixed schedule of
//! drives and ticks, failing at the first check that does not hold.
//!
//! usage: fill CASE [--budget B] [--threads T] [--shard I/N] [--keep K]
//!
//! Case file (scripts/fill_screen.py writes it; one item per line, blank-separated):
//!     var N                         N unknowns
//!     state V STATE                 the next state of unknown V (cheapest first)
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
//! Assignments are walked in rising order of the sum of their state indices (so cheap fills
//! first), and a candidate stops at the first want that fails, counted under its I. A panic
//! (behaviour not ported) counts as refused. One JSON line on stdout.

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
    /// The ground with the fixed blocks that precede every hole in placement order.
    base: Option<Level>,
    /// How many of the sorted fixed cells `base` has placed.
    placed: usize,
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
        let first_hole = self.holes.iter().map(|h| key(&h.0)).min();
        self.placed = match (self.update.as_str(), first_hole) {
            ("unobserved", _) => 0,
            (_, None) => self.cells.len(),
            (_, Some(k)) => self.cells.iter().take_while(|c| key(&c.0) < k).count(),
        };
        let mut base = ground;
        let strict = self.update == "strict";
        for (p, b) in &self.cells[..self.placed] {
            if !b.air {
                place(&mut base, self.abs(*p), b, strict);
            }
        }
        self.base = Some(base);
    }

    /// Build.to_commands for this assignment, from `base` on; then the ops. Err(op id) at the
    /// first want that fails.
    fn run(&self, alpha: &[Vec<(String, Placed)>], choice: &[usize]) -> Result<(), usize> {
        let mut level = self.base.as_ref().unwrap().clone();
        let mut all: Vec<(P, &Placed)> = self.cells.iter().map(|(p, b)| (*p, b)).collect();
        for &(p, v) in &self.holes {
            all.push((p, &alpha[v][choice[v]].1));
        }
        all.retain(|c| !c.1.air);
        all.sort_by_key(|c| key(&c.0));
        let in_base = |p: &P| self.cells[..self.placed].binary_search_by_key(&key(p), |c| key(&c.0)).is_ok();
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
        for (id, op) in &self.ops {
            match op {
                Op::Drive(p, v) => {
                    setblock(&mut level, self.abs(*p), if *v { &on } else { &off }, false);
                }
                Op::Tick(n) => {
                    for _ in 0..*n {
                        level.tick();
                    }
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
                        return Err(*id);
                    }
                }
            }
        }
        Ok(())
    }
}

fn load_case(path: &str) -> (Vec<Vec<(String, Placed)>>, Vec<(String, Test)>) {
    let text = std::fs::read_to_string(path).expect("case file");
    let mut alpha: Vec<Vec<(String, Placed)>> = vec![];
    let mut tests: Vec<(String, Test)> = vec![];
    let mut cur: Option<(String, Test)> = None;
    for line in text.lines().filter(|l| !l.trim().is_empty()) {
        let w: Vec<&str> = line.split_whitespace().collect();
        if w[0] == "var" {
            alpha = (0..w[1].parse::<usize>().unwrap()).map(|_| vec![]).collect();
            continue;
        }
        if w[0] == "state" {
            alpha[w[1].parse::<usize>().unwrap()].push((w[2].to_string(), parse_placed(w[2])));
            continue;
        }
        if w[0] == "test" {
            let t = Test { origin: (0, 0, 0), floor: (None, [0; 6]), flush: 0, update: "all".into(), cells: vec![], holes: vec![],
                           ops: vec![], base: None, placed: 0 };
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
    (alpha, tests)
}

fn arg(args: &[String], name: &str) -> Option<String> {
    args.iter().rposition(|a| a == name).map(|i| args[i + 1].clone())
}

/// Every assignment with digits summing to s, s rising; `emit` returns false to stop.
fn walk(sizes: &[usize], emit: &mut dyn FnMut(&[usize]) -> bool) {
    let max: usize = sizes.iter().map(|n| n - 1).sum();
    let mut cur = vec![0; sizes.len()];
    fn rec(i: usize, left: usize, sizes: &[usize], room: &[usize], cur: &mut Vec<usize>, emit: &mut dyn FnMut(&[usize]) -> bool) -> bool {
        if i == sizes.len() {
            return left != 0 || emit(cur);
        }
        let lo = left.saturating_sub(room[i + 1]);
        for d in lo..=left.min(sizes[i] - 1) {
            cur[i] = d;
            if !rec(i + 1, left - d, sizes, room, cur, emit) {
                return false;
            }
        }
        true
    }
    // room[i]: the most the digits from i on can add up to.
    let mut room = vec![0; sizes.len() + 1];
    for i in (0..sizes.len()).rev() {
        room[i] = room[i + 1] + sizes[i] - 1;
    }
    for s in 0..=max {
        if !rec(0, s, sizes, &room, &mut cur, emit) {
            return;
        }
    }
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let (alpha, mut tests) = load_case(&args[1]);
    std::panic::set_hook(Box::new(|_| {}));
    for (_, t) in tests.iter_mut() {
        t.prepare();
    }
    let budget: Option<u64> = arg(&args, "--budget").map(|v| v.parse::<f64>().unwrap() as u64);
    let threads: usize = arg(&args, "--threads").map_or(1, |v| v.parse().unwrap());
    let keep: usize = arg(&args, "--keep").map_or(100_000, |v| v.parse().unwrap());
    let (shard, shards): (u64, u64) = arg(&args, "--shard").map_or((0, 1), |v| {
        let (i, n) = v.split_once('/').expect("--shard I/N");
        (i.parse().unwrap(), n.parse().unwrap())
    });
    let sizes: Vec<usize> = alpha.iter().map(|a| a.len()).collect();
    let space: u128 = sizes.iter().map(|&n| n as u128).product();
    let started = Instant::now();

    const CHUNK: usize = 64;
    let (tx, rx) = mpsc::sync_channel::<Vec<Vec<usize>>>(threads * 4);
    let rx = Mutex::new(rx);
    let hits: Mutex<Vec<Vec<usize>>> = Mutex::new(vec![]);
    let fails: Mutex<HashMap<usize, u64>> = Mutex::new(HashMap::new());
    // Near misses: a few fills for each of the latest checks any fill failed at.
    const NEAR_CHECKS: usize = 3;
    const NEAR_EACH: usize = 3;
    let near: Mutex<std::collections::BTreeMap<usize, Vec<Vec<usize>>>> = Mutex::new(Default::default());
    let refused = AtomicU64::new(0);
    let evaluated = AtomicU64::new(0);
    let mut walked: u64 = 0;
    std::thread::scope(|s| {
        for _ in 0..threads {
            s.spawn(|| {
                let mut local: HashMap<usize, u64> = HashMap::new();
                let mut local_near: std::collections::BTreeMap<usize, Vec<Vec<usize>>> = Default::default();
                loop {
                    let Ok(chunk) = rx.lock().unwrap().recv() else { break };
                    evaluated.fetch_add(chunk.len() as u64, Ordering::Relaxed);
                    for choice in chunk {
                        let r = catch_unwind(AssertUnwindSafe(|| {
                            for (_, t) in &tests {
                                t.run(&alpha, &choice)?;
                            }
                            Ok(())
                        }));
                        match r {
                            Ok(Ok(())) => {
                                let mut h = hits.lock().unwrap();
                                if h.len() < keep {
                                    h.push(choice);
                                }
                            }
                            Ok(Err(id)) => {
                                *local.entry(id).or_default() += 1;
                                let latest = local_near.len() < NEAR_CHECKS || local_near.keys().next().is_some_and(|&k| id >= k);
                                if latest {
                                    let e = local_near.entry(id).or_default();
                                    if e.len() < NEAR_EACH {
                                        e.push(choice);
                                    }
                                    if local_near.len() > NEAR_CHECKS {
                                        local_near.pop_first();
                                    }
                                }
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
                for (k, v) in local_near {
                    let e = n.entry(k).or_default();
                    e.extend(v.into_iter().take(NEAR_EACH - e.len().min(NEAR_EACH)));
                }
                while n.len() > NEAR_CHECKS {
                    n.pop_first();
                }
            });
        }
        let mut buf = Vec::with_capacity(CHUNK);
        let mut index: u64 = 0;
        walk(&sizes, &mut |c| {
            if budget.is_some_and(|b| walked >= b) {
                return false;
            }
            walked += 1;
            if (index / CHUNK as u64) % shards == shard {
                buf.push(c.to_vec());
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
    });
    let hits = hits.into_inner().unwrap();
    let fails = fails.into_inner().unwrap();
    let hit_list: Vec<String> = hits.iter().map(|h| format!("[{}]", h.iter().map(|x| x.to_string()).collect::<Vec<_>>().join(","))).collect();
    let fail_list: Vec<String> = fails.iter().map(|(k, v)| format!("\"{k}\":{v}")).collect();
    let list = |c: &Vec<usize>| format!("[{}]", c.iter().map(|x| x.to_string()).collect::<Vec<_>>().join(","));
    let near_list: Vec<String> = near
        .into_inner()
        .unwrap()
        .iter()
        .map(|(k, v)| format!("\"{k}\":[{}]", v.iter().map(list).collect::<Vec<_>>().join(",")))
        .collect();
    println!(
        "{{\"space\":{space},\"walked\":{walked},\"evaluated\":{},\"complete\":{},\"shard\":{shard},\"shards\":{shards},\"hits\":[{}],\"hits_all\":{},\"fails\":{{{}}},\"near\":{{{}}},\"refused\":{},\"seconds\":{:.3}}}",
        evaluated.load(Ordering::Relaxed),
        walked as u128 == space,
        hit_list.join(","),
        hits.len() < keep,
        fail_list.join(","),
        near_list.join(","),
        refused.load(Ordering::Relaxed),
        started.elapsed().as_secs_f64()
    );
}
