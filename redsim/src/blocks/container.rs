//! DispenserBlock with a water bucket or an empty bucket (DispenseItemBehavior's bucket
//! behaviours, BucketItem.emptyContents, SimpleWaterloggedBlock), ComposterBlock and
//! CopperBulbBlock: the blocks a comparator reads here.
//!
//! Fluids are not ticked: water only ever enters a waterlogged mangrove root here, whose full
//! collision shape keeps it from spreading, so its fluid ticks change nothing. A dispense that
//! would place a water block, spit an item or need more than one slot panics instead.

use super::kinds;
use crate::core::{BlockPos, Direction};
use crate::level::Level;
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

/// DispenserBlock.tick: dispenseFrom (DropperBlock's for a dropper).
pub fn dispenser_tick(level: &mut Level, state: BlockState, pos: BlockPos) {
    if state.block().name() == "dropper" {
        return super::inventory::dropper_dispense(level, pos);
    }
    let Some(be) = level.get_block_entity(pos) else { return };
    let Some((slot, stack)) = super::inventory::dispenser_slot(level, be) else {
        // levelEvent 1001, and the game event a sculk sensor hears.
        let s = level.be_arena[be].state;
        crate::vibration::game_event(level, crate::vibration::Ev::BlockActivate, pos, Some(s));
        return;
    };
    let target = pos.relative(state.get_dir("facing"));
    let ts = level.get_block_state(target);
    let roots = ts.is(kinds().mangrove_roots);
    let wet = roots && ts.get_bool("waterlogged");
    let item = super::inventory::item_name(stack.item);
    if item.ends_with("shulker_box") || item == "glowstone" {
        let left = if item == "glowstone" { charge_anchor(level, target, ts, stack) } else { place_shulker_box(level, state, target, ts, stack) };
        let be = level.get_block_entity(pos).expect("dispenser block entity");
        super::inventory::dispenser_set(level, be, slot, left);
        return;
    }
    let new_item = match item {
        "water_bucket" if stack.count == 1 && roots && !wet => {
            // SimpleWaterloggedBlock.placeLiquid; its fluid tick is not modelled (module comment).
            level.set_block_and_update(target, ts.set_bool("waterlogged", true));
            crate::vibration::game_event(level, crate::vibration::Ev::FluidPlace, target, None);
            "bucket"
        }
        "bucket" if stack.count == 1 && wet => {
            // pickupBlock; mangrove roots always survive.
            level.set_block_and_update(target, ts.set_bool("waterlogged", false));
            crate::vibration::game_event(level, crate::vibration::Ev::FluidPickup, target, None);
            "water_bucket"
        }
        _ => unimplemented!("dispensing {} {item} into {}", stack.count, ts.block().name()),
    };
    // setItem: setChanged updates comparators reading the dispenser.
    let be = level.get_block_entity(pos).expect("dispenser block entity");
    let id = super::inventory::item_id(new_item).unwrap();
    super::inventory::dispenser_set(level, be, slot, super::inventory::Stack { item: id, count: 1 });
}

/// The glowstone behaviour (DispenseItemBehavior.bootStrap): charge a respawn anchor below 4.
fn charge_anchor(level: &mut Level, target: BlockPos, ts: BlockState, mut stack: super::inventory::Stack) -> super::inventory::Stack {
    if ts.block().name() != "respawn_anchor" {
        unimplemented!("dispensing glowstone as an item entity");
    }
    let c = ts.get_int("charges");
    if c != 4 {
        let ns = ts.set("charges", &(c + 1).to_string());
        level.set_block_and_update(target, ns); // RespawnAnchorBlock.charge
        crate::vibration::game_event(level, crate::vibration::Ev::BlockChange, target, Some(ns));
        stack.count -= 1;
    }
    stack
}

/// ShulkerBoxDispenseBehavior: BlockItem.place with a DirectionalPlaceContext; there are no
/// entities to obstruct it.
fn place_shulker_box(level: &mut Level, dispenser: BlockState, target: BlockPos, ts: BlockState, mut stack: super::inventory::Stack) -> super::inventory::Stack {
    // canBeReplaced(context) with a shulker box in hand is the state's flag for every block
    // whose override is ported (slabs); only air of the replaceable blocks is ported.
    if !ts.is_air() && ts.can_be_replaced() {
        unimplemented!("a shulker box dispensed into {}", ts.block().name());
    }
    if !ts.is_air() {
        return stack; // canPlace fails: setSuccess(false)
    }
    let facing = dispenser.get_dir("facing");
    let face = if level.get_block_state(target.below()).is_air() { facing } else { Direction::Up };
    let block = crate::state::Block::by_name(super::inventory::item_name(stack.item)).expect("shulker box block");
    let state = block.default_state().set("facing", face.name());
    if !level.set_block_flags(target, state, 11) {
        return stack;
    }
    let placed = level.get_block_state(target);
    if placed.is(block) {
        // updateBlockEntityComponents: the item's empty container copied in, then setChanged.
        if let Some(be) = level.get_block_entity(target) {
            super::inventory::set_changed_be(level, be);
        }
    }
    crate::vibration::game_event(level, crate::vibration::Ev::BlockPlace, target, Some(placed));
    stack.count -= 1;
    stack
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

/// getAnalogOutputSignal of the blocks ported here and in inventory.rs.
pub fn analog_output(level: &Level, state: BlockState, pos: BlockPos, d: Direction) -> i32 {
    let k = kinds();
    if let Some(v) = super::inventory::analog_output(level, state, pos, d) {
        v
    } else if state.is(k.composter) {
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
