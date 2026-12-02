//! LevelTicks / LevelChunkTicks / ScheduledTick (world/ticks/).
//!
//! Not a line-by-line port of the per-chunk containers: with every chunk loaded and ticking and
//! no overdue tick, LevelTicks' merge of per-chunk PriorityQueues (DRAIN_ORDER inside a chunk,
//! INTRA_TICK_DRAIN_ORDER across chunk heads) yields exactly the due ticks sorted by
//! (priority, subTickOrder), because subTickOrder is unique. An overdue tick (only possible
//! after the 65,536 cap) would break that equivalence, so it panics.

use crate::core::BlockPos;
use crate::state::Block;
use std::collections::{BTreeSet, HashSet};

/// TickPriority, ordered as its ordinal (EXTREMELY_HIGH first).
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Debug)]
pub enum TickPriority {
    ExtremelyHigh = -3,
    VeryHigh = -2,
    High = -1,
    Normal = 0,
    Low = 1,
    VeryLow = 2,
    ExtremelyLow = 3,
}

/// Block ticks by default; ServerLevel keeps a second one for fluids (crate::fluid::Fluid).
#[derive(Clone)]
pub struct LevelTicks<T = Block> {
    /// (triggerTick, priority, subTickOrder, pos, type): DRAIN_ORDER.
    queue: BTreeSet<(i64, TickPriority, i64, BlockPos, T)>,
    /// LevelChunkTicks.ticksPerPosition (UNIQUE_TICK_HASH: pos and type).
    per_position: HashSet<(BlockPos, T)>,
    to_run_this_tick: Vec<(BlockPos, T)>,
    to_run_this_tick_set: HashSet<(BlockPos, T)>,
    collected: bool,
}

impl<T> Default for LevelTicks<T> {
    fn default() -> Self {
        LevelTicks { queue: BTreeSet::new(), per_position: HashSet::new(), to_run_this_tick: Vec::new(), to_run_this_tick_set: HashSet::new(), collected: false }
    }
}

impl<T: Copy + Ord + std::hash::Hash> LevelTicks<T> {
    /// LevelChunkTicks.schedule: dropped if the same (pos, type) is already queued.
    pub fn schedule(&mut self, block: T, pos: BlockPos, trigger: i64, priority: TickPriority, sub: i64) {
        if self.per_position.insert((pos, block)) {
            self.queue.insert((trigger, priority, sub, pos, block));
        }
    }

    pub fn has_scheduled_tick(&self, pos: BlockPos, block: T) -> bool {
        self.per_position.contains(&(pos, block))
    }

    /// willTickThisTick: collected for this tick and not yet run.
    pub fn will_tick_this_tick(&mut self, pos: BlockPos, block: T) -> bool {
        self.to_run_this_tick_set.contains(&(pos, block))
    }

    /// collectTicks: polls every due tick (leaving the dedupe set, as LevelChunkTicks.poll does).
    pub fn collect(&mut self, current: i64, max: usize) -> Vec<(BlockPos, T)> {
        let mut due: Vec<(TickPriority, i64, BlockPos, T, i64)> = Vec::new();
        while let Some(&first) = self.queue.iter().next() {
            if first.0 > current {
                break;
            }
            assert!(first.0 == current, "overdue scheduled tick at {:?}: ordering not modelled", first.3);
            self.queue.remove(&first);
            due.push((first.1, first.2, first.3, first.4, first.0));
        }
        due.sort_by_key(|t| (t.0, t.1));
        assert!(due.len() <= max, "more than {max} scheduled ticks in one tick");
        for t in &due {
            self.per_position.remove(&(t.2, t.3));
        }
        self.to_run_this_tick = due.iter().map(|t| (t.2, t.3)).collect();
        self.to_run_this_tick_set = self.to_run_this_tick.iter().copied().collect();
        self.collected = true;
        self.to_run_this_tick.clone()
    }

    /// runCollectedTicks: each entry leaves the willTickThisTick set as it runs.
    pub fn mark_run(&mut self, pos: BlockPos, block: T) {
        self.to_run_this_tick_set.remove(&(pos, block));
    }

    pub fn cleanup_after_tick(&mut self) {
        self.to_run_this_tick.clear();
        self.to_run_this_tick_set.clear();
        self.collected = false;
    }

    pub fn len(&self) -> usize {
        self.queue.len()
    }

    pub fn is_empty(&self) -> bool {
        self.queue.is_empty()
    }

    /// Pending ticks in drain order: (trigger, priority, pos, type).
    pub fn pending(&self) -> Vec<(i64, TickPriority, BlockPos, T)> {
        self.queue.iter().map(|t| (t.0, t.1, t.3, t.4)).collect()
    }
}
