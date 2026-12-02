//! A door as a search case (scripts/probe/case.py writes it): the build as SimRig places it, the
//! input schedule, the doorway cells compared, the slots and the alphabet. Shared by the
//! searchers in src/bin.

use crate::commands::{setblock, BlockInput};
use crate::core::BlockPos;
use crate::level::Level;
use crate::state::Block;

#[derive(Clone)]
pub struct Placed {
    pub input: BlockInput,
    /// Block-entity NBT, loaded as BlockInput.place loads it.
    pub nbt: Option<crate::nbt::Value>,
}

pub fn parse_placed(s: &str) -> Placed {
    let (block, nbt) = match s.find('{') {
        Some(i) => (&s[..i], Some(&s[i..])),
        None => (s, None),
    };
    let input = BlockInput::parse(block.trim_start_matches("minecraft:")).unwrap_or_else(|| panic!("unknown block state {block}"));
    let nbt = nbt.map(|n| crate::nbt::parse(n).unwrap_or_else(|e| panic!("NBT not modelled: {n}: {e}")));
    Placed { input, nbt }
}

pub fn place(level: &mut Level, p: BlockPos, b: &Placed, strict: bool) {
    match &b.nbt {
        None => {
            setblock(level, p, &b.input, strict);
        }
        Some(v) => {
            crate::commands::setblock_nbt(level, p, &b.input, strict, v).unwrap_or_else(|e| panic!("NBT not modelled: {e}"));
        }
    }
}

pub struct Case {
    pub origin: (i32, i32, i32),
    pub floor: (Placed, [i32; 6]),
    pub flush: u32,
    /// The build: relative position, state, strict.
    pub cmds: Vec<((i32, i32, i32), Placed, bool, String)>,
    pub input: (i32, i32, i32),
    pub settle: u32,
    pub cycles: u32,
    pub half: u32,
    pub watch: Vec<(i32, i32, i32)>,
    /// Slot position and its index in cmds.
    pub slots: Vec<((i32, i32, i32), usize)>,
    pub alpha: Vec<(String, Placed)>,
}

pub fn rel(w: &[&str]) -> (i32, i32, i32) {
    let n = |s: &str| s.trim_start_matches('~').parse::<i32>().unwrap_or(0);
    (n(w[0]), n(w[1]), n(w[2]))
}

pub fn load_case(path: &str) -> Case {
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
                let ok = crate::state::BlockState::parse(s.trim_start_matches("minecraft:")).is_some_and(crate::blocks::supported);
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
    pub fn abs(&self, p: (i32, i32, i32)) -> BlockPos {
        BlockPos::new(self.origin.0 + p.0, self.origin.1 + p.1, self.origin.2 + p.2)
    }

    /// The world as SimRig leaves it before the build: floor, then FLUSH_TICKS.
    pub fn ground(&self) -> Level {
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
    pub fn run(&self, mut level: Level, from: usize, sub: &[(usize, usize)], reference: Option<&[Vec<Block>]>) -> Result<Vec<Vec<Block>>, usize> {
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

pub struct Rng(pub u64);
impl Rng {
    pub fn next(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9E3779B97F4A7C15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58476D1CE4E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D049BB133111EB);
        z ^ (z >> 31)
    }
    pub fn below(&mut self, n: u64) -> u64 {
        (self.next() as u128 * n as u128 >> 64) as u64
    }
}

