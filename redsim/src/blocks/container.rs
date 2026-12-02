//! DispenserBlock holding one bucket (its bucket behaviours are in liquid.rs), ComposterBlock and
//! CopperBulbBlock: the blocks a comparator reads here. A dispense that would spit an item or
//! need more than one slot panics.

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

/// DispenserBlock.tick: dispenseFrom.
pub fn dispenser_tick(level: &mut Level, state: BlockState, pos: BlockPos) {
    let Some(be) = level.get_block_entity(pos) else { return };
    let item = level.be_arena[be].item;
    if item == 0 {
        return; // levelEvent 1001 and a game event: nothing a block sees
    }
    let target = pos.relative(state.get_dir("facing"));
    let new_item = super::liquid::dispense_bucket(level, target, item);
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
    if let Some(v) = super::liquid::cauldron_analog_output(state) {
        v
    } else if state.is(k.composter) {
        state.get_int("level")
    } else if k.copper_bulbs.contains(&state.block()) {
        if level.get_block_state(pos).get_bool("lit") { 15 } else { 0 }
    } else {
        unimplemented!("analog output of {}", state.block().name())
    }
}
