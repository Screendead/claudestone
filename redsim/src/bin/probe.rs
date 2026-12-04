//! The search-size probe's searcher (scripts/probe): empties k slots of a working door and
//! counts the assignments from an alphabet that restore its doorway, tick for tick.
//!
//! usage: probe CASE --k K --draws D [--first D0] [--seed S] [--budget B] [--threads T] [--out FILE]
//!        probe CASE --k 1 --every --draws D   draw d empties slot d
//!        add --shard I/N to run one of N processes over the same draws (merged by scripts.probe fit)
//!        probe CASE --reference         print the original door's doorway trace
//!        probe CASE --eval 'x,y,z=STATE;...'   one assignment: the first tick that differs
//!        probe CASE --alphabet          the alphabet in index order, one state a line (what hit_list indexes)
//!
//! Each draw picks k slots at random and walks the |alphabet|^k assignments in a random order
//! (an affine bijection of the index), up to B candidates (all of them without --budget). A
//! candidate the simulator refuses (it panics on behaviour not ported) is counted as refused,
//! never as a miss. One JSON line per draw; its checksum is a sum over every candidate evaluated
//! of a hash of its index and outcome, so it does not depend on thread count or finishing order.

use redsim::commands::{setblock, BlockInput};
use redsim::core::BlockPos;
use redsim::level::Level;
use redsim::state::Block;
use std::fmt::Write as _;
use std::io::Write as _;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Mutex;
use std::time::Instant;

#[derive(Clone)]
struct Placed {
    input: BlockInput,
    /// Block-entity NBT, loaded as BlockInput.place loads it.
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

struct Case {
    origin: (i32, i32, i32),
    floor: (Placed, [i32; 6]),
    flush: u32,
    /// The build: relative position, state, strict.
    cmds: Vec<((i32, i32, i32), Placed, bool, String)>,
    input: (i32, i32, i32),
    settle: u32,
    cycles: u32,
    half: u32,
    watch: Vec<(i32, i32, i32)>,
    /// Slot position and its index in cmds.
    slots: Vec<((i32, i32, i32), usize)>,
    alpha: Vec<(String, Placed)>,
}

fn rel(w: &[&str]) -> (i32, i32, i32) {
    let n = |s: &str| s.trim_start_matches('~').parse::<i32>().unwrap_or(0);
    (n(w[0]), n(w[1]), n(w[2]))
}

fn load_case(path: &str) -> Case {
    let text = std::fs::read_to_string(path).expect("case file");
    let mut c = Case {
        origin: (0, 0, 0),
        floor: (parse_placed("sandstone"), [0; 6]),
        flush: 0,
        cmds: vec![],
        input: (0, 0, 0),
        settle: 0,
        cycles: 0,
        half: 0,
        watch: vec![],
        slots: vec![],
        alpha: vec![],
    };
    for line in text.lines().filter(|l| !l.trim().is_empty()) {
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
                c.cmds.push((rel(&w[2..5]), parse_placed(w[5]), w.get(6) == Some(&"strict"), w[5].to_string()));
            }
            "input" => c.input = rel(&w[1..4]),
            "schedule" => {
                c.settle = w[1].parse().unwrap();
                c.cycles = w[2].parse().unwrap();
                c.half = w[3].parse().unwrap();
            }
            "watch" => c.watch.push(rel(&w[1..4])),
            "slot" => {
                let p = rel(&w[1..4]);
                let i = c.cmds.iter().position(|x| x.0 == p).unwrap_or_else(|| panic!("slot {p:?} is not in the build"));
                c.slots.push((p, i));
                if !c.alpha.iter().any(|a| a.0 == w[4]) {
                    c.alpha.push((w[4].to_string(), parse_placed(w[4])));
                }
            }
            "alpha" => {
                let s = w[1].split('{').next().unwrap();
                let ok = redsim::state::BlockState::parse(s.trim_start_matches("minecraft:")).is_some_and(redsim::blocks::supported);
                if !ok {
                    eprintln!("alphabet: {} is not ported, left out", w[1]);
                } else if !c.alpha.iter().any(|a| a.0 == w[1]) {
                    c.alpha.push((w[1].to_string(), parse_placed(w[1])));
                }
            }
            _ => panic!("case line: {line}"),
        }
    }
    c
}

