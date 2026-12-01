//! One case of the differential harness (redstone/oracle), run as the server runs it: the
//! placement commands at the case's origin, then per frame the captured box, that tick's
//! inputs and a level tick. The trace has the shape of the harness's server traces, with
//! states as text: frame 0 in full, then [tick, cell, value] for each change; a value is a
//! state with every property in name order, or [state, block entity text] for a moving
//! piston or a comparator (redstone/oracle/driver.py, `canon`).

use crate::commands::{setblock, setblock_with, BlockInput};
use crate::core::BlockPos;
use crate::fixture::Fixture;
use crate::level::Level;
use crate::state::BlockState;
use serde_json::{json, Value};

/// redstone.harness.FLUSH_TICKS: the driver waits this long between clearing and placing.
const FLUSH_TICKS: u32 = 170;
/// The world's surface layer (server.properties generator-settings), up to y = 55.
const FLOOR: &str = "sandstone";
const FLOOR_Y: i32 = 55;
/// redstone/oracle/pack.py REACH: how far from its box a case can leave a block.
const REACH: i32 = 13;

fn text(s: BlockState) -> String {
    let full = s.to_string_full();
    match full.split_once('[') {
        Some((name, props)) => {
            let mut props: Vec<&str> = props.trim_end_matches(']').split(',').collect();
            props.sort();
            format!("{name}[{}]", props.join(","))
        }
        None => full,
    }
}

/// A cell's state and, for a moving piston or a comparator, its block entity as text.
fn cell(level: &Level, p: BlockPos) -> (BlockState, Option<String>) {
    let s = level.get_block_state(p);
    if s.is_air() {
        return (s, None);
    }
    let be = level.block_entities.get(&p).map(|&id| &level.be_arena[id]).filter(|be| !be.removed);
    let be = match (s.block().name(), be) {
        ("moving_piston", Some(be)) => be.piston.map(|d| {
            let m = d.moved_state;
            let moved = if m == m.block().default_state() { m.block().name().to_string() } else { text(m) };
            format!("{moved};{};{};{};{}", (d.progress_o * 2.0).round() as i32, d.extending as u8, d.source as u8, d.direction.data3d())
        }),
        ("comparator", Some(be)) => Some(be.output.to_string()),
        _ => None,
    };
    (s, be)
}

fn value(cell: &(BlockState, Option<String>)) -> Value {
    match &cell.1 {
        Some(be) => json!([text(cell.0), be]),
        None => json!(text(cell.0)),
    }
}

fn ints(v: &Value) -> Vec<i32> {
    v.as_array().expect("a list").iter().map(|n| n.as_i64().expect("an integer") as i32).collect()
}

fn block(state: &str) -> Result<BlockInput, String> {
    let name = state.trim_start_matches("minecraft:");
    match BlockInput::parse(name) {
        Some(b) if b.state.is_air() || crate::blocks::supported(b.state) => Ok(b),
        _ => Err(name.split('[').next().unwrap().to_string()),
    }
}

/// What a placement command loads into its block's entity.
enum Loaded {
    Nothing,
    Output(i32),
    Item(u8),
}

/// A `setblock ~x ~y ~z block[{nbt}] [strict]` of the placement, in its parts. The NBT read is
/// what SimRig reads (py/simrig.py): a comparator's OutputSignal, or one bucket in a
/// dispenser's first slot.
fn placement(command: &str) -> Result<(Vec<&str>, BlockInput, Loaded, bool), String> {
    let t: Vec<&str> = command.splitn(5, ' ').collect();
    let (rest, strict) = match t[4].strip_suffix(" strict") {
        Some(rest) => (rest, true),
        None => (t[4], false),
    };
    let (state, nbt) = match rest.find('{') {
        Some(i) => (&rest[..i], &rest[i..]),
        None => (rest, ""),
    };
    let number = |text: &str| text.strip_prefix("{OutputSignal:").and_then(|v| v.strip_suffix('}')).and_then(|v| v.parse().ok());
    let loaded = match nbt {
        "" => Loaded::Nothing,
        "{Items:[{Slot:0b,id:\"minecraft:water_bucket\",count:1}]}" => Loaded::Item(crate::level::ITEM_WATER_BUCKET),
        "{Items:[{Slot:0b,id:\"minecraft:bucket\",count:1}]}" => Loaded::Item(crate::level::ITEM_BUCKET),
        _ => Loaded::Output(number(nbt).ok_or_else(|| format!("NBT {nbt}"))?),
    };
    Ok((t, block(state)?, loaded, strict))
}

