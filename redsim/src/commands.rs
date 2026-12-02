//! The commands the harness sends (server/commands/SetBlockCommand.java, CloneCommands.java,
//! commands/arguments/blocks/BlockInput.java), for one block each, as Build.to_commands and
//! Rig.drive use them.

use crate::blocks::{self, inventory};
use crate::core::BlockPos;
use crate::nbt::Value;
use crate::level::Level;
use crate::state::BlockState;

/// A parsed block argument: the block's default state plus the properties the command names.
#[derive(Clone, Debug)]
pub struct BlockInput {
    pub state: BlockState,
    pub defined: Vec<(String, String)>,
}

impl BlockInput {
    pub fn parse(s: &str) -> Option<BlockInput> {
        let (name, props) = match s.split_once('[') {
            Some((n, p)) => (n, p.strip_suffix(']')?),
            None => (s, ""),
        };
        let mut state = crate::state::Block::by_name(name.trim())?.default_state();
        let mut defined = Vec::new();
        for kv in props.split(',').filter(|kv| !kv.trim().is_empty()) {
            let (k, v) = kv.split_once('=')?;
            if !state.has(k.trim()) {
                return None;
            }
            state = state.set(k.trim(), v.trim());
            defined.push((k.trim().to_string(), v.trim().to_string()));
        }
        Some(BlockInput { state, defined })
    }

    fn overwrite_with_defined_properties(&self, mut s: BlockState) -> BlockState {
        for (k, v) in &self.defined {
            if s.has(k) {
                s = s.set(k, v);
            }
        }
        s
    }

    /// BlockInput.place (no block-entity NBT yet).
    pub fn place(&self, level: &mut Level, pos: BlockPos, update: i32) -> bool {
        let mut state = if update & 16 != 0 { self.state } else { blocks::update_from_neighbour_shapes(level, self.state, pos) };
        if state.is_air() {
            state = self.state;
        }
        state = self.overwrite_with_defined_properties(state);
        level.set_block_flags(pos, state, update)
    }
}

/// `setblock <pos> <block> [replace|strict]`: false where the command fails.
pub fn setblock(level: &mut Level, pos: BlockPos, block: &BlockInput, strict: bool) -> bool {
    setblock_with(level, pos, block, strict, |_, _| {})
}

/// `setblock` with block-entity NBT: BlockInput.place loads it into the new block entity
/// right after setBlock, before the command's neighbour updates.
pub fn setblock_with(level: &mut Level, pos: BlockPos, block: &BlockInput, strict: bool, load: impl FnOnce(&mut Level, usize)) -> bool {
    let old = level.get_block_state(pos);
    if !block.place(level, pos, 2 | if strict { 816 } else { 256 }) {
        return false;
    }
    if let Some(be) = level.get_block_entity(pos) {
        load(level, be);
    }
    if !strict {
        level.update_neighbours_on_block_set(pos, old);
    }
    true
}

/// The block-entity data `setblock` and `data` load and compare (saveWithoutMetadata).
pub fn be_save(level: &Level, be: usize) -> Option<Value> {
    let e = &level.be_arena[be];
    if let Some(inv) = &e.inv {
        return Some(inventory::save(inv));
    }
    if e.state.is(blocks::kinds().comparator) {
        return Some(Value::Compound(vec![("OutputSignal".into(), Value::Int(e.output))]));
    }
    None
}

/// BlockEntity.loadWithComponents for the data modelled; anything else is an error.
pub fn be_load(level: &mut Level, be: usize, v: &Value) -> Result<(), String> {
    let e = &mut level.be_arena[be];
    if let Some(inv) = &mut e.inv {
        return inventory::load(inv, v);
    }
    if e.state.is(blocks::kinds().comparator) && v.keys().iter().all(|&k| k == "OutputSignal") {
        e.output = v.get("OutputSignal").map_or(Some(0), Value::as_int).ok_or("OutputSignal not a number")?;
        return Ok(());
    }
    Err(format!("block-entity data of {} not modelled", e.state.block().name()))
}

