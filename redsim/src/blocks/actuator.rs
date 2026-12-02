//! Blocks that act on power or change state an observer sees (world/level/block/): DoorBlock,
//! FenceGateBlock, BellBlock, AbstractSkullBlock (heads), BigDripleafBlock and
//! BigDripleafStemBlock, TntBlock, CommandBlock, PotentSulfurBlock and CreakingHeartBlock.
//!
//! What stays out, and why nothing here sees it: sounds, game events (sculk sensors are not
//! ported), particles, item drops (entities), the bell's block-entity ticker (it counts its
//! shaking ticks and looks for raiders, read by no block), and the skull ticker (client only).
//! Where an entity would come into being or a level random be read, the port refuses
//! (`unimplemented!`), never guesses: TNT being primed, a creaking heart waking.

use super::shape::{face_sturdy, Support};
use super::{kind, kinds, Kind};
use crate::core::{BlockPos, Direction};
use crate::level::{flags, Level};
use crate::state::{tags, Block, BlockState};
use crate::ticks::TickPriority;
use std::sync::OnceLock;

/// Block tags these blocks test, resolved by tools/gen_tags.py.
struct Tags {
    walls: Vec<bool>,
    unstable_bottom_center: Vec<bool>,
    supports_big_dripleaf: Vec<bool>,
    pale_oak_logs: Vec<bool>,
}

fn tag_table(names: &[&str]) -> Vec<bool> {
    let mut t = vec![false; crate::state::BLOCK_COUNT];
    for n in names {
        if let Some(b) = Block::by_name(n) {
            t[b.0 as usize] = true;
        }
    }
    t
}

fn tag() -> &'static Tags {
    static T: OnceLock<Tags> = OnceLock::new();
    T.get_or_init(|| Tags {
        walls: tag_table(tags::WALLS),
        unstable_bottom_center: tag_table(tags::UNSTABLE_BOTTOM_CENTER),
        supports_big_dripleaf: tag_table(tags::SUPPORTS_BIG_DRIPLEAF),
        pale_oak_logs: tag_table(tags::PALE_OAK_LOGS),
    })
}

fn is(t: &[bool], s: BlockState) -> bool {
    t[s.block().0 as usize]
}

fn is_vertical(d: Direction) -> bool {
    matches!(d, Direction::Up | Direction::Down)
}

fn same_axis(a: Direction, b: Direction) -> bool {
    a == b || a == b.opposite()
}

/// Direction.getClockWise (horizontal directions).
fn clockwise(d: Direction) -> Direction {
    match d {
        Direction::North => Direction::East,
        Direction::East => Direction::South,
        Direction::South => Direction::West,
        Direction::West => Direction::North,
        _ => panic!("clockwise of {d:?}"),
    }
}

// --- DoorBlock ---

fn door_can_survive(level: &Level, state: BlockState, pos: BlockPos) -> bool {
    let below = level.get_block_state(pos.below());
    if state.get("half") == Some("lower") { face_sturdy(level, pos.below(), below, Direction::Up, Support::Full) } else { below.is(state.block()) }
}

pub fn door_update_shape(level: &mut Level, state: BlockState, pos: BlockPos, d: Direction, neighbor_state: BlockState) -> BlockState {
    let lower = state.get("half") == Some("lower");
    if !is_vertical(d) || lower != (d == Direction::Up) {
        if lower && d == Direction::Down && !door_can_survive(level, state, pos) {
            return BlockState::AIR;
        }
        return state;
    }
    // The other half: any door block, its state copied whole.
    if kind(neighbor_state) == Kind::Door && neighbor_state.get("half") != state.get("half") {
        neighbor_state.set("half", state.get("half").unwrap())
    } else {
        BlockState::AIR
    }
}

pub fn door_neighbor_changed(level: &mut Level, state: BlockState, pos: BlockPos, block: Block) {
    let other = if state.get("half") == Some("lower") { Direction::Up } else { Direction::Down };
    let signal = level.has_neighbor_signal(pos) || level.has_neighbor_signal(pos.relative(other));
    if block != state.block() && signal != state.get_bool("powered") {
        level.set_block_flags(pos, state.set_bool("powered", signal).set_bool("open", signal), 2);
    }
}

