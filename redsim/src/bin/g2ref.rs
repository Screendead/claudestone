//! G2's reference runs: oracle cases on redsim, for gpu/g2_authority.py. Reads cases from stdin, one
//! block per case:
//!
//!   C <id> <ox> <oy> <oz> <ticks> <x0> <y0> <z0> <x1> <y1> <z1>
//!   B <x> <y> <z> <state>[{OutputSignal:n}]      placed with setblock ... strict
//!   I <tick> <x> <y> <z> <state>                 setblock (with updates) before level tick <tick>
//!   E
//!
//! and writes, per case, frame 0 in full and then each cell that changed, in the harness's frame
//! order (y, then z, then x over the box): `F <k> <cell> <state> [<comparator output>]`, closed by
//! `E <id> <frames> <pending ticks after placement and a clone of every block onto itself>` (observers'
//! ticks not counted).
//! With --rest, the case is placed, every block is cloned onto itself (each gets an update) and
//! the pending tick count is reported in the E line, before the run starts again from a fresh level.
//! With --bench, nothing is read back: each case is placed and run with its inputs, and the total
//! seconds spent placing and ticking are printed at the end (gpu/bench_vs_redsim.py).

use redsim::commands::{clone_self, setblock, setblock_with, BlockInput};
use redsim::core::BlockPos;
use redsim::level::Level;
use std::io::{BufRead, Write};

struct Case {
    id: String,
    origin: (i32, i32, i32),
    ticks: usize,
    lo: (i32, i32, i32),
    hi: (i32, i32, i32),
    blocks: Vec<(i32, i32, i32, String)>,
    inputs: Vec<(usize, i32, i32, i32, String)>,
}

fn place(case: &Case) -> Level {
    let mut level = Level::new();
    let (ox, oy, oz) = case.origin;
    for (x, y, z, s) in &case.blocks {
        let (block, nbt) = match s.find('{') {
            Some(i) => (&s[..i], Some(&s[i..])),
            None => (s.as_str(), None),
        };
        let input = BlockInput::parse(block).unwrap_or_else(|| panic!("unknown block state {block}"));
        let pos = BlockPos::new(ox + x, oy + y, oz + z);
        let ok = match nbt {
            None => setblock(&mut level, pos, &input, true),
            Some(n) => {
                let v: i32 = n.trim_start_matches("{OutputSignal:").trim_end_matches('}').parse().expect("OutputSignal");
                setblock_with(&mut level, pos, &input, true, |l, be| l.be_arena[be].output = v)
            }
        };
        assert!(ok, "setblock failed at {pos:?}");
    }
    level
}

fn cells(case: &Case) -> Vec<BlockPos> {
    let (ox, oy, oz) = case.origin;
    let mut out = Vec::new();
    for y in case.lo.1..=case.hi.1 {
        for z in case.lo.2..=case.hi.2 {
            for x in case.lo.0..=case.hi.0 {
                out.push(BlockPos::new(ox + x, oy + y, oz + z));
            }
        }
    }
    out
}

fn value(level: &Level, p: BlockPos) -> String {
    let s = level.get_block_state(p).to_string_full();
    if s.starts_with("comparator") {
        let out = match level.block_entities.get(&p) {
            Some(&id) if !level.be_arena[id].removed => level.be_arena[id].output,
            _ => 0,
        };
        format!("{s} {out}")
    } else {
        s
    }
}

/// Pending ticks and events, plus cells changed, after every placed block is cloned onto itself
/// (a comparator holding an output, which redsim does not clone, is sent a neighbour update instead).
fn rest_check(case: &Case) -> usize {
    let mut level = place(case);
    let (ox, oy, oz) = case.origin;
    let cells = cells(case);
    let before: Vec<String> = cells.iter().map(|&p| value(&level, p)).collect();
    for (x, y, z, s) in &case.blocks {
        let p = BlockPos::new(ox + x, oy + y, oz + z);
        if s.contains('{') {
            let b = level.get_block_state(p).block();
            level.neighbor_changed(p, b);
        } else {
            clone_self(&mut level, p);
        }
    }
    let changed = cells.iter().zip(&before).filter(|(&p, v)| value(&level, p) != **v).count();
    level.pending_ticks_count() + changed
}

