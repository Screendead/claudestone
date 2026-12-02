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
pub fn liquid_tick(_level: &mut Level, state: BlockState, _pos: BlockPos) {
    if bubble_column_occupies(state) {
        unimplemented!("bubble columns");
    }
}

/// The water tick a waterlogged block schedules at the top of its updateShape (slabs,
/// trapdoors, leaves, mangrove roots, heavy cores, barriers).
pub fn schedule_if_waterlogged(level: &mut Level, state: BlockState, pos: BlockPos) {
    if state.get("waterlogged") == Some("true") {
        level.schedule_fluid_tick(pos, Fluid::Water, Family::Water.tick_delay(), TickPriority::Normal);
    }
}

/// Whether a waterlogged state is ported: its block schedules its water tick first thing in
/// updateShape (see schedule_if_waterlogged), and the rest of it is ported.
pub fn waterlogged_ported(state: BlockState) -> bool {
    match kind(state) {
        Kind::Trapdoor | Kind::Leaves | Kind::Roots => true,
        Kind::Plain => {
            let n = state.block().name();
            n.ends_with("_slab") || n == "heavy_core" || n == "barrier"
        }
        _ => false,
    }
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
        _ if state.block().name() == "powder_snow" => {
            level.set_block_flags(pos, BlockState::AIR, 11);
            Some(Picked::PowderSnow)
        }
        _ if state.has("waterlogged") && crate::fluid::is_bucket_pickup(state) => {
            if !state.get_bool("waterlogged") {
                return None;
            }
            if !waterlogged_ported(state) {
                unimplemented!("pickupBlock from {}", state.block().name());
            }
            level.set_block_and_update(pos, state.set_bool("waterlogged", false));
            // canSurvive: every block admitted by waterlogged_ported survives anywhere.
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
