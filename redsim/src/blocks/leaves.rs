//! LeavesBlock, TrapDoorBlock, RedstoneLampBlock and NoteBlock (world/level/block/). Waterlogged states are refused at load
//! (no fluids), so their fluid ticks never arise.

use super::{kind, Kind};
use crate::core::{BlockPos, Direction};
use crate::level::Level;
use crate::state::BlockState;
use crate::ticks::TickPriority;

/// The jar's PREVENTS_NEARBY_LEAF_DECAY block tag, resolved (logs, wood and stems). They have
/// no redstone behaviour of their own.
pub const LEAF_DECAY_PREVENTERS: &[&str] = &[
    "dark_oak_log",
    "dark_oak_wood",
    "stripped_dark_oak_log",
    "stripped_dark_oak_wood",
    "pale_oak_log",
    "pale_oak_wood",
    "stripped_pale_oak_log",
    "stripped_pale_oak_wood",
    "oak_log",
    "oak_wood",
    "stripped_oak_log",
    "stripped_oak_wood",
    "acacia_log",
    "acacia_wood",
    "stripped_acacia_log",
    "stripped_acacia_wood",
    "birch_log",
    "birch_wood",
    "stripped_birch_log",
    "stripped_birch_wood",
    "jungle_log",
    "jungle_wood",
    "stripped_jungle_log",
    "stripped_jungle_wood",
    "spruce_log",
    "spruce_wood",
    "stripped_spruce_log",
    "stripped_spruce_wood",
    "mangrove_log",
    "mangrove_wood",
    "stripped_mangrove_log",
    "stripped_mangrove_wood",
    "cherry_log",
    "cherry_wood",
    "stripped_cherry_log",
    "stripped_cherry_wood",
    "poplar_log",
    "poplar_wood",
    "stripped_poplar_log",
    "stripped_poplar_wood",
    "crimson_stem",
    "stripped_crimson_stem",
    "crimson_hyphae",
    "stripped_crimson_hyphae",
    "warped_stem",
    "stripped_warped_stem",
    "warped_hyphae",
    "stripped_warped_hyphae",
];

/// getDistanceAt.
fn distance_at(state: BlockState) -> i32 {
    match kind(state) {
        Kind::Log => 0,
        Kind::Leaves => state.get_int("distance"),
        _ => 7,
    }
}

pub fn leaves_update_shape(level: &mut Level, state: BlockState, pos: BlockPos, neighbor_state: BlockState) -> BlockState {
    let from_neighbor = distance_at(neighbor_state) + 1;
    if from_neighbor != 1 || state.get_int("distance") != from_neighbor {
        level.schedule_tick(pos, state.block(), 1, TickPriority::Normal);
    }
    state
}

pub fn leaves_tick(level: &mut Level, state: BlockState, pos: BlockPos) {
    let mut d = 7;
    for dir in Direction::VALUES {
        d = d.min(distance_at(level.get_block_state(pos.relative(dir))) + 1);
        if d == 1 {
            break;
        }
    }
    level.set_block_and_update(pos, state.set_int("distance", d));
}

pub fn trapdoor_neighbor_changed(level: &mut Level, state: BlockState, pos: BlockPos) {
    let signal = level.has_neighbor_signal(pos);
    if signal != state.get_bool("powered") {
        let mut s = state;
        if s.get_bool("open") != signal {
            s = s.set_bool("open", signal);
            crate::vibration::game_event(level, if signal { crate::vibration::Ev::BlockOpen } else { crate::vibration::Ev::BlockClose }, pos, None);
        }
        level.set_block_flags(pos, s.set_bool("powered", signal), 2);
        super::liquid::schedule_if_waterlogged(level, s, pos);
    }
}

/// RedstoneLampBlock.neighborChanged.
pub fn lamp_neighbor_changed(level: &mut Level, state: BlockState, pos: BlockPos) {
    let lit = state.get_bool("lit");
    if lit != level.has_neighbor_signal(pos) {
        if lit {
            level.schedule_tick(pos, state.block(), 4, TickPriority::Normal);
        } else {
            level.set_block_flags(pos, state.set_bool("lit", true), 2);
        }
    }
}

pub fn lamp_tick(level: &mut Level, state: BlockState, pos: BlockPos) {
    if state.get_bool("lit") && !level.has_neighbor_signal(pos) {
        level.set_block_flags(pos, state.set_bool("lit", false), 2);
    }
}

/// NoteBlock.setInstrument.
fn note_instrument(level: &Level, pos: BlockPos, state: BlockState) -> BlockState {
    let above = level.get_block_state(pos.above()).instrument();
    if above.1 {
        return state.set("instrument", above.0);
    }
    let below = level.get_block_state(pos.below()).instrument();
    state.set("instrument", if below.1 { "harp" } else { below.0 })
}

pub fn note_update_shape(level: &mut Level, state: BlockState, pos: BlockPos, d: Direction) -> BlockState {
    if matches!(d, Direction::Up | Direction::Down) { note_instrument(level, pos, state) } else { state }
}

/// NoteBlock.neighborChanged; its block event only plays a sound.
pub fn note_neighbor_changed(level: &mut Level, state: BlockState, pos: BlockPos) {
    let signal = level.has_neighbor_signal(pos);
    if signal != state.get_bool("powered") {
        if signal {
            if crate::state::instrument_works_above(state.get("instrument").unwrap()) || level.get_block_state(pos.above()).is_air() {
                level.block_event(pos, state.block(), 0, 0);
                crate::vibration::game_event(level, crate::vibration::Ev::NoteBlockPlay, pos, None);
            }
        }
        level.set_block_and_update(pos, state.set_bool("powered", signal));
    }
}
