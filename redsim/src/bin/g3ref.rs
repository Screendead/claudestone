//! G3's reference side (gpu/g3.h): turns a probe case (scripts/probe) into G3's numeric case, draws
//! the probe's candidates, and judges G3 against redsim on them.
//!
//!   g3ref props                                  every G3 cell code with redsim's properties of its state
//!   g3ref compile CASE OUT                       the case as gpu/g3_twin.c and gpu/g3_gpu.py read it
//!   g3ref trim CASE OUT                          the case without the alphabet entries G3 flags (states
//!                                                it has no code for, block-entity data)
//!   g3ref draw CASE --k K --draws D [--first D0] [--seed S] [--budget B] OUT
//!                                                the candidates `probe` runs for the same arguments,
//!                                                one line each: draw, then (cmd index, alphabet index) pairs
//!   g3ref judge CASE CANDS OUT [--threads T]     each candidate (and the original door, as line 0 of OUT)
//!                                                run on redsim for the whole schedule; per frame, a hash of
//!                                                every cell G3 may write, in G3's codes (u64 LE)
//!   g3ref frames CASE 'i=a;...' [--from F --to T]   the cells that change, per frame, in G3's codes
//!   g3ref names                                  the block names G3 has codes for
//!   g3ref script-compile SCRIPT OUT              a recorded library test (gpu/g3_specs.py) as the twin's
//!                                                case and commands; exit 3 when G3 cannot hold it
//!   g3ref script-judge SCRIPT OUT                the script on redsim: a frame hash after each command
//!                                                and each tick
//!
//! Frames: 0 after the build is placed, then one after each settle tick, then per half cycle one
//! after the input's setblock and one after each tick.

use redsim::commands::{setblock, BlockInput};
use redsim::core::{BlockPos, Direction};
use redsim::level::Level;
use redsim::state::{Block, BlockState, PushReaction};
use std::io::Write as _;

const KINDS: [&str; 27] = [
    "air", "stone", "sandstone", "white_concrete", "smooth_quartz", "glass", "obsidian", "slime_block", "honey_block",
    "redstone_block", "note_block", "observer", "piston", "sticky_piston", "piston_head", "moving_piston", "repeater",
    "iron_trapdoor", "redstone_wire", "redstone_torch", "redstone_wall_torch", "comparator", "redstone_lamp", "target",
    "lever", "stone_button", "oak_button",
];
const K_NOTE: u16 = 10;
const K_OBSERVER: u16 = 11;
const K_PISTON: u16 = 12;
const K_STICKY: u16 = 13;
const K_HEAD: u16 = 14;
const K_MOVING: u16 = 15;
const K_REPEATER: u16 = 16;
const K_TRAPDOOR: u16 = 17;
const K_WIRE: u16 = 18;
const K_TORCH: u16 = 19;
const K_WTORCH: u16 = 20;
const K_COMPARATOR: u16 = 21;
const K_LAMP: u16 = 22;
const K_TARGET: u16 = 23;
const K_LEVER: u16 = 24;
const K_BUTTON: u16 = 25;
const K_WBUTTON: u16 = 26;
const K_PLAIN: u16 = 27;
/// Full solid conductors with no redstone role of their own: one G3 kind, told apart by instrument
/// (for a note block above) and their place among the blocks of that instrument.
const PLAIN: [&str; 14] = [
    "smooth_stone", "quartz_block", "black_concrete", "gray_concrete", "light_gray_concrete", "stone_bricks", "cobblestone",
    "iron_block", "white_wool", "lime_wool", "gray_wool", "red_wool", "yellow_wool", "light_gray_wool",
];
fn plain_code(name: &str) -> Option<u16> {
    let i = PLAIN.iter().position(|&n| n == name)?;
    let inst = |n: &str| Block::by_name(n).unwrap().default_state().instrument().0;
    let mine = inst(name);
    let id = PLAIN[..i].iter().filter(|&&n| inst(n) == mine).count() as u16;
    assert!(id < 8);
    Some(K_PLAIN | (INSTRUMENTS.iter().position(|&n| n == mine).unwrap() as u16) << 8 | id << 13)
}
const SIDES: [&str; 4] = ["north", "east", "south", "west"];
const WIRE_SIDE: [&str; 3] = ["none", "side", "up"];
const FACES: [&str; 3] = ["floor", "wall", "ceiling"];
/// redsim's INSTRUMENTS order; G3 keeps the index.
const INSTRUMENTS: [&str; 27] = [
    "harp", "basedrum", "bass", "snare", "hat", "guitar", "bell", "iron_xylophone", "flute", "cow_bell", "pling",
    "didgeridoo", "bit", "skeleton", "wither_skeleton", "zombie", "custom_head", "creeper", "dragon", "piglin", "banjo",
    "chime", "xylophone", "trumpet", "trumpet_exposed", "trumpet_weathered", "trumpet_oxidized",
];
pub const UNSUPPORTED: u16 = 0xFFFF;

fn dir_index(name: &str) -> u16 {
    ["down", "up", "north", "south", "west", "east"].iter().position(|&d| d == name).unwrap() as u16
}

