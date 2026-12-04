//! Power sources and player inputs, block side: LeverBlock, ButtonBlock (through
//! FaceAttachedHorizontalDirectionalBlock), BasePressurePlateBlock with PressurePlateBlock and
//! WeightedPressurePlateBlock, TargetBlock, LightningRodBlock, TripWireHookBlock and TripWireBlock.
//!
//! No entities exist here, so every entity query (arrows on a button, mobs on a plate, anything in
//! a string) finds none. Of the game events, only the hook's reach a block here (a sculk
//! sensor): the lever's, button's, plate's, target's and rod's come from players and entities.

use super::kinds;
use super::shape::{face_sturdy, Support};
use crate::core::{BlockPos, Direction};
use crate::level::Level;
use crate::state::{Block, BlockState};
use crate::ticks::TickPriority;

// --- FaceAttachedHorizontalDirectionalBlock: levers and buttons ---

/// getConnectedDirection: from the block toward its face, the opposite of the support's side.
fn connected(state: BlockState) -> Direction {
    match state.get("face") {
        Some("ceiling") => Direction::Down,
        Some("floor") => Direction::Up,
        _ => state.get_dir("facing"),
    }
}

/// FaceAttachedHorizontalDirectionalBlock.canSurvive (canAttach, FULL).
pub(crate) fn attached_can_survive(level: &Level, pos: BlockPos, state: BlockState) -> bool {
    let d = connected(state).opposite();
    let p = pos.relative(d);
    face_sturdy(level, p, level.get_block_state(p), d.opposite(), Support::Full)
}

pub fn attached_update_shape(level: &Level, state: BlockState, pos: BlockPos, d: Direction) -> BlockState {
    if connected(state).opposite() == d && !attached_can_survive(level, pos, state) { BlockState::AIR } else { state }
}

/// LeverBlock/ButtonBlock.updateNeighbours: the block's own neighbours, then the support's.
fn attached_update_neighbours(level: &mut Level, state: BlockState, pos: BlockPos) {
    let front = connected(state).opposite();
    level.update_neighbors_at(pos, state.block());
    level.update_neighbors_at(pos.relative(front), state.block());
}

pub fn attached_get_signal(state: BlockState) -> i32 {
    if state.get_bool("powered") { 15 } else { 0 }
}

pub fn attached_get_direct_signal(state: BlockState, d: Direction) -> i32 {
    if state.get_bool("powered") && connected(state) == d { 15 } else { 0 }
}

pub fn attached_affect_neighbors_after_removal(level: &mut Level, state: BlockState, pos: BlockPos, moved_by_piston: bool) {
    if !moved_by_piston && state.get_bool("powered") {
        attached_update_neighbours(level, state, pos);
    }
}


/// ButtonBlock.tick: checkPressed, with no arrow in the button.
pub fn button_tick(level: &mut Level, state: BlockState, pos: BlockPos) {
    if state.get_bool("powered") {
        level.set_block_and_update(pos, state.set_bool("powered", false));
        attached_update_neighbours(level, state, pos);
    }
}

// --- BasePressurePlateBlock ---

pub fn plate_signal(state: BlockState) -> i32 {
    match state.get("power") {
        Some(p) => p.parse().unwrap(),
        None => {
            if state.get_bool("powered") {
                15
            } else {
                0
            }
        }
    }
}

fn plate_with_signal(state: BlockState, signal: i32) -> BlockState {
    if state.has("power") { state.set_int("power", signal) } else { state.set_bool("powered", signal > 0) }
}

pub fn plate_get_direct_signal(state: BlockState, d: Direction) -> i32 {
    if d == Direction::Up { plate_signal(state) } else { 0 }
}

/// canSurvive: canSupportRigidBlock or canSupportCenter(UP) below.
pub fn plate_update_shape(level: &Level, state: BlockState, pos: BlockPos, d: Direction) -> BlockState {
    if d != Direction::Down {
        return state;
    }
    let below = pos.below();
    let bs = level.get_block_state(below);
    if face_sturdy(level, below, bs, Direction::Up, Support::Rigid) || face_sturdy(level, below, bs, Direction::Up, Support::Center) {
        state
    } else {
        BlockState::AIR
    }
}

fn plate_update_neighbours(level: &mut Level, block: Block, pos: BlockPos) {
    level.update_neighbors_at(pos, block);
    level.update_neighbors_at(pos.below(), block);
}

/// BasePressurePlateBlock.tick: checkPressed with no entity on the plate.
pub fn plate_tick(level: &mut Level, state: BlockState, pos: BlockPos) {
    if plate_signal(state) > 0 {
        level.set_block_flags(pos, plate_with_signal(state, 0), 2);
        plate_update_neighbours(level, state.block(), pos);
    }
}

pub fn plate_affect_neighbors_after_removal(level: &mut Level, state: BlockState, pos: BlockPos, moved_by_piston: bool) {
    if !moved_by_piston && plate_signal(state) > 0 {
        plate_update_neighbours(level, state.block(), pos);
    }
}

