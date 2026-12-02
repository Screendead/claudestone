//! DispenserBlock with a water bucket or an empty bucket (DispenseItemBehavior's bucket
//! behaviours, BucketItem.emptyContents, SimpleWaterloggedBlock), ComposterBlock and
//! CopperBulbBlock: the blocks a comparator reads here.
//!
//! Fluids are not ticked: water only ever enters a waterlogged mangrove root here, whose full
//! collision shape keeps it from spreading, so its fluid ticks change nothing. A dispense that
//! would place a water block, spit an item or need more than one slot panics instead.

use super::kinds;
use crate::core::{BlockPos, Direction};
use crate::level::{Level, ITEM_BUCKET, ITEM_WATER_BUCKET};
use crate::state::BlockState;
use crate::ticks::TickPriority;

pub fn dispenser_neighbor_changed(level: &mut Level, state: BlockState, pos: BlockPos) {
    let should = level.has_neighbor_signal(pos) || level.has_neighbor_signal(pos.above());
    let triggered = state.get_bool("triggered");
    if should && !triggered {
        level.schedule_tick(pos, state.block(), 4, TickPriority::Normal);
        level.set_block_flags(pos, state.set_bool("triggered", true), 2);
    } else if !should && triggered {
        level.set_block_flags(pos, state.set_bool("triggered", false), 2);
    }
}

/// DispenserBlock.tick: dispenseFrom.
pub fn dispenser_tick(level: &mut Level, state: BlockState, pos: BlockPos) {
    let Some(be) = level.get_block_entity(pos) else { return };
    let item = level.be_arena[be].item;
    if item == 0 {
        let s = level.be_arena[be].state;
        crate::vibration::game_event(level, crate::vibration::Ev::BlockActivate, pos, Some(s));
        return;
    }
    let target = pos.relative(state.get_dir("facing"));
    let ts = level.get_block_state(target);
    let roots = ts.is(kinds().mangrove_roots);
    let wet = roots && ts.get_bool("waterlogged");
    let new_item = match item {
        ITEM_WATER_BUCKET if roots && !wet => {
            // SimpleWaterloggedBlock.placeLiquid; its fluid tick is not modelled (module comment).
            level.set_block_and_update(target, ts.set_bool("waterlogged", true));
            crate::vibration::game_event(level, crate::vibration::Ev::FluidPlace, target, None);
            ITEM_BUCKET
        }
        ITEM_BUCKET if wet => {
            // pickupBlock; mangrove roots always survive.
            level.set_block_and_update(target, ts.set_bool("waterlogged", false));
            crate::vibration::game_event(level, crate::vibration::Ev::FluidPickup, target, None);
            ITEM_WATER_BUCKET
        }
        _ => unimplemented!("dispensing item {item} into {}", ts.block().name()),
    };
    // setItem: setChanged updates comparators reading the dispenser.
    let be = level.get_block_entity(pos).expect("dispenser block entity");
    level.be_arena[be].item = new_item;
    let s = level.get_block_state(pos);
    if !s.is_air() {
        level.update_neighbour_for_output_signal(pos, s.block());
    }
}

pub fn composter_on_place(level: &mut Level, state: BlockState, pos: BlockPos) {
    if state.get_int("level") == 7 {
        level.schedule_tick(pos, state.block(), 20, TickPriority::Normal);
    }
}

pub fn composter_tick(level: &mut Level, state: BlockState, pos: BlockPos) {
    if state.get_int("level") == 7 {
        level.set_block_and_update(pos, state.set("level", "8"));
    }
}

/// CopperBulbBlock.checkAndFlip (onPlace from another block, and neighborChanged).
pub fn bulb_check_and_flip(level: &mut Level, state: BlockState, pos: BlockPos) {
    let signal = level.has_neighbor_signal(pos);
    if signal != state.get_bool("powered") {
        let mut s = state;
        if !state.get_bool("powered") {
            s = s.set_bool("lit", !s.get_bool("lit"));
        }
        level.set_block_and_update(pos, s.set_bool("powered", signal));
    }
}

/// getAnalogOutputSignal of the blocks ported here.
pub fn analog_output(level: &Level, state: BlockState, pos: BlockPos, _d: Direction) -> i32 {
    let k = kinds();
    if state.is(k.composter) {
        state.get_int("level")
    } else if state.block().name() == "detector_rail" {
        super::rail::detector_analog_output()
    } else if k.copper_bulbs.contains(&state.block()) {
        if level.get_block_state(pos).get_bool("lit") { 15 } else { 0 }
    } else if crate::vibration::is_sensor(state) {
        crate::vibration::sensor_analog_output(level, state, pos)
    } else {
        unimplemented!("analog output of {}", state.block().name())
    }
}
