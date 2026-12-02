//! Load a spec exported by tools/export_spec.py at an absolute origin, as Rig does: the plot
//! is cleared to air, the floor below stays, the build's commands run in order, inputs are
//! redstone blocks set by `setblock` between ticks.

use crate::commands::{clone_self, setblock, BlockInput};
use crate::core::BlockPos;
use crate::level::Level;
use std::collections::HashMap;

pub struct Fixture {
    pub commands: Vec<String>,
    pub inputs: HashMap<String, Vec<(i32, i32, i32)>>,
    pub tests: Vec<(String, Vec<Step>)>,
}

#[derive(Clone, Debug)]
pub enum Step {
    Drive(String, bool),
    Wait(i32),
}

impl Fixture {
    pub fn parse(text: &str) -> Fixture {
        let mut f = Fixture { commands: Vec::new(), inputs: HashMap::new(), tests: Vec::new() };
        for line in text.lines() {
            let (kind, rest) = line.split_once(' ').unwrap_or((line, ""));
            match kind {
                "cmd" => f.commands.push(rest.to_string()),
                "input" => {
                    let v: Vec<&str> = rest.split(' ').collect();
                    let p = (v[1].parse().unwrap(), v[2].parse().unwrap(), v[3].parse().unwrap());
                    f.inputs.entry(v[0].to_string()).or_default().push(p);
                }
                "test" => f.tests.push((rest.to_string(), Vec::new())),
                "drive" => {
                    let (n, v) = rest.split_once(' ').unwrap();
                    f.tests.last_mut().unwrap().1.push(Step::Drive(n.to_string(), v == "1"));
                }
                "wait" => f.tests.last_mut().unwrap().1.push(Step::Wait(rest.parse().unwrap())),
                _ => panic!("fixture line {line:?}"),
            }
        }
        f
    }

    /// Block names in the build whose behaviour the simulator does not port.
    pub fn unsupported_blocks(&self) -> Vec<String> {
        let mut out: Vec<String> = self
            .commands
            .iter()
            .filter(|c| c.starts_with("setblock"))
            .filter_map(|c| BlockInput::parse(c.split_whitespace().nth(4).unwrap()))
            .filter(|b| !crate::blocks::supported(b.state))
            .map(|b| b.state.block().name().to_string())
            .collect();
        out.sort();
        out.dedup();
        out
    }

    /// Run one `~x ~y ~z`-relative harness command at `origin`.
    pub fn run_command(level: &mut Level, origin: BlockPos, cmd: &str) -> bool {
        let t: Vec<&str> = cmd.split_whitespace().collect();
        let rel = |i: usize| -> BlockPos {
            let c = |s: &str, o: i32| o + s.trim_start_matches('~').parse::<i32>().unwrap_or(0);
            BlockPos::new(c(t[i], origin.x), c(t[i + 1], origin.y), c(t[i + 2], origin.z))
        };
        match t[0] {
            "setblock" => {
                let block = BlockInput::parse(t[4]).unwrap_or_else(|| panic!("block {}", t[4]));
                setblock(level, rel(1), &block, t.get(5) == Some(&"strict"))
            }
            "clone" => {
                assert!(rel(1) == rel(4) && rel(1) == rel(7) && t[10] == "replace" && t[11] == "force", "{cmd}");
                clone_self(level, rel(1))
            }
            _ => panic!("command not modelled: {cmd}"),
        }
    }

    /// The level with the build loaded at `origin` on a solid floor one block below it.
    pub fn load(&self, origin: BlockPos) -> Level {
        let mut level = Level::new();
        let floor = BlockInput::parse("stone").unwrap();
        let (mut lo, mut hi) = ((i32::MAX, i32::MAX), (i32::MIN, i32::MIN));
        for c in &self.commands {
            let t: Vec<&str> = c.split_whitespace().collect();
            let x: i32 = t[1].trim_start_matches('~').parse().unwrap_or(0);
            let z: i32 = t[3].trim_start_matches('~').parse().unwrap_or(0);
            lo = (lo.0.min(x), lo.1.min(z));
            hi = (hi.0.max(x), hi.1.max(z));
        }
        for x in lo.0 - 2..=hi.0 + 2 {
            for z in lo.1 - 2..=hi.1 + 2 {
                setblock(&mut level, BlockPos::new(origin.x + x, origin.y - 1, origin.z + z), &floor, true);
            }
        }
        for c in &self.commands {
            Fixture::run_command(&mut level, origin, c);
        }
        level
    }

    pub fn drive(&self, level: &mut Level, origin: BlockPos, name: &str, on: bool) {
        let block = BlockInput::parse(if on { "redstone_block" } else { "air" }).unwrap();
        for &(x, y, z) in &self.inputs[name] {
            setblock(level, BlockPos::new(origin.x + x, origin.y + y, origin.z + z), &block, false);
        }
    }
}
