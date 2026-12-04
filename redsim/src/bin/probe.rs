//! The search-size probe's searcher (scripts/probe): empties k slots of a working door and
//! counts the assignments from an alphabet that restore its doorway, tick for tick.
//!
//! usage: probe CASE --k K --draws D [--first D0] [--seed S] [--budget B] [--threads T] [--out FILE]
//!        probe CASE --k 1 --every --draws D   draw d empties slot d
//!        add --shard I/N to run one of N processes over the same draws (merged by scripts.probe fit)
//!        probe CASE --reference         print the original door's doorway trace
//!        probe CASE --eval 'x,y,z=STATE;...'   one assignment: the first tick that differs
//!        probe CASE --k K --touch-stats --draws D [--per-draw C] [--verify N]   per candidate: holes the run touched by its stop
//!        probe CASE --k K --leaves-check --draws D   exhaustive: an exact touch walk's leaves against the sampled estimate
//!        probe CASE --k K --merge-stats --draws S [--near]   one touched hole through the alphabet: behaviour classes
//!        probe CASE --k K --positions [--seed S] [--every] [--threads T]   "DRAW POS" lines on stdin, a
//!            blank line ending each batch: the outcome of each (works, the tick that differs, refused)
//!        probe CASE --k K --draws D --walk tree [--no-support] [--cap-ticks N] [--resume L,L,...]
//!            [--threads T] [--expand] [--verdict-hash]   the exact pruned tree walk (probe/tree.rs);
//!            its line has covered, filtered and simulated in place of evaluated and first_hit
//!        probe CASE --k K --draws D --support [--verdict-hash] ...   the affine walk, its line
//!            unchanged but for extra fields: filtered, legal_hits, legal_refused, legal_fail_tick, hit_legal
//!        probe CASE --k K --draws D --support-table   each draw's support constraints: per hole the
//!            letters the fixed cells allow (a hex bitmask over letter indices), and per pair of holes
//!            (dep resting on sup) the letters of sup each letter of dep allows
//!        probe CASE --check-legal FILE.jsonl   each listed hit of probe's lines in FILE (the same case's
//!            build), judged by the support rule: one line per illegal hit, then a count
//!        probe CASE --k K --metamorphic N   N random full candidates: a hole untouched up to the
//!            verdict changes letter, and the verdict must not change
//!
//! Each draw picks k slots at random and walks the |alphabet|^k assignments in a random order
//! (an affine bijection of the index), up to B candidates (all of them without --budget). A
//! candidate the simulator refuses (it panics on behaviour not ported) is counted as refused,
//! never as a miss. One JSON line per draw.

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

#[path = "probe/tree.rs"]
mod tree;

