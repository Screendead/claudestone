//! BaseRailBlock, RailBlock, PoweredRailBlock (powered and activator rails), DetectorRailBlock
//! and RailState (world/level/block/), block side only: a detector rail never sees a minecart,
//! so it is pressed only if placed powered, and then only until its first check.
//!
//! Several hooks act on the state they are handed rather than the level's (BaseRailBlock's
//! neighborChanged and updateState, PoweredRailBlock.updateState, RailState); the port keeps that.

use super::shape::{face_sturdy, Support};
use crate::core::{BlockPos, Direction};
use crate::level::Level;
use crate::state::{Block, BlockState};

/// BaseRailBlock.isRail: the block is in BlockTags.RAILS (these four) and is a BaseRailBlock.
pub fn is_rail_block(b: Block) -> bool {
    matches!(b.name(), "rail" | "powered_rail" | "detector_rail" | "activator_rail")
}

fn is_rail_at(level: &Level, pos: BlockPos) -> bool {
    is_rail_block(level.get_block_state(pos).block())
}

/// BaseRailBlock.isStraight: every rail but the plain one.
fn is_straight(b: Block) -> bool {
    b.name() != "rail"
}

fn is_slope(shape: &str) -> bool {
    shape.starts_with("ascending_")
}

/// Block.canSupportRigidBlock.
pub(crate) fn can_support_rigid(level: &Level, pos: BlockPos) -> bool {
    face_sturdy(level, pos, level.get_block_state(pos), Direction::Up, Support::Rigid)
}

/// BlockStateBase.isSignalSource: redstone wire's depends on its global shouldSignal.
fn is_signal_source(level: &Level, state: BlockState) -> bool {
    if state.is(super::kinds().redstone_wire) { level.should_signal } else { state.is_signal_source() }
}

pub struct RailState {
    pos: BlockPos,
    state: BlockState,
    straight: bool,
    connections: Vec<BlockPos>,
}

impl RailState {
    pub fn new(pos: BlockPos, state: BlockState) -> RailState {
        let mut r = RailState { pos, state, straight: is_straight(state.block()), connections: Vec::new() };
        r.update_connections(state.get("shape").unwrap());
        r
    }

    fn update_connections(&mut self, shape: &str) {
        let p = self.pos;
        self.connections = match shape {
            "north_south" => vec![p.relative(Direction::North), p.relative(Direction::South)],
            "east_west" => vec![p.relative(Direction::West), p.relative(Direction::East)],
            "ascending_east" => vec![p.relative(Direction::West), p.relative(Direction::East).above()],
            "ascending_west" => vec![p.relative(Direction::West).above(), p.relative(Direction::East)],
            "ascending_north" => vec![p.relative(Direction::North).above(), p.relative(Direction::South)],
            "ascending_south" => vec![p.relative(Direction::North), p.relative(Direction::South).above()],
            "south_east" => vec![p.relative(Direction::East), p.relative(Direction::South)],
            "south_west" => vec![p.relative(Direction::West), p.relative(Direction::South)],
            "north_west" => vec![p.relative(Direction::West), p.relative(Direction::North)],
            "north_east" => vec![p.relative(Direction::East), p.relative(Direction::North)],
            _ => panic!("rail shape {shape}"),
        };
    }

    fn remove_soft_connections(&mut self, level: &Level) {
        let mut i = 0;
        while i < self.connections.len() {
            match get_rail(level, self.connections[i]) {
                Some(rail) if rail.connects_to(self) => {
                    self.connections[i] = rail.pos;
                    i += 1;
                }
                _ => {
                    self.connections.remove(i);
                }
            }
        }
    }

    fn has_rail(level: &Level, pos: BlockPos) -> bool {
        is_rail_at(level, pos) || is_rail_at(level, pos.above()) || is_rail_at(level, pos.below())
    }

    fn connects_to(&self, rail: &RailState) -> bool {
        self.has_connection(rail.pos)
    }

    fn has_connection(&self, rail_pos: BlockPos) -> bool {
        self.connections.iter().any(|p| p.x == rail_pos.x && p.z == rail_pos.z)
    }

