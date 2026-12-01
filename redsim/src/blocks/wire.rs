//! RedstoneWireBlock with the legacy DefaultRedstoneWireEvaluator (world/level/block/
//! RedstoneWireBlock.java, world/level/redstone/DefaultRedstoneWireEvaluator.java,
//! RedstoneWireEvaluator.java). redstone_experiments is off, so the experimental evaluator and
//! Orientation never run.

use super::{kinds, should_redstone_wire_connect_to};
use crate::core::{BlockPos, Direction};
use crate::javahash::JavaHashSet;
use crate::level::Level;
use crate::state::{Block, BlockState};

fn side_prop(d: Direction) -> &'static str {
    match d {
        Direction::North => "north",
        Direction::East => "east",
        Direction::South => "south",
        Direction::West => "west",
        _ => unreachable!(),
    }
}

/// RedstoneSide: "up", "side" or "none".
fn connected(v: &str) -> bool {
    v != "none"
}

fn side(state: BlockState, d: Direction) -> &'static str {
    state.get(side_prop(d)).unwrap()
}

fn wire() -> Block {
    kinds().redstone_wire
}

fn cross_state() -> BlockState {
    let mut s = wire().default_state();
    for d in Direction::HORIZONTAL {
        s = s.set(side_prop(d), "side");
    }
    s
}

fn is_cross(s: BlockState) -> bool {
    Direction::HORIZONTAL.iter().all(|&d| connected(side(s, d)))
}

fn is_dot(s: BlockState) -> bool {
    !Direction::HORIZONTAL.iter().any(|&d| connected(side(s, d)))
}

fn get_connection_state(level: &Level, state: BlockState, pos: BlockPos) -> BlockState {
    let was_dot = is_dot(state);
    let mut state = get_missing_connections(level, wire().default_state().set_int("power", state.get_int("power")), pos);
    if was_dot && is_dot(state) {
        return state;
    }
    let north = connected(side(state, Direction::North));
    let south = connected(side(state, Direction::South));
    let east = connected(side(state, Direction::East));
    let west = connected(side(state, Direction::West));
    let north_south_empty = !north && !south;
    let east_west_empty = !east && !west;
    if !west && north_south_empty {
        state = state.set("west", "side");
    }
    if !east && north_south_empty {
        state = state.set("east", "side");
    }
    if !north && east_west_empty {
        state = state.set("north", "side");
    }
    if !south && east_west_empty {
        state = state.set("south", "side");
    }
    state
}

fn get_missing_connections(level: &Level, mut state: BlockState, pos: BlockPos) -> BlockState {
    let above = pos.above();
    let can_connect_up = !super::is_redstone_conductor(level, level.get_block_state(above), above);
    for d in Direction::HORIZONTAL {
        if !connected(side(state, d)) {
            let c = get_connecting_side_up(level, pos, d, can_connect_up);
            state = state.set(side_prop(d), c);
        }
    }
    state
}

pub fn update_shape(level: &mut Level, state: BlockState, pos: BlockPos, d: Direction, neighbor_pos: BlockPos, neighbor_state: BlockState) -> BlockState {
    if d == Direction::Down {
        return if !can_survive_on(level, neighbor_pos, neighbor_state) { BlockState::AIR } else { state };
    }
    if d == Direction::Up {
        return get_connection_state(level, state, pos);
    }
    let c = get_connecting_side(level, pos, d);
    if connected(c) == connected(side(state, d)) && !is_cross(state) {
        state.set(side_prop(d), c)
    } else {
        get_connection_state(level, cross_state().set_int("power", state.get_int("power")).set(side_prop(d), c), pos)
    }
}

pub fn update_indirect_neighbour_shapes(level: &mut Level, state: BlockState, pos: BlockPos, flags: i32, limit: i32) {
    for d in Direction::HORIZONTAL {
        let value = side(state, d);
        let mut bp = pos.relative(d);
        if connected(value) && !level.get_block_state(bp).is(wire()) {
            bp = bp.relative(Direction::Down);
            if level.get_block_state(bp).is(wire()) {
                let np = bp.relative(d.opposite());
                let ns = level.get_block_state(np);
                level.neighbor_shape_changed(d.opposite(), bp, np, ns, flags, limit);
            }
            bp = pos.relative(d).relative(Direction::Up);
            if level.get_block_state(bp).is(wire()) {
                let np = bp.relative(d.opposite());
                let ns = level.get_block_state(np);
                level.neighbor_shape_changed(d.opposite(), bp, np, ns, flags, limit);
            }
        }
    }
}

fn get_connecting_side(level: &Level, pos: BlockPos, d: Direction) -> &'static str {
    let above = pos.above();
    get_connecting_side_up(level, pos, d, !super::is_redstone_conductor(level, level.get_block_state(above), above))
}

fn get_connecting_side_up(level: &Level, pos: BlockPos, d: Direction, can_connect_up: bool) -> &'static str {
    let rp = pos.relative(d);
    let rs = level.get_block_state(rp);
    if can_connect_up {
        let placeable_above = kinds().trapdoors.contains(&rs.block()) || can_survive_on(level, rp, rs);
        if placeable_above && should_connect_to(level, rp.above(), None) {
            if super::shape::face_sturdy(level, rp, rs, d.opposite(), super::shape::Support::Full) {
                return "up";
            }
            return "side";
        }
    }
    if !should_connect_to_state(rs, Some(d)) && (super::is_redstone_conductor(level, rs, rp) || !should_connect_to(level, rp.below(), None)) {
        "none"
    } else {
        "side"
    }
}

