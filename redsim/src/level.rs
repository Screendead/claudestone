//! ServerLevel / Level / LevelChunk, reduced to what redstone needs, ported literally.
//! Sources: world/level/Level.java (setBlock, updateNeighbourForOutputSignal, tickBlockEntities),
//! world/level/chunk/LevelChunk.java (setBlockState), server/level/ServerLevel.java (tick,
//! runBlockEvents, updateNeighborsAt, updateNeighboursOnBlockSet), world/level/SignalGetter.java.
//!
//! Assumptions, each asserted or documented where it applies: every chunk is loaded and
//! block-ticking (the harness force-loads its plot), redstone experiments are off (so
//! Orientation is always null), no entities, the world is not frozen while a tick runs.

use crate::blocks;
use crate::core::{BlockPos, Direction};
use crate::fluid::{Fluid, FluidState};
use crate::state::{Block, BlockState};
use crate::ticks::{LevelTicks, TickPriority};
use crate::updater::NeighborUpdater;
use std::collections::{HashMap, HashSet, VecDeque};

pub const MIN_Y: i32 = -64;
pub const MAX_Y: i32 = 319;

/// Block.UpdateFlags.
pub mod flags {
    pub const UPDATE_NEIGHBORS: i32 = 1;
    pub const UPDATE_CLIENTS: i32 = 2;
    pub const UPDATE_INVISIBLE: i32 = 4;
    pub const UPDATE_IMMEDIATE: i32 = 8;
    pub const UPDATE_KNOWN_SHAPE: i32 = 16;
    pub const UPDATE_SUPPRESS_DROPS: i32 = 32;
    pub const UPDATE_MOVE_BY_PISTON: i32 = 64;
    pub const UPDATE_SKIP_SHAPE_UPDATE_ON_WIRE: i32 = 128;
    pub const UPDATE_SKIP_BLOCK_ENTITY_SIDEEFFECTS: i32 = 256;
    pub const UPDATE_SKIP_ON_PLACE: i32 = 512;
    pub const UPDATE_NONE: i32 = 260;
    pub const UPDATE_ALL: i32 = 3;
    pub const UPDATE_ALL_IMMEDIATE: i32 = 11;
    pub const UPDATE_LIMIT: i32 = 512;
}

#[derive(Clone)]
struct Section {
    states: Box<[u16; 4096]>,
    non_air: u16,
}

#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug)]
pub struct BlockEventData {
    pub pos: BlockPos,
    pub block: Block,
    pub a: i32,
    pub b: i32,
}

/// A block entity: identity, state and removal, plus the moving piston's fields.
#[derive(Clone, Debug)]
pub struct BlockEntity {
    pub pos: BlockPos,
    pub state: BlockState,
    pub removed: bool,
    pub piston: Option<PistonData>,
    /// ComparatorBlockEntity.output.
    pub output: i32,
    /// The inventory and fields of a container or comparator-read block entity (inventory.rs).
    pub inv: Option<Box<crate::blocks::inventory::Inventory>>,
    /// A sculk sensor's vibration data.
    pub sculk: Option<Box<crate::vibration::Sculk>>,
    /// A command block's entity.
    pub command: Option<crate::blocks::actuator::CommandData>,
}

impl BlockEntity {
    pub fn new(pos: BlockPos, state: BlockState) -> BlockEntity {
        let inv = crate::blocks::inventory::InvKind::of(state.block()).map(|k| Box::new(crate::blocks::inventory::Inventory::new(k, state)));
        BlockEntity { pos, state, removed: false, piston: None, output: 0, inv, sculk: None, command: None }
    }
}

/// PistonMovingBlockEntity's fields.
#[derive(Clone, Copy, Debug)]
pub struct PistonData {
    pub moved_state: BlockState,
    pub direction: Direction,
    pub extending: bool,
    pub source: bool,
    pub progress: f32,
    pub progress_o: f32,
    pub last_ticked: i64,
}

/// LevelChunk.RebindableTickingBlockEntityWrapper: bound to a block entity, or to NULL_TICKER
/// (None), which reports itself removed.
#[derive(Clone, Debug)]
pub struct TickerWrapper {
    pub bound: Option<usize>,
}