    pub fn count_potential_connections(&self, level: &Level) -> i32 {
        Direction::HORIZONTAL.iter().filter(|&&d| Self::has_rail(level, self.pos.relative(d))).count() as i32
    }

    fn can_connect_to(&self, rail: &RailState) -> bool {
        self.connects_to(rail) || self.connections.len() != 2
    }

    fn connect_to(&mut self, level: &mut Level, rail_pos: BlockPos) {
        self.connections.push(rail_pos);
        let p = self.pos;
        let (north, south, west, east) =
            (p.relative(Direction::North), p.relative(Direction::South), p.relative(Direction::West), p.relative(Direction::East));
        let (n, s, w, e) = (self.has_connection(north), self.has_connection(south), self.has_connection(west), self.has_connection(east));
        let mut shape: Option<&str> = None;
        if n || s {
            shape = Some("north_south");
        }
        if w || e {
            shape = Some("east_west");
        }
        if !self.straight {
            if s && e && !n && !w {
                shape = Some("south_east");
            }
            if s && w && !n && !e {
                shape = Some("south_west");
            }
            if n && w && !s && !e {
                shape = Some("north_west");
            }
            if n && e && !s && !w {
                shape = Some("north_east");
            }
        }
        shape = slope(level, shape, north, south, west, east);
        let shape = shape.unwrap_or("north_south");
        self.state = self.state.set("shape", shape);
        level.set_block_and_update(self.pos, self.state);
    }

    fn has_neighbor_rail(&self, level: &Level, rail_pos: BlockPos) -> bool {
        match get_rail(level, rail_pos) {
            None => false,
            Some(mut neighbor) => {
                neighbor.remove_soft_connections(level);
                neighbor.can_connect_to(self)
            }
        }
    }

    pub fn place(&mut self, level: &mut Level, has_signal: bool, first: bool, default_shape: &'static str) -> BlockState {
        let p = self.pos;
        let (north, south, west, east) =
            (p.relative(Direction::North), p.relative(Direction::South), p.relative(Direction::West), p.relative(Direction::East));
        let n = self.has_neighbor_rail(level, north);
        let s = self.has_neighbor_rail(level, south);
        let w = self.has_neighbor_rail(level, west);
        let e = self.has_neighbor_rail(level, east);
        let mut shape: Option<&'static str> = None;
        let north_or_south = n || s;
        let west_or_east = w || e;
        if north_or_south && !west_or_east {
            shape = Some("north_south");
        }
        if west_or_east && !north_or_south {
            shape = Some("east_west");
        }
        let (se, sw, ne, nw) = (s && e, s && w, n && e, n && w);
        if !self.straight {
            if se && !n && !w {
                shape = Some("south_east");
            }
            if sw && !n && !e {
                shape = Some("south_west");
            }
            if nw && !s && !e {
                shape = Some("north_west");
            }
            if ne && !s && !w {
                shape = Some("north_east");
            }
        }
        if shape.is_none() {
            if north_or_south && west_or_east {
                shape = Some(default_shape);
            } else if north_or_south {
                shape = Some("north_south");
            } else if west_or_east {
                shape = Some("east_west");
            }
            if !self.straight {
                if has_signal {
                    if se {
                        shape = Some("south_east");
                    }
                    if sw {
                        shape = Some("south_west");
                    }
                    if ne {
                        shape = Some("north_east");
                    }
                    if nw {
                        shape = Some("north_west");
                    }
                } else {
                    if nw {
                        shape = Some("north_west");
                    }
                    if ne {
                        shape = Some("north_east");
                    }
                    if sw {
                        shape = Some("south_west");
                    }
                    if se {
                        shape = Some("south_east");
                    }
                }
            }
        }
        shape = slope(level, shape, north, south, west, east);
        let shape = shape.unwrap_or(default_shape);
        self.update_connections(shape);
        self.state = self.state.set("shape", shape);
        if first || level.get_block_state(self.pos) != self.state {
            level.set_block_and_update(self.pos, self.state);
            for i in 0..self.connections.len() {
                if let Some(mut neighbor) = get_rail(level, self.connections[i]) {
                    neighbor.remove_soft_connections(level);
                    if neighbor.can_connect_to(self) {
                        neighbor.connect_to(level, self.pos);
                    }
                }
            }
        }
        self.state
    }
}