/// A redsim state as G3's cell code, or None when G3 has no code for it.
fn encode(s: BlockState) -> Option<u16> {
    let name = s.block().name();
    if PLAIN.contains(&name) {
        return if s == s.block().default_state() { plain_code(name) } else { None };
    }
    let kind = KINDS.iter().position(|&k| k == name)? as u16;
    let f = |p: &str| dir_index(s.get(p).unwrap()) << 5;
    let b = |p: &str| s.get_bool(p) as u16;
    Some(match kind {
        0..=9 => kind,
        K_NOTE => {
            if s.get_int("note") != 0 {
                return None;
            }
            let i = INSTRUMENTS.iter().position(|&n| Some(n) == s.get("instrument"))? as u16;
            kind | b("powered") << 8 | i << 9
        }
        K_OBSERVER => kind | f("facing") | b("powered") << 8,
        K_PISTON | K_STICKY => kind | f("facing") | b("extended") << 8,
        K_HEAD => kind | f("facing") | ((s.get("type") == Some("sticky")) as u16) << 8 | b("short") << 9,
        K_MOVING => kind | f("facing") | ((s.get("type") == Some("sticky")) as u16) << 8,
        K_REPEATER => kind | f("facing") | b("powered") << 8 | b("locked") << 9 | (s.get_int("delay") as u16 - 1) << 10,
        K_TRAPDOOR => {
            if s.get_bool("waterlogged") {
                return None;
            }
            kind | f("facing") | b("powered") << 8 | b("open") << 9 | ((s.get("half") == Some("top")) as u16) << 10
        }
        K_WIRE => {
            let mut conn = 0u16;
            for (i, side) in SIDES.iter().enumerate() {
                conn += WIRE_SIDE.iter().position(|&v| Some(v) == s.get(side)).unwrap() as u16 * 3u16.pow(i as u32);
            }
            kind | (s.get_int("power") as u16) << 5 | conn << 9
        }
        K_TORCH | K_LAMP => kind | b("lit") << 8,
        K_WTORCH => kind | f("facing") | b("lit") << 8,
        K_COMPARATOR => kind | f("facing") | b("powered") << 8 | ((s.get("mode") == Some("subtract")) as u16) << 9,
        K_TARGET => kind | (s.get_int("power") as u16) << 8,
        K_LEVER | K_BUTTON | K_WBUTTON => {
            kind | f("facing") | b("powered") << 8 | (FACES.iter().position(|&v| Some(v) == s.get("face")).unwrap() as u16) << 9
        }
        _ => unreachable!(),
    })
}

fn decode(c: u16) -> BlockState {
    let kind = c & 31;
    if kind == K_PLAIN {
        let n = PLAIN.iter().find(|&&n| plain_code(n) == Some(c)).expect("plain code");
        return Block::by_name(n).unwrap().default_state();
    }
    let mut s = Block::by_name(KINDS[kind as usize]).unwrap().default_state();
    let dir = |c: u16| ["down", "up", "north", "south", "west", "east"][(c >> 5 & 7) as usize];
    let bit = |n: u16| if c >> n & 1 != 0 { "true" } else { "false" };
    match kind {
        K_NOTE => s = s.set("powered", bit(8)).set("instrument", INSTRUMENTS[(c >> 9 & 31) as usize]),
        K_OBSERVER => s = s.set("facing", dir(c)).set("powered", bit(8)),
        K_PISTON | K_STICKY => s = s.set("facing", dir(c)).set("extended", bit(8)),
        K_HEAD => s = s.set("facing", dir(c)).set("type", if c >> 8 & 1 != 0 { "sticky" } else { "normal" }).set("short", bit(9)),
        K_MOVING => s = s.set("facing", dir(c)).set("type", if c >> 8 & 1 != 0 { "sticky" } else { "normal" }),
        K_REPEATER => {
            s = s.set("facing", dir(c)).set("powered", bit(8)).set("locked", bit(9)).set_int("delay", (c >> 10 & 3) as i32 + 1)
        }
        K_TRAPDOOR => {
            s = s.set("facing", dir(c)).set("powered", bit(8)).set("open", bit(9)).set("half", if c >> 10 & 1 != 0 { "top" } else { "bottom" })
        }
        K_WIRE => {
            let mut conn = c >> 9;
            s = s.set_int("power", (c >> 5 & 15) as i32);
            for side in SIDES {
                s = s.set(side, WIRE_SIDE[(conn % 3) as usize]);
                conn /= 3;
            }
        }
        K_TORCH | K_LAMP => s = s.set("lit", bit(8)),
        K_WTORCH => s = s.set("facing", dir(c)).set("lit", bit(8)),
        K_COMPARATOR => s = s.set("facing", dir(c)).set("powered", bit(8)).set("mode", if c >> 9 & 1 != 0 { "subtract" } else { "compare" }),
        K_TARGET => s = s.set_int("power", (c >> 8 & 15) as i32),
        K_LEVER | K_BUTTON | K_WBUTTON => s = s.set("facing", dir(c)).set("powered", bit(8)).set("face", FACES[(c >> 9 & 3) as usize]),
        _ => {}
    }
    s
}