// --- FenceGateBlock ---

pub fn gate_update_shape(level: &mut Level, state: BlockState, pos: BlockPos, d: Direction, neighbor_state: BlockState) -> BlockState {
    if !same_axis(clockwise(state.get_dir("facing")), d) {
        return state;
    }
    let walls = &tag().walls;
    let in_wall = is(walls, neighbor_state) || is(walls, level.get_block_state(pos.relative(d.opposite())));
    state.set_bool("in_wall", in_wall)
}

pub fn gate_neighbor_changed(level: &mut Level, state: BlockState, pos: BlockPos) {
    let power = level.has_neighbor_signal(pos);
    if state.get_bool("powered") != power {
        level.set_block_flags(pos, state.set_bool("powered", power).set_bool("open", power), 2);
    }
}

// --- BellBlock ---

/// getConnectedDirection(state).getOpposite(): the side the bell hangs from.
fn bell_support(state: BlockState) -> Direction {
    match state.get("attachment").unwrap() {
        "floor" => Direction::Down,
        "ceiling" => Direction::Up,
        _ => state.get_dir("facing"),
    }
}

fn bell_can_survive(level: &Level, state: BlockState, pos: BlockPos) -> bool {
    let d = bell_support(state);
    let np = pos.relative(d);
    let n = level.get_block_state(np);
    if d == Direction::Up {
        // Block.canSupportCenter(level, above, DOWN)
        !is(&tag().unstable_bottom_center, n) && face_sturdy(level, np, n, Direction::Down, Support::Center)
    } else {
        face_sturdy(level, np, n, d.opposite(), Support::Full)
    }
}

pub fn bell_update_shape(level: &mut Level, state: BlockState, pos: BlockPos, d: Direction, neighbor_state: BlockState) -> BlockState {
    let attachment = state.get("attachment").unwrap();
    let support = bell_support(state);
    if support == d && !bell_can_survive(level, state, pos) && attachment != "double_wall" {
        return BlockState::AIR;
    }
    let facing = state.get_dir("facing");
    let np = pos.relative(d);
    if same_axis(d, facing) {
        if attachment == "double_wall" && !face_sturdy(level, np, neighbor_state, d, Support::Full) {
            return state.set("attachment", "single_wall").set("facing", d.opposite().name());
        }
        if attachment == "single_wall" && support.opposite() == d && face_sturdy(level, np, neighbor_state, facing, Support::Full) {
            return state.set("attachment", "double_wall");
        }
    }
    state
}

pub fn bell_neighbor_changed(level: &mut Level, state: BlockState, pos: BlockPos) {
    let signal = level.has_neighbor_signal(pos);
    if signal != state.get_bool("powered") {
        if signal && level.get_block_entity(pos).is_some() {
            // attemptToRing -> BellBlockEntity.onHit: the ring is a block event.
            let facing = level.get_block_state(pos).get_dir("facing");
            level.block_event(pos, state.block(), 1, facing.data3d() as i32);
        }
        level.set_block_and_update(pos, state.set_bool("powered", signal));
    }
}

// --- AbstractSkullBlock ---

pub fn head_neighbor_changed(level: &mut Level, state: BlockState, pos: BlockPos) {
    let signal = level.has_neighbor_signal(pos);
    if signal != state.get_bool("powered") {
        level.set_block_flags(pos, state.set_bool("powered", signal), 2);
    }
}

// --- BigDripleafBlock, BigDripleafStemBlock ---

fn leaf_can_survive(level: &Level, pos: BlockPos) -> bool {
    let k = kinds();
    let below = level.get_block_state(pos.below());
    below.is(k.big_dripleaf) || below.is(k.big_dripleaf_stem) || is(&tag().supports_big_dripleaf, below)
}

