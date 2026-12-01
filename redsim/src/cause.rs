//! The opt-in causal log: for every state change, what caused it. Off (`Level::cause` is None)
//! it costs one branch per hook. On, it keeps one event per change, scheduled tick, block event
//! and refused piston move, each with the event it came from, so a chain can be walked back to
//! a harness command. Neighbour and shape updates are kept only when something under them is
//! (`full` keeps every one, in the microscope's line kinds, for the order cross-check).
//!
//! Kinds: C command, B block changed (old>new), P tick scheduled, p scheduling dropped (one was
//! pending), S scheduled tick run, Q block event queued, q dropped, E block event run, N
//! neighbour update delivered (pos told, other: the block that changed), U shape update (pos
//! told, other: the neighbour), M moving block's tick, V block moved by a piston (pos: from,
//! other: to; text "push" or "glue x y z", the slime or honey that carried it), X piston move
//! refused (other: the block in the way), W power into a block that changed (other: source,
//! via: the block it went through; text: path and strength).

use crate::blocks::{self, kinds, Kind};
use crate::core::{BlockPos, Direction};
use crate::level::Level;
use crate::state::{Block, BlockState};
use std::collections::HashMap;

#[derive(Clone, Debug)]
pub struct Event {
    pub kind: char,
    pub tick: i64,
    pub pos: BlockPos,
    pub other: BlockPos,
    pub via: BlockPos,
    pub parent: i32,
    pub text: String,
}

#[derive(Clone, Debug)]
struct Frame {
    id: i32,
    pending: Option<Event>,
}

#[derive(Clone, Default)]
pub struct CauseLog {
    pub events: Vec<Event>,
    pub full: bool,
    frames: Vec<Frame>,
    ticks: HashMap<(BlockPos, Block), i32>,
    block_events: HashMap<(BlockPos, Block, i32, i32), i32>,
    moving: HashMap<BlockPos, i32>,
    changed: Vec<BlockPos>,
    /// Cause ids beside the neighbour updater's stack and added lists.
    pub stack: Vec<i32>,
    pub added: Vec<i32>,
}

impl CauseLog {
    /// Adds an event under what is running now.
    fn push_here(&mut self, mut e: Event) -> i32 {
        e.parent = self.top();
        self.push(e)
    }

    fn push(&mut self, e: Event) -> i32 {
        self.events.push(e);
        self.events.len() as i32 - 1
    }

    /// The innermost frame's event id, materialising lazy frames.
    fn top(&mut self) -> i32 {
        let n = self.frames.len();
        for i in 0..n {
            if self.frames[i].id < 0 {
                let e = self.frames[i].pending.take().unwrap();
                self.events.push(e);
                self.frames[i].id = self.events.len() as i32 - 1;
            }
        }
        self.frames.last().map_or(-1, |f| f.id)
    }

    fn enter(&mut self, e: Event) {
        if self.full {
            let id = self.push(e);
            self.frames.push(Frame { id, pending: None });
        } else {
            self.frames.push(Frame { id: -1, pending: Some(e) });
        }
    }

    fn enter_id(&mut self, id: i32) {
        self.frames.push(Frame { id, pending: None });
    }
}

fn ev(kind: char, tick: i64, pos: BlockPos, other: BlockPos, parent: i32, text: String) -> Event {
    Event { kind, tick, pos, other, via: other, parent, text }
}

fn coords(p: BlockPos) -> String {
    format!("{} {} {}", p.x, p.y, p.z)
}

impl Level {
    pub fn cause_on(&mut self, full: bool) {
        self.cause = Some(Box::new(CauseLog { full, ..Default::default() }));
    }

    pub fn cause_depth(&self) -> usize {
        self.cause.as_ref().map_or(0, |c| c.frames.len())
    }

    pub fn cause_unwind(&mut self, depth: usize) {
        if let Some(c) = self.cause.as_mut() {
            c.frames.truncate(depth);
        }
    }

    /// A harness command: everything until `cause_end` comes from it.
    pub fn cause_command(&mut self, text: &str) {
        let t = self.game_time;
        if let Some(c) = self.cause.as_mut() {
            c.frames.clear();
            let id = c.push(ev('C', t, BlockPos::new(0, 0, 0), BlockPos::new(0, 0, 0), -1, text.to_string()));
            c.enter_id(id);
        }
    }

    pub fn cause_end(&mut self) {
        if self.cause.is_some() {
            self.cause_power();
            self.cause.as_mut().unwrap().frames.clear();
        }
    }