#[derive(Clone)]
pub struct Level {
    sections: HashMap<(i32, i32, i32), Section>,
    pub game_time: i64,
    sub_tick_count: i64,
    pub handling_tick: bool,
    /// RedstoneWireBlock.shouldSignal: a field of the one wire Block instance, so level-global.
    pub should_signal: bool,
    pub updater: NeighborUpdater,
    pub block_events: VecDeque<BlockEventData>,
    block_event_set: HashSet<BlockEventData>,
    pub block_ticks: LevelTicks,
    pub fluid_ticks: LevelTicks<Fluid>,
    /// Every block entity ever created; LevelChunk.blockEntities maps positions into it.
    pub be_arena: Vec<BlockEntity>,
    pub block_entities: HashMap<BlockPos, usize>,
    /// LevelChunk.tickersInLevel.
    tickers_in_level: HashMap<BlockPos, usize>,
    pub wrappers: Vec<TickerWrapper>,
    pub block_entity_tickers: Vec<usize>,
    pub pending_block_entity_tickers: Vec<usize>,
    pub ticking_block_entities: bool,
    /// TickRateManager.runsNormally(): false while frozen and not stepping.
    pub runs_normally: bool,
    /// Every block event run and scheduled tick fired, in order, for tests and traces.
    pub journal: Vec<String>,
    pub journal_on: bool,
    /// Piston events that changed their piston's block, in run order: (pos, event, facing), for
    /// reading a build's firing schedule.
    pub fired: Vec<(BlockPos, i32, i32)>,
    pub record_fired: bool,
    /// A firing schedule drives the pistons instead of power: they ignore neighbour updates and
    /// placement, and run every event queued at them (scripts.timing's replay).
    pub scripted: bool,
    /// Scripted events waiting for a piston to land at their cell this tick: (pos, extend). Real
    /// power fires a landing piston from its placement check, in the tick it lands.
    pub on_landing: Vec<(BlockPos, bool)>,
    /// RedstoneTorchBlock.RECENT_TOGGLES for this level: (pos, game time), oldest first.
    pub torch_toggles: Vec<(BlockPos, i64)>,
    /// The causal log (cause.rs); None unless asked for.
    pub cause: Option<Box<crate::cause::CauseLog>>,
    /// Some block dropped item entities, which a hopper could pick up (not modelled).
    pub items_dropped: bool,
    /// The block_drops gamerule (Block.popResource drops nothing without it).
    pub block_drops: bool,
    /// Each chunk section's game event listeners (sculk sensors' block entities), in the order
    /// they registered: EuclideanGameEventListenerRegistry, keyed by (chunk x, section y, chunk z).
    pub listeners: HashMap<(i32, i32, i32), Vec<usize>>,
    /// Which cells of a box the run has read or written, and when (bin/compose); None unless asked for.
    pub touch: Option<Box<TouchLog>>,
    /// Cells whose contents are not decided yet (probe's tree walk); None unless asked for.
    pub holes: Option<Box<HoleWatch>>,
    /// Block states written so far: unchanged over a tick, no block changed in it.
    pub writes: u64,
}

/// Every read and write of a block state inside a box, as the simulator makes them: a cell the
/// run never touched cannot have changed it, whatever stood there.
pub struct TouchLog {
    lo: BlockPos,
    dims: (i32, i32, i32),
    /// Per cell: 0 until touched, then (tick << 32 | order), order counting first touches from 1.
    first: Vec<std::sync::atomic::AtomicU64>,
    /// Per cell: a hash of the ticks of all its touches.
    reads: Vec<std::sync::atomic::AtomicU64>,
    order: std::sync::atomic::AtomicU64,
    /// Game time of the log's tick 0.
    pub epoch: i64,
}

impl Clone for TouchLog {
    fn clone(&self) -> Self {
        use std::sync::atomic::{AtomicU64, Ordering::Relaxed};
        let copy = |v: &Vec<AtomicU64>| v.iter().map(|a| AtomicU64::new(a.load(Relaxed))).collect();
        TouchLog { lo: self.lo, dims: self.dims, first: copy(&self.first), reads: copy(&self.reads), order: AtomicU64::new(self.order.load(Relaxed)), epoch: self.epoch }
    }
}

impl TouchLog {
    pub fn new(lo: BlockPos, hi: BlockPos, epoch: i64) -> TouchLog {
        use std::sync::atomic::AtomicU64;
        let dims = (hi.x - lo.x + 1, hi.y - lo.y + 1, hi.z - lo.z + 1);
        let n = (dims.0 * dims.1 * dims.2) as usize;
        TouchLog { lo, dims, first: (0..n).map(|_| AtomicU64::new(0)).collect(), reads: (0..n).map(|_| AtomicU64::new(0)).collect(), order: AtomicU64::new(0), epoch }
    }