pub fn can_survive(level: &Level, pos: BlockPos) -> bool {
    let below = pos.below();
    can_survive_on(level, below, level.get_block_state(below))
}

fn can_survive_on(level: &Level, pos: BlockPos, state: BlockState) -> bool {
    super::shape::face_sturdy(level, pos, state, Direction::Up, super::shape::Support::Full) || state.is(kinds().hopper)
}

fn should_connect_to(level: &Level, pos: BlockPos, d: Option<Direction>) -> bool {
    should_connect_to_state(level.get_block_state(pos), d)
}

fn should_connect_to_state(state: BlockState, d: Option<Direction>) -> bool {
    should_redstone_wire_connect_to(state, d)
}

/// RedstoneWireBlock.updatePowerStrength -> DefaultRedstoneWireEvaluator.updatePowerStrength.
fn update_power_strength(level: &mut Level, pos: BlockPos, state: BlockState) {
    let target = calculate_target_strength(level, pos);
    if state.get_int("power") != target {
        if level.get_block_state(pos) == state {
            level.set_block_flags(pos, state.set_int("power", target), 2);
        }
        let mut to_update = JavaHashSet::new();
        to_update.insert(pos);
        for d in Direction::VALUES {
            to_update.insert(pos.relative(d));
        }
        let order: Vec<BlockPos> = to_update.iter().copied().collect();
        level.note(|| format!("# wire {} {} {} power {} to {}", pos.x, pos.y, pos.z, state.get_int("power"), target));
        for p in order {
            level.update_neighbors_at(p, wire());
        }
    }
}

fn calculate_target_strength(level: &mut Level, pos: BlockPos) -> i32 {
    let block_signal = get_block_signal(level, pos);
    if block_signal == 15 { block_signal } else { block_signal.max(get_incoming_wire_signal(level, pos)) }
}

pub fn get_block_signal(level: &mut Level, pos: BlockPos) -> i32 {
    level.should_signal = false;
    let s = level.get_best_neighbor_signal(pos);
    level.should_signal = true;
    s
}

fn get_wire_signal(state: BlockState) -> i32 {
    if state.is(wire()) { state.get_int("power") } else { 0 }
}

fn get_incoming_wire_signal(level: &Level, pos: BlockPos) -> i32 {
    let mut w = 0;
    for d in Direction::HORIZONTAL {
        let np = pos.relative(d);
        let ns = level.get_block_state(np);
        w = w.max(get_wire_signal(ns));
        let above = pos.above();
        if super::is_redstone_conductor(level, ns, np) && !super::is_redstone_conductor(level, level.get_block_state(above), above) {
            w = w.max(get_wire_signal(level.get_block_state(np.above())));
        } else if !super::is_redstone_conductor(level, ns, np) {
            w = w.max(get_wire_signal(level.get_block_state(np.below())));
        }
    }
    (w - 1).max(0)
}

fn check_corner_change_at(level: &mut Level, pos: BlockPos) {
    if level.get_block_state(pos).is(wire()) {
        level.update_neighbors_at(pos, wire());
        for d in Direction::VALUES {
            level.update_neighbors_at(pos.relative(d), wire());
        }
    }
}

pub fn on_place(level: &mut Level, state: BlockState, pos: BlockPos, old: BlockState, _moved: bool) {
    if !old.is(state.block()) {
        update_power_strength(level, pos, state);
        for d in Direction::VERTICAL {
            level.update_neighbors_at(pos.relative(d), wire());
        }
        update_neighbors_of_neighboring_wires(level, pos);
    }
}

pub fn affect_neighbors_after_removal(level: &mut Level, state: BlockState, pos: BlockPos, moved_by_piston: bool) {
    if !moved_by_piston {
        for d in Direction::VALUES {
            level.update_neighbors_at(pos.relative(d), wire());
        }
        update_power_strength(level, pos, state);
        update_neighbors_of_neighboring_wires(level, pos);
    }
}

fn update_neighbors_of_neighboring_wires(level: &mut Level, pos: BlockPos) {
    for d in Direction::HORIZONTAL {
        check_corner_change_at(level, pos.relative(d));
    }
    for d in Direction::HORIZONTAL {
        let t = pos.relative(d);
        if super::is_redstone_conductor(level, level.get_block_state(t), t) {
            check_corner_change_at(level, t.above());
        } else {
            check_corner_change_at(level, t.below());
        }
    }
}

pub fn neighbor_changed(level: &mut Level, state: BlockState, pos: BlockPos, _block: Block, _moved: bool) {
    if can_survive(level, pos) {
        update_power_strength(level, pos, state);
    } else {
        // dropResources spawns an item entity (out of scope); the block is removed as in the game.
        level.remove_block(pos, false);
    }
}

pub fn get_direct_signal(level: &Level, state: BlockState, pos: BlockPos, d: Direction) -> i32 {
    if !level.should_signal { 0 } else { get_signal(level, state, pos, d) }
}

pub fn get_signal(level: &Level, state: BlockState, pos: BlockPos, d: Direction) -> i32 {
    if level.should_signal && d != Direction::Down {
        let power = state.get_int("power");
        if power == 0 {
            0
        } else if d != Direction::Up && !connected(side(get_connection_state(level, state, pos), d.opposite())) {
            0
        } else {
            power
        }
    } else {
        0
    }
}