/// The case's trace, or the name of a block the simulator does not port. `case` holds the
/// harness's `origin`, `inputs`, `ticks` and `box`, and under `commands` the text of
/// Build.to_commands for its blocks and placement. With `journal` true the trace also lists,
/// by level tick (-1: the placement), every scheduled tick and block event the level ran.
pub fn run(case: &Value) -> Result<Value, String> {
    let o = ints(&case["origin"]);
    let origin = BlockPos::new(o[0], o[1], o[2]);
    let (lo, hi) = (ints(&case["box"][0]), ints(&case["box"][1]));
    let commands: Vec<&str> = case["commands"].as_array().expect("commands").iter().map(|c| c.as_str().expect("a command")).collect();
    for c in &commands {
        if c.starts_with("setblock ") {
            placement(c)?;
        } else if !c.starts_with("clone ") {
            return Err(c.split(' ').next().unwrap().to_string());
        }
    }
    let mut inputs: Vec<(i64, BlockPos, BlockInput, bool)> = Vec::new();
    for e in case["inputs"].as_array().expect("inputs") {
        let p = BlockPos::new(o[0] + e[1].as_i64().unwrap() as i32, o[1] + e[2].as_i64().unwrap() as i32, o[2] + e[3].as_i64().unwrap() as i32);
        inputs.push((e[0].as_i64().unwrap(), p, block(e[4].as_str().unwrap())?, e[5].as_bool().unwrap_or(false)));
    }

    let mut level = Level::new();
    let floor = BlockInput::parse(FLOOR).unwrap();
    for x in o[0] + lo[0] - REACH..=o[0] + hi[0] + REACH {
        for z in o[2] + lo[2] - REACH..=o[2] + hi[2] + REACH {
            for y in FLOOR_Y - 1..=FLOOR_Y {
                setblock(&mut level, BlockPos::new(x, y, z), &floor, true);
            }
        }
    }
    for _ in 0..FLUSH_TICKS {
        level.tick();
    }
    let journal = case["journal"].as_bool().unwrap_or(false);
    level.journal_on = journal;
    let mut ran = Vec::new();
    for c in &commands {
        if !c.starts_with("setblock ") {
            Fixture::run_command(&mut level, origin, c);
            continue;
        }
        let (t, b, loaded, strict) = placement(c)?;
        let at = |i: usize, o: i32| o + t[i].trim_start_matches('~').parse::<i32>().unwrap_or(0);
        setblock_with(&mut level, BlockPos::new(at(1, o[0]), at(2, o[1]), at(3, o[2])), &b, strict, |level, be| match loaded {
            Loaded::Nothing => {}
            Loaded::Output(v) => level.be_arena[be].output = v,
            Loaded::Item(v) => level.be_arena[be].item = v,
        });
    }
    if journal {
        ran.push(json!([-1, std::mem::take(&mut level.journal)]));
    }

    // pack.cells: y, then z, then x.
    let mut cells = Vec::new();
    for y in lo[1]..=hi[1] {
        for z in lo[2]..=hi[2] {
            for x in lo[0]..=hi[0] {
                cells.push(BlockPos::new(o[0] + x, o[1] + y, o[2] + z));
            }
        }
    }
    let ticks = case["ticks"].as_i64().expect("ticks");
    let mut now: Vec<(BlockState, Option<String>)> = Vec::new();
    let mut first = Vec::new();
    let mut changes = Vec::new();
    for k in 0..=ticks {
        let frame: Vec<(BlockState, Option<String>)> = cells.iter().map(|&p| cell(&level, p)).collect();
        if k == 0 {
            first = frame.iter().map(value).collect();
        } else {
            for (i, v) in frame.iter().enumerate() {
                if *v != now[i] {
                    changes.push(json!([k, i, value(v)]));
                }
            }
        }
        now = frame;
        for (tick, p, b, strict) in &inputs {
            if *tick == k {
                setblock(&mut level, *p, b, *strict);
            }
        }
        level.tick();
        if journal {
            ran.push(json!([k, std::mem::take(&mut level.journal)]));
        }
    }
    if journal {
        return Ok(json!({"first": first, "changes": changes, "journal": ran}));
    }
    Ok(json!({"first": first, "changes": changes}))
}
