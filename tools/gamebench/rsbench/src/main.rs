//! rsbench <case> <warm> <runs> [frames-out]: whole candidates on redsim (a fresh Level, SimRig's
//! floor, the placement, then every tick's commands and a read of the box), as GameBench runs them.
use redsim::commands::{clone, setblock, BlockInput, CloneMode};
use redsim::core::BlockPos;
use redsim::level::Level;
use std::collections::BTreeMap;
use std::io::Write;
use std::time::Instant;

struct Case {
    bx: [i32; 6],
    clear: [i32; 6],
    ticks: usize,
    place: Vec<String>,
    at: BTreeMap<usize, Vec<String>>,
}

fn six(s: &str) -> [i32; 6] {
    let v: Vec<i32> = s.split_whitespace().map(|w| w.parse().unwrap()).collect();
    [v[0], v[1], v[2], v[3], v[4], v[5]]
}

fn read(path: &str) -> Case {
    let mut c = Case { bx: [0; 6], clear: [0; 6], ticks: 0, place: vec![], at: BTreeMap::new() };
    for line in std::fs::read_to_string(path).unwrap().lines() {
        let (k, v) = line.split_once(' ').unwrap_or((line, ""));
        match k {
            "box" => c.bx = six(v),
            "clear" => c.clear = six(v),
            "ticks" => c.ticks = v.parse().unwrap(),
            ">" => c.place.push(v.to_string()),
            "at" => {
                let (t, cmd) = v.split_once(' ').unwrap();
                c.at.entry(t.parse().unwrap()).or_default().push(cmd.to_string());
            }
            _ => {}
        }
    }
    c
}

fn pos(w: &[&str]) -> BlockPos {
    BlockPos::new(w[0].parse().unwrap(), w[1].parse().unwrap(), w[2].parse().unwrap())
}

fn run_cmd(level: &mut Level, c: &str) {
    let w: Vec<&str> = c.split_whitespace().collect();
    match w[0] {
        "setblock" => {
            let b = BlockInput::parse(w[4].trim_start_matches("minecraft:")).expect(c);
            setblock(level, pos(&w[1..4]), &b, w.len() > 5);
        }
        "clone" => {
            let mode = match w[11] { "force" => CloneMode::Force, "move" => CloneMode::Move, _ => CloneMode::Normal };
            clone(level, pos(&w[1..4]), pos(&w[4..7]), pos(&w[7..10]), w[10] == "masked", mode, w[12..].contains(&"strict"));
        }
        _ => panic!("command {c}"),
    }
}

fn region(level: &Level, b: &[i32; 6], out: &mut Vec<u16>) {
    out.clear();
    for y in b[1]..=b[4] {
        for z in b[2]..=b[5] {
            for x in b[0]..=b[3] {
                out.push(level.get_block_state(BlockPos::new(x, y, z)).0);
            }
        }
    }
}

fn candidate(c: &Case, floor: &BlockInput, frames: &mut Vec<Vec<u16>>) {
    let mut level = Level::new();
    let k = &c.clear;
    for x in k[0] - 2..=k[3] + 2 {
        for z in k[2] - 2..=k[5] + 2 {
            for y in 54..=55 {
                setblock(&mut level, BlockPos::new(x, y, z), floor, true);
            }
        }
    }
    for cmd in &c.place {
        run_cmd(&mut level, cmd);
    }
    region(&level, &c.bx, &mut frames[0]);
    for t in 1..=c.ticks {
        if let Some(due) = c.at.get(&(t - 1)) {
            for cmd in due {
                run_cmd(&mut level, cmd);
            }
        }
        level.tick();
        region(&level, &c.bx, &mut frames[t]);
    }
}

fn main() {
    let a: Vec<String> = std::env::args().collect();
    let c = read(&a[1]);
    let (warm, runs): (usize, usize) = (a[2].parse().unwrap(), a[3].parse().unwrap());
    let floor = BlockInput::parse("sandstone").unwrap();
    let mut frames = vec![Vec::new(); c.ticks + 1];
    for _ in 0..warm {
        candidate(&c, &floor, &mut frames);
    }
    let t0 = Instant::now();
    for _ in 0..runs {
        candidate(&c, &floor, &mut frames);
    }
    let per = t0.elapsed().as_secs_f64() / runs as f64;
    let cells = frames[0].len();
    println!("RESULT engine=redsim cells={cells} ticks={} runs={runs} per_candidate_ms={:.3} us_per_tick={:.2}",
             c.ticks, per * 1e3, per * 1e6 / c.ticks as f64);
    if let Some(out) = a.get(4) {
        let mut f = std::io::BufWriter::new(std::fs::File::create(out).unwrap());
        for row in &frames {
            let s: Vec<String> = row.iter().map(|v| v.to_string()).collect();
            writeln!(f, "{}", s.join(",")).unwrap();
        }
    }
}