/// Every code G3 can hold (a moving piston's block-entity bits aside).
fn all_codes() -> Vec<u16> {
    let mut v: Vec<u16> = (0..10).collect();
    for i in 0..27u16 {
        for p in 0..2 {
            v.push(K_NOTE | p << 8 | i << 9);
        }
    }
    for f in 0..6u16 {
        for b in 0..2 {
            v.push(K_OBSERVER | f << 5 | b << 8);
            v.push(K_PISTON | f << 5 | b << 8);
            v.push(K_STICKY | f << 5 | b << 8);
            v.push(K_MOVING | f << 5 | b << 8);
            for sh in 0..2 {
                v.push(K_HEAD | f << 5 | b << 8 | sh << 9);
            }
        }
    }
    for f in 2..6u16 {
        for bits in 0..16u16 {
            v.push(K_REPEATER | f << 5 | bits << 8);
        }
        for bits in 0..8u16 {
            v.push(K_TRAPDOOR | f << 5 | bits << 8);
        }
    }
    for p in 0..16u16 {
        for conn in 0..81u16 {
            v.push(K_WIRE | p << 5 | conn << 9);
        }
    }
    for b in 0..2u16 {
        v.push(K_TORCH | b << 8);
        v.push(K_LAMP | b << 8);
    }
    for f in 2..6u16 {
        for bits in 0..4u16 {
            v.push(K_COMPARATOR | f << 5 | bits << 8);
        }
        for b in 0..2u16 {
            v.push(K_WTORCH | f << 5 | b << 8);
        }
        for face in 0..3u16 {
            for b in 0..2u16 {
                for k in [K_LEVER, K_BUTTON, K_WBUTTON] {
                    v.push(k | f << 5 | b << 8 | face << 9);
                }
            }
        }
    }
    for p in 0..16u16 {
        v.push(K_TARGET | p << 8);
    }
    v.extend(PLAIN.iter().map(|n| plain_code(n).unwrap()));
    v
}

fn cmd_names() {
    let mut names: Vec<String> = all_codes().into_iter().map(|c| decode(c).block().name().to_string()).collect();
    names.sort();
    names.dedup();
    println!("{}", names.join("\n"));
}

fn cmd_props() {
    for c in all_codes() {
        let s = decode(c);
        assert_eq!(encode(s), Some(c), "code {c:#x} does not round-trip ({})", s.to_string_full());
        let push = match s.push_reaction() {
            PushReaction::PushPull => 0,
            PushReaction::Push => 1,
            PushReaction::Popped => 2,
            PushReaction::Immoveable => 3,
            PushReaction::IgnoreEntity => 4,
        };
        let (inst, above) = s.instrument();
        let inst = INSTRUMENTS.iter().position(|&n| n == inst).unwrap();
        let mask = |f: &dyn Fn(Direction) -> bool| Direction::VALUES.iter().enumerate().map(|(i, &d)| (f(d) as u8) << i).sum::<u8>();
        println!(
            "{c} cond {} push {} unbreakable {} be {} full {} center {} rigid {} inst {} above {} sticky {} source {} analog {} fullbox {}",
            s.is_redstone_conductor() as u8,
            push,
            (s.destroy_speed() == -1.0) as u8,
            s.has_block_entity() as u8,
            mask(&|d| s.is_face_sturdy(d)),
            mask(&|d| s.is_face_sturdy_center(d)),
            mask(&|d| s.is_face_sturdy_rigid(d)),
            inst,
            above as u8,
            (s.block().name() == "slime_block" || s.block().name() == "honey_block") as u8,
            s.is_signal_source() as u8,
            s.has_analog_output_signal() as u8,
            s.is_collision_shape_full_block() as u8,
        );
    }
}

// ---- the probe's case, as probe.rs reads it -------------------------------------------------

struct Placed {
    input: BlockInput,
    text: String,
}

struct Case {
    origin: (i32, i32, i32),
    floor: (String, [i32; 6]),
    flush: u32,
    cmds: Vec<((i32, i32, i32), Placed, bool)>,
    input: (i32, i32, i32),
    settle: u32,
    cycles: u32,
    half: u32,
    watch: Vec<(i32, i32, i32)>,
    slots: Vec<((i32, i32, i32), usize)>,
    alpha: Vec<Placed>,
}

fn rel(w: &[&str]) -> (i32, i32, i32) {
    let n = |s: &str| s.trim_start_matches('~').parse::<i32>().unwrap_or(0);
    (n(w[0]), n(w[1]), n(w[2]))
}

fn placed(s: &str) -> Placed {
    let state = s.split('{').next().unwrap().trim_start_matches("minecraft:");
    Placed { input: BlockInput::parse(state).unwrap_or_else(|| panic!("unknown state {s}")), text: s.to_string() }
}

fn load_case(path: &str) -> Case {
    let text = std::fs::read_to_string(path).expect("case file");
    let mut c = Case {
        origin: (0, 0, 0),
        floor: (String::new(), [0; 6]),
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
                c.floor = (w[1].to_string(), [v[0], v[1], v[2], v[3], v[4], v[5]]);
            }
            "flush" => c.flush = w[1].parse().unwrap(),
            "cmd" => {
                assert_eq!(w[1], "setblock");
                c.cmds.push((rel(&w[2..5]), placed(w[5]), w.get(6) == Some(&"strict")));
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
                let i = c.cmds.iter().position(|x| x.0 == p).unwrap();
                c.slots.push((p, i));
                if !c.alpha.iter().any(|a| a.text == w[4]) {
                    c.alpha.push(placed(w[4]));
                }
            }
            "alpha" => {
                let s = w[1].split('{').next().unwrap();
                let ok = BlockState::parse(s.trim_start_matches("minecraft:")).is_some_and(redsim::blocks::supported);
                if ok && !c.alpha.iter().any(|a| a.text == w[1]) {
                    c.alpha.push(placed(w[1]));
                }
            }
            "refcmd" => panic!("cut cases (refcmd) are not in G3"),
            _ => panic!("case line: {line}"),
        }
    }
    assert!(c.cmds.iter().all(|x| x.2), "G3 builds with setblock ... strict only");
    c
}

