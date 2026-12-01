//! CollectingNeighborUpdater, ported literally (world/level/redstone/CollectingNeighborUpdater.java
//! and NeighborUpdater.java). Updates caused while one runs are collected per layer and pushed
//! so the first collected runs first, before the parent's remaining directions.

use crate::blocks;
use crate::core::{BlockPos, Direction};
use crate::level::Level;
use crate::state::{Block, BlockState};

#[derive(Clone, Debug)]
pub enum Update {
    Shape { direction: Direction, neighbor_state: BlockState, pos: BlockPos, neighbor_pos: BlockPos, flags: i32, limit: i32 },
    Simple { pos: BlockPos, block: Block },
    Full { state: BlockState, pos: BlockPos, block: Block, moved_by_piston: bool },
    Multi { source: BlockPos, block: Block, skip: Option<Direction>, idx: usize },
}

#[derive(Clone)]
pub struct NeighborUpdater {
    max_chained: i32,
    stack: Vec<Update>,
    added: Vec<Update>,
    count: i32,
    /// Positions skipped after the chain limit, as the game logs the first one.
    pub overflowed: Option<BlockPos>,
}

impl NeighborUpdater {
    pub fn new(max_chained: i32) -> Self {
        NeighborUpdater { max_chained, stack: Vec::new(), added: Vec::new(), count: 0, overflowed: None }
    }
}

fn multi(source: BlockPos, block: Block, skip: Option<Direction>) -> Update {
    let mut idx = 0;
    if Some(Direction::UPDATE_ORDER[0]) == skip {
        idx += 1;
    }
    Update::Multi { source, block, skip, idx }
}

impl Level {
    pub fn neighbor_shape_changed(&mut self, direction: Direction, pos: BlockPos, neighbor_pos: BlockPos, neighbor_state: BlockState, flags: i32, limit: i32) {
        self.add_and_run(pos, Update::Shape { direction, neighbor_state, pos, neighbor_pos, flags, limit });
    }

    /// Level.neighborChanged(pos, block, orientation).
    pub fn neighbor_changed(&mut self, pos: BlockPos, block: Block) {
        self.add_and_run(pos, Update::Simple { pos, block });
    }

    /// Level.neighborChanged(state, pos, block, orientation, movedByPiston).
    pub fn neighbor_changed_full(&mut self, state: BlockState, pos: BlockPos, block: Block, moved_by_piston: bool) {
        self.add_and_run(pos, Update::Full { state, pos, block, moved_by_piston });
    }

    /// ServerLevel.updateNeighborsAt(pos, block).
    pub fn update_neighbors_at(&mut self, pos: BlockPos, block: Block) {
        self.add_and_run(pos, multi(pos, block, None));
    }

    pub fn update_neighbors_at_except_from_facing(&mut self, pos: BlockPos, block: Block, skip: Direction) {
        self.add_and_run(pos, multi(pos, block, Some(skip)));
    }

    fn add_and_run(&mut self, pos: BlockPos, update: Update) {
        let u = &mut self.updater;
        let running_already = u.count > 0;
        let too_many = u.max_chained >= 0 && u.count >= u.max_chained;
        u.count += 1;
        if !too_many {
            if running_already {
                u.added.push(update);
            } else {
                u.stack.push(update);
            }
        } else if u.count - 1 == u.max_chained {
            u.overflowed = Some(pos);
        }
        if !running_already {
            self.run_updates();
        }
    }

    fn run_updates(&mut self) {
        while !self.updater.stack.is_empty() || !self.updater.added.is_empty() {
            let added = std::mem::take(&mut self.updater.added);
            self.updater.stack.extend(added.into_iter().rev());
            let top = self.updater.stack.len() - 1;
            while self.updater.added.is_empty() {
                if !self.run_next(top) {
                    self.updater.stack.pop();
                    break;
                }
            }
        }
        // finally
        self.updater.stack.clear();
        self.updater.added.clear();
        self.updater.count = 0;
    }

    /// NeighborUpdates.runNext: whether this entry has more to run.
    fn run_next(&mut self, i: usize) -> bool {
        match self.updater.stack[i].clone() {
            Update::Shape { direction, neighbor_state, pos, neighbor_pos, flags, limit } => {
                self.execute_shape_update(direction, pos, neighbor_pos, neighbor_state, flags, limit);
                false
            }
            Update::Simple { pos, block } => {
                let state = self.get_block_state(pos);
                self.execute_update(state, pos, block, false);
                false
            }
            Update::Full { state, pos, block, moved_by_piston } => {
                self.execute_update(state, pos, block, moved_by_piston);
                false
            }
            Update::Multi { source, block, skip, idx } => {
                let direction = Direction::UPDATE_ORDER[idx];
                let mut idx = idx + 1;
                let neighbor_pos = source.relative(direction);
                let state = self.get_block_state(neighbor_pos);
                self.execute_update(state, neighbor_pos, block, false);
                if idx < Direction::UPDATE_ORDER.len() && Some(Direction::UPDATE_ORDER[idx]) == skip {
                    idx += 1;
                }
                if let Update::Multi { idx: slot, .. } = &mut self.updater.stack[i] {
                    *slot = idx;
                }
                idx < Direction::UPDATE_ORDER.len()
            }
        }
    }

    /// NeighborUpdater.executeUpdate.
    fn execute_update(&mut self, state: BlockState, pos: BlockPos, block: Block, moved_by_piston: bool) {
        self.note(|| format!("N {} {} {} minecraft:{} minecraft:{}", pos.x, pos.y, pos.z, state.block().name(), block.name()));
        blocks::neighbor_changed(self, state, pos, block, moved_by_piston);
    }

    /// NeighborUpdater.executeShapeUpdate.
    fn execute_shape_update(&mut self, direction: Direction, pos: BlockPos, neighbor_pos: BlockPos, neighbor_state: BlockState, flags: i32, limit: i32) {
        self.note(|| {
            let (n, name) = (neighbor_pos, neighbor_state.block().name());
            format!("U {} {} {} {} {} {} {} minecraft:{name}", pos.x, pos.y, pos.z, direction.name(), n.x, n.y, n.z)
        });
        let current = self.get_block_state(pos);
        let wire = Block::by_name("redstone_wire").unwrap();
        if flags & 128 == 0 || !current.is(wire) {
            let new = blocks::update_shape(self, current, pos, direction, neighbor_pos, neighbor_state);
            blocks::update_or_destroy(self, current, new, pos, flags, limit);
        }
    }
}
