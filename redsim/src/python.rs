//! `import redsim`: the level and the harness's commands, for py/simrig.py.

use crate::commands::{clone_self, setblock, BlockInput};
use crate::core::BlockPos;
use crate::level::Level;
use crate::state::BlockState;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

#[pyclass(unsendable)]
pub struct Sim {
    level: Level,
}

fn pos(p: (i32, i32, i32)) -> BlockPos {
    BlockPos::new(p.0, p.1, p.2)
}

#[pymethods]
impl Sim {
    #[new]
    fn new() -> Self {
        Sim { level: Level::new() }
    }

    /// `setblock` at an absolute position: whether the command succeeded.
    #[pyo3(signature = (p, block, strict=false))]
    fn setblock(&mut self, p: (i32, i32, i32), block: &str, strict: bool) -> PyResult<bool> {
        let b = BlockInput::parse(block.trim_start_matches("minecraft:"))
            .ok_or_else(|| PyValueError::new_err(format!("unknown block state {block}")))?;
        Ok(setblock(&mut self.level, pos(p), &b, strict))
    }

    /// `setblock` with block-entity NBT; a ValueError names NBT the simulator does not model.
    #[pyo3(signature = (p, block, nbt, strict=false))]
    fn setblock_nbt(&mut self, p: (i32, i32, i32), block: &str, nbt: &str, strict: bool) -> PyResult<bool> {
        let b = BlockInput::parse(block.trim_start_matches("minecraft:"))
            .ok_or_else(|| PyValueError::new_err(format!("unknown block state {block}")))?;
        let v = crate::nbt::parse(nbt).map_err(|e| PyValueError::new_err(format!("NBT not modelled: {nbt}: {e}")))?;
        crate::commands::setblock_nbt(&mut self.level, pos(p), &b, strict, &v).map_err(|e| PyValueError::new_err(format!("NBT not modelled: {e}")))
    }

    /// The block entity's data as `data get` sees it (saveWithoutMetadata), as SNBT; None when
    /// there is no block entity, a ValueError when its data is not modelled.
    fn be_nbt(&mut self, p: (i32, i32, i32)) -> PyResult<Option<String>> {
        let Some(be) = self.level.get_block_entity(pos(p)) else { return Ok(None) };
        match crate::commands::be_save(&self.level, be) {
            Some(v) => Ok(Some(crate::nbt::to_snbt(&v))),
            None => Err(PyValueError::new_err(format!("block-entity data of {} not modelled", self.level.be_arena[be].state.block().name()))),
        }
    }

    /// BlockDataAccessor.setData: load the data, then setChanged.
    fn be_load(&mut self, p: (i32, i32, i32), nbt: &str) -> PyResult<()> {
        let v = crate::nbt::parse(nbt).map_err(|e| PyValueError::new_err(format!("NBT not modelled: {nbt}: {e}")))?;
        let be = self.level.get_block_entity(pos(p)).ok_or_else(|| PyValueError::new_err("no block entity"))?;
        crate::commands::be_load(&mut self.level, be, &v).map_err(|e| PyValueError::new_err(format!("NBT not modelled: {e}")))?;
        crate::blocks::inventory::set_changed_be(&mut self.level, be);
        Ok(())
    }

    /// `item replace block <pos> container.<slot> with <item> <count>`.
    fn item_replace(&mut self, p: (i32, i32, i32), slot: usize, item: &str, count: i32) -> PyResult<()> {
        crate::blocks::inventory::item_replace(&mut self.level, pos(p), slot, item, count).map_err(PyValueError::new_err)
    }

    /// Whether a block dropped an item entity (none exist otherwise: what would spawn one is refused).
    fn items_dropped(&self) -> bool {
        self.level.items_dropped
    }

    /// The block_drops gamerule (the differential harness turns it off).
    fn set_block_drops(&mut self, on: bool) {
        self.level.block_drops = on;
    }

    /// `setblock` of a command block with its NBT: a command that is empty or "Searge" (any
    /// case; nothing else runs), and the entity's flags, absent keys at their defaults.
    #[pyo3(signature = (p, block, strict=false, searge=false, auto=false, powered=false, condition_met=false, success_count=0))]
    #[allow(clippy::too_many_arguments)]
    fn setblock_command(&mut self, p: (i32, i32, i32), block: &str, strict: bool, searge: bool, auto: bool, powered: bool, condition_met: bool, success_count: i32) -> PyResult<bool> {
        let b = BlockInput::parse(block.trim_start_matches("minecraft:"))
            .ok_or_else(|| PyValueError::new_err(format!("unknown block state {block}")))?;
        let data = crate::blocks::actuator::CommandData { powered, auto, condition_met, success_count, searge, last_execution: -1 };
        Ok(crate::commands::setblock_with(&mut self.level, pos(p), &b, strict, |level, be| {
            if level.be_arena[be].command.is_some() {
                crate::blocks::actuator::command_load(level, be, data);
            }
        }))
    }

