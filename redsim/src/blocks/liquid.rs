//! LiquidBlock (water and lava blocks), SimpleWaterloggedBlock and LiquidBlockContainer,
//! BucketPickup, and the cauldrons' comparator output.

use super::{kind, Kind};
use crate::core::{BlockPos, Direction};
use crate::fluid::{Family, Fluid, FluidState};
use crate::level::Level;
use crate::state::{Block, BlockState};
use crate::ticks::TickPriority;
use std::sync::OnceLock;

struct Blocks {
    water: Block,
    soul_soil: Block,
    blue_ice: Block,
    obsidian: Block,
    cobblestone: Block,
    basalt: Block,
    cauldron: Block,
    water_cauldron: Block,
    lava_cauldron: Block,
    powder_snow_cauldron: Block,
    no_liquid: Vec<Block>,
    special: Vec<Block>,
}

fn b() -> &'static Blocks {
    static B: OnceLock<Blocks> = OnceLock::new();
    B.get_or_init(|| {
        let n = |s: &str| Block::by_name(s).unwrap_or_else(|| panic!("no block {s}"));
        let all = (0..crate::state::BLOCK_COUNT as u16).map(Block);
        Blocks {
            water: n("water"),
            soul_soil: n("soul_soil"),
            blue_ice: n("blue_ice"),
            obsidian: n("obsidian"),
            cobblestone: n("cobblestone"),
            basalt: n("basalt"),
            cauldron: n("cauldron"),
            water_cauldron: n("water_cauldron"),
            lava_cauldron: n("lava_cauldron"),
            powder_snow_cauldron: n("powder_snow_cauldron"),
            // LiquidBlockContainers whose placeLiquid is `false` (kelp and seagrass).
            no_liquid: ["kelp", "kelp_plant", "seagrass", "tall_seagrass"].iter().map(|s| n(s)).collect(),
            // placeLiquid with side effects not ported: candles and campfires go out, dried ghasts play a sound.
            special: all.filter(|x| x.name().ends_with("candle") || x.name().ends_with("campfire") || x.name() == "dried_ghast").collect(),
        }
    })
}

fn family_of_block(state: BlockState) -> Family {
    if state.is(b().water) { Family::Water } else { Family::Lava }
}

/// LiquidBlock.shouldSpreadLiquid: lava touching water turns to obsidian or cobblestone, and
/// over soul soil beside blue ice to basalt.
fn should_spread_liquid(level: &mut Level, pos: BlockPos, state: BlockState) -> bool {
    if family_of_block(state) == Family::Lava {
        let over_soul_soil = level.get_block_state(pos.below()).is(b().soul_soil);
        for d in [Direction::Down, Direction::South, Direction::North, Direction::East, Direction::West] {
            let np = pos.relative(d.opposite());
            if level.get_fluid_state(np).is_water() {
                let to = if level.get_fluid_state(pos).is_source() { b().obsidian } else { b().cobblestone };
                level.set_block_and_update(pos, to.default_state());
                return false; // fizz: a level event
            }
            if over_soul_soil && level.get_block_state(np).is(b().blue_ice) {
                level.set_block_and_update(pos, b().basalt.default_state());
                return false;
            }
        }
    }
    true
}

/// LiquidBlock.shouldBubbleColumnOccupy.
fn bubble_column_occupies(state: BlockState) -> bool {
    let fs = FluidState::of(state);
    fs.fluid == Fluid::Water && fs.is_full()
}

fn try_schedule_bubble_column(level: &mut Level, pos: BlockPos, below: BlockState) {
    if crate::fluid::enables_bubble_column_drag_down(below) || crate::fluid::enables_bubble_column_push_up(below) {
        level.schedule_tick(pos, b().water, 20, TickPriority::Normal);
    }
}

/// LiquidBlock.onPlace and neighborChanged.
pub fn liquid_on_place(level: &mut Level, state: BlockState, pos: BlockPos) {
    if should_spread_liquid(level, pos, state) {
        level.schedule_fluid_tick(pos, FluidState::of(state).fluid, family_of_block(state).tick_delay(), TickPriority::Normal);
    }
    if bubble_column_occupies(state) {
        let below = level.get_block_state(pos.below());
        try_schedule_bubble_column(level, pos, below);
    }
}