pub fn leaf_update_shape(level: &mut Level, state: BlockState, pos: BlockPos, d: Direction, neighbor_state: BlockState) -> BlockState {
    if d == Direction::Down && !leaf_can_survive(level, pos) {
        return BlockState::AIR;
    }
    if d == Direction::Up && neighbor_state.is(kinds().big_dripleaf) {
        // BIG_DRIPLEAF_STEM.withPropertiesOf(state)
        let stem = kinds().big_dripleaf_stem.default_state();
        return stem.set("facing", state.get("facing").unwrap()).set("waterlogged", state.get("waterlogged").unwrap());
    }
    state
}

fn leaf_set_tilt(level: &mut Level, state: BlockState, pos: BlockPos, tilt: &str) {
    level.set_block_flags(pos, state.set("tilt", tilt), 2);
}

pub fn leaf_neighbor_changed(level: &mut Level, state: BlockState, pos: BlockPos) {
    if level.has_neighbor_signal(pos) {
        leaf_set_tilt(level, state, pos, "none");
    }
}

pub fn leaf_tick(level: &mut Level, state: BlockState, pos: BlockPos) {
    if level.has_neighbor_signal(pos) {
        leaf_set_tilt(level, state, pos, "none");
        return;
    }
    // setTiltAndScheduleTick with DELAY_UNTIL_NEXT_TILT_STATE of the new tilt.
    let (next, delay) = match state.get("tilt").unwrap() {
        "unstable" => ("partial", Some(10)),
        "partial" => ("full", Some(100)),
        "full" => ("none", None),
        _ => return,
    };
    leaf_set_tilt(level, state, pos, next);
    if let Some(delay) = delay {
        level.schedule_tick(pos, state.block(), delay, TickPriority::Normal);
    }
}

fn stem_can_survive(level: &Level, state: BlockState, pos: BlockPos) -> bool {
    let below = level.get_block_state(pos.below());
    let above = level.get_block_state(pos.above());
    (below.is(state.block()) || is(&tag().supports_big_dripleaf, below)) && (above.is(state.block()) || above.is(kinds().big_dripleaf))
}

pub fn stem_update_shape(level: &mut Level, state: BlockState, pos: BlockPos, d: Direction) -> BlockState {
    if is_vertical(d) && !stem_can_survive(level, state, pos) {
        level.schedule_tick(pos, state.block(), 1, TickPriority::Normal);
    }
    state
}

pub fn stem_tick(level: &mut Level, state: BlockState, pos: BlockPos) {
    if !stem_can_survive(level, state, pos) {
        level.destroy_block(pos, true, flags::UPDATE_LIMIT);
    }
}

// --- TntBlock ---

pub fn tnt_on_place(level: &mut Level, state: BlockState, pos: BlockPos, old: BlockState) {
    if !old.is(state.block()) {
        tnt_neighbor_changed(level, pos);
    }
}

pub fn tnt_neighbor_changed(level: &mut Level, pos: BlockPos) {
    if level.has_neighbor_signal(pos) {
        // TntBlock.prime: with tnt_explodes on (the harness's baseline) a PrimedTnt entity
        // replaces the block and explodes 80 ticks later.
        unimplemented!("TNT primed at {pos:?}: the primed TNT entity is not modelled");
    }
}

// --- CommandBlock (with no command, or the built-in "Searge") ---

/// CommandBlockEntity's fields and its BaseCommandBlock's, as far as a block can see them.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct CommandData {
    pub powered: bool,
    pub auto: bool,
    pub condition_met: bool,
    pub success_count: i32,
    /// The command is "Searge" (any case), which succeeds once without running anything;
    /// otherwise it is empty. Any other command is refused at load.
    pub searge: bool,
    pub last_execution: i64,
}

impl CommandData {
    /// A new CommandBlockEntity: `auto` is the block's own (true for the chain command block).
    pub fn new(auto: bool) -> Self {
        CommandData { powered: false, auto, condition_met: false, success_count: 0, searge: false, last_execution: -1 }
    }
}

impl Default for CommandData {
    fn default() -> Self {
        Self::new(false)
    }
}