    fn index(&self, p: BlockPos) -> Option<usize> {
        let (x, y, z) = (p.x - self.lo.x, p.y - self.lo.y, p.z - self.lo.z);
        if x < 0 || y < 0 || z < 0 || x >= self.dims.0 || y >= self.dims.1 || z >= self.dims.2 {
            return None;
        }
        Some(((y * self.dims.2 + z) * self.dims.0 + x) as usize)
    }

    #[inline]
    fn touch(&self, p: BlockPos, game_time: i64) {
        use std::sync::atomic::Ordering::Relaxed;
        if let Some(i) = self.index(p) {
            let t = (game_time - self.epoch) as u64;
            if self.first[i].load(Relaxed) == 0 {
                let n = self.order.fetch_add(1, Relaxed) + 1;
                self.first[i].store(t << 32 | n, Relaxed);
            }
            let r = self.reads[i].load(Relaxed);
            self.reads[i].store((r ^ (t + 1)).wrapping_mul(0x100000001B3), Relaxed);
        }
    }

    /// (tick, order) of the cell's first touch.
    pub fn first(&self, p: BlockPos) -> Option<(u32, u32)> {
        let v = self.first[self.index(p)?].load(std::sync::atomic::Ordering::Relaxed);
        (v != 0).then_some(((v >> 32) as u32, v as u32))
    }

    pub fn reads(&self, p: BlockPos) -> u64 {
        self.index(p).map_or(0, |i| self.reads[i].load(std::sync::atomic::Ordering::Relaxed))
    }
}

/// Up to 64 watched cells, each pending or not, and which pending ones the run has read or
/// written (a block state, or a block entity through get_block_entity) since `clear`, the first
/// of them apart. A run that touched no pending cell is the same whatever the pending cells hold.
pub struct HoleWatch {
    lo: BlockPos,
    hi: BlockPos,
    cells: Vec<BlockPos>,
    pending: std::sync::atomic::AtomicU64,
    touched: std::sync::atomic::AtomicU64,
    /// 0, or 1 + the index of the first pending cell touched.
    first: std::sync::atomic::AtomicU32,
}

impl Clone for HoleWatch {
    fn clone(&self) -> Self {
        use std::sync::atomic::{AtomicU32, AtomicU64, Ordering::Relaxed};
        HoleWatch {
            lo: self.lo,
            hi: self.hi,
            cells: self.cells.clone(),
            pending: AtomicU64::new(self.pending.load(Relaxed)),
            touched: AtomicU64::new(self.touched.load(Relaxed)),
            first: AtomicU32::new(self.first.load(Relaxed)),
        }
    }
}

impl HoleWatch {
    /// Every cell pending.
    pub fn new(cells: Vec<BlockPos>) -> HoleWatch {
        use std::sync::atomic::{AtomicU32, AtomicU64};
        assert!(!cells.is_empty() && cells.len() <= 64, "1 to 64 watched cells");
        let lo = BlockPos::new(cells.iter().map(|c| c.x).min().unwrap(), cells.iter().map(|c| c.y).min().unwrap(), cells.iter().map(|c| c.z).min().unwrap());
        let hi = BlockPos::new(cells.iter().map(|c| c.x).max().unwrap(), cells.iter().map(|c| c.y).max().unwrap(), cells.iter().map(|c| c.z).max().unwrap());
        let all = if cells.len() == 64 { u64::MAX } else { (1u64 << cells.len()) - 1 };
        HoleWatch { lo, hi, cells, pending: AtomicU64::new(all), touched: AtomicU64::new(0), first: AtomicU32::new(0) }
    }

    #[inline]
    fn touch(&self, p: BlockPos) {
        use std::sync::atomic::Ordering::Relaxed;
        if p.x < self.lo.x || p.y < self.lo.y || p.z < self.lo.z || p.x > self.hi.x || p.y > self.hi.y || p.z > self.hi.z {
            return;
        }
        let pending = self.pending.load(Relaxed);
        for (i, c) in self.cells.iter().enumerate() {
            if *c == p && pending >> i & 1 == 1 {
                self.touched.fetch_or(1 << i, Relaxed);
                if self.first.load(Relaxed) == 0 {
                    self.first.store(i as u32 + 1, Relaxed);
                }
            }
        }
    }

    /// The index of the first pending cell touched since `clear`.
    pub fn first(&self) -> Option<usize> {
        let f = self.first.load(std::sync::atomic::Ordering::Relaxed);
        (f != 0).then(|| f as usize - 1)
    }