/// G3's box: the build's bounds grown by MOVE (room to move) joined with the floor, then READ more
/// cells of air each way, which G3 reads but never writes.
const MOVE: i32 = 3;
const READ: i32 = 4;

struct Boxed {
    lo: (i32, i32, i32),
    dims: (i32, i32, i32),
    allow_lo: (i32, i32, i32),
    allow_hi: (i32, i32, i32),
}

fn boxed(c: &Case) -> Boxed {
    let mut lo = (i32::MAX, i32::MAX, i32::MAX);
    let mut hi = (i32::MIN, i32::MIN, i32::MIN);
    for (p, _, _) in &c.cmds {
        lo = (lo.0.min(p.0), lo.1.min(p.1), lo.2.min(p.2));
        hi = (hi.0.max(p.0), hi.1.max(p.1), hi.2.max(p.2));
    }
    lo = (lo.0 - MOVE, lo.1 - MOVE, lo.2 - MOVE);
    hi = (hi.0 + MOVE, hi.1 + MOVE, hi.2 + MOVE);
    let f = c.floor.1;
    let (o0, o1, o2) = c.origin;
    lo = (lo.0.min(f[0] - o0), lo.1.min(f[4] - o1), lo.2.min(f[2] - o2));
    hi = (hi.0.max(f[1] - o0), hi.1.max(f[5] - o1), hi.2.max(f[3] - o2));
    let blo = (lo.0 - READ, lo.1 - READ, lo.2 - READ);
    Boxed { lo: blo, dims: (hi.0 - lo.0 + 1 + 2 * READ, hi.1 - lo.1 + 1 + 2 * READ, hi.2 - lo.2 + 1 + 2 * READ), allow_lo: lo, allow_hi: hi }
}

impl Boxed {
    fn index(&self, p: (i32, i32, i32)) -> usize {
        let (x, y, z) = (p.0 - self.lo.0, p.1 - self.lo.1, p.2 - self.lo.2);
        assert!(x >= 0 && y >= 0 && z >= 0 && x < self.dims.0 && y < self.dims.1 && z < self.dims.2);
        ((y * self.dims.2 + z) * self.dims.0 + x) as usize
    }
    /// Relative positions G3 may write, in cell order.
    fn allowed(&self) -> Vec<(usize, (i32, i32, i32))> {
        let mut v = vec![];
        for y in self.allow_lo.1..=self.allow_hi.1 {
            for z in self.allow_lo.2..=self.allow_hi.2 {
                for x in self.allow_lo.0..=self.allow_hi.0 {
                    v.push((self.index((x, y, z)), (x, y, z)));
                }
            }
        }
        v
    }
}

fn code_of(p: &Placed) -> u16 {
    // A comparator's block entity starts at 0, as placed() leaves it; any other data is not in G3.
    if p.text.contains('{') && !(p.input.state.block().name() == "comparator" && p.text.ends_with("{OutputSignal:0}")) {
        return UNSUPPORTED;
    }
    encode(p.input.state).unwrap_or(UNSUPPORTED)
}

/// The case with every alphabet line G3 cannot encode dropped, so `probe` and G3 draw from one alphabet.
fn cmd_trim(case_path: &str, out: &str) {
    let text = std::fs::read_to_string(case_path).expect("case file");
    let mut kept = String::new();
    let mut dropped = 0;
    for line in text.lines() {
        let w: Vec<&str> = line.split_whitespace().collect();
        if w.first() == Some(&"alpha") && code_of(&placed(w[1])) == UNSUPPORTED {
            dropped += 1;
            continue;
        }
        kept.push_str(line);
        kept.push('\n');
    }
    std::fs::write(out, kept).expect("write");
    eprintln!("{out}: {dropped} alphabet lines not in G3 dropped");
}

fn cmd_compile(case_path: &str, out: &str) {
    let c = load_case(case_path);
    let b = boxed(&c);
    let mut s = String::new();
    use std::fmt::Write as _;
    writeln!(s, "g3case 1").unwrap();
    writeln!(s, "dims {} {} {}", b.dims.0, b.dims.1, b.dims.2).unwrap();
    writeln!(s, "abs {} {} {}", c.origin.0 + b.lo.0, c.origin.1 + b.lo.1, c.origin.2 + b.lo.2).unwrap();
    let a = |p: (i32, i32, i32)| (p.0 - b.lo.0, p.1 - b.lo.1, p.2 - b.lo.2);
    let (l, h) = (a(b.allow_lo), a(b.allow_hi));
    writeln!(s, "allow {} {} {} {} {} {}", l.0, h.0, l.1, h.1, l.2, h.2).unwrap();
    writeln!(s, "flush {}", c.flush).unwrap();
    let f = c.floor.1;
    let fc = code_of(&placed(&c.floor.0));
    assert_ne!(fc, UNSUPPORTED, "floor block not in G3");
    let mut floor = vec![];
    for x in f[0]..=f[1] {
        for z in f[2]..=f[3] {
            for y in f[4]..=f[5] {
                floor.push(b.index((x - c.origin.0, y - c.origin.1, z - c.origin.2)));
            }
        }
    }
    write!(s, "floor {} {}", fc, floor.len()).unwrap();
    for i in &floor {
        write!(s, " {i}").unwrap();
    }
    writeln!(s).unwrap();
    writeln!(s, "cmds {}", c.cmds.len()).unwrap();
    for (p, pl, _) in &c.cmds {
        writeln!(s, "{} {}", b.index(*p), code_of(pl)).unwrap();
    }
    writeln!(s, "input {}", b.index(c.input)).unwrap();
    writeln!(s, "schedule {} {} {}", c.settle, c.cycles, c.half).unwrap();
    write!(s, "watch {}", c.watch.len()).unwrap();
    for w in &c.watch {
        write!(s, " {}", b.index(*w)).unwrap();
    }
    writeln!(s).unwrap();
    write!(s, "alpha {}", c.alpha.len()).unwrap();
    for p in &c.alpha {
        write!(s, " {}", code_of(p)).unwrap();
    }
    writeln!(s).unwrap();
    std::fs::write(out, s).unwrap();
    let unsupported = c.alpha.iter().filter(|p| code_of(p) == UNSUPPORTED).count();
    eprintln!("{out}: box {:?} ({} cells), {} commands, alphabet {} ({} not in G3)", b.dims, b.dims.0 * b.dims.1 * b.dims.2, c.cmds.len(), c.alpha.len(), unsupported);
}