fn command_data(level: &mut Level, pos: BlockPos) -> Option<(usize, CommandData)> {
    let be = level.get_block_entity(pos)?;
    let d = level.be_arena[be].command.get_or_insert_with(Default::default);
    Some((be, *d))
}

fn set_command_data(level: &mut Level, be: usize, d: CommandData) {
    level.be_arena[be].command = Some(d);
}

/// CommandBlockEntity.getMode: 0 REDSTONE, 1 AUTO, 2 SEQUENCE.
fn command_mode(state: BlockState) -> u8 {
    let k = kinds();
    if state.is(k.repeating_command_block) {
        1
    } else if state.is(k.chain_command_block) {
        2
    } else {
        0
    }
}

/// CommandBlockEntity.markConditionMet.
fn mark_condition_met(level: &mut Level, be: usize, pos: BlockPos) -> bool {
    let mut d = level.be_arena[be].command.unwrap_or_default();
    d.condition_met = true;
    let state = level.get_block_state(pos);
    if kind(state) == Kind::CommandBlock && state.get_bool("conditional") {
        let behind = pos.relative(state.get_dir("facing").opposite());
        d.condition_met = kind(level.get_block_state(behind)) == Kind::CommandBlock
            && command_data(level, behind).is_some_and(|(_, b)| b.success_count > 0);
    }
    set_command_data(level, be, d);
    d.condition_met
}

/// BaseCommandBlock.performCommand: whether it ran.
fn perform_command(level: &mut Level, be: usize) -> bool {
    let mut d = level.be_arena[be].command.unwrap_or_default();
    if level.game_time == d.last_execution {
        return false;
    }
    // Searge: success 1, and lastExecution is left as it was.
    if d.searge {
        d.success_count = 1;
        set_command_data(level, be, d);
        return true;
    }
    d.success_count = 0;
    d.last_execution = level.game_time; // updateLastExecution defaults to true
    set_command_data(level, be, d);
    true
}

pub fn command_neighbor_changed(level: &mut Level, state: BlockState, pos: BlockPos) {
    if let Some((be, _)) = command_data(level, pos) {
        let signal = level.has_neighbor_signal(pos);
        set_powered_and_update(level, state, pos, be, signal);
    }
}

fn set_powered_and_update(level: &mut Level, state: BlockState, pos: BlockPos, be: usize, powered: bool) {
    let mut d = level.be_arena[be].command.unwrap_or_default();
    if powered != d.powered {
        d.powered = powered;
        set_command_data(level, be, d);
        if powered {
            if d.auto || command_mode(level.be_arena[be].state) == 2 {
                return;
            }
            mark_condition_met(level, be, pos);
            level.schedule_tick(pos, state.block(), 1, TickPriority::Normal);
        }
    }
}

pub fn command_tick(level: &mut Level, state: BlockState, pos: BlockPos) {
    let Some((be, d)) = command_data(level, pos) else { return };
    let mode = command_mode(level.be_arena[be].state);
    let was_met = d.condition_met;
    let conditional = state.get_bool("conditional");
    if mode == 1 {
        mark_condition_met(level, be, pos);
        if was_met {
            command_execute(level, state, pos, be);
        } else if conditional {
            set_success(level, be, 0);
        }
        let d = level.be_arena[be].command.unwrap_or_default();
        if d.powered || d.auto {
            level.schedule_tick(pos, state.block(), 1, TickPriority::Normal);
        }
    } else if mode == 0 {
        if was_met {
            command_execute(level, state, pos, be);
        } else if conditional {
            set_success(level, be, 0);
        }
    }
    level.update_neighbour_for_output_signal(pos, state.block());
}

fn set_success(level: &mut Level, be: usize, n: i32) {
    let mut d = level.be_arena[be].command.unwrap_or_default();
    d.success_count = n;
    set_command_data(level, be, d);
}

