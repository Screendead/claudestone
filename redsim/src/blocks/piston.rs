//! PistonBaseBlock, PistonHeadBlock, MovingPistonBlock, PistonMovingBlockEntity and
//! PistonStructureResolver (world/level/block/piston/). Entities are out of scope, so the
//! entity pushing in the moving block's tick is left out; drops are entities too.

use super::kinds;
use crate::core::{BlockPos, Direction};
use crate::javahash::JavaHashMap;
use crate::level::{flags, BlockEntity, Level, PistonData, MAX_Y, MIN_Y};
use crate::state::{BlockState, PushReaction};

pub fn neighbor_changed(level: &mut Level, state: BlockState, pos: BlockPos) {
    if level.scripted {
        return;
    }
    check_if_extend(level, pos, state);
}

pub fn on_place(level: &mut Level, state: BlockState, pos: BlockPos, old: BlockState) {
    if level.scripted && !old.is(state.block()) && level.get_block_entity(pos).is_none() {
        if let Some(i) = level.on_landing.iter().position(|(p, _)| *p == pos) {
            if fire(level, pos, level.on_landing[i].1) {
                level.on_landing.remove(i);
            }
        }
    }
    if !level.scripted && !old.is(state.block()) && level.get_block_entity(pos).is_none() {
        check_if_extend(level, pos, state);
    }
}

fn check_if_extend(level: &mut Level, pos: BlockPos, state: BlockState) {
    let direction = state.get_dir("facing");
    let extend = get_neighbor_signal(level, pos, direction);
    if extend && !state.get_bool("extended") {
        let mut r = Resolver::new(level, pos, direction, true);
        if r.resolve(level) {
            level.block_event(pos, state.block(), 0, direction.data3d() as i32);
        } else if level.cause.is_some() {
            let (at, why) = r.fail.unwrap_or((pos, "refused"));
            level.cause_note('X', pos, at, || format!("extend {why}"));
        }
    } else if !extend && state.get_bool("extended") {
        let pushed_pos = pos.relative_n(direction, 2);
        let pushed = level.get_block_state(pushed_pos);
        let mut event = 1;
        if pushed.is(kinds().moving_piston) && pushed.get_dir("facing") == direction {
            if let Some(d) = moving_data(level, pushed_pos) {
                if d.extending && (d.progress_o < 0.5 || level.game_time == d.last_ticked || level.handling_tick) {
                    event = 2;
                }
            }
        }
        level.block_event(pos, state.block(), event, direction.data3d() as i32);
    }
}

/// Queues a scripted piston event at `pos` as checkIfExtend would on a power change: 0 extends
/// (if the push resolves), retracting is 2 while its push is still moving, else 1. Whether it queued.
pub fn fire(level: &mut Level, pos: BlockPos, extend: bool) -> bool {
    let state = level.get_block_state(pos);
    if !state.is(kinds().piston) && !state.is(kinds().sticky_piston) {
        return false;
    }
    let direction = state.get_dir("facing");
    if extend && !state.get_bool("extended") {
        if Resolver::new(level, pos, direction, true).resolve(level) {
            level.block_event(pos, state.block(), 0, direction.data3d() as i32);
            return true;
        }
    } else if !extend && state.get_bool("extended") {
        let pushed_pos = pos.relative_n(direction, 2);
        let pushed = level.get_block_state(pushed_pos);
        let mut event = 1;
        if pushed.is(kinds().moving_piston) && pushed.get_dir("facing") == direction {
            if let Some(d) = moving_data(level, pushed_pos) {
                if d.extending && (d.progress_o < 0.5 || level.game_time == d.last_ticked || level.handling_tick) {
                    event = 2;
                }
            }
        }
        level.block_event(pos, state.block(), event, direction.data3d() as i32);
        return true;
    }
    false
}

/// Level.getBlockEntity(pos) as a PistonMovingBlockEntity.
fn moving_entity(level: &mut Level, pos: BlockPos) -> Option<usize> {
    let id = level.get_block_entity(pos)?;
    level.be_arena[id].piston.is_some().then_some(id)
}

fn moving_data(level: &mut Level, pos: BlockPos) -> Option<PistonData> {
    let id = moving_entity(level, pos)?;
    level.be_arena[id].piston
}

fn is_sticky_piston(state: BlockState) -> bool {
    state.is(kinds().sticky_piston)
}

