//! Lazy cells: a cell whose block is not chosen yet holds a set of alphabet states (its domain)
//! and is decided only as far as the game's code asks. A read through `get_block_state` picks
//! one state; the typed reads at the dispatch sites (a shape update, a neighbour update, a
//! signal query) only split the domain into the classes that read can tell apart, so a cell
//! no action distinguishes stays undecided. Every choice goes through `pick`, in execution
//! order, so replaying a tick from its start with a prefix of choices walks the tree of
//! distinguishable designs (scripts/lazy, src/bin/lazy.rs).
//!
//! Invariant: an undecided cell is in the state it was placed in (strict placement, never
//! touched), so the class tables below describe placed states only. A state that does anything
//! on its own after a strict placement (a block entity, a scheduled tick) cannot be lazy:
//! `Lazy::new` refuses it.

use crate::blocks::{self, Kind};
use crate::core::{BlockPos, Direction};
use crate::level::Level;
use crate::state::{Block, BlockState};
use std::cell::{Cell, RefCell};
use std::collections::HashMap;

#[derive(Clone)]
pub struct Lazy {
    /// The marker an undecided cell holds in the chunk sections.
    pub poison: BlockState,
    pub alpha: Vec<BlockState>,
    index: HashMap<BlockPos, u32>,
    pub pos: Vec<BlockPos>,
    /// Per lazy cell: the alphabet states still possible (one bit: decided, and that state is
    /// what the cell was placed as, whatever it has become since).
    pub dom: RefCell<Vec<u128>>,
    /// Choices of this replay unit: (group taken, groups there were, cell).
    pub script: RefCell<Vec<(u8, u8, u32)>>,
    pub cursor: Cell<usize>,
    /// Path-following: per lazy cell the alphabet index of a concrete design, whose group is
    /// taken at every choice.
    pub guide: Option<Vec<u8>>,
    /// Typed reads on; off, every read decides the cell (the reference engine).
    pub hooks: bool,
    /// Cells a block may be set in (inclusive box); a write outside sets `escaped`.
    pub bounds: Option<(BlockPos, BlockPos)>,
    pub escaped: Cell<bool>,
    shape_inert: Vec<[bool; 6]>,
    /// 0: ignores neighbour updates; 1: reacts only to power; 2: anything else.
    nb_class: Vec<u8>,
    /// The state's own signal towards each direction, or -1 where it depends on the level.
    sig: Vec<[i16; 6]>,
    dsig: Vec<[i16; 6]>,
    conductor: Vec<bool>,
    /// States that need a real placement (a block entity): deciding a cell to one stops the
    /// unit with `Restart`, and the driver places it before running the unit again.
    pub eager: Vec<bool>,
    pub restart: Cell<Option<(u32, u8)>>,
    /// How each state is placed (for trying one out): the parsed block and its NBT.
    pub inputs: Vec<(crate::commands::BlockInput, Option<crate::nbt::Value>)>,
    /// This level is a throwaway copy trying one state: a choice there marks it `impure`.
    pub in_trial: bool,
    pub impure: Cell<bool>,
    /// The order states are tried in (groups are numbered by their first state in it).
    pub order: Vec<u8>,
    /// Print where each new choice came from (LAZY_TRACE).
    pub trace: bool,
    /// Decisions made (all units), for reports.
    pub picks: Cell<u64>,
}

/// The panic payload of a unit stopped for an eager placement.
pub struct Restart;

/// A run held to another run's block changes: every change outside the lazy cells must be
/// the next one of `rows[row]`, or the unit stops with `HoldFail`. With `record` the changes
/// are collected instead.
#[derive(Clone, Default)]
pub struct Hold {
    pub rows: std::sync::Arc<Vec<Vec<(BlockPos, BlockState)>>>,
    pub row: usize,
    pub next: usize,
    pub record: Option<Vec<(BlockPos, BlockState)>>,
}

/// The panic payload of a unit stopped by a block change the held run does not make.
pub struct HoldFail;

// A level with lazy cells is driven by one thread at a time (each searcher thread clones its
// own); the interior cells are only reached through that thread's &Level.
unsafe impl Sync for Lazy {}