impl Case {
    fn abs(&self, p: (i32, i32, i32)) -> BlockPos {
        BlockPos::new(self.origin.0 + p.0, self.origin.1 + p.1, self.origin.2 + p.2)
    }

    /// The world as SimRig leaves it before the build: floor, then FLUSH_TICKS.
    fn ground(&self) -> Level {
        let mut level = Level::new();
        let [x0, x1, z0, z1, y0, y1] = self.floor.1;
        for x in x0..=x1 {
            for z in z0..=z1 {
                for y in y0..=y1 {
                    place(&mut level, BlockPos::new(x, y, z), &self.floor.0, true);
                }
            }
        }
        for _ in 0..self.flush {
            level.tick();
        }
        level
    }

    /// Run commands from..end with `sub` (cmd index -> alphabet index) and trace the doorway.
    /// Stops at the first tick that differs from `reference`, if given: Err(tick).
    fn run(&self, mut level: Level, from: usize, sub: &[(usize, usize)], reference: Option<&[Vec<Block>]>) -> Result<Vec<Vec<Block>>, usize> {
        for (i, (p, b, strict, _)) in self.cmds.iter().enumerate().skip(from) {
            let b = sub.iter().find(|s| s.0 == i).map(|s| &self.alpha[s.1].1).unwrap_or(b);
            place(&mut level, self.abs(*p), b, *strict);
        }
        for _ in 0..self.settle {
            level.tick();
        }
        let input = self.abs(self.input);
        let (on, off) = (BlockInput::parse("redstone_block").unwrap(), BlockInput::parse("air").unwrap());
        let mut rows = Vec::new();
        for _ in 0..self.cycles {
            for drive in [&on, &off] {
                setblock(&mut level, input, drive, false);
                for _ in 0..self.half {
                    level.tick();
                    let row: Vec<Block> = self.watch.iter().map(|w| level.get_block_state(self.abs(*w)).block()).collect();
                    if let Some(r) = reference {
                        if r[rows.len()] != row {
                            return Err(rows.len());
                        }
                    }
                    rows.push(row);
                }
            }
        }
        Ok(rows)
    }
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

fn gcd(a: u128, b: u128) -> u128 {
    if b == 0 { a } else { gcd(b, a % b) }
}

fn fmix(mut z: u64) -> u64 {
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58476D1CE4E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D049BB133111EB);
    z ^ (z >> 31)
}

fn arg(args: &[String], name: &str) -> Option<String> {
    // The last occurrence wins, so a job's resume step can append flags.
    args.iter().rposition(|a| a == name).map(|i| args[i + 1].clone())
}