// ---- draws, as probe.rs makes them -----------------------------------------------------------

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

fn arg(args: &[String], name: &str) -> Option<String> {
    args.iter().rposition(|a| a == name).map(|i| args[i + 1].clone())
}

/// probe's enumeration for one draw: the candidates in the order it walks them.
fn draw_candidates(c: &Case, k: usize, draw: u64, seed: u64, budget: Option<u128>) -> Vec<Vec<(usize, usize)>> {
    let mut rng = Rng(seed ^ (k as u64) << 48 ^ draw.wrapping_mul(0x2545F4914F6CDD1D));
    let mut pool: Vec<usize> = (0..c.slots.len()).collect();
    let mut chosen = vec![];
    for _ in 0..k {
        let j = rng.below(pool.len() as u64) as usize;
        chosen.push(pool.swap_remove(j));
    }
    chosen.sort_by_key(|&s| c.slots[s].1);
    let cmd_of: Vec<usize> = chosen.iter().map(|&s| c.slots[s].1).collect();
    let a = c.alpha.len() as u128;
    let space = a.pow(k as u32);
    let mut mul = (rng.next() as u128 % space.max(1)) | 1;
    while gcd(mul, space) != 1 {
        mul = (mul + 2) % space.max(2);
    }
    let add = rng.next() as u128 % space.max(1);
    let total = budget.map_or(space, |b| b.min(space));
    (0..total)
        .map(|pos| {
            let mut idx = (mul * pos + add) % space;
            cmd_of
                .iter()
                .map(|&ci| {
                    let s = (ci, (idx % a) as usize);
                    idx /= a;
                    s
                })
                .collect()
        })
        .collect()
}

fn cmd_draw(args: &[String]) {
    let c = load_case(&args[2]);
    let k: usize = arg(args, "--k").expect("--k").parse().unwrap();
    let draws: u64 = arg(args, "--draws").map_or(1, |v| v.parse().unwrap());
    let first: u64 = arg(args, "--first").map_or(0, |v| v.parse().unwrap());
    let seed: u64 = arg(args, "--seed").map_or(1, |v| v.parse().unwrap());
    let budget: Option<u128> = arg(args, "--budget").map(|v| v.parse::<f64>().unwrap() as u128);
    let out = args.last().unwrap();
    let mut w = std::io::BufWriter::new(std::fs::File::create(out).unwrap());
    let mut n = 0;
    for d in first..first + draws {
        for cand in draw_candidates(&c, k, d, seed, budget) {
            write!(w, "{d} {}", cand.len()).unwrap();
            for (ci, ai) in cand {
                write!(w, " {ci} {ai}").unwrap();
            }
            writeln!(w).unwrap();
            n += 1;
        }
    }
    eprintln!("{out}: {n} candidates");
}

fn read_cands(path: &str) -> Vec<Vec<(usize, usize)>> {
    std::fs::read_to_string(path)
        .unwrap()
        .lines()
        .filter(|l| !l.trim().is_empty())
        .map(|l| {
            let v: Vec<usize> = l.split_whitespace().map(|x| x.parse().unwrap()).collect();
            (0..v[1]).map(|i| (v[2 + 2 * i], v[3 + 2 * i])).collect()
        })
        .collect()
}

// ---- runs on redsim ---------------------------------------------------------------------------

fn mix(mut z: u64) -> u64 {
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58476D1CE4E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D049BB133111EB);
    z ^ (z >> 31)
}

impl Case {
    fn abs(&self, p: (i32, i32, i32)) -> BlockPos {
        BlockPos::new(self.origin.0 + p.0, self.origin.1 + p.1, self.origin.2 + p.2)
    }

    fn ground(&self) -> Level {
        let mut level = Level::new();
        let fl = BlockInput::parse(&self.floor.0).unwrap();
        let [x0, x1, z0, z1, y0, y1] = self.floor.1;
        for x in x0..=x1 {
            for z in z0..=z1 {
                for y in y0..=y1 {
                    setblock(&mut level, BlockPos::new(x, y, z), &fl, true);
                }
            }
        }
        for _ in 0..self.flush {
            level.tick();
        }
        level
    }