    /// The pending cells touched since `clear`, one bit each.
    pub fn touched(&self) -> u64 {
        self.touched.load(std::sync::atomic::Ordering::Relaxed)
    }

    pub fn clear(&self) {
        use std::sync::atomic::Ordering::Relaxed;
        self.first.store(0, Relaxed);
        self.touched.store(0, Relaxed);
    }

    pub fn pending(&self) -> u64 {
        self.pending.load(std::sync::atomic::Ordering::Relaxed)
    }

    /// Cell i is decided from now on.
    pub fn decide(&self, i: usize) {
        self.pending.fetch_and(!(1u64 << i), std::sync::atomic::Ordering::Relaxed);
    }
}

fn section_key(p: BlockPos) -> (i32, i32, i32) {
    (p.x >> 4, p.y >> 4, p.z >> 4)
}

fn local_index(p: BlockPos) -> usize {
    (((p.y & 15) << 8) | ((p.z & 15) << 4) | (p.x & 15)) as usize
}

impl Default for Level {
    fn default() -> Self {
        Self::new()
    }
}

impl Level {
    pub fn new() -> Self {
        Level {
            sections: HashMap::new(),
            game_time: 0,
            sub_tick_count: 0,
            handling_tick: false,
            should_signal: true,
            updater: NeighborUpdater::new(1_000_000),
            block_events: VecDeque::new(),
            block_event_set: HashSet::new(),
            block_ticks: LevelTicks::default(),
            fluid_ticks: LevelTicks::default(),
            be_arena: Vec::new(),
            block_entities: HashMap::new(),
            tickers_in_level: HashMap::new(),
            wrappers: Vec::new(),
            block_entity_tickers: Vec::new(),
            pending_block_entity_tickers: Vec::new(),
            ticking_block_entities: false,
            runs_normally: true,
            journal: Vec::new(),
            journal_on: false,
            fired: Vec::new(),
            record_fired: false,
            scripted: false,
            on_landing: Vec::new(),
            torch_toggles: Vec::new(),
            cause: None,
            items_dropped: false,
            block_drops: true,
            listeners: HashMap::new(),
            touch: None,
            holes: None,
            writes: 0,
        }
    }

    pub fn note(&mut self, f: impl FnOnce() -> String) {
        if self.journal_on {
            let s = f();
            self.journal.push(s);
        }
    }

    pub fn is_in_valid_bounds(&self, p: BlockPos) -> bool {
        p.y >= MIN_Y && p.y <= MAX_Y && p.x >= -30_000_000 && p.x < 30_000_000 && p.z >= -30_000_000 && p.z < 30_000_000
    }

    pub fn get_block_state(&self, p: BlockPos) -> BlockState {
        if let Some(t) = &self.touch {
            t.touch(p, self.game_time);
        }
        if let Some(h) = &self.holes {
            h.touch(p);
        }
        self.peek(p)
    }

    /// The block state, outside the touch log: for a harness reading the world, never for the game's own logic.
    pub fn peek(&self, p: BlockPos) -> BlockState {
        if p.y < MIN_Y || p.y > MAX_Y {
            return BlockState::AIR; // void air in the game; same block for redstone purposes
        }
        match self.sections.get(&section_key(p)) {
            Some(s) => BlockState(s.states[local_index(p)]),
            None => BlockState::AIR,
        }
    }

    /// Level.getFluidState.
    pub fn get_fluid_state(&self, p: BlockPos) -> FluidState {
        FluidState::of(self.get_block_state(p))
    }

