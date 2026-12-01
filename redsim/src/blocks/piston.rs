//! PistonBaseBlock (world/level/block/piston/PistonBaseBlock.java) and PistonStructureResolver.
//! So far: power, checkIfExtend and the resolver. triggerEvent, moveBlocks and the moving
//! piston arrive with the piston tier.

use super::kinds;
use crate::core::{BlockPos, Direction};
use crate::level::{Level, MAX_Y, MIN_Y};
use crate::state::{BlockState, PushReaction};

pub fn neighbor_changed(level: &mut Level, state: BlockState, pos: BlockPos) {
    check_if_extend(level, pos, state);
}

pub fn on_place(level: &mut Level, state: BlockState, pos: BlockPos, old: BlockState) {
    if !old.is(state.block()) && !level.block_entities.contains_key(&pos) {
        check_if_extend(level, pos, state);
    }
}

fn check_if_extend(level: &mut Level, pos: BlockPos, state: BlockState) {
    let direction = state.get_dir("facing");
    let extend = get_neighbor_signal(level, pos, direction);
    if extend && !state.get_bool("extended") {
        if Resolver::new(level, pos, direction, true).resolve(level) {
            level.block_event(pos, state.block(), 0, direction.data3d() as i32);
        }
    } else if !extend && state.get_bool("extended") {
        unimplemented!("piston retraction (piston tier)");
    }
}

fn get_neighbor_signal(level: &Level, pos: BlockPos, push_direction: Direction) -> bool {
    for d in Direction::VALUES {
        if d != push_direction && level.has_signal(pos.relative(d), d) {
            return true;
        }
    }
    if level.has_signal(pos, Direction::Down) {
        return true;
    }
    let above = pos.above();
    for d in Direction::VALUES {
        if d != Direction::Down && level.has_signal(above.relative(d), d) {
            return true;
        }
    }
    false
}

pub fn trigger_event(_level: &mut Level, _state: BlockState, _pos: BlockPos, _a: i32, _b: i32) {
    unimplemented!("piston block events (piston tier)");
}

/// PistonBaseBlock.isPushable. The world border is the vanilla default, far outside any build.
pub fn is_pushable(state: BlockState, pos: BlockPos, direction: Direction, allow_destroyable: bool, connection_direction: Direction) -> bool {
    if pos.y < MIN_Y || pos.y > MAX_Y {
        return false;
    }
    if state.is_air() {
        return true;
    }
    if direction == Direction::Down && pos.y == MIN_Y {
        return false;
    }
    if direction == Direction::Up && pos.y == MAX_Y {
        return false;
    }
    let k = kinds();
    if !state.is(k.piston) && !state.is(k.sticky_piston) {
        if state.destroy_speed() == -1.0 {
            return false;
        }
        match state.push_reaction() {
            PushReaction::Immoveable => return false,
            PushReaction::Popped => return allow_destroyable,
            PushReaction::Push => return direction == connection_direction,
            _ => {}
        }
    } else if state.get_bool("extended") {
        return false;
    }
    !state.has_block_entity()
}

pub struct Resolver {
    piston_pos: BlockPos,
    extending: bool,
    start_pos: BlockPos,
    push_direction: Direction,
    pub to_push: Vec<BlockPos>,
    pub to_destroy: Vec<BlockPos>,
    piston_direction: Direction,
}

fn is_sticky(s: BlockState) -> bool {
    s.is(kinds().slime_block) || s.is(kinds().honey_block)
}

fn can_stick_to_each_other(a: BlockState, b: BlockState) -> bool {
    let (slime, honey) = (kinds().slime_block, kinds().honey_block);
    if a.is(honey) && b.is(slime) {
        false
    } else if a.is(slime) && b.is(honey) {
        false
    } else {
        is_sticky(a) || is_sticky(b)
    }
}

impl Resolver {
    pub fn new(_level: &Level, piston_pos: BlockPos, direction: Direction, extending: bool) -> Self {
        let (push_direction, start_pos) =
            if extending { (direction, piston_pos.relative(direction)) } else { (direction.opposite(), piston_pos.relative_n(direction, 2)) };
        Resolver { piston_pos, extending, start_pos, push_direction, to_push: Vec::new(), to_destroy: Vec::new(), piston_direction: direction }
    }