    /// The whole schedule with `sub` substituted; `frame` sees the level after each frame.
    fn run(&self, mut level: Level, sub: &[(usize, usize)], mut frame: impl FnMut(&Level, usize)) {
        for (i, (p, b, strict)) in self.cmds.iter().enumerate() {
            let b = sub.iter().find(|s| s.0 == i).map(|s| &self.alpha[s.1]).unwrap_or(b);
            setblock(&mut level, self.abs(*p), &b.input, *strict);
        }
        let mut f = 0;
        frame(&level, f);
        for _ in 0..self.settle {
            level.tick();
            f += 1;
            frame(&level, f);
        }
        let input = self.abs(self.input);
        let (on, off) = (BlockInput::parse("redstone_block").unwrap(), BlockInput::parse("air").unwrap());
        for _ in 0..self.cycles {
            for drive in [&on, &off] {
                setblock(&mut level, input, drive, false);
                f += 1;
                frame(&level, f);
                for _ in 0..self.half {
                    level.tick();
                    f += 1;
                    frame(&level, f);
                }
            }
        }
    }

    fn frames(&self) -> usize {
        1 + self.settle as usize + self.cycles as usize * 2 * (1 + self.half as usize)
    }
}

/// G3's view of one cell: its code, and a moving piston's block-entity fields. None: no G3 code.
fn cell_view(level: &Level, p: BlockPos) -> Option<(u16, Option<u64>)> {
    let s = level.peek(p);
    let c = encode(s)?;
    if c & 31 == K_COMPARATOR {
        let out = match level.block_entities.get(&p) {
            Some(&id) if !level.be_arena[id].removed => level.be_arena[id].output,
            _ => 0,
        };
        return Some((c | (out as u16) << 10, None));
    }
    if c & 31 != K_MOVING {
        return Some((c, None));
    }
    let be = match level.block_entities.get(&p) {
        Some(&id) if !level.be_arena[id].removed => level.be_arena[id].piston,
        _ => None,
    };
    Some((c, match be {
        None => None,
        Some(d) => Some(
            encode(d.moved_state)? as u64
                | (d.extending as u64) << 16
                | (d.source as u64) << 17
                | ((d.progress * 2.0) as u64) << 18
                | ((d.progress_o * 2.0) as u64) << 20
                | (d.direction as u64) << 22,
        ),
    }))
}

/// The frame hash gpu/g3.h computes (g3_frame_hash): over the cells G3 may write, in cell order.
fn frame_hash(level: &Level, cells: &[(usize, BlockPos)]) -> u64 {
    let mut h: u64 = 0x6A09E667F3BCC909;
    for &(i, p) in cells {
        match cell_view(level, p) {
            None => return 0, // a state G3 cannot hold: never equal to G3's hash
            Some((0, _)) => {}
            Some((c, be)) => {
                h = mix(h ^ (c as u64 | (i as u64) << 16));
                if let Some(e) = be {
                    h = mix(h ^ e ^ 1 << 63);
                }
            }
        }
    }
    h
}

fn cmd_judge(args: &[String]) {
    let c = load_case(&args[2]);
    let mut cands = read_cands(&args[3]);
    cands.insert(0, vec![]);
    let out = &args[4];
    let threads: usize = arg(args, "--threads").map_or(1, |v| v.parse().unwrap());
    let b = boxed(&c);
    let cells: Vec<(usize, BlockPos)> = b.allowed().into_iter().map(|(i, p)| (i, c.abs(p))).collect();
    let ground = c.ground();
    let nf = c.frames();
    let mut hashes = vec![0u64; cands.len() * nf];
    let refused = std::sync::atomic::AtomicU64::new(0);
    std::panic::set_hook(Box::new(|_| {}));
    let chunk = cands.len().div_ceil(threads);
    std::thread::scope(|s| {
        for (ci, out) in cands.chunks(chunk).zip(hashes.chunks_mut(chunk * nf)) {
            let (c, cells, ground, refused) = (&c, &cells, &ground, &refused);
            s.spawn(move || {
                for (j, cand) in ci.iter().enumerate() {
                    let row = &mut out[j * nf..(j + 1) * nf];
                    let r = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                        c.run(ground.clone(), cand, |l, f| row[f] = frame_hash(l, cells));
                    }));
                    if r.is_err() {
                        refused.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
                        row.iter_mut().for_each(|h| *h = u64::MAX);
                    }
                }
            });
        }
    });
    let mut w = std::io::BufWriter::new(std::fs::File::create(out).unwrap());
    for h in &hashes {
        w.write_all(&h.to_le_bytes()).unwrap();
    }
    eprintln!("{out}: {} runs (the original door first) x {nf} frames, {} refused by redsim", cands.len(), refused.into_inner());
}

fn cmd_frames(args: &[String]) {
    let c = load_case(&args[2]);
    let mut sub = vec![];
    for part in args[3].split(';').filter(|p| !p.is_empty()) {
        let (i, a) = part.split_once('=').unwrap();
        sub.push((i.parse().unwrap(), a.parse().unwrap()));
    }
    let from: usize = arg(args, "--from").map_or(0, |v| v.parse().unwrap());
    let to: usize = arg(args, "--to").map_or(usize::MAX, |v| v.parse().unwrap());
    let b = boxed(&c);
    let cells: Vec<(usize, BlockPos)> = b.allowed().into_iter().map(|(i, p)| (i, c.abs(p))).collect();
    let mut prev: Vec<Option<(u16, Option<u64>)>> = vec![None; cells.len()];
    c.run(c.ground(), &sub, |l, f| {
        let mut line = String::new();
        for (j, &(i, p)) in cells.iter().enumerate() {
            let v = cell_view(l, p);
            if v != prev[j] {
                prev[j] = v;
                if f >= from && f <= to {
                    match v {
                        None => line += &format!(" {i}=?{}", l.peek(p).to_string_full()),
                        Some((code, be)) => {
                            line += &format!(" {i}={code}");
                            if let Some(e) = be {
                                line += &format!("/{e:x}");
                            }
                        }
                    }
                }
            }
        }
        if f >= from && f <= to && !line.is_empty() {
            println!("{f}{line}");
        }
    });
}

