//! DiodeBlock and RepeaterBlock (world/level/block/). The comparator, the other diode, arrives
//! with the logic tier; until then it is refused at load, so `is_diode` sees only repeaters.

use super::kinds;
use crate::core::{BlockPos, Direction};
use crate::level::Level;
use crate::state::{Block, BlockState};
use crate::ticks::TickPriority;

fn repeater() -> Block {
    kinds().repeater
}

fn is_diode(state: BlockState) -> bool {
    state.is(kinds().repeater) || state.is(kinds().comparator)
}

fn clockwise(d: Direction) -> Direction {
    match d {
        Direction::North => Direction::East,
        Direction::East => Direction::South,
        Direction::South => Direction::West,
        Direction::West => Direction::North,
        _ => panic!("getClockWise of {d:?}"),
    }
}

/// canSurviveOn: isFaceSturdy(UP, RIGID), read from the FULL table; the two differ only for
/// partial faces.
fn can_survive_on(below: BlockState) -> bool {
    below.is_face_sturdy(Direction::Up)
}

fn can_survive(level: &Level, pos: BlockPos) -> bool {
    can_survive_on(level.get_block_state(pos.below()))
}

fn delay(state: BlockState) -> i32 {
    state.get_int("delay") * 2
}

pub fn get_signal(state: BlockState, d: Direction) -> i32 {
    if state.get_dir("facing") == d && state.get_bool("powered") {
        15
    } else {
        0
    }
}

/// getAlternateSignal with sideInputDiodesOnly (getControlInputSignal).
fn is_locked(level: &Level, pos: BlockPos, state: BlockState) -> bool {
    let f = state.get_dir("facing");
    let side = |d: Direction| {
        let p = pos.relative(d);
        if is_diode(level.get_block_state(p)) { level.get_direct_signal(p, d) } else { 0 }
    };
    side(clockwise(f)).max(side(clockwise(f).opposite())) > 0
}

fn input_signal(level: &Level, pos: BlockPos, state: BlockState) -> i32 {
    let d = state.get_dir("facing");
    let target = pos.relative(d);
    let input = level.get_signal(target, d);
    if input >= 15 {
        return input;
    }
    let ts = level.get_block_state(target);
    input.max(if ts.is(kinds().redstone_wire) { ts.get_int("power") } else { 0 })
}

fn should_prioritize(level: &Level, pos: BlockPos, state: BlockState) -> bool {
    let d = state.get_dir("facing").opposite();
    let opposite = level.get_block_state(pos.relative(d));
    is_diode(opposite) && opposite.get_dir("facing") != d
}

pub fn tick(level: &mut Level, state: BlockState, pos: BlockPos) {
    if is_locked(level, pos, state) {
        return;
    }
    let on = state.get_bool("powered");
    let should = input_signal(level, pos, state) > 0;
    if on && !should {
        level.set_block_flags(pos, state.set_bool("powered", false), 2);
    } else if !on {
        level.set_block_flags(pos, state.set_bool("powered", true), 2);
        if !should {
            level.schedule_tick(pos, repeater(), delay(state), TickPriority::VeryHigh);
        }
    }
}

pub fn neighbor_changed(level: &mut Level, state: BlockState, pos: BlockPos) {
    if !level.get_block_state(pos).is(repeater()) {
        return;
    }
    if can_survive(level, pos) {
        check_tick_on_neighbor(level, pos, state);
    } else {
        level.remove_block(pos, false);
        for d in Direction::VALUES {
            level.update_neighbors_at(pos.relative(d), repeater());
        }
    }
}

fn check_tick_on_neighbor(level: &mut Level, pos: BlockPos, state: BlockState) {
    if is_locked(level, pos, state) {
        return;
    }
    let on = state.get_bool("powered");
    let should = input_signal(level, pos, state) > 0;
    if on != should && !level.will_tick_this_tick(pos, repeater()) {
        let priority = if should_prioritize(level, pos, state) {
            TickPriority::ExtremelyHigh
        } else if on {
            TickPriority::VeryHigh
        } else {
            TickPriority::High
        };
        level.schedule_tick(pos, repeater(), delay(state), priority);
    }
}

pub fn on_place(level: &mut Level, state: BlockState, pos: BlockPos) {
    update_neighbors_in_front(level, pos, state);
}

pub fn affect_neighbors_after_removal(level: &mut Level, state: BlockState, pos: BlockPos, moved_by_piston: bool) {
    if !moved_by_piston {
        update_neighbors_in_front(level, pos, state);
    }
}

fn update_neighbors_in_front(level: &mut Level, pos: BlockPos, state: BlockState) {
    let d = state.get_dir("facing");
    let opposite = pos.relative(d.opposite());
    level.neighbor_changed(opposite, repeater());
    level.update_neighbors_at_except_from_facing(opposite, repeater(), d);
}

pub fn update_shape(level: &mut Level, state: BlockState, pos: BlockPos, d: Direction, neighbor_state: BlockState) -> BlockState {
    if d == Direction::Down && !can_survive_on(neighbor_state) {
        return BlockState::AIR;
    }
    if axis_of(d) != axis_of(state.get_dir("facing")) {
        return state.set_bool("locked", is_locked(level, pos, state));
    }
    state
}

fn axis_of(d: Direction) -> u8 {
    match d {
        Direction::West | Direction::East => 0,
        Direction::Down | Direction::Up => 1,
        Direction::North | Direction::South => 2,
    }
}