    /// LevelChunk.setBlockState: the old state, or None when nothing changed.
    fn chunk_set_block_state(&mut self, pos: BlockPos, state: BlockState, fl: i32) -> Option<BlockState> {
        if let Some(t) = &self.touch {
            t.touch(pos, self.game_time);
        }
        if let Some(h) = &self.holes {
            h.touch(pos);
        }
        self.writes += 1;
        let key = section_key(pos);
        let was_empty = self.sections.get(&key).map_or(true, |s| s.non_air == 0);
        if was_empty && state.is_air() {
            return None;
        }
        let section = self.sections.entry(key).or_insert_with(|| Section { states: Box::new([0; 4096]), non_air: 0 });
        let i = local_index(pos);
        let old = BlockState(section.states[i]);
        section.states[i] = state.0;
        if !old.is_air() {
            section.non_air -= 1;
        }
        if !state.is_air() {
            section.non_air += 1;
        }
        if old == state {
            return None;
        }
        if self.cause.is_some() {
            self.cause_set(pos, old, state);
        }
        // Heightmaps, light and section-emptiness bookkeeping have no redstone effect here.
        let new_block = state.block();
        let block_changed = !old.is(new_block);
        let moved_by_piston = fl & flags::UPDATE_MOVE_BY_PISTON != 0;
        let side_effects = fl & flags::UPDATE_SKIP_BLOCK_ENTITY_SIDEEFFECTS == 0;
        if block_changed && old.has_block_entity() && !blocks::should_changed_state_keep_block_entity(state, old) {
            if side_effects {
                if let Some(be) = self.get_block_entity(pos) {
                    blocks::pre_remove_side_effects(self, be, pos, old);
                }
            }
            self.remove_block_entity(pos);
        }
        if (block_changed || blocks::is_rail(new_block)) && (fl & flags::UPDATE_NEIGHBORS != 0 || moved_by_piston) {
            blocks::affect_neighbors_after_removal(self, old, pos, moved_by_piston);
        }
        if !self.get_block_state(pos).is(new_block) {
            return None;
        }
        if fl & flags::UPDATE_SKIP_ON_PLACE == 0 {
            blocks::on_place(self, state, pos, old, moved_by_piston);
        }
        if state.has_block_entity() && self.get_block_state(pos).is(new_block) {
            let mut be = self.get_block_entity(pos);
            if let Some(id) = be {
                if !blocks::block_entity_valid_for(&self.be_arena[id], state) {
                    self.remove_block_entity(pos);
                    be = None;
                }
            }
            match be {
                None => {
                    if let Some(new) = blocks::new_block_entity(pos, state) {
                        self.be_arena.push(new);
                        let id = self.be_arena.len() - 1;
                        self.add_and_register_block_entity(id);
                    }
                }
                Some(id) => {
                    self.be_arena[id].state = state;
                    self.update_block_entity_ticker(id);
                }
            }
        }
        Some(old)
    }

    /// LevelChunk.getBlockEntity(pos, CHECK): a removed entry is dropped and not returned.
    pub fn get_block_entity(&mut self, pos: BlockPos) -> Option<usize> {
        if let Some(h) = &self.holes {
            h.touch(pos);
        }
        let id = *self.block_entities.get(&pos)?;
        if self.be_arena[id].removed {
            self.block_entities.remove(&pos);
            return None;
        }
        Some(id)
    }

    /// Level.setBlockEntity with a new block entity: its arena id.
    pub fn add_block_entity(&mut self, be: BlockEntity) -> usize {
        let pos = be.pos;
        self.be_arena.push(be);
        let id = self.be_arena.len() - 1;
        if self.is_in_valid_bounds(pos) {
            self.add_and_register_block_entity(id);
        }
        id
    }

    /// LevelChunk.addAndRegisterBlockEntity (the chunk is loaded).
    fn add_and_register_block_entity(&mut self, id: usize) {
        self.set_block_entity(id);
        crate::vibration::register(self, id);
        self.update_block_entity_ticker(id);
    }

    /// LevelChunk.setBlockEntity.
    pub fn set_block_entity(&mut self, id: usize) {
        let pos = self.be_arena[id].pos;
        let state = self.get_block_state(pos);
        if !state.has_block_entity() {
            return; // the game logs a warning
        }
        if state != self.be_arena[id].state {
            if !blocks::block_entity_valid_for(&self.be_arena[id], state) {
                return;
            }
            self.be_arena[id].state = state;
        }
        self.be_arena[id].removed = false;
        if let Some(prev) = self.block_entities.insert(pos, id) {
            if prev != id {
                self.be_arena[prev].removed = true;
            }
        }
    }

    /// LevelChunk.updateBlockEntityTicker: a position that already has a ticker wrapper is
    /// rebound in place and keeps its slot in the ticker list.
    fn update_block_entity_ticker(&mut self, id: usize) {
        let pos = self.be_arena[id].pos;
        if !blocks::has_ticker(self.be_arena[id].state) {
            self.remove_block_entity_ticker(pos);
            return;
        }
        match self.tickers_in_level.get(&pos) {
            Some(&w) => self.wrappers[w].bound = Some(id),
            None => {
                self.wrappers.push(TickerWrapper { bound: Some(id) });
                let w = self.wrappers.len() - 1;
                self.add_block_entity_ticker(w);
                self.tickers_in_level.insert(pos, w);
            }
        }
    }

    /// Level.addBlockEntityTicker: pending only while block entities are ticking.
    fn add_block_entity_ticker(&mut self, w: usize) {
        if self.ticking_block_entities {
            self.pending_block_entity_tickers.push(w);
        } else {
            self.block_entity_tickers.push(w);
        }
    }