/// LiquidBlock.updateShape.
pub fn liquid_update_shape(level: &mut Level, state: BlockState, pos: BlockPos, d: Direction, neighbor: BlockState) -> BlockState {
    if FluidState::of(state).is_source() || FluidState::of(neighbor).is_source() {
        level.schedule_fluid_tick(pos, FluidState::of(state).fluid, family_of_block(state).tick_delay(), TickPriority::Normal);
    }
    if d == Direction::Down && bubble_column_occupies(state) {
        try_schedule_bubble_column(level, pos, neighbor);
    }
    state
}

/// LiquidBlock.tick: a bubble column check.
pub fn liquid_tick(level: &mut Level, state: BlockState, pos: BlockPos) {
    if bubble_column_occupies(state) {
        let below = level.get_block_state(pos.below());
        update_column(level, pos, state, below);
    }
}

/// The water tick a waterlogged block schedules at the top of its updateShape. blocks::update_shape
/// calls it for every block whose updateShape does so (fluid::water_tick_first), so a block's own
/// port must not schedule it again: a second call takes a sub-tick number too.
pub fn schedule_if_waterlogged(level: &mut Level, state: BlockState, pos: BlockPos) {
    if state.get("waterlogged") == Some("true") {
        level.schedule_fluid_tick(pos, Fluid::Water, Family::Water.tick_delay(), TickPriority::Normal);
    }
}

/// Whether a waterlogged state is ported: the rest of its block is, and its updateShape schedules
/// its water tick first thing (see schedule_if_waterlogged). Blocks that schedule it elsewhere in
/// updateShape (ladders, hanging roots, coral, dripleaves, sea pickles) are not admitted yet.
pub fn waterlogged_ported(state: BlockState) -> bool {
    kind(state) != Kind::Unported && crate::fluid::water_tick_first(state)
}

/// LiquidBlockContainer.placeLiquid.
pub fn place_liquid(level: &mut Level, pos: BlockPos, state: BlockState, fs: FluidState) -> bool {
    let block = state.block();
    if b().no_liquid.contains(&block) {
        return false;
    }
    if b().special.contains(&block) {
        unimplemented!("placeLiquid into {}", block.name());
    }
    if block.name().ends_with("_slab") && state.get("type") == Some("double") {
        return false;
    }
    // SimpleWaterloggedBlock.placeLiquid
    if !state.get_bool("waterlogged") && fs.fluid == Fluid::Water {
        level.set_block_and_update(pos, state.set_bool("waterlogged", true));
        level.schedule_fluid_tick(pos, fs.fluid, fs.fluid.tick_delay(), TickPriority::Normal);
        true
    } else {
        false
    }
}

/// What a bucket picks up.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Picked {
    Water,
    Lava,
    PowderSnow,
}

/// BucketPickup.pickupBlock with no user: what the bucket now holds, or None.
pub fn pickup_block(level: &mut Level, pos: BlockPos, state: BlockState) -> Option<Picked> {
    match kind(state) {
        Kind::Liquid => {
            if state.get_int("level") != 0 {
                return None;
            }
            level.set_block_flags(pos, BlockState::AIR, 11);
            Some(if family_of_block(state) == Family::Water { Picked::Water } else { Picked::Lava })
        }
        _ if state.block().name() == "barrier" => None, // a creative player only
        _ if state.is(bubble_column()) => {
            level.set_block_flags(pos, BlockState::AIR, 11);
            Some(Picked::Water)
        }
        _ if state.block().name() == "powder_snow" => {
            level.set_block_flags(pos, BlockState::AIR, 11);
            Some(Picked::PowderSnow)
        }
        _ if state.has("waterlogged") && crate::fluid::is_bucket_pickup(state) => {
            if !state.get_bool("waterlogged") {
                return None;
            }
            // canSurvive, after the water goes: true for these blocks anywhere; others need theirs.
            let n = state.block().name();
            let survives = matches!(kind(state), Kind::Trapdoor | Kind::Leaves | Kind::Roots) || n.ends_with("_slab") || n == "heavy_core" || n.ends_with("_chain") || n.ends_with("copper_grate");
            if !survives || !waterlogged_ported(state) {
                unimplemented!("pickupBlock from {}", n);
            }
            level.set_block_and_update(pos, state.set_bool("waterlogged", false));
            Some(Picked::Water)
        }
        _ => unimplemented!("pickupBlock from {}", state.block().name()),
    }
}

/// getAnalogOutputSignal of the cauldrons, or None for another block.
pub fn cauldron_analog_output(state: BlockState) -> Option<i32> {
    let x = b();
    let block = state.block();
    if block == x.cauldron {
        Some(0)
    } else if block == x.water_cauldron || block == x.powder_snow_cauldron {
        Some(state.get_int("level"))
    } else if block == x.lava_cauldron {
        Some(3)
    } else {
        None
    }
}