    /// The id of what is running now, for an update queued now.
    pub fn cause_now(&mut self) -> i32 {
        self.cause.as_mut().map_or(-1, |c| c.top())
    }

    /// A state change; its frame stays open until the caller unwinds past it.
    pub fn cause_set(&mut self, pos: BlockPos, old: BlockState, new: BlockState) {
        let t = self.game_time;
        if let Some(c) = self.cause.as_mut() {
            let text = format!("{}>{}", old.to_string_full(), new.to_string_full());
            let id = c.push_here(ev('B', t, pos, pos, -1, text));
            if new.is(kinds().moving_piston) {
                c.moving.insert(pos, id);
            }
            c.changed.push(pos);
            c.enter_id(id);
        }
    }

    pub fn cause_schedule(&mut self, pos: BlockPos, block: Block, delay: i32, priority: i32, order: i64, dropped: bool) {
        let t = self.game_time;
        if let Some(c) = self.cause.as_mut() {
            let text = format!("{} {} {} {}", block.name(), delay, priority, order);
            let id = c.push_here(ev(if dropped { 'p' } else { 'P' }, t, pos, pos, -1, text));
            if !dropped {
                c.ticks.insert((pos, block), id);
            }
        }
    }

    pub fn cause_block_event(&mut self, pos: BlockPos, block: Block, a: i32, b: i32, dropped: bool) {
        let t = self.game_time;
        if let Some(c) = self.cause.as_mut() {
            let id = c.push_here(ev(if dropped { 'q' } else { 'Q' }, t, pos, pos, -1, format!("{} {} {}", block.name(), a, b)));
            if !dropped {
                c.block_events.insert((pos, block, a, b), id);
            }
        }
    }

    /// Enters a scheduled tick (S), block event (E) or moving block's tick (M).
    pub fn cause_enter_run(&mut self, kind: char, pos: BlockPos, block: Block, a: i32, b: i32) {
        let t = self.game_time;
        if let Some(c) = self.cause.as_mut() {
            let parent = match kind {
                'S' => c.ticks.remove(&(pos, block)),
                'E' => c.block_events.remove(&(pos, block, a, b)),
                _ => c.moving.get(&pos).copied(),
            }
            .unwrap_or(-1);
            let text = if kind == 'E' { format!("{} {} {}", block.name(), a, b) } else { block.name().to_string() };
            let e = ev(kind, t, pos, pos, parent, text);
            if kind == 'M' {
                c.enter(e);
            } else {
                c.frames.clear();
                let id = c.push(e);
                c.enter_id(id);
            }
        }
    }

    /// Enters a neighbour (N) or shape (U) update delivered to `pos` from `other`.
    pub fn cause_enter_update(&mut self, kind: char, pos: BlockPos, other: BlockPos, parent: i32, text: impl FnOnce() -> String) {
        let t = self.game_time;
        if let Some(c) = self.cause.as_mut() {
            c.enter(ev(kind, t, pos, other, parent, text()));
        }
    }

    pub fn cause_leave(&mut self) {
        if let Some(c) = self.cause.as_mut() {
            c.frames.pop();
        }
    }

    pub fn cause_note(&mut self, kind: char, pos: BlockPos, other: BlockPos, text: impl FnOnce() -> String) {
        let t = self.game_time;
        if let Some(c) = self.cause.as_mut() {
            c.push_here(ev(kind, t, pos, other, -1, text()));
        }
    }

    /// W events: what powers each block that changed since the last call, as it is now.
    pub fn cause_power(&mut self) {
        let Some(c) = self.cause.as_mut() else { return };
        let mut changed = std::mem::take(&mut c.changed);
        changed.sort_by_key(|p| (p.x, p.y, p.z));
        changed.dedup();
        let t = self.game_time;
        let mut found = Vec::new();
        for p in changed {
            for s in power_sources(self, p) {
                found.push((p, s));
            }
        }
        let c = self.cause.as_mut().unwrap();
        for (p, s) in found {
            c.events.push(Event { kind: 'W', tick: t, pos: p, other: s.source, via: s.via, parent: -1, text: format!("{} {}", s.path, s.strength) });
        }
    }
}

pub struct Source {
    pub source: BlockPos,
    pub via: BlockPos,
    /// "direct", "strong" (through a block a diode, torch or observer powers), "weak" (through
    /// a block dust powers), "qc" (quasi-connectivity: into the block above), "dust" (dust from
    /// dust), "observes".
    pub path: &'static str,
    pub strength: i32,
}