/// `setblock` with block-entity NBT, as BlockInput.place loads it: when the saved data changes,
/// setChanged updates the comparators reading the block, before the command's neighbour updates.
pub fn setblock_nbt(level: &mut Level, pos: BlockPos, block: &BlockInput, strict: bool, nbt: &Value) -> Result<bool, String> {
    let old = level.get_block_state(pos);
    // BlockInput.place: the command succeeds when the block or its saved data changed.
    let mut affected = block.place(level, pos, 2 | if strict { 816 } else { 256 });
    if let Some(be) = level.get_block_entity(pos) {
        let before = be_save(level, be);
        be_load(level, be, nbt)?;
        let after = be_save(level, be);
        if !matches!((&before, &after), (Some(a), Some(b)) if a.same(b)) {
            affected = true;
            inventory::set_changed_be(level, be);
        }
    }
    if !affected {
        return Ok(false);
    }
    if !strict {
        level.update_neighbours_on_block_set(pos, old);
    }
    Ok(true)
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum CloneMode {
    Force,
    Move,
    Normal,
}

/// `clone <from> <to> <dest> [replace|masked] [force|move|normal] [strict]`, CloneCommands.clone
/// in one dimension: the number of blocks set, or None where the command fails. A block entity's
/// data (be_save, a sculk sensor's vibration, a command block's) is copied as its NBT would be,
/// and setChanged runs as the command does.
pub fn clone(level: &mut Level, start: BlockPos, end: BlockPos, dest: BlockPos, masked: bool, mode: CloneMode, strict: bool) -> Option<usize> {
    let (min, max) = (
        BlockPos::new(start.x.min(end.x), start.y.min(end.y), start.z.min(end.z)),
        BlockPos::new(start.x.max(end.x), start.y.max(end.y), start.z.max(end.z)),
    );
    let span = (max.x - min.x, max.y - min.y, max.z - min.z);
    let dmax = BlockPos::new(dest.x + span.0, dest.y + span.1, dest.z + span.2);
    let intersects = !(dmax.x < min.x || dest.x > max.x || dmax.y < min.y || dest.y > max.y || dmax.z < min.z || dest.z > max.z);
    if mode == CloneMode::Normal && intersects {
        return None; // ERROR_OVERLAP
    }
    let offset = (dest.x - min.x, dest.y - min.y, dest.z - min.z);
    struct Info {
        pos: BlockPos,
        state: BlockState,
        previous: BlockState,
        /// saveCustomOnly of the source's block entity: its modelled NBT and a sculk sensor's data.
        saved: Option<(Option<Value>, Option<Box<crate::vibration::Sculk>>)>,
        /// The source's block-entity data the copy loads (saveCustomOnly): a command block's.
        command: Option<crate::blocks::actuator::CommandData>,
    }
    let (mut solid, mut with_be, mut other) = (Vec::new(), Vec::new(), Vec::new());
    let mut clear: std::collections::VecDeque<BlockPos> = std::collections::VecDeque::new();
    for z in min.z..=max.z {
        for y in min.y..=max.y {
            for x in min.x..=max.x {
                let source = BlockPos::new(x, y, z);
                let dpos = BlockPos::new(x + offset.0, y + offset.1, z + offset.2);
                let state = level.get_block_state(source);
                if masked && state.is_air() {
                    continue;
                }
                let command = level.get_block_entity(source).and_then(|be| level.be_arena[be].command);
                let mut info = Info { pos: dpos, state, previous: level.get_block_state(dpos), saved: None, command };
                if let Some(id) = level.get_block_entity(source) {
                    info.saved = Some((be_save(level, id), level.be_arena[id].sculk.clone()));
                    with_be.push(info);
                    clear.push_back(source);
                } else if !state.is_solid_render() && !state.is_collision_shape_full_block() {
                    other.push(info);
                    clear.push_front(source);
                } else {
                    solid.push(info);
                    clear.push_back(source);
                }
            }
        }
    }
    let default_flags = 2 | if strict { 816 } else { 0 };
    let barrier = crate::state::Block::by_name("barrier").unwrap().default_state();
    if mode == CloneMode::Move {
        for &p in &clear {
            level.set_block_flags(p, barrier, default_flags | 816);
        }
        let standard = if strict { default_flags } else { 3 };
        for &p in &clear {
            level.set_block_flags(p, BlockState::AIR, standard);
        }
    }
    let n_be = with_be.len();
    let mut list: Vec<Info> = solid;
    let be_start = list.len();
    list.extend(with_be);
    list.extend(other);
    for info in list.iter().rev() {
        level.set_block_flags(info.pos, barrier, default_flags | 816);
    }
    let mut count = 0;
    for info in &list {
        if level.set_block_flags(info.pos, info.state, default_flags) {
            count += 1;
        }
    }
    for info in &list[be_start..be_start + n_be] {
        if let (Some((data, sculk)), Some(id)) = (&info.saved, level.get_block_entity(info.pos)) {
            if let Some(d) = data {
                be_load(level, id, d).expect("cloned block-entity data");
            }
            level.be_arena[id].sculk = sculk.clone();
            if let Some(data) = info.command {
                crate::blocks::actuator::command_load(level, id, data);
            }
            inventory::set_changed_be(level, id);
        }
        level.set_block_flags(info.pos, info.state, default_flags);
    }
    if !strict {
        for info in list.iter().rev() {
            level.update_neighbours_on_block_set(info.pos, info.previous);
        }
    }
    // copyAreaFrom: pending ticks of the source area are scheduled again at the destination.
    // Onto itself, outside a tick, every copy is still queued at its own (pos, type), so
    // LevelChunkTicks.schedule drops it and nothing changes.
    if (!level.block_ticks.is_empty() || !level.fluid_ticks.is_empty()) && offset != (0, 0, 0) {
        unimplemented!("clone of an area with pending scheduled ticks to another place");
    }
    if count == 0 { None } else { Some(count) }
}

/// `clone <p> <p> <p> replace force`: one block onto itself, as the harness's update pass.
pub fn clone_self(level: &mut Level, pos: BlockPos) -> bool {
    clone(level, pos, pos, pos, false, CloneMode::Force, false).is_some()
}
