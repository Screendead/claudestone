//! The search-size probe's searcher (scripts/probe): empties k slots of a working door and
//! counts the assignments from an alphabet that restore its doorway, tick for tick.
//!
//! usage: probe CASE --k K --draws D [--first D0] [--seed S] [--budget B] [--threads T] [--out FILE]
//!        probe CASE --k 1 --every --draws D   draw d empties slot d
//!        add --shard I/N to run one of N processes over the same draws (merged by scripts.probe fit)
//!        probe CASE --reference         print the original door's doorway trace
//!        probe CASE --eval 'x,y,z=STATE;...'   one assignment: the first tick that differs
//!
//! Each draw picks k slots at random and walks the |alphabet|^k assignments in a random order
//! (an affine bijection of the index), up to B candidates (all of them without --budget). A
//! candidate the simulator refuses (it panics on behaviour not ported) is counted as refused,
//! never as a miss. One JSON line per draw.

use redsim::case::{load_case, place, Rng};
use redsim::state::Block;
use std::fmt::Write as _;
use std::io::Write as _;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Mutex;
use std::time::Instant;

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
        let fail_ticks: Mutex<Vec<u64>> = Mutex::new(vec![0; reference.len() + 1]);
        const CHUNK: u64 = 64;
        std::thread::scope(|s| {
            for _ in 0..threads {
                s.spawn(|| {
                    let mut local_fail = vec![0u64; reference.len() + 1];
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
                            match catch_unwind(AssertUnwindSafe(|| case.run(base.clone(), from, &sub, Some(&reference)))) {
                                Ok(Ok(_)) => found.lock().unwrap().push((pos, sub.iter().map(|s| s.1).collect())),
                                Ok(Err(t)) => local_fail[t] += 1,
                                Err(_) => {
                                    refused.fetch_add(1, Ordering::Relaxed);
                                }
                            }
                        }
                    }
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
        writeln!(out, "{line}").unwrap();
        out.flush().unwrap();
    }
}
