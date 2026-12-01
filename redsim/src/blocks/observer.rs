//! ObserverBlock (world/level/block/ObserverBlock.java).

use super::kinds;
use crate::core::{BlockPos, Direction};
use crate::level::Level;
use crate::state::{Block, BlockState};
use crate::ticks::TickPriority;

fn observer() -> Block {
    kinds().observer
}

pub fn get_signal(state: BlockState, d: Direction) -> i32 {
    if state.get_dir("facing") == d && state.get_bool("powered") {
        15
    } else {
        0
    }
}

pub fn tick(level: &mut Level, state: BlockState, pos: BlockPos) {
    if state.get_bool("powered") {
        level.set_block_flags(pos, state.set_bool("powered", false), 2);
    } else {
        level.set_block_flags(pos, state.set_bool("powered", true), 2);
        level.schedule_tick(pos, observer(), 2, TickPriority::Normal);
    }
    update_neighbors_in_front(level, pos, state);
}

pub fn update_shape(level: &mut Level, state: BlockState, pos: BlockPos, d: Direction) -> BlockState {
    if state.get_dir("facing") == d && !state.get_bool("powered") && !level.has_scheduled_tick(pos, observer()) {
        level.schedule_tick(pos, observer(), 2, TickPriority::Normal);
    }
    state
}

fn update_neighbors_in_front(level: &mut Level, pos: BlockPos, state: BlockState) {
    let d = state.get_dir("facing");
    let opposite = pos.relative(d.opposite());
    level.neighbor_changed(opposite, observer());
    level.update_neighbors_at_except_from_facing(opposite, observer(), d);
}

pub fn on_place(level: &mut Level, state: BlockState, pos: BlockPos, old: BlockState) {
    if !state.is(old.block()) && state.get_bool("powered") && !level.has_scheduled_tick(pos, observer()) {
        let new_state = state.set_bool("powered", false);
        level.set_block_flags(pos, new_state, 18);
        update_neighbors_in_front(level, pos, new_state);
    }
}

pub fn affect_neighbors_after_removal(level: &mut Level, state: BlockState, pos: BlockPos) {
    if state.get_bool("powered") && level.has_scheduled_tick(pos, observer()) {
        update_neighbors_in_front(level, pos, state.set_bool("powered", false));
    }
}