#[derive(Clone)]
pub(crate) struct Placed {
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
        self.run_in(&mut level, from, sub, reference, None, |_| {})
    }

    /// `run` on a level the caller keeps. `touch`: a box whose TouchLog starts once the build is
    /// placed (placement writes every hole). `each_tick` sees the level after every tick.
    fn run_in(&self, level: &mut Level, from: usize, sub: &[(usize, usize)], reference: Option<&[Vec<Block>]>, touch: Option<(BlockPos, BlockPos)>, mut each_tick: impl FnMut(&Level)) -> Result<Vec<Vec<Block>>, usize> {
        let level = &mut *level;
        for (i, (p, b, strict, _)) in self.cmds.iter().enumerate().skip(from) {
            let b = sub.iter().find(|s| s.0 == i).map(|s| &self.alpha[s.1].1).unwrap_or(b);
            place(level, self.abs(*p), b, *strict);
        }
        if let Some((lo, hi)) = touch {
            level.touch = Some(Box::new(redsim::level::TouchLog::new(lo, hi, level.game_time)));
        }
        for _ in 0..self.settle {
            level.tick();
            each_tick(level);
        }
        let input = self.abs(self.input);
        let (on, off) = (BlockInput::parse("redstone_block").unwrap(), BlockInput::parse("air").unwrap());
        let mut rows = Vec::new();
        for _ in 0..self.cycles {
            for drive in [&on, &off] {
                setblock(level, input, drive, false);
                for _ in 0..self.half {
                    level.tick();
                    each_tick(level);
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

/// One draw: the k slots it empties (as build command indices, in build order), their
/// original states, and the affine walk of the |alphabet|^k assignments.
struct Draw {
    cmd_of: Vec<usize>,
    original: Vec<usize>,
    from: usize,
    a: u128,
    space: u128,
    mul: u128,
    add: u128,
}

impl Draw {
    fn new(case: &Case, k: usize, draw: u64, seed: u64, every: bool) -> Draw {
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
        let a = case.alpha.len() as u128;
        let space = a.pow(k as u32);
        // index i -> (mul * i + add) mod space, a bijection when gcd(mul, space) = 1.
        let mut mul = (rng.next() as u128 % space.max(1)) | 1;
        while gcd(mul, space) != 1 {
            mul = (mul + 2) % space.max(2);
        }
        let add = rng.next() as u128 % space.max(1);
        Draw { from: cmd_of[0], cmd_of, original, a, space, mul, add }
    }

    /// The candidate at position `pos` of the walk: (command index, alphabet index) per slot.
    fn sub(&self, pos: u128) -> Vec<(usize, usize)> {
        let mut idx = (self.mul * pos + self.add) % self.space;
        self.cmd_of
            .iter()
            .map(|&ci| {
                let s = (ci, (idx % self.a) as usize);
                idx /= self.a;
                s
            })
            .collect()
    }
}

/// --positions: reads batches of "DRAW POS" lines on stdin, each batch ended by a blank line or
/// EOF, and answers each line in order with "DRAW POS works", "DRAW POS <tick>" (the first doorway
/// row that differs) or "DRAW POS refused". Another backend sends here what it cannot run.
fn serve_positions(case: &Case, ground: &Level, reference: &[Vec<Block>], k: usize, seed: u64, every: bool, threads: usize) {
    use std::io::BufRead;
    let stdin = std::io::stdin();
    let mut lines = stdin.lock().lines();
    let mut draws: std::collections::HashMap<u64, (Draw, Level)> = std::collections::HashMap::new();
    let mut out = std::io::stdout();
    loop {
        let mut batch: Vec<(u64, u128)> = vec![];
        let mut eof = true;
        for line in lines.by_ref() {
            let line = line.expect("stdin");
            if line.trim().is_empty() {
                eof = false;
                break;
            }
            let mut w = line.split_whitespace();
            batch.push((w.next().unwrap().parse().unwrap(), w.next().unwrap().parse().unwrap()));
        }
        for &(draw, _) in &batch {
            draws.entry(draw).or_insert_with(|| {
                let d = Draw::new(case, k, draw, seed, every);
                let mut base = ground.clone();
                for (p, b, strict, _) in &case.cmds[..d.from] {
                    place(&mut base, case.abs(*p), b, *strict);
                }
                (d, base)
            });
        }
        let results: Vec<Mutex<String>> = batch.iter().map(|_| Mutex::new(String::new())).collect();
        let next = AtomicU64::new(0);
        std::thread::scope(|s| {
            for _ in 0..threads {
                s.spawn(|| loop {
                    let i = next.fetch_add(1, Ordering::Relaxed) as usize;
                    if i >= batch.len() {
                        break;
                    }
                    let (draw, pos) = batch[i];
                    let (d, base) = &draws[&draw];
                    let sub = d.sub(pos);
                    let r = match catch_unwind(AssertUnwindSafe(|| case.run(base.clone(), d.from, &sub, Some(reference)))) {
                        Ok(Ok(_)) => "works".to_string(),
                        Ok(Err(t)) => t.to_string(),
                        Err(_) => "refused".to_string(),
                    };
                    *results[i].lock().unwrap() = format!("{draw} {pos} {r}");
                });
            }
        });
        for r in results {
            writeln!(out, "{}", r.into_inner().unwrap()).unwrap();
        }
        out.flush().unwrap();
        if eof {
            return;
        }
    }
}

fn gcd(a: u128, b: u128) -> u128 {
    if b == 0 { a } else { gcd(b, a % b) }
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
    if std::env::var_os("PROBE_PANICS").is_none() {
        std::panic::set_hook(Box::new(|_| {}));
    }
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

    if let Some(file) = arg(&args, "--check-legal") {
        check_legal(&case, &tree::SupportBase::new(&case, &ground), &file);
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
    let mut out: Box<dyn std::io::Write + Send> = match arg(&args, "--out") {
        Some(p) => Box::new(std::fs::OpenOptions::new().create(true).append(true).open(p).unwrap()),
        None => Box::new(std::io::stdout()),
    };
    let a = case.alpha.len() as u128;
    let space = a.pow(k as u32);

    let mode = ["--touch-stats", "--leaves-check", "--merge-stats"].into_iter().find(|m| args.iter().any(|a| a == m));
    if let Some(mode) = mode {
        let abs: Vec<BlockPos> = case.cmds.iter().map(|c| case.abs(c.0)).collect();
        let lo = BlockPos::new(abs.iter().map(|p| p.x).min().unwrap(), abs.iter().map(|p| p.y).min().unwrap(), abs.iter().map(|p| p.z).min().unwrap());
        let hi = BlockPos::new(abs.iter().map(|p| p.x).max().unwrap(), abs.iter().map(|p| p.y).max().unwrap(), abs.iter().map(|p| p.z).max().unwrap());
        let c = measure::Ctx { case: &case, ground: &ground, reference: &reference, lo, hi };
        let per: u64 = arg(&args, "--per-draw").map_or(500, |v| v.parse().unwrap());
        let verify: u64 = arg(&args, "--verify").map_or(0, |v| v.parse().unwrap());
        match mode {
            "--touch-stats" => measure::touch_stats(&c, k, draws, per, seed, threads, verify),
            "--leaves-check" => measure::leaves_check(&c, k, draws, seed, threads),
            _ => measure::merge_stats(&c, k, draws, seed, threads, args.iter().any(|a| a == "--near")),
        }
        return;
    }
    if args.iter().any(|a| a == "--positions") {
        serve_positions(&case, &ground, &reference, k, seed, every, threads);
        return;
    }
    if let Some(n) = arg(&args, "--metamorphic") {
        let (tried, free, bad, when) = tree::metamorphic(&case, &ground, &reference, k, n.parse().unwrap(), seed);
        println!(
            "{{\"metamorphic\":{{\"k\":{k},\"seed\":{seed},\"candidates\":{tried},\"with_untouched_hole\":{free},\"verdict_changed\":{bad},\
             \"fail_rows_0_9\":{},\"fail_rows_10_39\":{},\"fail_rows_40_on\":{},\"passed\":{},\"refused\":{}}}}}",
            when[0], when[1], when[2], when[3], when[4]
        );
        return;
    }
    let tree_walk = match arg(&args, "--walk").as_deref() {
        None | Some("affine") => false,
        Some("tree") => true,
        Some(w) => panic!("--walk affine|tree, not {w}"),
    };
    let use_support = tree_walk && !args.iter().any(|a| a == "--no-support") || args.iter().any(|a| a == "--support" || a == "--support-table");
    let support_base = (use_support || tree_walk).then(|| tree::SupportBase::new(&case, &ground));
    let want_hash = args.iter().any(|a| a == "--verdict-hash");
    if args.iter().any(|a| a == "--support-table") {
        let base = support_base.as_ref().expect("--support-table needs the support rule");
        let hex = |b: u128| format!("\"{b:x}\"");
        for draw in first_draw..first_draw + draws {
            let d = Draw::new(&case, k, draw, seed, every);
            let s = base.draw(&case, &d.cmd_of);
            let slots: Vec<String> = d.cmd_of.iter().map(|&i| format!("[{},{},{}]", case.cmds[i].0 .0, case.cmds[i].0 .1, case.cmds[i].0 .2)).collect();
            let unary: Vec<String> = s.unary.iter().map(|&u| hex(u)).collect();
            let pairs: Vec<String> = s.pairs.iter().map(|p| format!("{{\"dep\":{},\"sup\":{},\"ok\":[{}]}}", p.dep, p.sup, p.ok.iter().map(|&r| hex(r)).collect::<Vec<_>>().join(","))).collect();
            writeln!(out, "{{\"support\":{{\"k\":{k},\"seed\":{seed},\"draw\":{draw},\"slots\":[{}],\"unary\":[{}],\"pairs\":[{}]}}}}", slots.join(","), unary.join(","), pairs.join(",")).unwrap();
        }
        return;
    }
    if tree_walk {
        assert!(budget.is_none() && shards == 1, "the tree walk takes no --budget or --shard: a draw is one unit (split it with --cap-ticks and --resume)");
        if let Some(b) = &support_base {
            tree::check_late_placement(&case, b);
        }
        let opts = TreeOpts {
            expand: args.iter().any(|a| a == "--expand"),
            hash: want_hash,
            cap: arg(&args, "--cap-ticks").map_or(u64::MAX, |v| v.parse::<f64>().unwrap() as u64),
            resume: arg(&args, "--resume").map_or(vec![], |v| v.split(',').map(|x| x.parse().unwrap()).collect()),
            keep_hits: max_hits,
        };
        let next = AtomicU64::new(first_draw);
        let out = Mutex::new(out);
        std::thread::scope(|s| {
            for _ in 0..threads {
                s.spawn(|| loop {
                    let draw = next.fetch_add(1, Ordering::Relaxed);
                    if draw >= first_draw + draws {
                        break;
                    }
                    let text = tree_draw(&case, &ground, &reference, support_base.as_ref().filter(|_| use_support), k, draw, seed, every, &opts);
                    let mut o = out.lock().unwrap();
                    o.write_all(text.as_bytes()).unwrap();
                    o.flush().unwrap();
                });
            }
        });
        return;
    }

    for draw in first_draw..first_draw + draws {
        let started = Instant::now();
        let d = Draw::new(&case, k, draw, seed, every);
        let (cmd_of, original, from) = (&d.cmd_of, &d.original, d.from);
        let mut base = ground.clone();
        for (p, b, strict, _) in &case.cmds[..from] {
            place(&mut base, case.abs(*p), b, *strict);
        }
        let total = budget.map_or(space, |b| b.min(space));
        let sup = support_base.as_ref().filter(|_| use_support).map(|b| b.draw(&case, cmd_of));
        let legal_tally = Mutex::new(LegalTally { fail: vec![0; reference.len() + 1], ..Default::default() });
        let next = AtomicU64::new(0);
        let found: Mutex<Vec<(u128, Vec<usize>)>> = Mutex::new(vec![]);
        let refused = AtomicU64::new(0);
        let evaluated = AtomicU64::new(0);
        let fail_ticks: Mutex<Vec<u64>> = Mutex::new(vec![0; reference.len() + 1]);
        const CHUNK: u64 = 64;
        std::thread::scope(|s| {
            for _ in 0..threads {
                s.spawn(|| {
                    let mut local_fail = vec![0u64; reference.len() + 1];
                    let mut lt = LegalTally { fail: vec![0; reference.len() + 1], ..Default::default() };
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
                            let sub = d.sub(pos);
                            let letters: Vec<usize> = sub.iter().map(|s| s.1).collect();
                            let legal = sup.as_ref().is_none_or(|s| s.legal(&letters));
                            let code = match catch_unwind(AssertUnwindSafe(|| case.run(base.clone(), from, &sub, Some(&reference)))) {
                                Ok(Ok(_)) => {
                                    found.lock().unwrap().push((pos, letters.clone()));
                                    tree::PASS
                                }
                                Ok(Err(t)) => {
                                    local_fail[t] += 1;
                                    t as u64
                                }
                                Err(_) => {
                                    refused.fetch_add(1, Ordering::Relaxed);
                                    tree::REFUSED
                                }
                            };
                            if !legal {
                                lt.filtered += 1;
                                continue;
                            }
                            match code {
                                tree::PASS => lt.hits += 1,
                                tree::REFUSED => lt.refused += 1,
                                t => lt.fail[t as usize] += 1,
                            }
                            if want_hash {
                                let idx = letters.iter().rev().fold(0u128, |x, &l| x * a + l as u128);
                                lt.hash = lt.hash.wrapping_add(tree::verdict_hash(idx, code));
                            }
                        }
                    }
                    let mut f = fail_ticks.lock().unwrap();
                    for (x, y) in f.iter_mut().zip(local_fail) {
                        *x += y;
                    }
                    legal_tally.lock().unwrap().add(&lt);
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
             \"complete\":{},\"first_hit\":{},\"hits\":{},\"refused\":{},\"hit_list\":[{}],\"fail_tick\":[{}],\"seconds\":{:.3}}}",
            slots.join(","),
            orig.join(","),
            evaluated.load(Ordering::Relaxed),
            total == space,
            first.map_or("null".into(), |f| f.to_string()),
            hits.len(),
            refused.into_inner(),
            hit_list.join(","),
            fail_hist.join(","),
            started.elapsed().as_secs_f64()
        )
        .unwrap();
        let lt = legal_tally.into_inner().unwrap();
        let legal_hash = lt.hash;
        if let Some(sup) = &sup {
            let legal: Vec<&str> = hits.iter().take(max_hits).map(|h| if sup.legal(&h.1) { "true" } else { "false" }).collect();
            line.pop();
            write!(
                line,
                ",\"filtered\":{},\"legal_hits\":{},\"legal_refused\":{},\"legal_fail_tick\":[{}],\"hit_legal\":[{}]",
                lt.filtered,
                lt.hits,
                lt.refused,
                lt.fail.iter().map(|x| x.to_string()).collect::<Vec<_>>().join(","),
                legal.join(",")
            )
            .unwrap();
            line.push('}');
        }
        if want_hash {
            line.pop();
            write!(line, ",\"verdict_hash\":{}}}", legal_hash).unwrap();
        }
        writeln!(out, "{line}").unwrap();
        out.flush().unwrap();
    }
}

/// The affine walk's tally of the candidates `--support` calls legal.
#[derive(Default)]
struct LegalTally {
    filtered: u64,
    hits: u64,
    refused: u64,
    fail: Vec<u64>,
    hash: u64,
}

impl LegalTally {
    fn add(&mut self, o: &LegalTally) {
        self.filtered += o.filtered;
        self.hits += o.hits;
        self.refused += o.refused;
        for (x, y) in self.fail.iter_mut().zip(&o.fail) {
            *x += y;
        }
        self.hash = self.hash.wrapping_add(o.hash);
    }
}

struct TreeOpts {
    expand: bool,
    hash: bool,
    cap: u64,
    resume: Vec<usize>,
    keep_hits: usize,
}

fn mulmod(a: u128, b: u128, m: u128) -> u128 {
    match a.checked_mul(b) {
        Some(x) => x % m,
        None => {
            let (mut r, mut a, mut b) = (0u128, a % m, b);
            while b > 0 {
                if b & 1 == 1 {
                    r = (r + a) % m;
                }
                a = (a + a) % m;
                b >>= 1;
            }
            r
        }
    }
}

/// x with x * a = 1 mod m (gcd(a, m) = 1).
fn modinv(a: u128, m: u128) -> u128 {
    let (mut t, mut nt, mut r, mut nr) = (0i128, 1i128, m as i128, (a % m) as i128);
    while nr != 0 {
        let q = r / nr;
        (t, nt) = (nt, t - q * nt);
        (r, nr) = (nr, r - q * nr);
    }
    assert_eq!(r, 1, "not invertible");
    (if t < 0 { t + m as i128 } else { t }) as u128
}

/// One draw by the tree walk: its JSON line, after a {"fewer": ...} line for each hit pattern
/// whose completion with the most air removes a block.
#[allow(clippy::too_many_arguments)]
fn tree_draw(case: &Case, ground: &Level, reference: &[Vec<Block>], base: Option<&tree::SupportBase>, k: usize, draw: u64, seed: u64, every: bool, o: &TreeOpts) -> String {
    let started = Instant::now();
    let d = Draw::new(case, k, draw, seed, every);
    let a = case.alpha.len();
    let sup = match base {
        Some(b) => b.draw(case, &d.cmd_of),
        None => tree::Support { a, unary: vec![if a == 128 { u128::MAX } else { (1u128 << a) - 1 }; k], pairs: vec![] },
    };
    let mut w = tree::Walk::new(case, reference, &sup, &d.cmd_of);
    w.expand = o.expand;
    w.hash = o.hash.then_some(0);
    w.cap = o.cap;
    w.resume = o.resume.clone();
    w.keep_hits = o.keep_hits;
    let start = w.start(ground, &d.cmd_of);
    w.run(start);
    let space = d.space;
    let complete = w.stopped.is_none() && o.resume.is_empty();
    if w.stopped.is_none() && o.resume.is_empty() {
        assert_eq!(w.covered + w.filtered, space, "draw {draw}: covered + filtered is not the space");
    }
    let air = case.alpha.iter().position(|x| x.0 == "air" || x.0 == "minecraft:air");
    let inv = modinv(d.mul, space);
    let mut text = String::new();
    let mut fewer_skipped = 0;
    for h in &w.hit_list {
        let pending: u64 = h.letters.iter().enumerate().filter(|(_, l)| l.is_none()).fold(0, |m, (i, _)| m | 1 << i);
        let Some(full) = sup.most_air(pending, &h.letters, air, &d.original) else {
            fewer_skipped += 1;
            continue;
        };
        let removed = full.iter().filter(|&&l| Some(l) == air).count();
        if removed == 0 {
            continue;
        }
        let idx = full.iter().rev().fold(0u128, |x, &l| x * a as u128 + l as u128);
        let pos = mulmod((idx + space - d.add % space) % space, inv, space);
        let cells: Vec<String> = d
            .cmd_of
            .iter()
            .zip(&full)
            .zip(&d.original)
            .filter(|((_, l), o)| l != o)
            .map(|((&ci, &l), _)| {
                let p = case.cmds[ci].0;
                format!("[{},{},{},\"{}\"]", p.0, p.1, p.2, case.alpha[l].0)
            })
            .collect();
        writeln!(text, "{{\"fewer\":{{\"k\":{k},\"seed\":{seed},\"draw\":{draw},\"pos\":{pos},\"removed\":{removed},\"cells\":[{}],\"walk\":\"tree\"}}}}", cells.join(",")).unwrap();
    }
    let slots: Vec<String> = d.cmd_of.iter().map(|&i| format!("[{},{},{}]", case.cmds[i].0 .0, case.cmds[i].0 .1, case.cmds[i].0 .2)).collect();
    let orig: Vec<String> = d.original.iter().map(|o| o.to_string()).collect();
    let pat = |h: &tree::Hit| format!("[{}]", h.letters.iter().map(|l| l.map_or("-1".to_string(), |x| x.to_string())).collect::<Vec<_>>().join(","));
    let hit_list: Vec<String> = w.hit_list.iter().map(pat).collect();
    let hit_counts: Vec<String> = w.hit_list.iter().map(|h| h.count.to_string()).collect();
    write!(
        text,
        "{{\"walk\":\"tree\",\"k\":{k},\"draw\":{draw},\"seed\":{seed},\"alphabet\":{a},\"slots\":[{}],\"original\":[{}],\"space\":{space},\
         \"support\":{},\"complete\":{complete},\"covered\":{},\"filtered\":{},\"hits\":{},\"refused\":{},\"hit_patterns\":{},\
         \"hit_list\":[{}],\"hit_counts\":[{}],\"fail_tick\":[{}],\"simulated\":{},\"leaves\":{},\"branches\":{},\"fewer_skipped\":{fewer_skipped},\"seconds\":{:.3}",
        slots.join(","),
        orig.join(","),
        base.is_some(),
        w.covered,
        w.filtered,
        w.hits,
        w.refused,
        w.hit_patterns,
        hit_list.join(","),
        hit_counts.join(","),
        w.fail.iter().map(|x| x.to_string()).collect::<Vec<_>>().join(","),
        w.simulated,
        w.leaves,
        w.branches,
        started.elapsed().as_secs_f64()
    )
    .unwrap();
    if !o.resume.is_empty() {
        write!(text, ",\"resumed\":[{}]", o.resume.iter().map(|x| x.to_string()).collect::<Vec<_>>().join(",")).unwrap();
    }
    if let Some(r) = &w.stopped {
        write!(text, ",\"resume\":[{}]", r.iter().map(|x| x.to_string()).collect::<Vec<_>>().join(",")).unwrap();
    }
    if let Some(h) = w.hash {
        write!(text, ",\"verdict_hash\":{h}").unwrap();
    }
    if o.expand {
        let mut e = w.expanded.clone();
        e.sort();
        let list: Vec<String> = e.iter().map(|x| format!("[{}]", x.iter().map(|l| l.to_string()).collect::<Vec<_>>().join(","))).collect();
        write!(text, ",\"expanded\":[{}]", list.join(",")).unwrap();
    }
    text.push_str("}\n");
    text
}

/// --check-legal: every hit listed in probe lines, judged by the support rule.
fn check_legal(case: &Case, base: &tree::SupportBase, file: &str) {
    let (mut hits, mut illegal) = (0u64, 0u64);
    for line in std::fs::read_to_string(file).expect("hits file").lines() {
        let field = |name: &str| -> Option<&str> {
            let i = line.find(&format!("\"{name}\":"))? + name.len() + 3;
            let rest = &line[i..];
            let mut depth = 0;
            for (j, c) in rest.char_indices() {
                match c {
                    '[' => depth += 1,
                    ']' => {
                        depth -= 1;
                        if depth == 0 {
                            return Some(&rest[..=j]);
                        }
                    }
                    _ => {}
                }
            }
            None
        };
        let (Some(slots), Some(list)) = (field("slots"), field("hit_list")) else { continue };
        let nums = |s: &str| -> Vec<i64> { s.split(|c: char| !(c.is_ascii_digit() || c == '-')).filter(|x| !x.is_empty()).map(|x| x.parse().unwrap()).collect() };
        let sv = nums(slots);
        let holes: Vec<usize> = sv.chunks(3).map(|c| case.cmds.iter().position(|x| x.0 == (c[0] as i32, c[1] as i32, c[2] as i32)).expect("slot not in the build")).collect();
        if holes.is_empty() {
            continue;
        }
        let sup = base.draw(case, &holes);
        for h in nums(list).chunks(holes.len()) {
            let letters: Vec<usize> = h.iter().map(|&x| x as usize).collect();
            hits += 1;
            if !sup.legal(&letters) {
                illegal += 1;
                let why: Vec<String> = (0..holes.len())
                    .filter(|&j| sup.unary[j] >> letters[j] & 1 == 0)
                    .map(|j| format!("{:?}={}", case.cmds[holes[j]].0, case.alpha[letters[j]].0))
                    .chain(sup.pairs.iter().filter(|p| p.ok[letters[p.dep]] >> letters[p.sup] & 1 == 0).map(|p| {
                        format!("{:?}={} on {:?}={}", case.cmds[holes[p.dep]].0, case.alpha[letters[p.dep]].0, case.cmds[holes[p.sup]].0, case.alpha[letters[p.sup]].0)
                    }))
                    .collect();
                println!("illegal {slots} {h:?}: {}", why.join("; "));
            }
        }
    }
    println!("{{\"hits\":{hits},\"illegal\":{illegal}}}");
}

/// Pruning measurements (--touch-stats, --leaves-check, --merge-stats): how much of a refill
/// an exact walk that branches only on holes the run reads could skip, and how many letters of
/// one read hole behave alike.
mod measure {
    use super::*;
    use std::collections::HashSet;

    pub struct Ctx<'a> {
        pub case: &'a Case,
        pub ground: &'a Level,
        pub reference: &'a [Vec<Block>],
        pub lo: BlockPos,
        pub hi: BlockPos,
    }

    /// Outcome of one candidate: the row it stops at, -1 works, -2 refused; and the holes
    /// (positions in `sub`) touched by then.
    pub fn touched_run(c: &Ctx, from: usize, sub: &[(usize, usize)]) -> (i64, Vec<usize>) {
        let mut level = c.ground.clone();
        for (p, b, strict, _) in &c.case.cmds[..from] {
            place(&mut level, c.case.abs(*p), b, *strict);
        }
        let r = catch_unwind(AssertUnwindSafe(|| {
            let r = c.case.run_in(&mut level, from, sub, Some(c.reference), Some((c.lo, c.hi)), |_| {});
            let log = level.touch.take().unwrap();
            let t: Vec<usize> = (0..sub.len()).filter(|&h| log.first(c.case.abs(c.case.cmds[sub[h].0].0)).is_some()).collect();
            (r, t)
        }));
        match r {
            Ok((Ok(_), t)) => (-1, t),
            Ok((Err(f), t)) => (f as i64, t),
            Err(_) => (-2, vec![]),
        }
    }

    fn random_sub(d: &Draw, rng: &mut Rng) -> Vec<(usize, usize)> {
        let pos = ((rng.next() as u128) << 64 | rng.next() as u128) % d.space;
        d.sub(pos)
    }

    fn door_hole(c: &Ctx, sub: &[(usize, usize)]) -> bool {
        sub.iter().any(|s| c.case.watch.contains(&c.case.cmds[s.0].0))
    }

    fn par<T: Send>(n: u64, threads: usize, f: impl Fn(u64) -> T + Sync) -> Vec<T> {
        let next = AtomicU64::new(0);
        let out: Vec<Mutex<Option<T>>> = (0..n).map(|_| Mutex::new(None)).collect();
        std::thread::scope(|s| {
            for _ in 0..threads {
                s.spawn(|| loop {
                    let i = next.fetch_add(1, Ordering::Relaxed);
                    if i >= n {
                        break;
                    }
                    *out[i as usize].lock().unwrap() = Some(f(i));
                });
            }
        });
        out.into_iter().map(|m| m.into_inner().unwrap().unwrap()).collect()
    }

    /// One line per candidate: "draw cand k touched stop door", then a soundness check on stderr:
    /// every `verify`th candidate with untouched holes is rerun with those holes re-drawn, and must
    /// stop at the same row having touched the same holes.
    pub fn touch_stats(c: &Ctx, k: usize, draws: u64, per_draw: u64, seed: u64, threads: usize, verify: u64) {
        let lines = par(draws, threads, |draw| {
            let d = Draw::new(c.case, k, draw, seed, false);
            let mut rng = Rng(seed ^ 0xA5A5_5A5A ^ draw.wrapping_mul(0x9E37_79B9_7F4A_7C15));
            let door = door_hole(c, &d.sub(0)) as u8;
            let (mut out, mut checked, mut bad) = (String::new(), 0u64, 0u64);
            for cand in 0..per_draw {
                let sub = random_sub(&d, &mut rng);
                let (stop, t) = touched_run(c, d.from, &sub);
                writeln!(out, "{draw} {cand} {k} {} {stop} {door}", t.len()).unwrap();
                if verify > 0 && cand % verify == 0 && stop != -2 && t.len() < k {
                    let mut sub2 = sub.clone();
                    for h in 0..k {
                        if !t.contains(&h) {
                            sub2[h].1 = rng.below(d.a as u64) as usize;
                        }
                    }
                    let (stop2, t2) = touched_run(c, d.from, &sub2);
                    checked += 1;
                    if stop2 != stop || t2 != t {
                        bad += 1;
                        eprintln!("MISMATCH draw {draw} cand {cand}: {sub:?} stop {stop} touched {t:?} / {sub2:?} stop {stop2} touched {t2:?}");
                    }
                }
            }
            (out, checked, bad)
        });
        let (mut checked, mut bad) = (0, 0);
        let mut so = std::io::stdout().lock();
        for (o, ch, b) in lines {
            so.write_all(o.as_bytes()).unwrap();
            checked += ch;
            bad += b;
        }
        eprintln!("verify: {checked} candidates re-drawn on their untouched holes, {bad} mismatches");
    }

    /// Every candidate of each draw: the distinct leaves (touched holes and their letters) of an
    /// exact walk against space * mean(A^-untouched). "draw leaves predicted refused".
    pub fn leaves_check(c: &Ctx, k: usize, draws: u64, seed: u64, threads: usize) {
        for draw in 0..draws {
            let d = Draw::new(c.case, k, draw, seed, false);
            let res = par(d.space as u64, threads, |pos| {
                let sub = d.sub(pos as u128);
                let (stop, t) = touched_run(c, d.from, &sub);
                (stop, t.iter().map(|&h| sub[h]).collect::<Vec<_>>(), k - t.len())
            });
            let a = d.a as f64;
            let refused = res.iter().filter(|r| r.0 == -2).count();
            let leaves: HashSet<Vec<(usize, usize)>> = res.iter().filter(|r| r.0 != -2).map(|r| r.1.clone()).collect();
            let predicted: f64 = res.iter().filter(|r| r.0 != -2).map(|r| a.powi(-(r.2 as i32))).sum();
            println!("{draw} {} {predicted:.3} {refused}", leaves.len());
        }
    }

    /// For each sample: a candidate (random letters, or with `near` every hole at its original
    /// letter), one hole it touched, and that hole run through the whole alphabet to the end of the
    /// schedule. Classes: the trace of every other cell of the box (full; up to the variant's own
    /// stop row with the row), the stop row alone, and works/fails. A refused letter is one class.
    /// "sample A trace_full trace_to_stop stop_row passfail refused stop door touched": door is
    /// whether the varied hole is a doorway cell; the full trace is keyed with the stop row (a
    /// doorway hole's own letter is outside the trace but decides the verdict).
    pub fn merge_stats(c: &Ctx, k: usize, samples: u64, seed: u64, threads: usize, near: bool) {
        let grow = 4;
        let (lo, hi) = (BlockPos::new(c.lo.x - grow, (c.lo.y - grow).max(c.case.floor.1[4]), c.lo.z - grow), BlockPos::new(c.hi.x + grow, c.hi.y + grow, c.hi.z + grow));
        let lines = par(samples, threads, |i| {
            let d = Draw::new(c.case, k, i, seed, false);
            let mut rng = Rng(seed ^ 0x5EED ^ i.wrapping_mul(0x2545F4914F6CDD1D));
            let sub: Vec<(usize, usize)> = if near { d.cmd_of.iter().zip(&d.original).map(|(&ci, &o)| (ci, o)).collect() } else { random_sub(&d, &mut rng) };
            let (stop, t) = touched_run(c, d.from, &sub);
            if t.is_empty() {
                return format!("{i} none - - - - - {stop} - 0");
            }
            let h = t[rng.below(t.len() as u64) as usize];
            let hp = c.case.abs(c.case.cmds[sub[h].0].0);
            let mut base = c.ground.clone();
            for (p, b, strict, _) in &c.case.cmds[..d.from] {
                place(&mut base, c.case.abs(*p), b, *strict);
            }
            let (mut full, mut to_stop, mut rows, mut pf) = (HashSet::new(), HashSet::new(), HashSet::new(), HashSet::new());
            let mut refused = 0;
            for letter in 0..c.case.alpha.len() {
                let mut s2 = sub.clone();
                s2[h].1 = letter;
                let mut level = base.clone();
                let mut snaps: Vec<u64> = vec![];
                let mut last = (u64::MAX, 0u64);
                let r = catch_unwind(AssertUnwindSafe(|| {
                    c.case.run_in(&mut level, d.from, &s2, None, None, |l| {
                        if l.writes != last.0 {
                            let mut hsh: u64 = 0xcbf29ce484222325;
                            for y in lo.y..=hi.y {
                                for z in lo.z..=hi.z {
                                    for x in lo.x..=hi.x {
                                        let p = BlockPos::new(x, y, z);
                                        if p != hp {
                                            hsh = (hsh ^ l.peek(p).0 as u64).wrapping_mul(0x100000001b3);
                                        }
                                    }
                                }
                            }
                            last = (l.writes, hsh);
                        }
                        snaps.push(last.1);
                    })
                }));
                let rows_out = match r {
                    Ok(Ok(rows)) => rows,
                    _ => {
                        refused += 1;
                        full.insert(vec![u64::MAX]);
                        to_stop.insert(vec![u64::MAX]);
                        rows.insert(-2i64);
                        pf.insert(-2i64);
                        continue;
                    }
                };
                let stop_row = rows_out.iter().zip(c.reference).position(|(a, b)| a != b).map_or(-1, |x| x as i64);
                rows.insert(stop_row);
                pf.insert((stop_row == -1) as i64);
                let cut = if stop_row < 0 { snaps.len() } else { c.case.settle as usize + stop_row as usize + 1 };
                let mut v = snaps[..cut].to_vec();
                v.push(stop_row as u64);
                to_stop.insert(v);
                snaps.push(stop_row as u64);
                full.insert(snaps);
            }
            let door = c.case.watch.contains(&c.case.cmds[sub[h].0].0) as u8;
            format!("{i} {} {} {} {} {} {refused} {stop} {door} {}", c.case.alpha.len(), full.len(), to_stop.len(), rows.len(), pf.len(), t.len())
        });
        let mut so = std::io::stdout().lock();
        for l in lines {
            writeln!(so, "{l}").unwrap();
        }
    }
}