    fn remove_block_entity_ticker(&mut self, pos: BlockPos) {
        if let Some(w) = self.tickers_in_level.remove(&pos) {
            self.wrappers[w].bound = None;
        }
    }

    /// LevelChunk.removeBlockEntity.
    pub fn remove_block_entity(&mut self, pos: BlockPos) {
        if let Some(id) = self.block_entities.remove(&pos) {
            crate::vibration::unregister(self, id);
            self.be_arena[id].removed = true;
        }
        self.remove_block_entity_ticker(pos);
    }

    fn wrapper_removed(&self, w: usize) -> bool {
        match self.wrappers[w].bound {
            None => true,
            Some(id) => self.be_arena[id].removed,
        }
    }

    /// Level.setBlock.
    pub fn set_block(&mut self, pos: BlockPos, state: BlockState, fl: i32, update_limit: i32) -> bool {
        if self.cause.is_none() {
            return self.set_block_inner(pos, state, fl, update_limit);
        }
        let depth = self.cause_depth();
        let r = self.set_block_inner(pos, state, fl, update_limit);
        self.cause_unwind(depth);
        r
    }

    fn set_block_inner(&mut self, pos: BlockPos, state: BlockState, fl: i32, update_limit: i32) -> bool {
        if !self.is_in_valid_bounds(pos) {
            return false;
        }
        let old = match self.chunk_set_block_state(pos, state, fl) {
            Some(o) => o,
            None => return false,
        };
        let new = self.get_block_state(pos);
        if new == state {
            // sendBlockUpdated: clients only.
            if fl & flags::UPDATE_NEIGHBORS != 0 {
                self.update_neighbors_at(pos, old.block());
                if state.has_analog_output_signal() {
                    self.update_neighbour_for_output_signal(pos, state.block());
                }
            }
            if fl & flags::UPDATE_KNOWN_SHAPE == 0 && update_limit > 0 {
                let nf = fl & !33;
                blocks::update_indirect_neighbour_shapes(self, old, pos, nf, update_limit - 1);
                self.update_neighbour_shapes(state, pos, nf, update_limit - 1);
                blocks::update_indirect_neighbour_shapes(self, state, pos, nf, update_limit - 1);
            }
        }
        true
    }

    pub fn set_block_flags(&mut self, pos: BlockPos, state: BlockState, fl: i32) -> bool {
        self.set_block(pos, state, fl, flags::UPDATE_LIMIT)
    }

    /// Level.setBlockAndUpdate.
    pub fn set_block_and_update(&mut self, pos: BlockPos, state: BlockState) -> bool {
        self.set_block(pos, state, flags::UPDATE_ALL, flags::UPDATE_LIMIT)
    }

    /// Level.removeBlock: the block's fluid stays.
    pub fn remove_block(&mut self, pos: BlockPos, moved_by_piston: bool) -> bool {
        let legacy = self.get_fluid_state(pos).create_legacy_block();
        self.set_block(pos, legacy, 3 | if moved_by_piston { 64 } else { 0 }, flags::UPDATE_LIMIT)
    }

    /// Level.destroyBlock: drops are entities, out of scope, but a hopper must not run after one.
    /// The block's fluid stays.
    pub fn destroy_block(&mut self, pos: BlockPos, drop: bool, update_limit: i32) -> bool {
        let state = self.get_block_state(pos);
        if state.is_air() {
            return false;
        }
        self.items_dropped |= drop && self.block_drops;
        let legacy = FluidState::of(state).create_legacy_block();
        let destroyed = self.set_block(pos, legacy, 3, update_limit);
        if destroyed {
            crate::vibration::game_event(self, crate::vibration::Ev::BlockDestroy, pos, Some(state));
        }
        destroyed
    }

    /// BlockStateBase.updateNeighbourShapes.
    pub fn update_neighbour_shapes(&mut self, state: BlockState, pos: BlockPos, fl: i32, update_limit: i32) {
        for d in Direction::UPDATE_SHAPE_ORDER {
            let n = pos.relative(d);
            self.neighbor_shape_changed(d.opposite(), n, pos, state, fl, update_limit);
        }
    }

    /// Level.updateNeighbourForOutputSignal.
    pub fn update_neighbour_for_output_signal(&mut self, pos: BlockPos, changed: Block) {
        let comparator = Block::by_name("comparator").unwrap();
        for d in Direction::HORIZONTAL {
            let mut rp = pos.relative(d);
            let mut st = self.get_block_state(rp);
            if st.is(comparator) {
                self.neighbor_changed_full(st, rp, changed, false);
            } else if blocks::is_redstone_conductor(self, st, rp) {
                rp = rp.relative(d);
                st = self.get_block_state(rp);
                if st.is(comparator) {
                    self.neighbor_changed_full(st, rp, changed, false);
                }
            }
        }
    }

