//! Game events and the vibrations sculk sensors hear: GameEventDispatcher.post over the chunk
//! sections' EuclideanGameEventListenerRegistry lists, VibrationSystem (Listener, Ticker, the
//! selector, occlusion by BlockGetter.traverseBlocks), SculkSensorBlock and its tuned
//! variant, and amethyst resonance.
//!
//! No entities exist, so every event's source entity is null. Every chunk a sensor's 3x3 reaches
//! is taken to tick blocks (a plot's forceloaded chunks and the ring around them do).

use crate::blocks::kinds;
use crate::core::{BlockPos, Direction};
use crate::level::Level;
use crate::state::BlockState;
use crate::ticks::TickPriority;

/// The game events a ported block can emit. Every one has notification radius 16.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Ev {
    BlockActivate,
    BlockAttach,
    BlockChange,
    BlockClose,
    BlockDeactivate,
    BlockDestroy,
    BlockDetach,
    BlockOpen,
    BlockPlace,
    FluidPickup,
    FluidPlace,
    NoteBlockPlay,
    /// RESONATE_1..15.
    Resonate(u8),
}

/// VibrationSystem.VIBRATION_FREQUENCY_FOR_EVENT. Every event here is in #vibrations.
pub fn frequency(e: Ev) -> i32 {
    match e {
        Ev::BlockClose | Ev::BlockDeactivate | Ev::BlockDetach => 9,
        Ev::BlockOpen | Ev::BlockActivate | Ev::BlockAttach | Ev::NoteBlockPlay => 10,
        Ev::BlockChange => 11,
        Ev::BlockDestroy | Ev::FluidPickup => 12,
        Ev::BlockPlace | Ev::FluidPlace => 13,
        Ev::Resonate(f) => f as i32,
    }
}

const RADIUS: i32 = 16;

/// VibrationInfo: the event, its float distance, and its source position.
#[derive(Clone, Copy, Debug)]
pub struct Vibration {
    pub event: Ev,
    pub distance: f32,
    pub pos: [f64; 3],
}

/// SculkSensorBlockEntity's fields: lastVibrationFrequency and VibrationSystem.Data.
#[derive(Clone, Debug, Default)]
pub struct Sculk {
    pub last_frequency: i32,
    pub current: Option<Vibration>,
    pub travel: i32,
    /// VibrationSelector.currentVibrationData: a candidate and the game time it came in.
    pub selected: Option<(Vibration, i64)>,
}

pub fn is_sensor(state: BlockState) -> bool {
    let k = kinds();
    state.is(k.sculk_sensor) || state.is(k.calibrated_sculk_sensor)
}

fn listener_radius(state: BlockState) -> i32 {
    if state.is(kinds().calibrated_sculk_sensor) { 16 } else { 8 }
}

fn section_of(p: BlockPos) -> (i32, i32, i32) {
    (p.x >> 4, p.y >> 4, p.z >> 4)
}

/// LevelChunk.addGameEventListener: a sensor's listener joins its section's list.
pub fn register(level: &mut Level, be: usize) {
    if is_sensor(level.be_arena[be].state) {
        let key = section_of(level.be_arena[be].pos);
        level.listeners.entry(key).or_default().push(be);
    }
}

/// LevelChunk.removeGameEventListener.
pub fn unregister(level: &mut Level, be: usize) {
    if is_sensor(level.be_arena[be].state) {
        let key = section_of(level.be_arena[be].pos);
        if let Some(list) = level.listeners.get_mut(&key) {
            if let Some(i) = list.iter().position(|&x| x == be) {
                list.remove(i);
            }
            if list.is_empty() {
                level.listeners.remove(&key);
            }
        }
    }
}

fn center(p: BlockPos) -> [f64; 3] {
    [p.x as f64 + 0.5, p.y as f64 + 0.5, p.z as f64 + 0.5]
}

fn containing(v: [f64; 3]) -> BlockPos {
    BlockPos::new(v[0].floor() as i32, v[1].floor() as i32, v[2].floor() as i32)
}