// --- TargetBlock ---

pub fn target_tick(level: &mut Level, state: BlockState, pos: BlockPos) {
    if state.get_int("power") != 0 {
        level.set_block_and_update(pos, state.set_int("power", 0));
    }
}

pub fn target_on_place(level: &mut Level, state: BlockState, pos: BlockPos, old: BlockState) {
    if !state.is(old.block()) && state.get_int("power") > 0 && !level.has_scheduled_tick(pos, state.block()) {
        level.set_block_flags(pos, state.set_int("power", 0), 18);
    }
}

// --- LightningRodBlock (the waxed rods, and the oxidized one, which never ages) ---

pub fn rod_get_signal(state: BlockState) -> i32 {
    if state.get_bool("powered") { 15 } else { 0 }
}

pub fn rod_get_direct_signal(state: BlockState, d: Direction) -> i32 {
    if state.get_bool("powered") && state.get_dir("facing") == d { 15 } else { 0 }
}

/// LightningRodBlock.updateNeighbours: only the neighbours of the block behind it.
fn rod_update_neighbours(level: &mut Level, state: BlockState, pos: BlockPos) {
    level.update_neighbors_at(pos.relative(state.get_dir("facing").opposite()), state.block());
}

pub fn rod_tick(level: &mut Level, state: BlockState, pos: BlockPos) {
    level.set_block_and_update(pos, state.set_bool("powered", false));
    rod_update_neighbours(level, state, pos);
}

pub fn rod_affect_neighbors_after_removal(level: &mut Level, state: BlockState, pos: BlockPos) {
    if state.get_bool("powered") {
        rod_update_neighbours(level, state, pos);
    }
}

pub fn rod_on_place(level: &mut Level, state: BlockState, pos: BlockPos, old: BlockState) {
    if !state.is(old.block()) && state.get_bool("powered") && !level.has_scheduled_tick(pos, state.block()) {
        level.schedule_tick(pos, state.block(), 8, TickPriority::Normal);
    }
}

// --- TripWireHookBlock ---

const WIRE_DIST_MAX: i32 = 42;

pub fn hook_get_signal(state: BlockState) -> i32 {
    if state.get_bool("powered") { 15 } else { 0 }
}

pub fn hook_get_direct_signal(state: BlockState, d: Direction) -> i32 {
    if state.get_bool("powered") && state.get_dir("facing") == d { 15 } else { 0 }
}

/// canSurvive: the block behind it is sturdy (FULL) on the hook's side.
pub fn hook_update_shape(level: &Level, state: BlockState, pos: BlockPos, d: Direction) -> BlockState {
    let f = state.get_dir("facing");
    if d.opposite() != f {
        return state;
    }
    let p = pos.relative(f.opposite());
    if face_sturdy(level, p, level.get_block_state(p), f, Support::Full) { state } else { BlockState::AIR }
}

fn hook_notify_neighbors(level: &mut Level, block: Block, pos: BlockPos, d: Direction) {
    let front = d.opposite();
    level.update_neighbors_at(pos, block);
    level.update_neighbors_at(pos.relative(front), block);
}

/// TripWireHookBlock.calculateState.
pub fn hook_calculate_state(
    level: &mut Level,
    pos: BlockPos,
    state: BlockState,
    being_destroyed: bool,
    can_update: bool,
    wire_source: i32,
    wire_source_state: Option<BlockState>,
) {
    let k = kinds();
    let Some(direction) = state.get("facing").and_then(Direction::by_name) else { return };
    let was_attached = state.get("attached") == Some("true");
    let was_powered = state.get("powered") == Some("true");
    let block = state.block();
    let mut attached = !being_destroyed;
    let mut powered = false;
    let mut receiver = 0;
    let mut wire_states: [Option<BlockState>; WIRE_DIST_MAX as usize] = [None; WIRE_DIST_MAX as usize];
    for i in 1..WIRE_DIST_MAX {
        let test = pos.relative_n(direction, i);
        let mut ws = level.get_block_state(test);
        if ws.is(k.tripwire_hook) {
            if ws.get_dir("facing") == direction.opposite() {
                receiver = i;
            }
            break;
        }
        if !ws.is(k.tripwire) && i != wire_source {
            wire_states[i as usize] = None;
            attached = false;
        } else {
            if i == wire_source {
                ws = wire_source_state.unwrap_or(ws);
            }
            let armed = !ws.get_bool("disarmed");
            let wire_powered = ws.get_bool("powered");
            powered |= armed && wire_powered;
            wire_states[i as usize] = Some(ws);
            if i == wire_source {
                level.schedule_tick(pos, block, 10, TickPriority::Normal);
                attached &= armed;
            }
        }
    }
    attached &= receiver > 1;
    powered &= attached;
    let new_state = block.default_state().set_bool("attached", attached).set_bool("powered", powered);
    if receiver > 0 {
        let test = pos.relative_n(direction, receiver);
        let opposite = direction.opposite();
        level.set_block_and_update(test, new_state.set("facing", opposite.name()));
        hook_notify_neighbors(level, block, test, opposite);
        if !level.get_block_state(pos).is(k.tripwire_hook) {
            hook_on_removed(level, new_state, pos);
            return;
        }
        hook_emit_state(level, test, attached, powered, was_attached, was_powered);
    }
    hook_emit_state(level, pos, attached, powered, was_attached, was_powered);
    if !being_destroyed {
        level.set_block_and_update(pos, new_state.set("facing", direction.name()));
        if can_update {
            hook_notify_neighbors(level, block, pos, direction);
        }
    }
    if was_attached != attached {
        for i in 1..receiver {
            let test = pos.relative_n(direction, i);
            if let Some(wd) = wire_states[i as usize] {
                let ts = level.get_block_state(test);
                if ts.is(k.tripwire) || ts.is(k.tripwire_hook) {
                    level.set_block_and_update(test, if wd.has("attached") { wd.set_bool("attached", attached) } else { wd });
                }
            }
        }
    }
}