    /// ServerLevel.updateNeighboursOnBlockSet (the setblock/fill/clone commands' update).
    pub fn update_neighbours_on_block_set(&mut self, pos: BlockPos, old: BlockState) {
        let state = self.get_block_state(pos);
        let new_block = state.block();
        if !old.is(new_block) {
            blocks::affect_neighbors_after_removal(self, old, pos, false);
        }
        self.update_neighbors_at(pos, state.block());
        if state.has_analog_output_signal() {
            self.update_neighbour_for_output_signal(pos, new_block);
        }
    }

    // --- scheduled ticks and block events ---

    pub fn next_sub_tick_count(&mut self) -> i64 {
        let c = self.sub_tick_count;
        self.sub_tick_count += 1;
        c
    }

    /// LevelAccessor.scheduleTick(pos, block, delay, priority).
    pub fn schedule_tick(&mut self, pos: BlockPos, block: Block, delay: i32, priority: TickPriority) {
        let sub = self.next_sub_tick_count();
        let t = self.game_time + delay as i64;
        if self.cause.is_some() {
            let dropped = self.block_ticks.has_scheduled_tick(pos, block);
            self.cause_schedule(pos, block, delay, priority as i32, sub, dropped);
        }
        self.block_ticks.schedule(block, pos, t, priority, sub);
    }

    /// LevelAccessor.scheduleTick(pos, fluid, delay): the same sub-tick counter as block ticks.
    pub fn schedule_fluid_tick(&mut self, pos: BlockPos, fluid: Fluid, delay: i32, priority: TickPriority) {
        let sub = self.next_sub_tick_count();
        let t = self.game_time + delay as i64;
        self.fluid_ticks.schedule(fluid, pos, t, priority, sub);
    }

    pub fn has_scheduled_tick(&self, pos: BlockPos, block: Block) -> bool {
        self.block_ticks.has_scheduled_tick(pos, block)
    }

    pub fn will_tick_this_tick(&mut self, pos: BlockPos, block: Block) -> bool {
        self.block_ticks.will_tick_this_tick(pos, block)
    }

    /// ServerLevel.blockEvent: an ObjectLinkedOpenHashSet, so an equal pending event is not re-added.
    pub fn block_event(&mut self, pos: BlockPos, block: Block, a: i32, b: i32) {
        let e = BlockEventData { pos, block, a, b };
        let added = self.block_event_set.insert(e);
        if added {
            self.block_events.push_back(e);
        }
        if self.cause.is_some() {
            self.cause_block_event(pos, block, a, b, !added);
        }
    }

    /// Forget the queued piston block events (scripted mode starts from none).
    pub fn drop_piston_events(&mut self) {
        let k = crate::blocks::kinds();
        let (piston, sticky) = (k.piston, k.sticky_piston);
        let set = &mut self.block_event_set;
        self.block_events.retain(|e| {
            let keep = e.block != piston && e.block != sticky;
            if !keep {
                set.remove(e);
            }
            keep
        });
    }

    /// ServerLevel.runBlockEvents (every chunk ticks, so nothing is rescheduled).
    fn run_block_events(&mut self) {
        while let Some(e) = self.block_events.pop_front() {
            self.block_event_set.remove(&e);
            let state = self.get_block_state(e.pos);
            if state.is(e.block) {
                self.note(|| format!("event {} {:?} {} {}", e.block.name(), e.pos, e.a, e.b));
                self.cause_enter_run('E', e.pos, e.block, e.a, e.b);
                blocks::trigger_event(self, state, e.pos, e.a, e.b);
                if self.record_fired && self.get_block_state(e.pos) != state {
                    self.fired.push((e.pos, e.a, e.b));
                }
                self.cause_leave();
            } else if self.cause.is_some() {
                // Dropped: the block changed since it was queued. Logged as run, as the microscope does.
                self.cause_enter_run('E', e.pos, e.block, e.a, e.b);
                self.cause_leave();
            }
        }
    }