// ---- scripts: a library test's commands as SimRig sent them to redsim (gpu/g3_specs.py) -----------

/// Library builds move further than a door's pistons: extenders push blocks several cells out.
const SCRIPT_MOVE: i32 = 6;

enum Op {
    Set { p: (i32, i32, i32), block: Placed, strict: bool, nbt: Option<String> },
    Clone((i32, i32, i32)),
    Tick(u32),
}

struct Script {
    ground: Vec<((i32, i32, i32), Placed)>,
    flush: u32,
    ops: Vec<Op>,
}

/// Script lines: `set X Y Z STATE strict|update [NBT]`, `clone X Y Z` (onto itself, force), `tick N`, in
/// absolute coordinates. The strict sets before the first tick are the ground; that tick is the flush.
fn load_script(path: &str) -> Script {
    let text = std::fs::read_to_string(path).expect("script file");
    let mut s = Script { ground: vec![], flush: 0, ops: vec![] };
    let mut in_ground = true;
    for line in text.lines() {
        let w: Vec<&str> = line.split_whitespace().collect();
        let p = |i: usize| (w[i].parse().unwrap(), w[i + 1].parse().unwrap(), w[i + 2].parse().unwrap());
        let op = match w[0] {
            "set" => Op::Set { p: p(1), block: placed(w[4]), strict: w[5] == "strict", nbt: w.get(6).map(|n| n.to_string()) },
            "clone" => Op::Clone(p(1)),
            "tick" => Op::Tick(w[1].parse().unwrap()),
            _ => panic!("script line: {line}"),
        };
        match op {
            Op::Set { p, block, strict: true, nbt: None } if in_ground => s.ground.push((p, block)),
            Op::Tick(n) if in_ground => {
                s.flush = n;
                in_ground = false;
            }
            _ => {
                assert!(!in_ground, "a script starts with its ground and the flush: {line}");
                s.ops.push(op);
            }
        }
    }
    s
}

impl Script {
    /// The box in absolute coordinates: the commands' cells grown by SCRIPT_MOVE (by MOVE when that box
    /// would pass G3's 65,535 cells), then READ, each dimension rounded up to a multiple of 4 so twins
    /// built for one box serve many scripts.
    fn boxed(&self) -> Boxed {
        let mut lo = (i32::MAX, i32::MAX, i32::MAX);
        let mut hi = (i32::MIN, i32::MIN, i32::MIN);
        for op in &self.ops {
            if let Op::Set { p, .. } | Op::Clone(p) = op {
                lo = (lo.0.min(p.0), lo.1.min(p.1), lo.2.min(p.2));
                hi = (hi.0.max(p.0), hi.1.max(p.1), hi.2.max(p.2));
            }
        }
        let r = |a: i32, b: i32| (b - a + 1 + 2 * READ + 3) / 4 * 4;
        let grown = |m: i32| {
            let allow_lo = (lo.0 - m, lo.1 - m, lo.2 - m);
            let allow_hi = (hi.0 + m, hi.1 + m, hi.2 + m);
            Boxed {
                lo: (allow_lo.0 - READ, allow_lo.1 - READ, allow_lo.2 - READ),
                dims: (r(allow_lo.0, allow_hi.0), r(allow_lo.1, allow_hi.1), r(allow_lo.2, allow_hi.2)),
                allow_lo,
                allow_hi,
            }
        };
        let b = grown(SCRIPT_MOVE);
        if b.dims.0 as i64 * b.dims.1 as i64 * b.dims.2 as i64 > 65535 { grown(MOVE) } else { b }
    }

    fn frames(&self) -> usize {
        self.ops.iter().map(|o| if let Op::Tick(n) = o { *n as usize } else { 1 }).sum()
    }

    /// The script on redsim; `frame` sees the level after each command and each tick.
    fn run(&self, mut frame: impl FnMut(&Level)) {
        let mut level = Level::new();
        let pos = |p: (i32, i32, i32)| BlockPos::new(p.0, p.1, p.2);
        for (p, b) in &self.ground {
            setblock(&mut level, pos(*p), &b.input, true);
        }
        for _ in 0..self.flush {
            level.tick();
        }
        for op in &self.ops {
            match op {
                Op::Set { p, block, strict, nbt: None } => {
                    setblock(&mut level, pos(*p), &block.input, *strict);
                }
                Op::Set { p, block, strict, nbt: Some(n) } => {
                    let v = redsim::nbt::parse(n).unwrap();
                    redsim::commands::setblock_nbt(&mut level, pos(*p), &block.input, *strict, &v).unwrap();
                }
                Op::Clone(p) => {
                    redsim::commands::clone_self(&mut level, pos(*p));
                }
                Op::Tick(n) => {
                    for _ in 0..*n {
                        level.tick();
                        frame(&level);
                    }
                    continue;
                }
            }
            frame(&level);
        }
    }
}

/// The comparator OutputSignal a set's NBT loads, -1 for none; None: data G3 does not hold.
fn script_out(block: &Placed, nbt: &Option<String>) -> Option<i32> {
    let Some(n) = nbt else { return Some(-1) };
    if block.input.state.block().name() != "comparator" {
        return None;
    }
    let v = redsim::nbt::parse(n).ok()?;
    if !v.keys().iter().all(|&k| k == "OutputSignal") {
        return None;
    }
    v.get("OutputSignal").map_or(Some(0), |x| x.as_int())
}

