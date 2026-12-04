//! RedstoneTorchBlock, RedstoneWallTorchBlock and BaseTorchBlock (world/level/block/), with
//! burnout. RECENT_TOGGLES is keyed by level, so it lives in `Level::torch_toggles`.

use super::kinds;
use super::shape::{face_sturdy, Support};
use crate::core::{BlockPos, Direction};
use crate::level::Level;
use crate::state::BlockState;
use crate::ticks::TickPriority;

fn is_wall(state: BlockState) -> bool {
    state.is(kinds().redstone_wall_torch)
}

pub fn get_signal(state: BlockState, d: Direction) -> i32 {
    let faces_away = if is_wall(state) { state.get_dir("facing") != d } else { d != Direction::Up };
    if faces_away && state.get_bool("lit") { 15 } else { 0 }
}

pub fn get_direct_signal(state: BlockState, d: Direction) -> i32 {
    if d == Direction::Down { get_signal(state, d) } else { 0 }
}

fn has_neighbor_signal(level: &Level, pos: BlockPos, state: BlockState) -> bool {
    if is_wall(state) {
        let o = state.get_dir("facing").opposite();
        level.has_signal(pos.relative(o), o)
    } else {
        level.has_signal(pos.below(), Direction::Down)
    }
}

/// BaseTorchBlock.canSurvive (canSupportCenter: CENTER) and the wall torch's (FULL).
pub(crate) fn can_survive(level: &Level, pos: BlockPos, state: BlockState) -> bool {
    if is_wall(state) {
        let f = state.get_dir("facing");
        let p = pos.relative(f.opposite());
        face_sturdy(level, p, level.get_block_state(p), f, Support::Full)
    } else {
        face_sturdy(level, pos.below(), level.get_block_state(pos.below()), Direction::Up, Support::Center)
    }
}

fn notify_neighbors(level: &mut Level, pos: BlockPos, state: BlockState) {
    for d in Direction::VALUES {
        level.update_neighbors_at(pos.relative(d), state.block());
    }
}

pub fn on_place(level: &mut Level, state: BlockState, pos: BlockPos) {
    notify_neighbors(level, pos, state);
}

pub fn affect_neighbors_after_removal(level: &mut Level, state: BlockState, pos: BlockPos, moved_by_piston: bool) {
    if !moved_by_piston {
        notify_neighbors(level, pos, state);
    }
}

fn toggled_too_frequently(level: &mut Level, pos: BlockPos, add: bool) -> bool {
    if add {
        let t = level.game_time;
        level.torch_toggles.push((pos, t));
    }
    level.torch_toggles.iter().filter(|(p, _)| *p == pos).count() >= 8
}

pub fn tick(level: &mut Level, state: BlockState, pos: BlockPos) {
    let signal = has_neighbor_signal(level, pos, state);
    while level.torch_toggles.first().is_some_and(|&(_, when)| level.game_time - when > 60) {
        level.torch_toggles.remove(0);
    }
    if state.get_bool("lit") {
        if signal {
            level.set_block_and_update(pos, state.set_bool("lit", false));
            if toggled_too_frequently(level, pos, true) {
                let b = level.get_block_state(pos).block();
                level.schedule_tick(pos, b, 160, TickPriority::Normal);
            }
        }
    } else if !signal && !toggled_too_frequently(level, pos, false) {
        level.set_block_and_update(pos, state.set_bool("lit", true));
    }
}

pub fn neighbor_changed(level: &mut Level, state: BlockState, pos: BlockPos) {
    if state.get_bool("lit") == has_neighbor_signal(level, pos, state) && !level.will_tick_this_tick(pos, state.block()) {
        level.schedule_tick(pos, state.block(), 2, TickPriority::Normal);
    }
}

pub fn update_shape(level: &mut Level, state: BlockState, pos: BlockPos, d: Direction) -> BlockState {
    let support = if is_wall(state) { d.opposite() == state.get_dir("facing") } else { d == Direction::Down };
    if support && !can_survive(level, pos, state) { BlockState::AIR } else { state }
}