    /// Level.tickBlockEntities.
    fn tick_block_entities(&mut self) {
        self.ticking_block_entities = true;
        if !self.pending_block_entity_tickers.is_empty() {
            let p = std::mem::take(&mut self.pending_block_entity_tickers);
            self.block_entity_tickers.extend(p);
        }
        let run = self.runs_normally;
        let mut i = 0;
        while i < self.block_entity_tickers.len() {
            let w = self.block_entity_tickers[i];
            if self.wrapper_removed(w) {
                self.block_entity_tickers.remove(i);
                continue;
            }
            if run {
                // BoundTickingBlockEntity.tick: skipped if removed or its state no longer fits.
                let id = self.wrappers[w].bound.unwrap();
                let pos = self.be_arena[id].pos;
                let state = self.get_block_state(pos);
                if !self.be_arena[id].removed && blocks::block_entity_valid_for(&self.be_arena[id], state) {
                    self.cause_enter_run('M', pos, state.block(), 0, 0);
                    blocks::tick_block_entity(self, id, pos, state);
                    self.cause_leave();
                }
            }
            i += 1;
        }
        self.ticking_block_entities = false;
    }

    /// ServerLevel.tick, the phases that can touch redstone, in the decompile's order.
    pub fn tick(&mut self) {
        self.handling_tick = true;
        let runs = self.runs_normally;
        // worldBorder.tick, weather, sleep, sky brightness: no redstone effect.
        if runs {
            self.game_time += 1; // tickTime (and scheduled functions, which the harness never uses)
        }
        if runs {
            let t = self.game_time;
            let ticks = self.block_ticks.collect(t, 65536);
            for (pos, block) in ticks {
                self.block_ticks.mark_run(pos, block);
                // ServerLevel.tickBlock
                let state = self.get_block_state(pos);
                if state.is(block) {
                    self.note(|| format!("tick {} {:?}", block.name(), pos));
                    self.cause_enter_run('S', pos, block, 0, 0);
                    blocks::tick(self, state, pos);
                    self.cause_leave();
                }
            }
            self.block_ticks.cleanup_after_tick();
            let ticks = self.fluid_ticks.collect(t, 65536);
            for (pos, fluid) in ticks {
                self.fluid_ticks.mark_run(pos, fluid);
                // ServerLevel.tickFluid
                let state = self.get_block_state(pos);
                let fs = FluidState::of(state);
                if fs.fluid == fluid {
                    self.note(|| format!("fluid tick {} {:?}", fluid.name(), pos));
                    crate::fluid::tick(self, pos, state, fs);
                }
            }
            self.fluid_ticks.cleanup_after_tick();
        }
        // raids.tick; chunkSource.tick (random ticks, spawning): a build with randomly ticking
        // blocks is refused at load, since the harness runs random_tick_speed 3.
        if runs {
            self.run_block_events();
        }
        self.handling_tick = false;
        // Entities: none. emptyTime stays under 300 because the plot is force-loaded.
        self.tick_block_entities();
        self.cause_power();
    }

    // --- SignalGetter ---

    pub fn get_signal(&self, pos: BlockPos, d: Direction) -> i32 {
        let st = self.get_block_state(pos);
        let s = blocks::get_signal(self, st, pos, d);
        if blocks::is_redstone_conductor(self, st, pos) { s.max(self.get_direct_signal_to(pos)) } else { s }
    }

    pub fn has_signal(&self, pos: BlockPos, d: Direction) -> bool {
        self.get_signal(pos, d) > 0
    }

    pub fn get_direct_signal(&self, pos: BlockPos, d: Direction) -> i32 {
        let st = self.get_block_state(pos);
        blocks::get_direct_signal(self, st, pos, d)
    }

    /// SignalGetter.getDirectSignalTo: D, U, N, S, W, E with an early exit at 15.
    pub fn get_direct_signal_to(&self, pos: BlockPos) -> i32 {
        let mut r = 0;
        for d in [Direction::Down, Direction::Up, Direction::North, Direction::South, Direction::West, Direction::East] {
            r = r.max(self.get_direct_signal(pos.relative(d), d));
            if r >= 15 {
                return r;
            }
        }
        r
    }

    pub fn has_neighbor_signal(&self, pos: BlockPos) -> bool {
        [Direction::Down, Direction::Up, Direction::North, Direction::South, Direction::West, Direction::East]
            .iter()
            .any(|&d| self.get_signal(pos.relative(d), d) > 0)
    }

    pub fn get_best_neighbor_signal(&self, pos: BlockPos) -> i32 {
        let mut best = 0;
        for d in Direction::VALUES {
            let s = self.get_signal(pos.relative(d), d);
            if s >= 15 {
                return 15;
            }
            best = best.max(s);
        }
        best
    }
}