fn own_signal(s: BlockState, d: Direction, direct: bool) -> i16 {
    match blocks::kind(s) {
        Kind::Plain | Kind::Piston | Kind::StickyPiston | Kind::Trapdoor | Kind::NoteBlock | Kind::Lamp => 0,
        Kind::RedstoneBlock => {
            if direct {
                0
            } else {
                15
            }
        }
        Kind::Observer => blocks::observer::get_signal(s, d) as i16,
        Kind::Torch => (if direct { blocks::torch::get_direct_signal(s, d) } else { blocks::torch::get_signal(s, d) }) as i16,
        // A diode's signal reads the level only for a powered comparator's output.
        Kind::Diode if !s.get_bool("powered") || s.get_dir("facing") != d => 0,
        Kind::Diode if s.is(blocks::kinds().repeater) => 15,
        _ => -1,
    }
}

impl Lazy {
    pub fn new(alpha: Vec<BlockState>, cells: Vec<BlockPos>) -> Lazy {
        assert!(alpha.len() <= 128, "at most 128 alphabet states");
        let poison = BlockState::parse("structure_void").unwrap();
        let mut shape_inert = vec![];
        let mut nb_class = vec![];
        let mut sig = vec![];
        let mut dsig = vec![];
        let mut conductor = vec![];
        for &s in &alpha {
            assert!(s != poison, "structure_void marks undecided cells");
            let k = blocks::kind(s);
            let mut si = [false; 6];
            for d in Direction::VALUES {
                si[d as usize] = match k {
                    Kind::Plain | Kind::RedstoneBlock | Kind::Piston | Kind::StickyPiston | Kind::Trapdoor | Kind::Lamp => true,
                    Kind::Observer => s.get_dir("facing") != d || s.get_bool("powered"),
                    Kind::NoteBlock => !matches!(d, Direction::Up | Direction::Down),
                    _ => false,
                };
            }
            shape_inert.push(si);
            nb_class.push(match k {
                Kind::Plain | Kind::RedstoneBlock | Kind::Observer => 0,
                Kind::Piston | Kind::StickyPiston if !s.get_bool("extended") => 1,
                Kind::Trapdoor | Kind::NoteBlock if !s.get_bool("powered") => 1,
                _ => 2,
            });
            let mut a = [0i16; 6];
            let mut b = [0i16; 6];
            for d in Direction::VALUES {
                a[d as usize] = own_signal(s, d, false);
                b[d as usize] = own_signal(s, d, true);
            }
            sig.push(a);
            dsig.push(b);
            conductor.push(s.is_redstone_conductor());
        }
        let index_len = alpha.len();
        let index = cells.iter().enumerate().map(|(i, &p)| (p, i as u32)).collect();
        let full = if alpha.len() == 128 { u128::MAX } else { (1u128 << alpha.len()) - 1 };
        Lazy {
            poison,
            dom: RefCell::new(vec![full; cells.len()]),
            alpha,
            index,
            pos: cells,
            script: RefCell::new(vec![]),
            cursor: Cell::new(0),
            guide: None,
            hooks: true,
            bounds: None,
            escaped: Cell::new(false),
            shape_inert,
            nb_class,
            sig,
            dsig,
            conductor,
            eager: vec![],
            restart: Cell::new(None),
            inputs: vec![],
            in_trial: false,
            impure: Cell::new(false),
            order: (0..index_len as u8).collect(),
            trace: std::env::var_os("LAZY_TRACE").is_some(),
            picks: Cell::new(0),
        }
    }

    pub fn cell(&self, p: BlockPos) -> Option<usize> {
        self.index.get(&p).map(|&i| i as usize)
    }

    /// Take one of `n` groups: the guide's, the script's, or the first (recorded).
    fn pick(&self, n: usize, cell: usize, guided: impl FnOnce() -> usize) -> usize {
        if self.in_trial {
            self.impure.set(true);
            return 0;
        }
        let c = self.cursor.get();
        self.cursor.set(c + 1);
        let mut script = self.script.borrow_mut();
        if self.guide.is_some() {
            let g = guided();
            script.truncate(c);
            script.push((g as u8, n as u8, cell as u32));
            return g;
        }
        if c < script.len() {
            assert_eq!((script[c].1 as usize, script[c].2 as usize), (n, cell), "replay diverged");
            return script[c].0 as usize;
        }
        self.picks.set(self.picks.get() + 1);
        script.push((0, n as u8, cell as u32));
        if self.trace {
            let bt = format!("{}", std::backtrace::Backtrace::force_capture());
            let fr: Vec<&str> = bt.lines().filter(|l| l.contains("redsim::") && !l.contains("lazy::Lazy")).take(4).map(|l| l.trim().rsplit("redsim::").next().unwrap_or("")).collect();
            eprintln!("pick {n} {}", fr.join(" < "));
        }
        0
    }

