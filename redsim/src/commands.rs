//! The commands the harness sends (server/commands/SetBlockCommand.java, CloneCommands.java,
//! commands/arguments/blocks/BlockInput.java), for one block each, as Build.to_commands and
//! Rig.drive use them.

use crate::blocks;
use crate::core::BlockPos;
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
    let old = level.get_block_state(pos);
    if !block.place(level, pos, 2 | if strict { 816 } else { 256 }) {
        return false;
    }
    if !strict {
        level.update_neighbours_on_block_set(pos, old);
    }
    true
}

/// `clone <p> <p> <p> replace force`: one block onto itself, as the harness's update pass.
pub fn clone_self(level: &mut Level, pos: BlockPos) -> bool {
    let state = level.get_block_state(pos);
    let barrier = crate::state::Block::by_name("barrier").unwrap().default_state();
    let previous = state;
    let flags = 2;
    level.set_block_flags(pos, barrier, flags | 816);
    let count = level.set_block_flags(pos, state, flags);
    if state.has_block_entity() {
        level.set_block_flags(pos, state, flags);
    }
    level.update_neighbours_on_block_set(pos, previous);
    // copyAreaFrom re-schedules the area's pending ticks onto themselves: the dedupe drops them.
    count
}