    pub fn push_direction(&self) -> Direction {
        self.push_direction
    }

    pub fn resolve(&mut self, level: &Level) -> bool {
        self.to_push.clear();
        self.to_destroy.clear();
        let next = level.get_block_state(self.start_pos);
        if !is_pushable(next, self.start_pos, self.push_direction, false, self.piston_direction) {
            if self.extending && next.push_reaction() == PushReaction::Popped {
                self.to_destroy.push(self.start_pos);
                return true;
            }
            return false;
        }
        if !self.add_block_line(level, self.start_pos, self.push_direction) {
            return false;
        }
        let mut i = 0;
        while i < self.to_push.len() {
            let p = self.to_push[i];
            if is_sticky(level.get_block_state(p)) && !self.add_branching_blocks(level, p) {
                return false;
            }
            i += 1;
        }
        true
    }

    fn add_block_line(&mut self, level: &Level, start: BlockPos, direction: Direction) -> bool {
        let mut next = level.get_block_state(start);
        if next.is_air() {
            return true;
        }
        if !is_pushable(next, start, self.push_direction, false, direction) {
            return true;
        }
        if start == self.piston_pos {
            return true;
        }
        if self.to_push.contains(&start) {
            return true;
        }
        let mut block_count = 1;
        if block_count + self.to_push.len() > 12 {
            return false;
        }
        while is_sticky(next) {
            let pos = start.relative_n(self.push_direction.opposite(), block_count as i32);
            let previous = next;
            next = level.get_block_state(pos);
            if next.is_air()
                || !can_stick_to_each_other(previous, next)
                || !is_pushable(next, pos, self.push_direction, false, self.push_direction.opposite())
                || pos == self.piston_pos
            {
                break;
            }
            block_count += 1;
            if block_count + self.to_push.len() > 12 {
                return false;
            }
        }
        let mut blocks_added = 0;
        for i in (0..block_count).rev() {
            self.to_push.push(start.relative_n(self.push_direction.opposite(), i as i32));
            blocks_added += 1;
        }
        let mut i = 1;
        loop {
            let pos = start.relative_n(self.push_direction, i);
            if let Some(collision) = self.to_push.iter().position(|&p| p == pos) {
                self.reorder_list_at_collision(blocks_added, collision);
                for j in 0..=collision + blocks_added {
                    let bp = self.to_push[j];
                    if is_sticky(level.get_block_state(bp)) && !self.add_branching_blocks(level, bp) {
                        return false;
                    }
                }
                return true;
            }
            next = level.get_block_state(pos);
            if next.is_air() {
                return true;
            }
            if !is_pushable(next, pos, self.push_direction, true, self.push_direction) || pos == self.piston_pos {
                return false;
            }
            if next.push_reaction() == PushReaction::Popped {
                self.to_destroy.push(pos);
                return true;
            }
            if self.to_push.len() >= 12 {
                return false;
            }
            self.to_push.push(pos);
            blocks_added += 1;
            i += 1;
        }
    }

    fn reorder_list_at_collision(&mut self, blocks_added: usize, collision: usize) {
        let n = self.to_push.len();
        let head = self.to_push[..collision].to_vec();
        let last_line = self.to_push[n - blocks_added..].to_vec();
        let collision_to_line = self.to_push[collision..n - blocks_added].to_vec();
        self.to_push.clear();
        self.to_push.extend(head);
        self.to_push.extend(last_line);
        self.to_push.extend(collision_to_line);
    }

    fn add_branching_blocks(&mut self, level: &Level, from: BlockPos) -> bool {
        let from_state = level.get_block_state(from);
        for d in Direction::VALUES {
            if axis(d) != axis(self.push_direction) {
                let np = from.relative(d);
                let ns = level.get_block_state(np);
                if can_stick_to_each_other(ns, from_state) && !self.add_block_line(level, np, d) {
                    return false;
                }
            }
        }
        true
    }
}

fn axis(d: Direction) -> u8 {
    match d {
        Direction::West | Direction::East => 0,
        Direction::Down | Direction::Up => 1,
        Direction::North | Direction::South => 2,
    }
}
