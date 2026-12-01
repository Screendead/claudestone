//! DiodeBlock, RepeaterBlock and ComparatorBlock (world/level/block/). Analog reads go to
//! container.rs; item frames are entities, refused at load.

use super::kinds;
use crate::core::{BlockPos, Direction};
use crate::level::Level;
use crate::state::BlockState;
use crate::ticks::TickPriority;

fn is_comparator(state: BlockState) -> bool {
    state.is(kinds().comparator)
}

/// ComparatorBlockEntity.getOutputSignal through Level.getBlockEntity, or 0.
fn comparator_output(level: &Level, pos: BlockPos) -> i32 {
    match level.block_entities.get(&pos) {
        Some(&id) if !level.be_arena[id].removed => level.be_arena[id].output,
        _ => 0,
    }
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

/// canSurviveOn: isFaceSturdy(UP, RIGID).
fn can_survive_on(level: &Level, below_pos: BlockPos, below: BlockState) -> bool {
    super::shape::face_sturdy(level, below_pos, below, Direction::Up, super::shape::Support::Rigid)
}

fn can_survive(level: &Level, pos: BlockPos) -> bool {
    can_survive_on(level, pos.below(), level.get_block_state(pos.below()))
}

fn delay(state: BlockState) -> i32 {
    if is_comparator(state) { 2 } else { state.get_int("delay") * 2 }
}

pub fn get_signal(level: &Level, state: BlockState, pos: BlockPos, d: Direction) -> i32 {
    if state.get_dir("facing") != d || !state.get_bool("powered") {
        0
    } else if is_comparator(state) {
        comparator_output(level, pos)
    } else {
        15
    }
}

/// getAlternateSignal (getControlInputSignal); the repeater reads side diodes only.
fn alternate_signal(level: &Level, pos: BlockPos, state: BlockState) -> i32 {
    let f = state.get_dir("facing");
    let diodes_only = !is_comparator(state);
    let side = |d: Direction| {
        let p = pos.relative(d);
        let s = level.get_block_state(p);
        if diodes_only {
            if is_diode(s) { level.get_direct_signal(p, d) } else { 0 }
        } else if s.is(kinds().redstone_block) {
            15
        } else if s.is(kinds().redstone_wire) {
            s.get_int("power")
        } else if s.is_signal_source() {
            level.get_direct_signal(p, d)
        } else {
            0
        }
    };
    side(clockwise(f)).max(side(clockwise(f).opposite()))
}

fn is_locked(level: &Level, pos: BlockPos, state: BlockState) -> bool {
    !is_comparator(state) && alternate_signal(level, pos, state) > 0
}

fn diode_input_signal(level: &Level, pos: BlockPos, state: BlockState) -> i32 {
    let d = state.get_dir("facing");
    let target = pos.relative(d);
    let input = level.get_signal(target, d);
    if input >= 15 {
        return input;
    }
    let ts = level.get_block_state(target);
    input.max(if ts.is(kinds().redstone_wire) { ts.get_int("power") } else { 0 })
}

fn input_signal(level: &Level, pos: BlockPos, state: BlockState) -> i32 {
    let result = diode_input_signal(level, pos, state);
    if !is_comparator(state) {
        return result;
    }
    let d = state.get_dir("facing");
    let target = pos.relative(d);
    let ts = level.get_block_state(target);
    if ts.has_analog_output_signal() {
        return super::container::analog_output(level, ts, target, d.opposite());
    } else if result < 15 && super::is_redstone_conductor(level, ts, target) {
        // Item frames are entities, which are refused at load.
        let behind_pos = target.relative(d);
        let behind = level.get_block_state(behind_pos);
        if behind.has_analog_output_signal() {
            return super::container::analog_output(level, behind, behind_pos, d.opposite());
        }
    }
    result
}

fn should_turn_on(level: &Level, pos: BlockPos, state: BlockState) -> bool {
    let input = input_signal(level, pos, state);
    if !is_comparator(state) {
        return input > 0;
    }
    if input == 0 {
        return false;
    }
    let side = alternate_signal(level, pos, state);
    input > side || (input == side && state.get("mode") == Some("compare"))
}

fn calculate_output_signal(level: &Level, pos: BlockPos, state: BlockState) -> i32 {
    let input = input_signal(level, pos, state);
    if input == 0 {
        return 0;
    }
    let side = alternate_signal(level, pos, state);
    if side > input {
        0
    } else if state.get("mode") == Some("subtract") {
        input - side
    } else {
        input
    }
}

fn refresh_output_state(level: &mut Level, pos: BlockPos, state: BlockState) {
    let out = calculate_output_signal(level, pos, state);
    let mut old = 0;
    if let Some(id) = level.get_block_entity(pos) {
        old = level.be_arena[id].output;
        level.be_arena[id].output = out;
    }
    if old != out || state.get("mode") == Some("compare") {
        let source_on = should_turn_on(level, pos, state);
        let is_on = state.get_bool("powered");
        if is_on && !source_on {
            level.set_block_flags(pos, state.set_bool("powered", false), 2);
        } else if !is_on && source_on {
            level.set_block_flags(pos, state.set_bool("powered", true), 2);
        }
        update_neighbors_in_front(level, pos, state);
    }
}

fn should_prioritize(level: &Level, pos: BlockPos, state: BlockState) -> bool {
    let d = state.get_dir("facing").opposite();
    let opposite = level.get_block_state(pos.relative(d));
    is_diode(opposite) && opposite.get_dir("facing") != d
}

pub fn tick(level: &mut Level, state: BlockState, pos: BlockPos) {
    if is_comparator(state) {
        refresh_output_state(level, pos, state);
        return;
    }
    if is_locked(level, pos, state) {
        return;
    }
    let on = state.get_bool("powered");
    let should = should_turn_on(level, pos, state);
    if on && !should {
        level.set_block_flags(pos, state.set_bool("powered", false), 2);
    } else if !on {
        level.set_block_flags(pos, state.set_bool("powered", true), 2);
        if !should {
            level.schedule_tick(pos, state.block(), delay(state), TickPriority::VeryHigh);
        }
    }
}

pub fn neighbor_changed(level: &mut Level, state: BlockState, pos: BlockPos) {
    let block = state.block();
    if !level.get_block_state(pos).is(block) {
        return;
    }
    if can_survive(level, pos) {
        check_tick_on_neighbor(level, pos, state);
    } else {
        level.remove_block(pos, false);
        for d in Direction::VALUES {
            level.update_neighbors_at(pos.relative(d), block);
        }
    }
}

fn check_tick_on_neighbor(level: &mut Level, pos: BlockPos, state: BlockState) {
    let block = state.block();
    if is_comparator(state) {
        if !level.will_tick_this_tick(pos, block) {
            let out = calculate_output_signal(level, pos, state);
            let old = match level.get_block_entity(pos) {
                Some(id) => level.be_arena[id].output,
                None => 0,
            };
            if out != old || state.get_bool("powered") != should_turn_on(level, pos, state) {
                let priority = if should_prioritize(level, pos, state) { TickPriority::High } else { TickPriority::Normal };
                level.schedule_tick(pos, block, 2, priority);
            }
        }
        return;
    }
    if is_locked(level, pos, state) {
        return;
    }
    let on = state.get_bool("powered");
    let should = should_turn_on(level, pos, state);
    if on != should && !level.will_tick_this_tick(pos, block) {
        let priority = if should_prioritize(level, pos, state) {
            TickPriority::ExtremelyHigh
        } else if on {
            TickPriority::VeryHigh
        } else {
            TickPriority::High
        };
        level.schedule_tick(pos, block, delay(state), priority);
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
    level.neighbor_changed(opposite, state.block());
    level.update_neighbors_at_except_from_facing(opposite, state.block(), d);
}

pub fn update_shape(level: &mut Level, state: BlockState, pos: BlockPos, d: Direction, neighbor_state: BlockState) -> BlockState {
    if d == Direction::Down && !can_survive_on(level, pos.below(), neighbor_state) {
        return BlockState::AIR;
    }
    if !is_comparator(state) && axis_of(d) != axis_of(state.get_dir("facing")) {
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