    /// `clone p p p replace force` of one block onto itself.
    fn clone_self(&mut self, p: (i32, i32, i32)) -> bool {
        clone_self(&mut self.level, pos(p))
    }

    /// `clone from to dest [replace|masked] [force|move|normal] [strict]`: blocks set, None on failure.
    #[pyo3(signature = (start, end, dest, masked=false, mode="normal", strict=false))]
    fn clone(&mut self, start: (i32, i32, i32), end: (i32, i32, i32), dest: (i32, i32, i32), masked: bool, mode: &str, strict: bool) -> PyResult<Option<usize>> {
        let m = match mode {
            "force" => crate::commands::CloneMode::Force,
            "move" => crate::commands::CloneMode::Move,
            "normal" => crate::commands::CloneMode::Normal,
            _ => return Err(PyValueError::new_err(format!("clone mode {mode}"))),
        };
        Ok(crate::commands::clone(&mut self.level, pos(start), pos(end), pos(dest), masked, m, strict))
    }

    /// The block state, with every property.
    fn get(&self, p: (i32, i32, i32)) -> String {
        self.level.get_block_state(pos(p)).to_string_full()
    }

    /// The state ids of every cell in the box lo..=hi, x fastest then z then y (for diffing runs).
    fn region(&self, lo: (i32, i32, i32), hi: (i32, i32, i32)) -> Vec<u16> {
        let mut out = Vec::new();
        for y in lo.1..=hi.1 {
            for z in lo.2..=hi.2 {
                for x in lo.0..=hi.0 {
                    out.push(self.level.get_block_state(BlockPos::new(x, y, z)).0);
                }
            }
        }
        out
    }

    /// The full state string of a state id from `region`.
    #[staticmethod]
    fn state_name(id: u16) -> String {
        BlockState(id).to_string_full()
    }

    /// `execute if block p <predicate>`: the named properties must match.
    fn matches(&self, p: (i32, i32, i32), predicate: &str) -> PyResult<bool> {
        let b = BlockInput::parse(predicate.trim_start_matches("minecraft:"))
            .ok_or_else(|| PyValueError::new_err(format!("unknown block predicate {predicate}")))?;
        let s = self.level.get_block_state(pos(p));
        Ok(s.block() == b.state.block() && b.defined.iter().all(|(k, v)| s.get(k) == Some(v.as_str())))
    }

    /// A moving piston block entity's saved `progress` (its progressO), or None without one.
    fn piston_progress(&self, p: (i32, i32, i32)) -> Option<f32> {
        let id = *self.level.block_entities.get(&pos(p))?;
        let be = &self.level.be_arena[id];
        if be.removed { None } else { be.piston.map(|d| d.progress_o) }
    }

    /// A moving piston block entity's saved fields: (moved state with every property, whether it
    /// is its block's default state, facing as its 3D value, extending, source, progress).
    fn piston_data(&self, p: (i32, i32, i32)) -> Option<(String, bool, u8, bool, bool, f32)> {
        let id = *self.level.block_entities.get(&pos(p))?;
        let be = &self.level.be_arena[id];
        let d = be.piston.filter(|_| !be.removed)?;
        let m = d.moved_state;
        Some((m.to_string_full(), m == m.block().default_state(), d.direction.data3d(), d.extending, d.source, d.progress_o))
    }

    /// A comparator block entity's OutputSignal, or None without one.
    fn comparator_output(&self, p: (i32, i32, i32)) -> Option<i32> {
        let id = *self.level.block_entities.get(&pos(p))?;
        let be = &self.level.be_arena[id];
        if be.removed || !be.state.is(crate::blocks::kinds().comparator) { None } else { Some(be.output) }
    }

    /// A sculk sensor block entity's last_vibration_frequency, or None without one.
    fn sculk_frequency(&self, p: (i32, i32, i32)) -> Option<i32> {
        let id = *self.level.block_entities.get(&pos(p))?;
        let be = &self.level.be_arena[id];
        if be.removed { None } else { be.sculk.as_ref().map(|d| d.last_frequency) }
    }

    /// Whether the block's game events are all ported (needed beside a sculk sensor).
    #[staticmethod]
    fn events_modelled(state: &str) -> bool {
        BlockState::parse(state.trim_start_matches("minecraft:")).is_some_and(crate::blocks::events_modelled)
    }

    /// Whether every block in the build's states is ported.
    #[staticmethod]
    fn supported(state: &str) -> bool {
        BlockState::parse(state.trim_start_matches("minecraft:")).is_some_and(crate::blocks::supported)
    }

    /// Starts the causal log (cause.rs); `full` keeps every neighbour and shape update.
    #[pyo3(signature = (full=false))]
    fn cause_on(&mut self, full: bool) {
        self.level.cause_on(full);
    }

    /// What follows, until cause_end, was caused by this harness command.
    fn cause_command(&mut self, text: &str) {
        self.level.cause_command(text);
    }

    fn cause_end(&mut self) {
        self.level.cause_end();
    }