    /// Split the cell's domain by `key` and keep one group; that group's key.
    fn split<K: PartialEq + Copy>(&self, cell: usize, key: impl Fn(usize) -> K) -> K {
        let d = self.dom.borrow()[cell];
        let mut groups: Vec<(K, u128)> = Vec::new();
        for &v in &self.order {
            let v = v as usize;
            if d >> v & 1 == 0 {
                continue;
            }
            let k = key(v);
            match groups.iter_mut().find(|g| g.0 == k) {
                Some(g) => g.1 |= 1u128 << v,
                None => groups.push((k, 1u128 << v)),
            }
        }
        if groups.len() == 1 {
            return groups[0].0;
        }
        let g = self.pick(groups.len(), cell, || {
            let want = self.guide.as_ref().unwrap()[cell];
            groups.iter().position(|g| g.1 >> want & 1 == 1).expect("the guide's state left the domain")
        });
        let m = groups[g].1;
        self.dom.borrow_mut()[cell] = m;
        if !self.in_trial && m.count_ones() == 1 && self.eager.get(m.trailing_zeros() as usize) == Some(&true) {
            self.restart.set(Some((cell as u32, m.trailing_zeros() as u8)));
            std::panic::panic_any(Restart);
        }
        groups[g].0
    }

    fn decide(&self, cell: usize) -> BlockState {
        let v = self.split(cell, |v| v);
        self.alpha[v]
    }

    pub fn decided(&self, cell: usize) -> Option<BlockState> {
        let d = self.dom.borrow()[cell];
        (d.count_ones() == 1).then(|| self.alpha[d.trailing_zeros() as usize])
    }
}

impl Level {
    /// The lazy cell at `p` if it is still as placed (the section holds the marker).
    fn lazy_at(&self, p: BlockPos, raw: BlockState) -> Option<(&Lazy, usize)> {
        let l = self.lazy.as_deref()?;
        if raw != l.poison {
            return None;
        }
        l.cell(p).map(|c| (l, c))
    }

    /// What `get_block_state` returns for the marker: the cell's state, decided now if need be.
    pub(crate) fn lazy_read(&self, p: BlockPos, raw: BlockState) -> BlockState {
        match self.lazy_at(p, raw) {
            Some((l, c)) => l.decide(c),
            None => raw,
        }
    }

    /// An undecided cell (more than one state left) with typed reads on.
    fn lazy_open(&self, p: BlockPos) -> Option<(&Lazy, usize)> {
        let l = self.lazy.as_deref()?;
        if !l.hooks {
            return None;
        }
        let raw = self.raw_state(p);
        if raw != l.poison {
            return None;
        }
        let c = l.cell(p)?;
        (l.dom.borrow()[c].count_ones() > 1).then_some((l, c))
    }

    pub(crate) fn lazy_undecided(&self, p: BlockPos) -> bool {
        self.lazy_open(p).is_some()
    }