pub fn is_cauldron(state: BlockState) -> bool {
    cauldron_analog_output(state).is_some()
}

/// DispenseItemBehavior's bucket behaviours for a dispenser's one bucket (crate::level's
/// ITEM_* codes): what the slot holds afterwards. Any outcome that would spit the bucket out
/// as an item panics.
pub fn dispense_bucket(level: &mut Level, target: BlockPos, item: u8) -> u8 {
    use crate::level::{ITEM_BUCKET, ITEM_LAVA_BUCKET, ITEM_POWDER_SNOW_BUCKET, ITEM_WATER_BUCKET};
    let ts = level.get_block_state(target);
    let placed = match item {
        ITEM_WATER_BUCKET => empty_contents(level, target, ts, Family::Water),
        ITEM_LAVA_BUCKET => empty_contents(level, target, ts, Family::Lava),
        ITEM_POWDER_SNOW_BUCKET => {
            // SolidBucketItem.emptyContents: into air only.
            if level.is_in_valid_bounds(target) && ts.is_air() {
                level.set_block_and_update(target, Block::by_name("powder_snow").unwrap().default_state());
                true
            } else {
                false
            }
        }
        ITEM_BUCKET => {
            let picked = if crate::fluid::is_bucket_pickup(ts) { pickup_block(level, target, ts) } else { None };
            return match picked {
                Some(Picked::Water) => ITEM_WATER_BUCKET,
                Some(Picked::Lava) => ITEM_LAVA_BUCKET,
                Some(Picked::PowderSnow) => ITEM_POWDER_SNOW_BUCKET,
                None => unimplemented!("an empty bucket dispensed as an item (facing {})", ts.block().name()),
            };
        }
        _ => unimplemented!("dispensing item {item}"),
    };
    if !placed {
        unimplemented!("a full bucket dispensed as an item (facing {})", ts.block().name());
    }
    ITEM_BUCKET
}

/// BucketItem.emptyContents with no user and no hit result, in the overworld.
fn empty_contents(level: &mut Level, pos: BlockPos, state: BlockState, f: Family) -> bool {
    let may_replace = crate::fluid::can_be_replaced_by(state, f);
    let container = crate::fluid::is_container(state);
    let place = may_replace || (container && crate::fluid::can_place_liquid(state, f.source()));
    if !(state.is_air() || place) {
        return false;
    }
    if container && f == Family::Water {
        place_liquid(level, pos, state, FluidState::source(f, false));
        return true;
    }
    if may_replace && !crate::fluid::is_liquid(state) {
        level.destroy_block(pos, true, crate::level::flags::UPDATE_LIMIT);
    }
    level.set_block_flags(pos, FluidState::source(f, false).create_legacy_block(), 11) || FluidState::of(state).is_source()
}

fn bubble_column() -> Block {
    static B: OnceLock<Block> = OnceLock::new();
    *B.get_or_init(|| Block::by_name("bubble_column").unwrap())
}

/// BubbleColumnBlock.canOccupy.
fn can_occupy(state: BlockState) -> bool {
    if state.is(bubble_column()) {
        return true;
    }
    let fs = FluidState::of(state);
    fs.fluid == Fluid::Water && kind(state) == Kind::Liquid && fs.amount >= 8
}

/// BubbleColumnBlock.getColumnState.
fn column_state(below: BlockState, occupy: BlockState) -> BlockState {
    let col = bubble_column();
    if below.is(col) {
        below
    } else if crate::fluid::enables_bubble_column_push_up(below) {
        col.default_state().set_bool("drag", false)
    } else if crate::fluid::enables_bubble_column_drag_down(below) {
        col.default_state().set_bool("drag", true)
    } else if occupy.is(col) {
        b().water.default_state()
    } else {
        occupy
    }
}

/// BubbleColumnBlock.updateColumn.
pub fn update_column(level: &mut Level, at: BlockPos, occupy: BlockState, below: BlockState) {
    if !can_occupy(occupy) {
        return;
    }
    let column = column_state(below, occupy);
    level.set_block_flags(at, column, 2);
    let mut p = at.above();
    while can_occupy(level.get_block_state(p)) {
        if !level.set_block_flags(p, column, 2) {
            return;
        }
        p = p.above();
    }
}

/// BubbleColumnBlock.tick.
pub fn bubble_column_tick(level: &mut Level, state: BlockState, pos: BlockPos) {
    let below = level.get_block_state(pos.below());
    update_column(level, pos, state, below);
}