fn dist_sqr(a: BlockPos, b: BlockPos) -> f64 {
    let (dx, dy, dz) = ((a.x - b.x) as f64, (a.y - b.y) as f64, (a.z - b.z) as f64);
    dx * dx + dy * dy + dz * dz
}

/// LevelAccessor.gameEvent(event, pos, Context.of(affected)): ServerLevel posts it at the
/// block's centre.
pub fn game_event(level: &mut Level, event: Ev, pos: BlockPos, affected: Option<BlockState>) {
    if level.listeners.is_empty() {
        return;
    }
    let source = center(pos);
    let c = containing(source);
    let (x0, y0, z0) = ((c.x - RADIUS) >> 4, (c.y - RADIUS) >> 4, (c.z - RADIUS) >> 4);
    let (x1, y1, z1) = ((c.x + RADIUS) >> 4, (c.y + RADIUS) >> 4, (c.z + RADIUS) >> 4);
    for cx in x0..=x1 {
        for cz in z0..=z1 {
            for sy in y0..=y1 {
                let Some(list) = level.listeners.get(&(cx, sy, cz)) else { continue };
                for be in list.clone() {
                    // getPostableListenerPosition: the listener's block within its radius.
                    let lp = level.be_arena[be].pos;
                    let r = listener_radius(level.be_arena[be].state);
                    if dist_sqr(lp, c) <= (r * r) as f64 {
                        handle(level, be, event, source, affected);
                    }
                }
            }
        }
    }
}

/// VibrationSystem.Listener.handleGameEvent.
fn handle(level: &mut Level, be: usize, event: Ev, source: [f64; 3], affected: Option<BlockState>) {
    let Some(data) = level.be_arena[be].sculk.as_ref() else { return };
    if data.current.is_some() {
        return;
    }
    // isValidVibration: no source entity; a dampening block is ignored.
    if affected.is_some_and(dampens) {
        return;
    }
    let lp = level.be_arena[be].pos;
    if !can_receive(level, be, containing(source), event) {
        return;
    }
    let dest = center(lp);
    if occluded(level, source, dest) {
        return;
    }
    let d = [dest[0] - source[0], dest[1] - source[1], dest[2] - source[2]];
    let distance = (d[0] * d[0] + d[1] * d[1] + d[2] * d[2]).sqrt() as f32;
    let now = level.game_time;
    let v = Vibration { event, distance, pos: source };
    let data = level.be_arena[be].sculk.as_mut().unwrap();
    // VibrationSelector.addCandidate.
    let replace = match data.selected {
        None => true,
        Some((prev, tick)) => {
            tick == now
                && (distance < prev.distance || (distance <= prev.distance && frequency(event) > frequency(prev.event)))
        }
    };
    if replace {
        data.selected = Some((v, now));
    }
}

/// BlockTags.DAMPENS_VIBRATIONS: wool, wool carpets, wool slabs and stairs (moss carpets are not wool).
fn dampens(state: BlockState) -> bool {
    let n = state.block().name();
    n.ends_with("_wool") || n.ends_with("_wool_slab") || n.ends_with("_wool_stairs") || n.ends_with("_carpet") && !n.ends_with("moss_carpet")
}

/// BlockTags.OCCLUDES_VIBRATION_SIGNALS: wool.
fn occludes(state: BlockState) -> bool {
    state.block().name().ends_with("_wool")
}

/// SculkSensorBlockEntity.VibrationUser.canReceiveVibration, and the tuned one's filter.
fn can_receive(level: &Level, be: usize, pos: BlockPos, event: Ev) -> bool {
    let e = &level.be_arena[be];
    if e.state.is(kinds().calibrated_sculk_sensor) {
        let back = e.state.get_dir("facing").opposite();
        let wanted = level.get_signal(e.pos.relative(back), back);
        if wanted != 0 && frequency(event) != wanted {
            return false;
        }
    }
    if pos == e.pos && matches!(event, Ev::BlockDestroy | Ev::BlockPlace) {
        return false;
    }
    e.state.get("sculk_sensor_phase") == Some("inactive")
}