/// TripWireHookBlock.emitState: its sounds, and the game event a sculk sensor hears.
fn hook_emit_state(level: &mut Level, pos: BlockPos, attached: bool, powered: bool, was_attached: bool, was_powered: bool) {
    use crate::vibration::{game_event, Ev};
    let event = if powered && !was_powered {
        Ev::BlockActivate
    } else if !powered && was_powered {
        Ev::BlockDeactivate
    } else if attached && !was_attached {
        Ev::BlockAttach
    } else if !attached && was_attached {
        Ev::BlockDetach
    } else {
        return;
    };
    game_event(level, event, pos, None);
}

pub fn hook_tick(level: &mut Level, state: BlockState, pos: BlockPos) {
    hook_calculate_state(level, pos, state, false, true, -1, None);
}

fn hook_on_removed(level: &mut Level, state: BlockState, pos: BlockPos) {
    let attached = state.get_bool("attached");
    let powered = state.get_bool("powered");
    if attached || powered {
        hook_calculate_state(level, pos, state, true, false, -1, None);
    }
    if powered {
        hook_notify_neighbors(level, state.block(), pos, state.get_dir("facing"));
    }
}

pub fn hook_affect_neighbors_after_removal(level: &mut Level, state: BlockState, pos: BlockPos, moved_by_piston: bool) {
    if !moved_by_piston {
        hook_on_removed(level, state, pos);
    }
}

// --- AmethystClusterBlock (buds and clusters) ---

/// canSurvive: the block it grows from is sturdy (FULL) on the face it grows out of.
pub fn cluster_update_shape(level: &Level, state: BlockState, pos: BlockPos, d: Direction) -> BlockState {
    let f = state.get_dir("facing");
    if d != f.opposite() {
        return state;
    }
    let p = pos.relative(f.opposite());
    if face_sturdy(level, p, level.get_block_state(p), f, Support::Full) { state } else { BlockState::AIR }
}

// --- TripWireBlock ---

fn wire_connects_to(state: BlockState, d: Direction) -> bool {
    let k = kinds();
    if state.is(k.tripwire_hook) { state.get_dir("facing") == d.opposite() } else { state.is(k.tripwire) }
}

pub fn string_update_shape(state: BlockState, d: Direction, neighbor: BlockState) -> BlockState {
    if d == Direction::Up || d == Direction::Down {
        return state;
    }
    state.set_bool(d.name(), wire_connects_to(neighbor, d))
}

/// TripWireBlock.updateSource: the hooks within 41 strings south and west of it.
fn string_update_source(level: &mut Level, pos: BlockPos, state: BlockState) {
    let k = kinds();
    for direction in [Direction::South, Direction::West] {
        for i in 1..WIRE_DIST_MAX {
            let test = pos.relative_n(direction, i);
            let b = level.get_block_state(test);
            if b.is(k.tripwire_hook) {
                if b.get_dir("facing") == direction.opposite() {
                    hook_calculate_state(level, test, b, false, true, i, Some(state));
                }
                break;
            }
            if !b.is(k.tripwire) {
                break;
            }
        }
    }
}

pub fn string_on_place(level: &mut Level, state: BlockState, pos: BlockPos, old: BlockState) {
    if !old.is(state.block()) {
        string_update_source(level, pos, state);
    }
}

pub fn string_affect_neighbors_after_removal(level: &mut Level, state: BlockState, pos: BlockPos, moved_by_piston: bool) {
    if !moved_by_piston {
        string_update_source(level, pos, state.set_bool("powered", true));
    }
}

/// TripWireBlock.tick: checkPressed with nothing in the string.
pub fn string_tick(level: &mut Level, pos: BlockPos) {
    let state = level.get_block_state(pos);
    if state.get_bool("powered") {
        let s = state.set_bool("powered", false);
        level.set_block_and_update(pos, s);
        string_update_source(level, pos, s);
        level.schedule_tick(pos, state.block(), 1, TickPriority::Normal);
    }
}