    /// Logged events from index `start`: (kind, game time, pos, other, via, parent index, text).
    #[pyo3(signature = (start=0))]
    #[allow(clippy::type_complexity)]
    fn causes(&self, start: usize) -> Vec<(char, i64, (i32, i32, i32), (i32, i32, i32), (i32, i32, i32), i32, String)> {
        let t = |p: BlockPos| (p.x, p.y, p.z);
        self.level.cause.as_ref().map_or(Vec::new(), |c| {
            c.events[start.min(c.events.len())..].iter().map(|e| (e.kind, e.tick, t(e.pos), t(e.other), t(e.via), e.parent, e.text.clone())).collect()
        })
    }

    /// The logged events as the microscope's events.log lines, from index `start`.
    #[pyo3(signature = (start=0))]
    fn microscope_lines(&self, start: usize) -> Vec<String> {
        self.level.cause.as_ref().map_or(Vec::new(), |c| c.events[start.min(c.events.len())..].iter().filter_map(crate::cause::microscope_line).collect())
    }

    /// What powers the block at p now: (source, via, path, strength).
    fn power_sources(&self, p: (i32, i32, i32)) -> Vec<((i32, i32, i32), (i32, i32, i32), String, i32)> {
        let t = |p: BlockPos| (p.x, p.y, p.z);
        crate::cause::power_sources(&self.level, pos(p)).into_iter().map(|s| (t(s.source), t(s.via), s.path.to_string(), s.strength)).collect()
    }

    fn tick(&mut self, n: u32) {
        for _ in 0..n {
            self.level.tick();
        }
    }

    /// Start or stop recording the piston events that change their piston (see `take_fired`).
    fn record_fired(&mut self, on: bool) {
        self.level.record_fired = on;
    }

    /// The recorded piston events since the last call: (pos, 0 extend or 1/2 retract), run order.
    fn take_fired(&mut self) -> Vec<((i32, i32, i32), i32)> {
        std::mem::take(&mut self.level.fired).into_iter().map(|(p, a, _, _)| ((p.x, p.y, p.z), a)).collect()
    }

    /// As take_fired, with the piston event whose run queued each one in the same tick, if any:
    /// [(pos, a, (parent pos, parent a) or None)].
    #[allow(clippy::type_complexity)]
    fn take_fired_by(&mut self) -> Vec<((i32, i32, i32), i32, Option<((i32, i32, i32), i32)>)> {
        std::mem::take(&mut self.level.fired)
            .into_iter()
            .map(|(p, a, _, by)| ((p.x, p.y, p.z), a, by.map(|(q, b)| ((q.x, q.y, q.z), b))))
            .collect()
    }

    /// Scripted mode: pistons ignore power and run only the events `fire` queues. Turning it on
    /// drops the piston events already queued: run on power, the server would re-check and might
    /// cancel them, and those that do run belong in the schedule.
    fn scripted(&mut self, on: bool) {
        self.level.scripted = on;
        if on {
            self.level.drop_piston_events();
        }
    }

    /// Queue a piston event at `p` for the next tick's block events; whether one was queued.
    fn fire(&mut self, p: (i32, i32, i32), extend: bool) -> bool {
        crate::blocks::piston::fire(&mut self.level, pos(p), extend)
    }

    /// Queue a piston event at `p` for when a piston lands there during the next tick, as power
    /// would fire it from its placement check. Events still waiting after that tick are dropped.
    fn fire_on_landing(&mut self, p: (i32, i32, i32), extend: bool) {
        self.level.on_landing.push((pos(p), extend));
    }

    /// Queue a piston event at `p` when the piston event at `parent` (extending or not) runs during
    /// the next tick, as the power that event changes would queue it then.
    fn fire_after(&mut self, parent: (i32, i32, i32), parent_extends: bool, p: (i32, i32, i32), extend: bool) {
        self.level.after_run.push(((pos(parent), parent_extends), (pos(p), extend)));
    }

    /// The fire_after events whose parent never ran, cleared: [(pos, extend)].
    fn take_after(&mut self) -> Vec<((i32, i32, i32), bool)> {
        std::mem::take(&mut self.level.after_run).into_iter().map(|(_, (p, e))| ((p.x, p.y, p.z), e)).collect()
    }

    /// The fire_on_landing events no piston took up, cleared: [(pos, extend)].
    fn take_unlanded(&mut self) -> Vec<((i32, i32, i32), bool)> {
        std::mem::take(&mut self.level.on_landing).into_iter().map(|(p, e)| ((p.x, p.y, p.z), e)).collect()
    }

    #[getter]
    fn game_time(&self) -> i64 {
        self.level.game_time
    }

    #[getter]
    fn pending_events(&self) -> usize {
        self.level.block_events.len()
    }

    #[getter]
    fn pending_ticks(&self) -> usize {
        self.level.block_ticks.len()
    }
}

#[pymodule]
fn redsim(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<Sim>()?;
    Ok(())
}