/// VibrationSystem.Listener.isOccluded: occluded only if a ray from each of six nudged copies
/// of the source cell's centre meets an occluding block.
fn occluded(level: &Level, origin: [f64; 3], dest: [f64; 3]) -> bool {
    let from = [origin[0].floor() + 0.5, origin[1].floor() + 0.5, origin[2].floor() + 0.5];
    let to = [dest[0].floor() + 0.5, dest[1].floor() + 0.5, dest[2].floor() + 0.5];
    let nudge = 1.0e-5f32 as f64;
    for d in Direction::VALUES {
        let (sx, sy, sz) = d.step();
        let nudged = [from[0] + nudge * sx as f64, from[1] + nudge * sy as f64, from[2] + nudge * sz as f64];
        if !line_hits(level, nudged, to) {
            return false;
        }
    }
    true
}

fn frac(v: f64) -> f64 {
    v - v.floor()
}

fn sign(v: f64) -> i32 {
    if v == 0.0 {
        0
    } else if v > 0.0 {
        1
    } else {
        -1
    }
}

fn lerp(t: f64, a: f64, b: f64) -> f64 {
    a + t * (b - a)
}

/// BlockGetter.isBlockInLine through traverseBlocks: whether an occluding block lies on the line.
fn line_hits(level: &Level, from: [f64; 3], to: [f64; 3]) -> bool {
    if from == to {
        return false;
    }
    let hit = |x: i32, y: i32, z: i32| occludes(level.get_block_state(BlockPos::new(x, y, z)));
    let (tox, toy, toz) = (lerp(-1.0e-7, to[0], from[0]), lerp(-1.0e-7, to[1], from[1]), lerp(-1.0e-7, to[2], from[2]));
    let (fx, fy, fz) = (lerp(-1.0e-7, from[0], to[0]), lerp(-1.0e-7, from[1], to[1]), lerp(-1.0e-7, from[2], to[2]));
    let (mut x, mut y, mut z) = (fx.floor() as i32, fy.floor() as i32, fz.floor() as i32);
    if hit(x, y, z) {
        return true;
    }
    let (dx, dy, dz) = (tox - fx, toy - fy, toz - fz);
    let (sx, sy, sz) = (sign(dx), sign(dy), sign(dz));
    let tdx = if sx == 0 { f64::MAX } else { sx as f64 / dx };
    let tdy = if sy == 0 { f64::MAX } else { sy as f64 / dy };
    let tdz = if sz == 0 { f64::MAX } else { sz as f64 / dz };
    let mut tx = tdx * if sx > 0 { 1.0 - frac(fx) } else { frac(fx) };
    let mut ty = tdy * if sy > 0 { 1.0 - frac(fy) } else { frac(fy) };
    let mut tz = tdz * if sz > 0 { 1.0 - frac(fz) } else { frac(fz) };
    while tx <= 1.0 || ty <= 1.0 || tz <= 1.0 {
        if tx < ty {
            if tx < tz {
                x += sx;
                tx += tdx;
            } else {
                z += sz;
                tz += tdz;
            }
        } else if ty < tz {
            y += sy;
            ty += tdy;
        } else {
            z += sz;
            tz += tdz;
        }
        if hit(x, y, z) {
            return true;
        }
    }
    false
}

/// VibrationSystem.Ticker.tick, as the sensor's block entity ticker.
pub fn tick_listener(level: &mut Level, be: usize) {
    let now = level.game_time;
    let data = level.be_arena[be].sculk.as_mut().unwrap();
    if data.current.is_none() {
        if let Some((v, tick)) = data.selected {
            if tick < now {
                data.current = Some(v);
                data.travel = v.distance.floor() as i32;
                data.selected = None;
                data_changed(level, be);
            }
        }
    }
    let data = level.be_arena[be].sculk.as_mut().unwrap();
    if let Some(v) = data.current {
        let mut changed = data.travel > 0;
        data.travel = (data.travel - 1).max(0);
        if data.travel <= 0 {
            receive(level, be, v);
            changed = true;
        }
        if changed {
            data_changed(level, be);
        }
    }
}