/// The ascending variants RailState.place and connectTo give a straight shape.
fn slope(level: &Level, shape: Option<&'static str>, north: BlockPos, south: BlockPos, west: BlockPos, east: BlockPos) -> Option<&'static str> {
    let mut shape = shape;
    if shape == Some("north_south") {
        if is_rail_at(level, north.above()) {
            shape = Some("ascending_north");
        }
        if is_rail_at(level, south.above()) {
            shape = Some("ascending_south");
        }
    }
    if shape == Some("east_west") {
        if is_rail_at(level, east.above()) {
            shape = Some("ascending_east");
        }
        if is_rail_at(level, west.above()) {
            shape = Some("ascending_west");
        }
    }
    shape
}

/// RailState.getRail: the rail at pos, else above, else below.
fn get_rail(level: &Level, pos: BlockPos) -> Option<RailState> {
    for p in [pos, pos.above(), pos.below()] {
        let s = level.get_block_state(p);
        if is_rail_block(s.block()) {
            return Some(RailState::new(p, s));
        }
    }
    None
}

fn shape_name(state: BlockState) -> &'static str {
    state.get("shape").unwrap()
}

/// BaseRailBlock.updateDir.
fn update_dir(level: &mut Level, pos: BlockPos, state: BlockState, first: bool) -> BlockState {
    let current = shape_name(state);
    let signal = level.has_neighbor_signal(pos);
    RailState::new(pos, state).place(level, signal, first, current)
}

/// BaseRailBlock.updateState(state, level, pos, movedByPiston).
fn update_state_placed(level: &mut Level, state: BlockState, pos: BlockPos, moved_by_piston: bool) -> BlockState {
    let state = update_dir(level, pos, state, true);
    if is_straight(state.block()) {
        level.neighbor_changed_full(state, pos, state.block(), moved_by_piston);
    }
    state
}

pub fn on_place(level: &mut Level, state: BlockState, pos: BlockPos, old: BlockState, moved_by_piston: bool) {
    if old.is(state.block()) {
        return;
    }
    let updated = update_state_placed(level, state, pos, moved_by_piston);
    if state.block().name() == "detector_rail" {
        check_pressed(level, pos, updated);
    }
}

fn should_be_removed(level: &Level, pos: BlockPos, shape: &str) -> bool {
    if !can_support_rigid(level, pos.below()) {
        return true;
    }
    match shape {
        "ascending_east" => !can_support_rigid(level, pos.relative(Direction::East)),
        "ascending_west" => !can_support_rigid(level, pos.relative(Direction::West)),
        "ascending_north" => !can_support_rigid(level, pos.relative(Direction::North)),
        "ascending_south" => !can_support_rigid(level, pos.relative(Direction::South)),
        _ => false,
    }
}

/// BaseRailBlock.neighborChanged. The drops are item entities, not modelled.
pub fn neighbor_changed(level: &mut Level, state: BlockState, pos: BlockPos, block: Block, moved_by_piston: bool) {
    if !level.get_block_state(pos).is(state.block()) {
        return;
    }
    if should_be_removed(level, pos, shape_name(state)) {
        level.remove_block(pos, moved_by_piston);
    } else {
        update_state_neighbor(level, state, pos, block);
    }
}

/// updateState(state, level, pos, block) of each rail class.
fn update_state_neighbor(level: &mut Level, state: BlockState, pos: BlockPos, block: Block) {
    match state.block().name() {
        "rail" => {
            let source = is_signal_source(level, block.default_state());
            if source && RailState::new(pos, state).count_potential_connections(level) == 3 {
                update_dir(level, pos, state, false);
            }
        }
        "powered_rail" | "activator_rail" => {
            let is_powered = state.get_bool("powered");
            let should = level.has_neighbor_signal(pos)
                || find_powered_rail_signal(level, pos, state, true, 0)
                || find_powered_rail_signal(level, pos, state, false, 0);
            if should != is_powered {
                let this = state.block();
                level.set_block_and_update(pos, state.set_bool("powered", should));
                level.update_neighbors_at(pos.below(), this);
                if is_slope(shape_name(state)) {
                    level.update_neighbors_at(pos.above(), this);
                }
            }
        }
        _ => {} // detector_rail: BaseRailBlock's no-op
    }
}