/// The blocks whose signal `pos` reads on its input sides, now, and the path each takes.
pub fn power_sources(level: &Level, pos: BlockPos) -> Vec<Source> {
    let state = level.get_block_state(pos);
    let k = kinds();
    let mut out = Vec::new();
    match blocks::kind(state) {
        Kind::Diode => {
            let f = state.get_dir("facing");
            into(level, pos.relative(f), f, pos, "", &mut out);
            if state.is(k.comparator) || state.is(k.repeater) {
                for d in Direction::HORIZONTAL.into_iter().filter(|&d| d != f && d != f.opposite()) {
                    let n = pos.relative(d);
                    let s = level.get_direct_signal(n, d);
                    if s > 0 {
                        out.push(Source { source: n, via: n, path: "side", strength: s });
                    }
                }
            }
        }
        Kind::Torch => {
            let d = if state.is(k.redstone_wall_torch) { state.get_dir("facing").opposite() } else { Direction::Down };
            into(level, pos.relative(d), d, pos, "", &mut out);
        }
        Kind::Observer => {
            let n = pos.relative(state.get_dir("facing"));
            out.push(Source { source: n, via: n, path: "observes", strength: 0 });
        }
        Kind::RedstoneWire => {
            let own = state.get("power").and_then(|v| v.parse::<i32>().ok()).unwrap_or(0);
            for d in Direction::HORIZONTAL {
                let n = pos.relative(d);
                for m in [n, n.above(), n.below()] {
                    let s = level.get_block_state(m);
                    if s.is(k.redstone_wire) && s.get("power").and_then(|v| v.parse::<i32>().ok()) == Some(own + 1) {
                        out.push(Source { source: m, via: m, path: "dust", strength: own + 1 });
                    }
                }
            }
            for d in Direction::VALUES {
                let n = pos.relative(d);
                if !level.get_block_state(n).is(k.redstone_wire) {
                    into(level, n, d, pos, "", &mut out);
                }
            }
        }
        Kind::Piston | Kind::StickyPiston | Kind::Dispenser => {
            let facing = state.get_dir("facing");
            for d in Direction::VALUES {
                if !(blocks::kind(state) != Kind::Dispenser && d == facing) {
                    into(level, pos.relative(d), d, pos, "", &mut out);
                }
            }
            let above = pos.above();
            for d in Direction::VALUES {
                if d != Direction::Down {
                    into(level, above.relative(d), d, above, "qc", &mut out);
                }
            }
        }
        Kind::Plain | Kind::Unported | Kind::MovingPiston | Kind::PistonHead | Kind::RedstoneBlock => {}
        _ => {
            for d in Direction::VALUES {
                into(level, pos.relative(d), d, pos, "", &mut out);
            }
        }
    }
    out
}

/// The signal `n` gives toward `d` (into `target`), split into its own and what flows through it.
fn into(level: &Level, n: BlockPos, d: Direction, target: BlockPos, tag: &'static str, out: &mut Vec<Source>) {
    let st = level.get_block_state(n);
    let own = blocks::get_signal(level, st, n, d);
    if own > 0 {
        out.push(Source { source: n, via: n, path: if tag.is_empty() { "direct" } else { tag }, strength: own });
    }
    if blocks::is_redstone_conductor(level, st, n) {
        for d2 in Direction::VALUES {
            let m = n.relative(d2);
            if m == target {
                continue;
            }
            let s = level.get_direct_signal(m, d2);
            if s > 0 {
                let dust = level.get_block_state(m).is(kinds().redstone_wire);
                let path = match (tag.is_empty(), dust) {
                    (true, true) => "weak",
                    (true, false) => "strong",
                    (false, _) => "qc",
                };
                out.push(Source { source: m, via: n, path, strength: s });
            }
        }
    }
}

/// The microscope's events.log line for an event, or None for kinds it does not log.
pub fn microscope_line(e: &Event) -> Option<String> {
    Some(match e.kind {
        'S' => format!("S {} {}", coords(e.pos), e.text),
        'P' => format!("P {} {}", coords(e.pos), e.text),
        'Q' => format!("Q {} {}", coords(e.pos), e.text),
        'E' => format!("E {} {}", coords(e.pos), e.text),
        'N' => format!("N {} {}", coords(e.pos), e.text),
        'U' => format!("U {} {}", coords(e.pos), e.text),
        _ => return None,
    })
}