/// VibrationUser.onDataChanged: BlockEntity.setChanged, which updates comparators reading it.
fn data_changed(level: &mut Level, be: usize) {
    let (pos, state) = (level.be_arena[be].pos, level.be_arena[be].state);
    if !state.is_air() {
        level.update_neighbour_for_output_signal(pos, state.block());
    }
}

/// Ticker.receiveVibration and VibrationUser.onReceiveVibration.
fn receive(level: &mut Level, be: usize, v: Vibration) {
    let origin = containing(v.pos);
    let pos = level.be_arena[be].pos;
    let state = level.be_arena[be].state;
    let distance = dist_sqr(origin, pos).sqrt() as f32;
    if state.get("sculk_sensor_phase") == Some("inactive") {
        let f = frequency(v.event);
        level.be_arena[be].sculk.as_mut().unwrap().last_frequency = f;
        let scale = 15.0 / listener_radius(state) as f64;
        let power = 1.max(15 - (scale * distance as f64).floor() as i32);
        activate(level, pos, state, power, f);
    }
    level.be_arena[be].sculk.as_mut().unwrap().current = None;
}

/// SculkSensorBlock.activate (its tendril-clicking event is not a vibration, so no one hears it).
fn activate(level: &mut Level, pos: BlockPos, state: BlockState, power: i32, frequency: i32) {
    level.set_block_and_update(pos, state.set("sculk_sensor_phase", "active").set_int("power", power));
    let ticks = if state.is(kinds().calibrated_sculk_sensor) { 10 } else { 30 };
    level.schedule_tick(pos, state.block(), ticks, TickPriority::Normal);
    update_neighbours(level, pos, state);
    // tryResonateVibration.
    for d in Direction::VALUES {
        let p = pos.relative(d);
        let s = level.get_block_state(p);
        if s.is(kinds().amethyst_block) {
            game_event(level, Ev::Resonate(frequency as u8), p, Some(s));
        }
    }
}

fn update_neighbours(level: &mut Level, pos: BlockPos, state: BlockState) {
    level.update_neighbors_at(pos, state.block());
    level.update_neighbors_at(pos.below(), state.block());
}

/// SculkSensorBlock.tick.
pub fn sensor_tick(level: &mut Level, state: BlockState, pos: BlockPos) {
    match state.get("sculk_sensor_phase") {
        Some("active") => {
            level.set_block_and_update(pos, state.set("sculk_sensor_phase", "cooldown").set_int("power", 0));
            level.schedule_tick(pos, state.block(), 10, TickPriority::Normal);
            update_neighbours(level, pos, state);
        }
        Some("cooldown") => {
            level.set_block_and_update(pos, state.set("sculk_sensor_phase", "inactive"));
        }
        _ => {}
    }
}

pub fn sensor_on_place(level: &mut Level, state: BlockState, pos: BlockPos, old: BlockState) {
    if !state.is(old.block()) && state.get_int("power") > 0 && !level.has_scheduled_tick(pos, state.block()) {
        level.set_block_flags(pos, state.set_int("power", 0), 18);
    }
}

pub fn sensor_affect_neighbors_after_removal(level: &mut Level, state: BlockState, pos: BlockPos) {
    if state.get("sculk_sensor_phase") == Some("active") {
        update_neighbours(level, pos, state);
    }
}

/// getSignal: the power, except into a tuned sensor's facing.
pub fn sensor_get_signal(state: BlockState, d: Direction) -> i32 {
    if state.is(kinds().calibrated_sculk_sensor) && state.get_dir("facing") == d {
        0
    } else {
        state.get_int("power")
    }
}

pub fn sensor_get_direct_signal(state: BlockState, d: Direction) -> i32 {
    if d == Direction::Up { sensor_get_signal(state, d) } else { 0 }
}

/// getAnalogOutputSignal: the last frequency while active.
pub fn sensor_analog_output(level: &Level, state: BlockState, pos: BlockPos) -> i32 {
    match level.block_entities.get(&pos) {
        Some(&id) if !level.be_arena[id].removed && level.be_arena[id].sculk.is_some() && state.get("sculk_sensor_phase") == Some("active") => {
            level.be_arena[id].sculk.as_ref().unwrap().last_frequency
        }
        _ => 0,
    }
}