fn run(case: &Case, rest: bool, out: &mut impl Write) {
    let pending = if rest { rest_check(case) } else { 0 };
    let mut level = place(case);
    level.journal_on = std::env::var("G2REF_JOURNAL").is_ok();
    let cells = cells(case);
    let (ox, oy, oz) = case.origin;
    let mut now: Vec<String> = cells.iter().map(|&p| value(&level, p)).collect();
    for (i, v) in now.iter().enumerate() {
        writeln!(out, "F 0 {i} {v}").unwrap();
    }
    let mut at = 0;
    for k in 0..case.ticks {
        while at < case.inputs.len() && case.inputs[at].0 == k {
            let (_, x, y, z, s) = &case.inputs[at];
            let input = BlockInput::parse(s).unwrap_or_else(|| panic!("unknown block state {s}"));
            setblock(&mut level, BlockPos::new(ox + x, oy + y, oz + z), &input, false);
            at += 1;
        }
        level.tick();
        for line in std::mem::take(&mut level.journal) {
            writeln!(out, "J {k} {line}").unwrap();
        }
        for (i, &p) in cells.iter().enumerate() {
            let v = value(&level, p);
            if v != now[i] {
                writeln!(out, "F {} {i} {v}", k + 1).unwrap();
                now[i] = v;
            }
        }
    }
    writeln!(out, "E {} {} {}", case.id, case.ticks + 1, pending).unwrap();
}

trait Pending {
    fn pending_ticks_count(&self) -> usize;
}
impl Pending for Level {
    /// Observers' ticks are left out: the clone of the cell an observer faces sends it a shape
    /// update, which a strict placement (the harness's) never does, and an observer has no input
    /// to disagree with.
    fn pending_ticks_count(&self) -> usize {
        let observer = redsim::state::Block::by_name("observer").unwrap();
        self.block_ticks.pending().iter().filter(|t| t.3 != observer).count() + self.block_events.len()
    }
}

fn bench(case: &Case) {
    let mut level = place(case);
    let (ox, oy, oz) = case.origin;
    let mut at = 0;
    for k in 0..case.ticks {
        while at < case.inputs.len() && case.inputs[at].0 == k {
            let (_, x, y, z, s) = &case.inputs[at];
            let input = BlockInput::parse(s).unwrap_or_else(|| panic!("unknown block state {s}"));
            setblock(&mut level, BlockPos::new(ox + x, oy + y, oz + z), &input, false);
            at += 1;
        }
        level.tick();
    }
    std::hint::black_box(&level);
}

fn main() {
    let rest = std::env::args().any(|a| a == "--rest");
    let timing = std::env::args().any(|a| a == "--bench");
    let mut spent = std::time::Duration::ZERO;
    let stdin = std::io::stdin();
    let stdout = std::io::stdout();
    let mut out = std::io::BufWriter::new(stdout.lock());
    let mut case: Option<Case> = None;
    for line in stdin.lock().lines() {
        let line = line.unwrap();
        let w: Vec<&str> = line.split_whitespace().collect();
        if w.is_empty() {
            continue;
        }
        let n = |i: usize| -> i32 { w[i].parse().unwrap() };
        match w[0] {
            "C" => {
                case = Some(Case {
                    id: w[1].to_string(),
                    origin: (n(2), n(3), n(4)),
                    ticks: w[5].parse().unwrap(),
                    lo: (n(6), n(7), n(8)),
                    hi: (n(9), n(10), n(11)),
                    blocks: Vec::new(),
                    inputs: Vec::new(),
                })
            }
            "B" => case.as_mut().unwrap().blocks.push((n(1), n(2), n(3), w[4].to_string())),
            "I" => case.as_mut().unwrap().inputs.push((w[1].parse().unwrap(), n(2), n(3), n(4), w[5].to_string())),
            "E" => {
                let c = case.take().unwrap();
                if timing {
                    let t = std::time::Instant::now();
                    bench(&c);
                    spent += t.elapsed();
                    continue;
                }
                writeln!(out, "C {}", c.id).unwrap();
                run(&c, rest, &mut out);
            }
            _ => panic!("bad line {line}"),
        }
    }
    if timing {
        writeln!(out, "T {}", spent.as_secs_f64()).unwrap();
    }
}