/// The properties a set names that G3 keeps over the shape updates (g3_cmd_setblock's mask).
fn script_mask(block: &Placed) -> u32 {
    let mut m = 0;
    for (k, _) in &block.input.defined {
        m |= match k.as_str() {
            "north" => 1,
            "east" => 2,
            "south" => 4,
            "west" => 8,
            "locked" => 16,
            "instrument" => 32,
            _ => 0,
        };
    }
    m
}

fn cmd_script_compile(path: &str, out: &str) {
    let s = load_script(path);
    let b = s.boxed();
    let cells = b.dims.0 as i64 * b.dims.1 as i64 * b.dims.2 as i64;
    if cells > 65535 {
        eprintln!("not in G3: box {:?} has {cells} cells", b.dims);
        std::process::exit(3);
    }
    let rel = |p: (i32, i32, i32)| (p.0 - b.lo.0, p.1 - b.lo.1, p.2 - b.lo.2);
    let inside = |p: (i32, i32, i32)| {
        let r = rel(p);
        r.0 >= 0 && r.1 >= 0 && r.2 >= 0 && r.0 < b.dims.0 && r.1 < b.dims.1 && r.2 < b.dims.2
    };
    let idx = |p: (i32, i32, i32)| b.index(p);
    let code = |pl: &Placed| {
        let c = encode(pl.input.state).unwrap_or(UNSUPPORTED);
        if c == UNSUPPORTED {
            eprintln!("not in G3: {}", pl.text);
            std::process::exit(3);
        }
        c
    };
    use std::fmt::Write as _;
    let mut t = String::new();
    writeln!(t, "g3case 1").unwrap();
    writeln!(t, "dims {} {} {}", b.dims.0, b.dims.1, b.dims.2).unwrap();
    writeln!(t, "abs {} {} {}", b.lo.0, b.lo.1, b.lo.2).unwrap();
    let (l, h) = (rel(b.allow_lo), rel(b.allow_hi));
    writeln!(t, "allow {} {} {} {} {} {}", l.0, h.0, l.1, h.1, l.2, h.2).unwrap();
    writeln!(t, "flush {}", s.flush).unwrap();
    let mut ground: std::collections::BTreeMap<usize, u16> = Default::default();
    for (p, pl) in &s.ground {
        if inside(*p) {
            ground.insert(idx(*p), code(pl));
        }
    }
    let mut by_code: std::collections::BTreeMap<u16, Vec<usize>> = Default::default();
    for (i, c) in ground {
        if c != 0 {
            by_code.entry(c).or_default().push(i);
        }
    }
    for (c, v) in by_code {
        write!(t, "floor {c} {}", v.len()).unwrap();
        for i in v {
            write!(t, " {i}").unwrap();
        }
        writeln!(t).unwrap();
    }
    writeln!(t, "ops {}", s.ops.len()).unwrap();
    for op in &s.ops {
        match op {
            Op::Set { p, block, strict, nbt } => {
                let Some(o) = script_out(block, nbt) else {
                    eprintln!("not in G3: {} {}", block.text, nbt.as_deref().unwrap_or(""));
                    std::process::exit(3);
                };
                writeln!(t, "0 {} {} {} {} {}", idx(*p), code(block), *strict as i32, script_mask(block), o).unwrap();
            }
            Op::Clone(p) => writeln!(t, "1 {} 0 0 0 0", idx(*p)).unwrap(),
            Op::Tick(n) => writeln!(t, "2 {n} 0 0 0 0").unwrap(),
        }
    }
    std::fs::write(out, t).unwrap();
    eprintln!("{out}: box {:?}, {} ground cells, {} commands, {} frames", b.dims, s.ground.len(), s.ops.len(), s.frames());
}

fn cmd_script_judge(path: &str, out: &str) {
    let s = load_script(path);
    let b = s.boxed();
    let cells: Vec<(usize, BlockPos)> = b.allowed().into_iter().map(|(i, p)| (i, BlockPos::new(p.0, p.1, p.2))).collect();
    let mut hashes = Vec::with_capacity(s.frames());
    std::panic::set_hook(Box::new(|_| {}));
    let r = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| s.run(|l| hashes.push(frame_hash(l, &cells)))));
    if r.is_err() {
        hashes = vec![u64::MAX; s.frames()];
    }
    let mut w = std::io::BufWriter::new(std::fs::File::create(out).unwrap());
    for h in &hashes {
        w.write_all(&h.to_le_bytes()).unwrap();
    }
    eprintln!("{out}: {} frames{}", hashes.len(), if r.is_err() { ", refused by redsim" } else { "" });
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    match args.get(1).map(String::as_str) {
        Some("props") => cmd_props(),
        Some("compile") => cmd_compile(&args[2], &args[3]),
        Some("trim") => cmd_trim(&args[2], &args[3]),
        Some("draw") => cmd_draw(&args),
        Some("judge") => cmd_judge(&args),
        Some("frames") => cmd_frames(&args),
        Some("script-compile") => cmd_script_compile(&args[2], &args[3]),
        Some("script-judge") => cmd_script_judge(&args[2], &args[3]),
        Some("names") => cmd_names(),
        _ => {
            eprintln!("usage: g3ref {{props | compile CASE OUT | trim CASE OUT | draw CASE --k K --draws D [--budget B] OUT | judge CASE CANDS OUT | frames CASE 'i=a;...'}}");
            std::process::exit(2);
        }
    }
}