    /// The states in `vals` that do nothing at all when `run` (one handler call) reaches the
    /// cell holding them, each tried on a throwaway copy of the level as it is now. A state
    /// whose handler has to choose for another lazy cell, or panics, is not counted.
    fn lazy_try(&self, c: usize, p: BlockPos, vals: u128, run: &dyn Fn(&mut Level, BlockState) -> bool) -> u128 {
        let l = self.lazy.as_deref().unwrap();
        if l.in_trial || l.inputs.is_empty() {
            return 0;
        }
        let mut inert = 0u128;
        let mut scratch: Option<Level> = None;
        for v in 0..l.alpha.len() {
            if vals >> v & 1 == 0 {
                continue;
            }
            let mut t = scratch.take().unwrap_or_else(|| {
                let mut t = self.clone();
                t.lazy.as_mut().unwrap().in_trial = true;
                t
            });
            let quiet = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                let tl = t.lazy.as_ref().unwrap();
                tl.dom.borrow_mut()[c] = 1u128 << v;
                tl.impure.set(false);
                t.raw_set(p, BlockState::AIR);
                let (input, nbt) = &l.inputs[v];
                match nbt {
                    None => {
                        crate::commands::setblock(&mut t, p, input, true);
                    }
                    Some(n) => {
                        crate::commands::setblock_nbt(&mut t, p, input, true, n).unwrap();
                    }
                }
                let before = t.effects;
                let state = t.raw_state(p);
                let changed = run(&mut t, state);
                !changed && t.effects == before && !t.lazy.as_ref().unwrap().impure.get()
            }));
            if matches!(quiet, Ok(true)) {
                inert |= 1u128 << v;
                if !l.alpha[v].has_block_entity() {
                    t.raw_set(p, l.poison);
                    scratch = Some(t);
                }
            }
        }
        inert
    }

    /// A shape update from `d` reaches `p`: true when the cell is left in a class that ignores it.
    pub(crate) fn lazy_shape_inert(&self, p: BlockPos, d: Direction, neighbor_pos: BlockPos, neighbor_state: BlockState) -> bool {
        let Some((l, c)) = self.lazy_open(p) else { return false };
        let dom = l.dom.borrow()[c];
        let fixed = (0..l.alpha.len()).filter(|&v| l.shape_inert[v][d as usize]).fold(0u128, |m, v| m | 1u128 << v);
        let rest = dom & !fixed;
        let tried = if rest == 0 {
            0
        } else {
            self.lazy_try(c, p, rest, &|t, s| blocks::update_shape(t, s, p, d, neighbor_pos, neighbor_state) != s)
        };
        let inert = fixed | tried;
        l.split(c, |v| if inert >> v & 1 == 1 { usize::MAX } else { v }) == usize::MAX
    }

    /// A neighbour update reaches `p`: true when the cell is left in a class that does nothing.
    pub(crate) fn lazy_neighbor_inert(&self, p: BlockPos, block: Block) -> bool {
        let Some((l, c)) = self.lazy_open(p) else { return false };
        let dom = l.dom.borrow()[c];
        let other = (0..l.alpha.len()).filter(|&v| l.nb_class[v] == 2).fold(0u128, |m, v| m | 1u128 << v) & dom;
        let tried = if other == 0 {
            0
        } else {
            self.lazy_try(c, p, other, &|t, s| {
                blocks::neighbor_changed(t, s, p, block, false);
                false
            })
        };
        let k = l.split(c, |v| match l.nb_class[v] {
            0 => usize::MAX,
            1 => usize::MAX - 1,
            _ if tried >> v & 1 == 1 => usize::MAX,
            _ => v,
        });
        if k == usize::MAX {
            return true;
        }
        if k == usize::MAX - 1 {
            // Pistons, note blocks and trapdoors as placed change only when a signal reaches
            // them (a piston also through the cell above); without one the class stays whole.
            let above = p.above();
            let powered = Direction::VALUES.iter().any(|&d| self.has_signal(p.relative(d), d))
                || Direction::VALUES.iter().any(|&d| d != Direction::Down && self.has_signal(above.relative(d), d));
            if !powered {
                return true;
            }
            l.decide(c);
        }
        false
    }

    /// `get_signal(p, d)` of an undecided cell, deciding only what the answer needs.
    pub(crate) fn lazy_signal(&self, p: BlockPos, d: Direction) -> Option<i32> {
        let (l, c) = self.lazy_open(p)?;
        let s = l.split(c, |v| if l.sig[v][d as usize] >= 0 { l.sig[v][d as usize] as i32 } else { 1000 + v as i32 });
        if s >= 1000 {
            return None;
        }
        if s >= 15 {
            return Some(s);
        }
        let direct = self.get_direct_signal_to(p);
        if direct <= s {
            return Some(s);
        }
        let conducts = l.split(c, |v| l.conductor[v]);
        Some(if conducts { direct } else { s })
    }

    pub(crate) fn lazy_direct_signal(&self, p: BlockPos, d: Direction) -> Option<i32> {
        let (l, c) = self.lazy_open(p)?;
        let s = l.split(c, |v| if l.dsig[v][d as usize] >= 0 { l.dsig[v][d as usize] as i32 } else { 1000 + v as i32 });
        (s < 1000).then_some(s)
    }

    /// Before a write to `p`: the old state of a lazy cell (decided now), and the bounds check.
    pub(crate) fn lazy_before_set(&self, p: BlockPos, raw: BlockState) -> BlockState {
        if let Some(l) = self.lazy.as_deref() {
            if let Some((lo, hi)) = l.bounds {
                if p.x < lo.x || p.x > hi.x || p.y < lo.y || p.y > hi.y || p.z < lo.z || p.z > hi.z {
                    l.escaped.set(true);
                }
            }
        }
        self.lazy_read(p, raw)
    }

    pub(crate) fn hold_write(&mut self, pos: BlockPos, state: BlockState) {
        if self.lazy.as_deref().is_some_and(|l| l.cell(pos).is_some()) {
            return;
        }
        let h = self.hold.as_mut().unwrap();
        if let Some(r) = h.record.as_mut() {
            r.push((pos, state));
        } else if h.rows[h.row].get(h.next) == Some(&(pos, state)) {
            h.next += 1;
        } else {
            std::panic::panic_any(HoldFail);
        }
    }

    /// A lazy cell decided to a state with a block entity gets it when first asked for (or at
    /// the flush): the placement the build would have made.
    pub(crate) fn lazy_materialise(&mut self, pos: BlockPos) {
        let Some(l) = self.lazy.as_deref() else { return };
        let Some(c) = l.cell(pos) else { return };
        if self.raw_state(pos) != l.poison {
            return;
        }
        let Some(s) = l.decided(c) else { return };
        if !s.has_block_entity() {
            return;
        }
        let v = l.dom.borrow()[c].trailing_zeros() as usize;
        let (input, nbt) = l.inputs[v].clone();
        let (effects, hold) = (self.effects, self.hold.take());
        self.raw_set(pos, BlockState::AIR);
        match nbt {
            None => {
                crate::commands::setblock(self, pos, &input, true);
            }
            Some(n) => {
                crate::commands::setblock_nbt(self, pos, &input, true, &n).unwrap();
            }
        }
        self.effects = effects;
        self.hold = hold;
    }

    /// Make `cells` lazy over `alpha`: each holds the marker until decided.
    pub fn make_lazy(&mut self, inputs: Vec<(crate::commands::BlockInput, Option<crate::nbt::Value>)>, cells: Vec<BlockPos>) {
        let mut l = Lazy::new(inputs.iter().map(|i| i.0.state).collect(), cells);
        // A comparator's block entity can wait (lazy_materialise): with none its output reads 0, as placed.
        let comparator = blocks::kinds().comparator;
        l.eager = inputs.iter().map(|i| i.0.state.has_block_entity() && !i.0.state.is(comparator)).collect();
        for i in &inputs {
            let zero = i.1.as_ref().is_none_or(|n| n.get("OutputSignal").and_then(crate::nbt::Value::as_int) == Some(0) && n.keys().len() == 1);
            assert!(!i.0.state.is(comparator) || zero, "a lazy comparator must be placed with OutputSignal 0");
        }
        l.inputs = inputs;
        for &p in &l.pos {
            self.raw_set(p, l.poison);
        }
        self.lazy = Some(Box::new(l));
    }

    /// Restrict a lazy cell to the alphabet states in `mask`.
    pub fn lazy_restrict(&mut self, p: BlockPos, mask: u128) {
        let l = self.lazy.as_deref().unwrap();
        let c = l.cell(p).expect("not a lazy cell");
        l.dom.borrow_mut()[c] &= mask;
        assert!(l.dom.borrow()[c] != 0, "empty domain");
    }

    /// Write decided cells into the sections (between ticks).
    pub fn lazy_flush(&mut self) {
        let Some(l) = self.lazy.as_deref() else { return };
        let mut todo = vec![];
        for (c, &p) in l.pos.iter().enumerate() {
            if self.raw_state(p) == l.poison {
                if let Some(s) = l.decided(c) {
                    todo.push((p, s));
                }
            }
        }
        for (p, s) in todo {
            if s.has_block_entity() {
                self.lazy_materialise(p);
            } else {
                self.raw_set(p, s);
            }
        }
    }

    /// Nothing pending: no scheduled tick, block event or ticking block entity.
    pub fn quiescent(&self) -> bool {
        self.block_ticks.is_empty() && self.block_events.is_empty() && !self.any_ticker()
    }
}

pub fn block_of(name: &str) -> Block {
    Block::by_name(name).unwrap()
}