fn command_execute(level: &mut Level, state: BlockState, pos: BlockPos, be: usize) {
    let d = level.be_arena[be].command.unwrap_or_default();
    if d.searge {
        perform_command(level, be);
    } else {
        set_success(level, be, 0); // commandSet is false
    }
    execute_chain(level, pos, state.get_dir("facing"));
}

/// CommandBlock.executeChain, with max_command_sequence_length at its default (65536).
fn execute_chain(level: &mut Level, start: BlockPos, mut direction: Direction) {
    let mut pos = start;
    let mut left = 65536;
    while left > 0 {
        left -= 1;
        pos = pos.relative(direction);
        let state = level.get_block_state(pos);
        if !state.is(kinds().chain_command_block) {
            break;
        }
        let Some((be, d)) = command_data(level, pos) else { break };
        if command_mode(level.be_arena[be].state) != 2 {
            break;
        }
        if d.powered || d.auto {
            if mark_condition_met(level, be, pos) {
                if !perform_command(level, be) {
                    break;
                }
                level.update_neighbour_for_output_signal(pos, state.block());
            } else if state.get_bool("conditional") {
                set_success(level, be, 0);
            }
        }
        direction = state.get_dir("facing");
    }
}

/// CommandBlockEntity.loadAdditional of `data` (the clone pass's copy, or a setblock's NBT
/// with absent keys at their defaults): every field, then setAutomatic.
pub fn command_load(level: &mut Level, be: usize, data: CommandData) {
    let previous = level.be_arena[be].command.unwrap_or_default().auto;
    set_command_data(level, be, CommandData { auto: previous, ..data });
    command_set_automatic(level, be, data.auto);
}

/// CommandBlockEntity.setAutomatic.
fn command_set_automatic(level: &mut Level, be: usize, auto: bool) {
    let mut d = level.be_arena[be].command.unwrap_or_default();
    let previous = d.auto;
    d.auto = auto;
    set_command_data(level, be, d);
    let state = level.be_arena[be].state;
    if !previous && auto && !d.powered && command_mode(state) != 2 {
        let pos = level.be_arena[be].pos;
        mark_condition_met(level, be, pos);
        level.schedule_tick(pos, state.block(), 1, TickPriority::Normal);
    }
}

// --- PotentSulfurBlock (dry only), CreakingHeartBlock (uprooted only) ---

pub fn creaking_heart_update_shape(level: &mut Level, state: BlockState, pos: BlockPos) -> BlockState {
    level.schedule_tick(pos, state.block(), 1, TickPriority::Normal);
    state
}

pub fn creaking_heart_tick(level: &mut Level, state: BlockState, pos: BlockPos) {
    let axis = state.get("axis").unwrap();
    let dirs = match axis {
        "x" => [Direction::West, Direction::East],
        "y" => [Direction::Down, Direction::Up],
        _ => [Direction::North, Direction::South],
    };
    let logs = dirs.iter().all(|&d| {
        let n = level.get_block_state(pos.relative(d));
        is(&tag().pale_oak_logs, n) && n.get("axis") == Some(axis)
    });
    if logs && state.get("creaking_heart_state") == Some("uprooted") {
        // updateState: dormant or awake by the environment, then a ticker on level random.
        unimplemented!("creaking heart at {pos:?} wakes between pale oak logs");
    }
}

/// getAnalogOutputSignal of the blocks here.
pub fn analog_output(level: &Level, state: BlockState, pos: BlockPos) -> i32 {
    match kind(state) {
        Kind::CommandBlock => level
            .block_entities
            .get(&pos)
            .filter(|&&be| !level.be_arena[be].removed)
            .and_then(|&be| level.be_arena[be].command)
            .map_or(0, |d| d.success_count),
        Kind::CreakingHeart => 0, // uprooted (the only state ported)
        _ => unreachable!(),
    }
}

/// Whether a state of these kinds is ported.
pub fn supported(state: BlockState) -> bool {
    match kind(state) {
        Kind::PotentSulfur => state.get("potent_sulfur_state") == Some("dry"),
        Kind::CreakingHeart => state.get("creaking_heart_state") == Some("uprooted"),
        _ => true,
    }
}