/// BubbleColumnBlock.updateShape.
pub fn bubble_column_update_shape(level: &mut Level, state: BlockState, pos: BlockPos, d: Direction, neighbor: BlockState) -> BlockState {
    level.schedule_fluid_tick(pos, Fluid::Water, Family::Water.tick_delay(), TickPriority::Normal);
    let below = level.get_block_state(pos.below());
    let survives = below.is(bubble_column()) || crate::fluid::enables_bubble_column_push_up(below) || crate::fluid::enables_bubble_column_drag_down(below);
    if !survives || d == Direction::Down || (d == Direction::Up && !neighbor.is(bubble_column()) && can_occupy(neighbor)) {
        level.schedule_tick(pos, bubble_column(), 5, TickPriority::Normal);
    }
    state
}

/// SpongeBlock.tryAbsorbWater (onPlace from another block, and neighborChanged).
pub fn sponge_try_absorb(level: &mut Level, pos: BlockPos) {
    if remove_water_breadth_first(level, pos) {
        level.set_block_flags(pos, Block::by_name("wet_sponge").unwrap().default_state(), 2);
    }
}

/// SpongeBlock.removeWaterBreadthFirstSearch over BlockPos.breadthFirstTraversal(start, 6, 65).
fn remove_water_breadth_first(level: &mut Level, start: BlockPos) -> bool {
    let mut nodes = std::collections::VecDeque::from([(start, 0)]);
    let mut visited = std::collections::HashSet::new();
    let mut count = 0;
    while let Some((p, depth)) = nodes.pop_front() {
        if !visited.insert(p) {
            continue;
        }
        if p != start && !absorb_one(level, p) {
            continue; // SKIP
        }
        count += 1;
        if count >= 65 {
            return count > 1;
        }
        if depth < 6 {
            for d in Direction::VALUES {
                nodes.push_back((p.relative(d), depth + 1));
            }
        }
    }
    count > 1
}

/// The sponge's node processor for one cell: true for ACCEPT, false for SKIP.
fn absorb_one(level: &mut Level, p: BlockPos) -> bool {
    let state = level.get_block_state(p);
    if !FluidState::of(state).is_water() {
        return false;
    }
    if crate::fluid::is_bucket_pickup(state) && pickup_block(level, p, state).is_some() {
        return true;
    }
    if kind(state) == Kind::Liquid {
        level.set_block_and_update(p, BlockState::AIR);
        return true;
    }
    if b().no_liquid.contains(&state.block()) {
        unimplemented!("a sponge taking {}", state.block().name()); // kelp and seagrass are not ported
    }
    false
}

/// FallingBlock.isFree.
fn is_free(state: BlockState) -> bool {
    let n = state.block().name();
    state.is_air() || n == "fire" || n == "soul_fire" || crate::fluid::is_liquid(state) || crate::fluid::can_be_replaced(state)
}

/// ConcretePowderBlock.touchesLiquid, with its quirk: the test position moves only after a check.
fn touches_liquid(level: &Level, pos: BlockPos) -> bool {
    let mut test = pos;
    for d in Direction::VALUES {
        let here = level.get_block_state(test);
        if d != Direction::Down || FluidState::of(here).is_water() {
            test = pos.relative(d);
            let s = level.get_block_state(test);
            if FluidState::of(s).is_water() && !s.is_face_sturdy(d.opposite()) {
                return true;
            }
        }
    }
    false
}

fn concrete_of(powder: BlockState) -> BlockState {
    Block::by_name(powder.block().name().strip_suffix("_powder").unwrap()).unwrap().default_state()
}

/// FallingBlock.onPlace.
pub fn powder_on_place(level: &mut Level, state: BlockState, pos: BlockPos) {
    level.schedule_tick(pos, state.block(), 2, TickPriority::Normal);
}

/// ConcretePowderBlock.updateShape over FallingBlock's.
pub fn powder_update_shape(level: &mut Level, state: BlockState, pos: BlockPos) -> BlockState {
    if touches_liquid(level, pos) {
        return concrete_of(state);
    }
    level.schedule_tick(pos, state.block(), 2, TickPriority::Normal);
    state
}

/// FallingBlock.tick: a falling block is an entity, not ported.
pub fn powder_tick(level: &mut Level, _state: BlockState, pos: BlockPos) {
    if is_free(level.get_block_state(pos.below())) && pos.y >= crate::level::MIN_Y {
        unimplemented!("a falling block at {pos:?}");
    }
}