/// PoweredRailBlock.findPoweredRailSignal; `state` is a powered or activator rail.
fn find_powered_rail_signal(level: &Level, pos: BlockPos, state: BlockState, forward: bool, depth: i32) -> bool {
    if depth >= 8 {
        return false;
    }
    let (mut x, mut y, mut z) = (pos.x, pos.y, pos.z);
    let mut check_below = true;
    let mut shape = shape_name(state);
    match shape {
        "north_south" => z += if forward { 1 } else { -1 },
        "east_west" => x += if forward { -1 } else { 1 },
        "ascending_east" => {
            if forward {
                x -= 1;
            } else {
                x += 1;
                y += 1;
                check_below = false;
            }
            shape = "east_west";
        }
        "ascending_west" => {
            if forward {
                x -= 1;
                y += 1;
                check_below = false;
            } else {
                x += 1;
            }
            shape = "east_west";
        }
        "ascending_north" => {
            if forward {
                z += 1;
            } else {
                z -= 1;
                y += 1;
                check_below = false;
            }
            shape = "north_south";
        }
        "ascending_south" => {
            if forward {
                z += 1;
                y += 1;
                check_below = false;
            } else {
                z -= 1;
            }
            shape = "north_south";
        }
        _ => {}
    }
    let this = state.block();
    is_same_rail_with_power(level, this, BlockPos::new(x, y, z), forward, depth, shape)
        || check_below && is_same_rail_with_power(level, this, BlockPos::new(x, y - 1, z), forward, depth, shape)
}

fn is_same_rail_with_power(level: &Level, this: Block, pos: BlockPos, forward: bool, depth: i32, dir: &str) -> bool {
    let state = level.get_block_state(pos);
    if !state.is(this) {
        return false;
    }
    let mine = shape_name(state);
    if dir == "east_west" && matches!(mine, "north_south" | "ascending_north" | "ascending_south") {
        return false;
    }
    if dir == "north_south" && matches!(mine, "east_west" | "ascending_east" | "ascending_west") {
        return false;
    }
    if !state.get_bool("powered") {
        return false;
    }
    level.has_neighbor_signal(pos) || find_powered_rail_signal(level, pos, state, forward, depth + 1)
}

/// BaseRailBlock.affectNeighborsAfterRemoval, for the old state of a rail.
pub fn affect_neighbors_after_removal(level: &mut Level, state: BlockState, pos: BlockPos, moved_by_piston: bool) {
    if moved_by_piston {
        return;
    }
    let this = state.block();
    if is_slope(shape_name(state)) {
        level.update_neighbors_at(pos.above(), this);
    }
    if is_straight(this) {
        level.update_neighbors_at(pos, this);
        level.update_neighbors_at(pos.below(), this);
    }
}

// --- DetectorRailBlock ---

pub fn detector_signal(state: BlockState) -> i32 {
    if state.get_bool("powered") { 15 } else { 0 }
}

pub fn detector_direct_signal(state: BlockState, d: Direction) -> i32 {
    if state.get_bool("powered") && d == Direction::Up { 15 } else { 0 }
}

pub fn detector_tick(level: &mut Level, state: BlockState, pos: BlockPos) {
    if state.get_bool("powered") {
        check_pressed(level, pos, state);
    }
}

/// DetectorRailBlock.checkPressed with no minecart in its box (carts are entities).
fn check_pressed(level: &mut Level, pos: BlockPos, state: BlockState) {
    let this = state.block();
    if !(can_support_rigid(level, pos.below()) && level.get_block_state(pos).is(this)) {
        return;
    }
    if state.get_bool("powered") {
        let new_state = state.set_bool("powered", false);
        level.set_block_and_update(pos, new_state);
        for p in RailState::new(pos, new_state).connections {
            let s = level.get_block_state(p);
            level.neighbor_changed_full(s, p, s.block(), false);
        }
        level.update_neighbors_at(pos, this);
        level.update_neighbors_at(pos.below(), this);
    }
    level.update_neighbour_for_output_signal(pos, this);
}

/// The detector rail's comparator output: 0 with no minecart on it.
pub fn detector_analog_output() -> i32 {
    0
}