fn moving_piston_state(direction: Direction, sticky: bool) -> BlockState {
    kinds().moving_piston.default_state().set("facing", direction.name()).set("type", if sticky { "sticky" } else { "normal" })
}

fn new_moving_entity(level: &mut Level, pos: BlockPos, state: BlockState, moved_state: BlockState, direction: Direction, extending: bool, source: bool) {
    let piston = PistonData { moved_state, direction, extending, source, progress: 0.0, progress_o: 0.0, last_ticked: 0 };
    level.add_block_entity(BlockEntity { piston: Some(piston), ..BlockEntity::new(pos, state) });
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

pub fn trigger_event(level: &mut Level, state: BlockState, pos: BlockPos, b0: i32, b1: i32) {
    let direction = state.get_dir("facing");
    let sticky = is_sticky_piston(state);
    let extended_state = state.set_bool("extended", true);
    let extend = if level.scripted { b0 == 0 } else { get_neighbor_signal(level, pos, direction) };
    if extend && (b0 == 1 || b0 == 2) {
        level.set_block_flags(pos, extended_state, 2);
        return;
    }
    if !extend && b0 == 0 {
        level.cause_note('X', pos, pos, || "extend: unpowered when its event ran".to_string());
        return;
    }
    if b0 == 0 {
        if !move_blocks(level, pos, direction, true, sticky) {
            return;
        }
        level.set_block_flags(pos, extended_state, 67);
        crate::vibration::game_event(level, crate::vibration::Ev::BlockActivate, pos, Some(extended_state));
    } else if b0 == 1 || b0 == 2 {
        if let Some(id) = moving_entity(level, pos.relative(direction)) {
            final_tick(level, id);
        }
        let moving = moving_piston_state(direction, sticky);
        level.set_block_flags(pos, moving, 276);
        let base = state.block().default_state().set("facing", Direction::from_3d((b1 & 7) as u8).name());
        new_moving_entity(level, pos, moving, base, direction, false, true);
        level.update_neighbors_at(pos, moving.block());
        level.update_neighbour_shapes(moving, pos, 2, flags::UPDATE_LIMIT);
        if sticky {
            let two = pos.relative_n(direction, 2);
            let moving_state = level.get_block_state(two);
            let mut piston_piece = false;
            if moving_state.is(kinds().moving_piston) {
                if let Some(id) = moving_entity(level, two) {
                    let d = level.be_arena[id].piston.unwrap();
                    if d.direction == direction && d.extending {
                        final_tick(level, id);
                        piston_piece = true;
                    }
                }
            }
            if !piston_piece {
                let k = kinds();
                if b0 != 1
                    || moving_state.is_air()
                    || !is_pushable(moving_state, two, direction.opposite(), false, direction)
                    || (moving_state.push_reaction() != PushReaction::PushPull && !moving_state.is(k.piston) && !moving_state.is(k.sticky_piston))
                {
                    level.remove_block(pos.relative(direction), false);
                } else {
                    move_blocks(level, pos, direction, false, sticky);
                }
            }
        } else {
            level.remove_block(pos.relative(direction), false);
        }
        crate::vibration::game_event(level, crate::vibration::Ev::BlockDeactivate, pos, Some(moving));
    }
}

fn move_blocks(level: &mut Level, piston_pos: BlockPos, direction: Direction, extending: bool, sticky: bool) -> bool {
    let k = kinds();
    let arm_pos = piston_pos.relative(direction);
    if !extending && level.get_block_state(arm_pos).is(k.piston_head) {
        level.set_block_flags(arm_pos, BlockState::AIR, 276);
    }
    let mut resolver = Resolver::new(level, piston_pos, direction, extending);
    if !resolver.resolve(level) {
        if level.cause.is_some() {
            let (at, why) = resolver.fail.unwrap_or((piston_pos, "refused"));
            level.cause_note('X', piston_pos, at, || format!("{} {why}", if extending { "extend" } else { "retract" }));
        }
        return false;
    }
    if level.cause.is_some() {
        let d = if extending { direction } else { direction.opposite() };
        for &p in &resolver.to_push {
            let carrier = resolver.glue.iter().find(|g| g.0 == p).map(|g| g.1);
            level.cause_note('V', p, p.relative(d), || match carrier {
                Some(c) => format!("glue {} {} {}", c.x, c.y, c.z),
                None => "push".to_string(),
            });
        }
    }
    let mut delete_after_move: JavaHashMap<BlockPos, BlockState> = JavaHashMap::new();
    let to_push = resolver.to_push.clone();
    let mut to_push_shapes = Vec::with_capacity(to_push.len());
    for &p in &to_push {
        let s = level.get_block_state(p);
        to_push_shapes.push(s);
        delete_after_move.insert(p, s);
    }
    let to_destroy = resolver.to_destroy.clone();
    let mut to_update = Vec::with_capacity(to_push.len() + to_destroy.len());
    let push_direction = if extending { direction } else { direction.opposite() };
    for &p in to_destroy.iter().rev() {
        let s = level.get_block_state(p);
        level.items_dropped |= level.block_drops; // dropResources
        level.set_block_flags(p, BlockState::AIR, 18);
        crate::vibration::game_event(level, crate::vibration::Ev::BlockDestroy, p, Some(s));
        to_update.push(s);
    }
    for i in (0..to_push.len()).rev() {
        let from = to_push[i];
        let s = level.get_block_state(from);
        let p = from.relative(push_direction);
        delete_after_move.remove(&p);
        let actual = k.moving_piston.default_state().set("facing", direction.name());
        level.set_block_flags(p, actual, 324);
        new_moving_entity(level, p, actual, to_push_shapes[i], direction, extending, false);
        to_update.push(s);
    }
    if extending {
        let head = k.piston_head.default_state().set("facing", direction.name()).set("type", if sticky { "sticky" } else { "normal" });
        let moving = moving_piston_state(direction, sticky);
        delete_after_move.remove(&arm_pos);
        level.set_block_flags(arm_pos, moving, 324);
        new_moving_entity(level, arm_pos, moving, head, direction, true, true);
    }
    let air = BlockState::AIR;
    let vacated: Vec<(BlockPos, BlockState)> = delete_after_move.iter().map(|(p, s)| (*p, *s)).collect();
    for &(p, _) in &vacated {
        level.set_block_flags(p, air, 82);
    }
    for &(p, old) in &vacated {
        super::update_indirect_neighbour_shapes(level, old, p, 2, flags::UPDATE_LIMIT);
        level.update_neighbour_shapes(air, p, 2, flags::UPDATE_LIMIT);
        super::update_indirect_neighbour_shapes(level, air, p, 2, flags::UPDATE_LIMIT);
    }
    let mut idx = 0;
    for &p in to_destroy.iter().rev() {
        let s = to_update[idx];
        idx += 1;
        super::affect_neighbors_after_removal(level, s, p, false);
        super::update_indirect_neighbour_shapes(level, s, p, 2, flags::UPDATE_LIMIT);
        level.update_neighbors_at(p, s.block());
    }
    for &p in to_push.iter().rev() {
        let b = to_update[idx].block();
        idx += 1;
        level.update_neighbors_at(p, b);
    }
    if extending {
        level.update_neighbors_at(arm_pos, k.piston_head);
    }
    true
}

/// PistonMovingBlockEntity.finalTick.
pub fn final_tick(level: &mut Level, id: usize) {
    let mut d = level.be_arena[id].piston.unwrap();
    if d.progress_o >= 1.0 {
        return;
    }
    d.progress = 1.0;
    d.progress_o = 1.0;
    level.be_arena[id].piston = Some(d);
    let pos = level.be_arena[id].pos;
    level.remove_block_entity(pos);
    level.be_arena[id].removed = true;
    if level.get_block_state(pos).is(kinds().moving_piston) {
        let new_state = if d.source { BlockState::AIR } else { super::update_from_neighbour_shapes(level, d.moved_state, pos) };
        level.set_block_and_update(pos, new_state);
        level.neighbor_changed(pos, new_state.block());
    }
}

/// PistonMovingBlockEntity.tick, without entities.
pub fn tick_moving(level: &mut Level, id: usize, pos: BlockPos) {
    let mut d = level.be_arena[id].piston.unwrap();
    d.last_ticked = level.game_time;
    d.progress_o = d.progress;
    if d.progress_o >= 1.0 {
        level.be_arena[id].piston = Some(d);
        level.remove_block_entity(pos);
        level.be_arena[id].removed = true;
        if level.get_block_state(pos).is(kinds().moving_piston) {
            let new_state = super::update_from_neighbour_shapes(level, d.moved_state, pos);
            if new_state.is_air() {
                level.set_block_flags(pos, d.moved_state, 340);
                super::update_or_destroy(level, d.moved_state, new_state, pos, 3, flags::UPDATE_LIMIT);
            } else {
                let new_state = if new_state.has("waterlogged") { new_state.set_bool("waterlogged", false) } else { new_state };
                level.set_block_flags(pos, new_state, 67);
                level.neighbor_changed(pos, new_state.block());
            }
        }
    } else {
        d.progress = (d.progress + 0.5).min(1.0);
        level.be_arena[id].piston = Some(d);
    }
}

// --- PistonHeadBlock ---

fn is_fitting_base(arm: BlockState, base: BlockState) -> bool {
    let k = kinds();
    let base_block = if arm.get("type") == Some("normal") { k.piston } else { k.sticky_piston };
    base.is(base_block) && base.get_bool("extended") && base.get_dir("facing") == arm.get_dir("facing")
}

pub(crate) fn head_can_survive(level: &Level, state: BlockState, pos: BlockPos) -> bool {
    let facing = state.get_dir("facing");
    let base = level.get_block_state(pos.relative(facing.opposite()));
    is_fitting_base(state, base) || (base.is(kinds().moving_piston) && base.get_dir("facing") == facing)
}

pub fn head_affect_neighbors_after_removal(level: &mut Level, state: BlockState, pos: BlockPos) {
    let base_pos = pos.relative(state.get_dir("facing").opposite());
    if is_fitting_base(state, level.get_block_state(base_pos)) {
        level.destroy_block(base_pos, true, flags::UPDATE_LIMIT);
    }
}

pub fn head_update_shape(level: &mut Level, state: BlockState, pos: BlockPos, d: Direction) -> BlockState {
    if d.opposite() == state.get_dir("facing") && !head_can_survive(level, state, pos) {
        BlockState::AIR
    } else {
        state
    }
}

pub fn head_neighbor_changed(level: &mut Level, state: BlockState, pos: BlockPos, block: crate::state::Block) {
    if head_can_survive(level, state, pos) {
        level.neighbor_changed(pos.relative(state.get_dir("facing").opposite()), block);
    }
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
    /// For the causal log: (block, the slime or honey that carried it), and where and why
    /// the move was refused. Nothing reads them in the move itself.
    pub glue: Vec<(BlockPos, BlockPos)>,
    pub fail: Option<(BlockPos, &'static str)>,
    explain: bool,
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
    pub fn new(level: &Level, piston_pos: BlockPos, direction: Direction, extending: bool) -> Self {
        let (push_direction, start_pos) =
            if extending { (direction, piston_pos.relative(direction)) } else { (direction.opposite(), piston_pos.relative_n(direction, 2)) };
        Resolver { piston_pos, extending, start_pos, push_direction, to_push: Vec::new(), to_destroy: Vec::new(), piston_direction: direction, glue: Vec::new(), fail: None, explain: level.cause.is_some() }
    }

    pub fn push_direction(&self) -> Direction {
        self.push_direction
    }

    pub fn resolve(&mut self, level: &Level) -> bool {
        self.to_push.clear();
        self.to_destroy.clear();
        self.glue.clear();
        self.fail = None;
        let next = level.get_block_state(self.start_pos);
        if !is_pushable(next, self.start_pos, self.push_direction, false, self.piston_direction) {
            if self.extending && next.push_reaction() == PushReaction::Popped {
                self.to_destroy.push(self.start_pos);
                return true;
            }
            self.fail = Some((self.start_pos, "blocked: immovable"));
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
            self.fail = Some((start, "blocked: push limit 12"));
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
                self.fail = Some((pos, "blocked: push limit 12"));
                return false;
            }
        }
        if self.explain {
            for i in 1..block_count {
                let p = start.relative_n(self.push_direction.opposite(), i as i32);
                self.glue.push((p, p.relative(self.push_direction)));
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
                self.fail = Some((pos, "blocked: immovable"));
                return false;
            }
            if next.push_reaction() == PushReaction::Popped {
                self.to_destroy.push(pos);
                return true;
            }
            if self.to_push.len() >= 12 {
                self.fail = Some((pos, "blocked: push limit 12"));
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
                if can_stick_to_each_other(ns, from_state) {
                    let had = self.explain && self.to_push.contains(&np);
                    if !self.add_block_line(level, np, d) {
                        return false;
                    }
                    if self.explain && !had && self.to_push.contains(&np) && !self.glue.iter().any(|g| g.0 == np) {
                        self.glue.push((np, from));
                    }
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