fn names(row: &[Block]) -> String {
    row.iter().map(|b| b.name()).collect::<Vec<_>>().join(" ")
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let case = load_case(&args[1]);
    if args.iter().any(|a| a == "--alphabet") {
        for a in &case.alpha {
            println!("{}", a.0);
        }
        return;
    }
    std::panic::set_hook(Box::new(|_| {}));
    let ground = case.ground();
    let reference = case.run(ground.clone(), 0, &[], None).expect("reference run");

    if args.iter().any(|a| a == "--reference") {
        let mut prev = String::new();
        for (t, row) in reference.iter().enumerate() {
            let s = names(row);
            if s != prev {
                println!("{t:4} {s}");
                prev = s;
            }
        }
        return;
    }
    if let Some(n) = arg(&args, "--bench") {
        let n: u32 = n.parse().unwrap();
        let t = Instant::now();
        for _ in 0..n {
            std::hint::black_box(ground.clone());
        }
        println!("clone ground: {:?}", t.elapsed() / n);
        let t = Instant::now();
        let mut built = ground.clone();
        for _ in 0..n {
            built = ground.clone();
            for (p, b, strict, _) in &case.cmds {
                place(&mut built, case.abs(*p), b, *strict);
            }
        }
        println!("clone + build: {:?}", t.elapsed() / n);
        let t = Instant::now();
        for _ in 0..n {
            let mut l = built.clone();
            for _ in 0..case.settle {
                l.tick();
            }
        }
        println!("clone + settle: {:?}", t.elapsed() / n);
        let t = Instant::now();
        for _ in 0..n {
            case.run(ground.clone(), 0, &[], None).unwrap();
        }
        println!("whole reference run: {:?}", t.elapsed() / n);
        return;
    }
    if let Some(spec) = arg(&args, "--eval") {
        let mut sub = vec![];
        for part in spec.split(';').filter(|p| !p.is_empty()) {
            let (p, s) = part.split_once('=').unwrap();
            let v: Vec<i32> = p.split(',').map(|x| x.parse().unwrap()).collect();
            let i = case.cmds.iter().position(|c| c.0 == (v[0], v[1], v[2])).expect("not a build cell");
            let a = case.alpha.iter().position(|a| a.0 == s).expect("state not in the alphabet");
            sub.push((i, a));
        }
        let from = sub.iter().map(|s| s.0).min().unwrap_or(0);
        let mut base = ground.clone();
        for (p, b, strict, _) in &case.cmds[..from] {
            place(&mut base, case.abs(*p), b, *strict);
        }
        match catch_unwind(AssertUnwindSafe(|| case.run(base, from, &sub, Some(&reference)))) {
            Ok(Ok(_)) => println!("works"),
            Ok(Err(t)) => println!("differs at tick {t}"),
            Err(_) => println!("refused"),
        }
        return;
    }

    let k: usize = arg(&args, "--k").expect("--k").parse().unwrap();
    let draws: u64 = arg(&args, "--draws").map_or(1, |v| v.parse().unwrap());
    let first_draw: u64 = arg(&args, "--first").map_or(0, |v| v.parse().unwrap());
    let seed: u64 = arg(&args, "--seed").map_or(1, |v| v.parse().unwrap());
    let budget: Option<u128> = arg(&args, "--budget").map(|v| v.parse::<f64>().unwrap() as u128);
    let threads: usize = arg(&args, "--threads").map_or(1, |v| v.parse().unwrap());
    let every = args.iter().any(|a| a == "--every");
    // --shard I/N: this process takes every Nth chunk of each draw. musl's allocator serialises
    // threads, so the desktop runs one single-threaded process per CPU.
    let (shard, shards): (u64, u64) = arg(&args, "--shard").map_or((0, 1), |v| {
        let (i, n) = v.split_once('/').expect("--shard I/N");
        (i.parse().unwrap(), n.parse().unwrap())
    });
    let max_hits: usize = arg(&args, "--keep-hits").map_or(200, |v| v.parse().unwrap());
    let mut out: Box<dyn std::io::Write> = match arg(&args, "--out") {
        Some(p) => Box::new(std::fs::OpenOptions::new().create(true).append(true).open(p).unwrap()),
        None => Box::new(std::io::stdout()),
    };
    let a = case.alpha.len() as u128;
    let space = a.pow(k as u32);

    for draw in first_draw..first_draw + draws {
        let started = Instant::now();
        let mut rng = Rng(seed ^ (k as u64) << 48 ^ draw.wrapping_mul(0x2545F4914F6CDD1D));
        let mut pool: Vec<usize> = (0..case.slots.len()).collect();
        let mut chosen = vec![];
        if every {
            assert_eq!(k, 1, "--every walks the slots one at a time");
            pool = vec![draw as usize % case.slots.len()];
        }
        for _ in 0..k {
            let j = rng.below(pool.len() as u64) as usize;
            chosen.push(pool.swap_remove(j));
        }
        chosen.sort_by_key(|&s| case.slots[s].1);
        let cmd_of: Vec<usize> = chosen.iter().map(|&s| case.slots[s].1).collect();
        let original: Vec<usize> = cmd_of.iter().map(|&i| case.alpha.iter().position(|x| x.0 == case.cmds[i].3).unwrap()).collect();
        let from = cmd_of[0];
        let mut base = ground.clone();
        for (p, b, strict, _) in &case.cmds[..from] {
            place(&mut base, case.abs(*p), b, *strict);
        }
        // index i -> (mul * i + add) mod space, a bijection when gcd(mul, space) = 1.
        let mut mul = (rng.next() as u128 % space.max(1)) | 1;
        while gcd(mul, space) != 1 {
            mul = (mul + 2) % space.max(2);
        }
        let add = rng.next() as u128 % space.max(1);
        let total = budget.map_or(space, |b| b.min(space));
        let next = AtomicU64::new(0);
        let found: Mutex<Vec<(u128, Vec<usize>)>> = Mutex::new(vec![]);
        let refused = AtomicU64::new(0);
        let evaluated = AtomicU64::new(0);
        let checksum = AtomicU64::new(0);
        let fail_ticks: Mutex<Vec<u64>> = Mutex::new(vec![0; reference.len() + 1]);
        const CHUNK: u64 = 64;
        std::thread::scope(|s| {
            for _ in 0..threads {
                s.spawn(|| {
                    let mut local_fail = vec![0u64; reference.len() + 1];
                    let mut local_sum = 0u64;
                    loop {
                        let start = next.fetch_add(CHUNK, Ordering::Relaxed) as u128;
                        if start >= total {
                            break;
                        }
                        if (start / CHUNK as u128) % shards as u128 != shard as u128 {
                            continue;
                        }
                        let end = (start + CHUNK as u128).min(total);
                        evaluated.fetch_add((end - start) as u64, Ordering::Relaxed);
                        for pos in start..end {
                            let mut idx = (mul * pos + add) % space;
                            let mut sub = Vec::with_capacity(k);
                            for &ci in &cmd_of {
                                sub.push((ci, (idx % a) as usize));
                                idx /= a;
                            }
                            let outcome = match catch_unwind(AssertUnwindSafe(|| case.run(base.clone(), from, &sub, Some(&reference)))) {
                                Ok(Ok(_)) => {
                                    found.lock().unwrap().push((pos, sub.iter().map(|s| s.1).collect()));
                                    u64::MAX
                                }
                                Ok(Err(t)) => {
                                    local_fail[t] += 1;
                                    t as u64
                                }
                                Err(_) => {
                                    refused.fetch_add(1, Ordering::Relaxed);
                                    u64::MAX - 1
                                }
                            };
                            local_sum = local_sum.wrapping_add(fmix(fmix(pos as u64 ^ (pos >> 64) as u64) ^ outcome));
                        }
                    }
                    checksum.fetch_add(local_sum, Ordering::Relaxed);
                    let mut f = fail_ticks.lock().unwrap();
                    for (x, y) in f.iter_mut().zip(local_fail) {
                        *x += y;
                    }
                });
            }
        });
        let mut hits = found.into_inner().unwrap();
        hits.sort();
        let first = hits.first().map(|h| h.0);
        let mut line = String::new();
        let slots: Vec<String> = cmd_of.iter().map(|&i| format!("[{},{},{}]", case.cmds[i].0 .0, case.cmds[i].0 .1, case.cmds[i].0 .2)).collect();
        let orig: Vec<String> = original.iter().map(|o| format!("{o}")).collect();
        let hit_list: Vec<String> = hits.iter().take(max_hits).map(|h| format!("[{}]", h.1.iter().map(|x| x.to_string()).collect::<Vec<_>>().join(","))).collect();
        let fails = fail_ticks.into_inner().unwrap();
        let fail_hist: Vec<String> = fails.iter().map(|x| x.to_string()).collect();
        write!(
            line,
            "{{\"k\":{k},\"draw\":{draw},\"shard\":{shard},\"shards\":{shards},\"seed\":{seed},\"alphabet\":{a},\"slots\":[{}],\"original\":[{}],\"space\":{space},\"evaluated\":{},\
             \"complete\":{},\"first_hit\":{},\"hits\":{},\"refused\":{},\"checksum\":\"{:016x}\",\"hit_list\":[{}],\"fail_tick\":[{}],\"seconds\":{:.3}}}",
            slots.join(","),
            orig.join(","),
            evaluated.load(Ordering::Relaxed),
            total == space,
            first.map_or("null".into(), |f| f.to_string()),
            hits.len(),
            refused.into_inner(),
            checksum.into_inner(),
            hit_list.join(","),
            fail_hist.join(","),
            started.elapsed().as_secs_f64()
        )
        .unwrap();
        writeln!(out, "{line}").unwrap();
        out.flush().unwrap();
    }
}
