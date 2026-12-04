//! Per-block behaviour (BlockBehaviour and its overrides), dispatched on the block type.
//! Blocks without an entry behave as BlockBehaviour's defaults; `supported` lists the blocks
//! whose behaviour is fully ported, so a build using anything else can be refused.

pub mod actuator;
pub mod container;
pub mod inventory;
pub mod inputs;
pub mod leaves;
pub mod liquid;
pub mod observer;
pub mod piston;
pub mod plain;
pub mod rail;
pub mod repeater;
pub mod shape;
pub mod torch;
pub mod wire;

use crate::core::{BlockPos, Direction};
use crate::level::{BlockEntity, Level};
use crate::state::{Block, BlockState};
use std::sync::OnceLock;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Kind {
    /// BlockBehaviour defaults: solid blocks, air and anything with no redstone role.
    Plain,
    RedstoneWire,
    RedstoneBlock,
    Piston,
    StickyPiston,
    MovingPiston,
    PistonHead,
    /// Repeaters and comparators.
    Diode,
    Observer,
    Leaves,
    Trapdoor,
    Torch,
    Lamp,
    NoteBlock,
    Dispenser,
    Composter,
    /// Waxed copper bulbs (the others oxidise, so tick at random).
    CopperBulb,
    /// Mangrove roots, which a dispenser waterlogs (see container.rs on fluids).
    Roots,
    /// Block entities with an inventory, and the blocks a comparator reads (inventory.rs).
    Inventory,
    /// In the PREVENTS_NEARBY_LEAF_DECAY tag; otherwise plain.
    Log,
    /// Water and lava blocks (LiquidBlock).
    Liquid,
    /// Cauldrons: plain blocks with a comparator output (liquid.rs).
    Cauldron,
    BubbleColumn,
    Sponge,
    /// Shapes, support, gravity, scaffolding and paths: `plain::rule` says which.
    PlainRule,
    /// RailBlock, PoweredRailBlock (powered and activator rails) and DetectorRailBlock.
    Rail,
    PoweredRail,
    DetectorRail,
    /// Every *_door (actuator.rs); the oxidising copper ones tick at random.
    Door,
    FenceGate,
    Bell,
    /// Skulls and heads, floor and wall (not the piston head).
    Head,
    BigDripleaf,
    DripleafStem,
    Tnt,
    /// Command, repeating and chain command blocks.
    CommandBlock,
    /// Dry only (water above makes it a geyser; fluids are not modelled).
    PotentSulfur,
    /// Uprooted only.
    CreakingHeart,
    Lever,
    /// Every button: stone and polished blackstone stay pressed 20 ticks, wooden ones 30.
    Button,
    /// Every pressure plate, plain (powered) and weighted (power).
    PressurePlate,
    Target,
    /// Waxed lightning rods and the oxidized one (the others age at random, so are refused).
    LightningRod,
    TripwireHook,
    Tripwire,
    /// Both kinds of sculk sensor (vibration.rs).
    SculkSensor,
    /// The sculk shrieker: its listener answers only players, so with no entities it does nothing.
    Shrieker,
    /// Amethyst buds and clusters: they pop when the block they grow from goes.
    AmethystCluster,
    /// Present in the game with behaviour not ported yet: refused by `supported`.
    Unported,
}

pub struct Kinds {
    kind: Vec<Kind>,
    pub redstone_wire: Block,
    pub redstone_block: Block,
    pub piston: Block,
    pub sticky_piston: Block,
    pub moving_piston: Block,
    pub piston_head: Block,
    pub slime_block: Block,
    pub honey_block: Block,
    pub obsidian: Block,
    pub hopper: Block,
    pub repeater: Block,
    pub comparator: Block,
    pub observer: Block,
    pub redstone_wall_torch: Block,
    pub trapdoors: Vec<Block>,
    pub composter: Block,
    pub mangrove_roots: Block,
    pub copper_bulbs: Vec<Block>,
    pub big_dripleaf: Block,
    pub big_dripleaf_stem: Block,
    pub repeating_command_block: Block,
    pub chain_command_block: Block,
    pub tripwire: Block,
    pub tripwire_hook: Block,
    pub sculk_sensor: Block,
    pub calibrated_sculk_sensor: Block,
    pub amethyst_block: Block,
}

/// The skull blocks (AbstractSkullBlock).
const HEADS: &[&str] = &[
    "skeleton_skull", "skeleton_wall_skull", "wither_skeleton_skull", "wither_skeleton_wall_skull", "zombie_head",
    "zombie_wall_head", "player_head", "player_wall_head", "creeper_head", "creeper_wall_head", "dragon_head",
    "dragon_wall_head", "piglin_head", "piglin_wall_head",
];

pub fn kinds() -> &'static Kinds {
    static K: OnceLock<Kinds> = OnceLock::new();
    K.get_or_init(|| {
        let b = |n: &str| Block::by_name(n).unwrap_or_else(|| panic!("no block {n}"));
        // From the classes: a block whose overrides all change nothing here is plain, one of a
        // ported class follows its rule, anything else is unported unless named below.
        let mut kind: Vec<Kind> = (0..crate::state::BLOCK_COUNT as u16)
            .map(|i| {
                let x = Block(i);
                if plain::relevant(x).is_empty() {
                    Kind::Plain
                } else if plain::rule(x).is_some() {
                    Kind::PlainRule
                } else {
                    Kind::Unported
                }
            })
            .collect();
        kind[b("redstone_wire").0 as usize] = Kind::RedstoneWire;
        kind[b("redstone_block").0 as usize] = Kind::RedstoneBlock;
        kind[b("piston").0 as usize] = Kind::Piston;
        kind[b("sticky_piston").0 as usize] = Kind::StickyPiston;
        kind[b("moving_piston").0 as usize] = Kind::MovingPiston;
        kind[b("piston_head").0 as usize] = Kind::PistonHead;
        kind[b("repeater").0 as usize] = Kind::Diode;
        kind[b("comparator").0 as usize] = Kind::Diode;
        kind[b("observer").0 as usize] = Kind::Observer;
        kind[b("redstone_torch").0 as usize] = Kind::Torch;
        kind[b("redstone_lamp").0 as usize] = Kind::Lamp;
        kind[b("note_block").0 as usize] = Kind::NoteBlock;
        kind[b("dispenser").0 as usize] = Kind::Dispenser;
        kind[b("dropper").0 as usize] = Kind::Dispenser;
        kind[b("composter").0 as usize] = Kind::Composter;
        kind[b("mangrove_roots").0 as usize] = Kind::Roots;
        kind[b("redstone_wall_torch").0 as usize] = Kind::Torch;
        kind[b("water").0 as usize] = Kind::Liquid;
        kind[b("lava").0 as usize] = Kind::Liquid;
        kind[b("bubble_column").0 as usize] = Kind::BubbleColumn;
        kind[b("sponge").0 as usize] = Kind::Sponge;
        for n in ["wet_sponge", "soul_sand", "magma_block"] {
            kind[b(n).0 as usize] = Kind::Plain; // bubble columns come from the water above them (liquid.rs)
        }
        kind[b("powder_snow").0 as usize] = Kind::Plain; // its behaviour is all entities, but for pickupBlock (liquid.rs)
        for x in 0..crate::state::BLOCK_COUNT {
            let name = Block(x as u16).name();
            if name.ends_with("_chain") || name.ends_with("copper_grate") {
                kind[x] = Kind::Plain; // ChainBlock and WaterloggedTransparentBlock: waterlogging only (liquid.rs)
            }
        }
        for n in ["cauldron", "water_cauldron", "lava_cauldron", "powder_snow_cauldron"] {
            kind[b(n).0 as usize] = Kind::Cauldron;
        }
        for n in ["end_portal_frame", "respawn_anchor", "beehive", "bee_nest"] {
            kind[b(n).0 as usize] = Kind::Inventory;
        }
        kind[b("rail").0 as usize] = Kind::Rail;
        kind[b("powered_rail").0 as usize] = Kind::PoweredRail;
        kind[b("activator_rail").0 as usize] = Kind::PoweredRail;
        kind[b("detector_rail").0 as usize] = Kind::DetectorRail;
        for n in HEADS {
            kind[b(n).0 as usize] = Kind::Head;
        }
        kind[b("bell").0 as usize] = Kind::Bell;
        kind[b("big_dripleaf").0 as usize] = Kind::BigDripleaf;
        kind[b("big_dripleaf_stem").0 as usize] = Kind::DripleafStem;
        kind[b("tnt").0 as usize] = Kind::Tnt;
        for n in ["command_block", "repeating_command_block", "chain_command_block"] {
            kind[b(n).0 as usize] = Kind::CommandBlock;
        }
        kind[b("potent_sulfur").0 as usize] = Kind::PotentSulfur;
        kind[b("creaking_heart").0 as usize] = Kind::CreakingHeart;
        // Lit only by players and entities; lit, it ticks at random and is refused.
        kind[b("redstone_ore").0 as usize] = Kind::Plain;
        kind[b("deepslate_redstone_ore").0 as usize] = Kind::Plain;
        kind[b("lever").0 as usize] = Kind::Lever;
        kind[b("target").0 as usize] = Kind::Target;
        kind[b("tripwire_hook").0 as usize] = Kind::TripwireHook;
        kind[b("tripwire").0 as usize] = Kind::Tripwire;
        kind[b("sculk_sensor").0 as usize] = Kind::SculkSensor;
        kind[b("calibrated_sculk_sensor").0 as usize] = Kind::SculkSensor;
        kind[b("sculk_shrieker").0 as usize] = Kind::Shrieker;
        for n in leaves::LEAF_DECAY_PREVENTERS {
            kind[b(n).0 as usize] = Kind::Log;
        }
        for x in 0..crate::state::BLOCK_COUNT {
            let name = Block(x as u16).name();
            if name.ends_with("_leaves") {
                kind[x] = Kind::Leaves;
            } else if name.ends_with("_trapdoor") {
                kind[x] = Kind::Trapdoor;
            } else if name.ends_with("_door") {
                kind[x] = Kind::Door; // supported() refuses the randomly ticking ones
            } else if name.ends_with("_fence_gate") {
                kind[x] = Kind::FenceGate;
            } else if name.ends_with("amethyst_bud") || name == "amethyst_cluster" {
                kind[x] = Kind::AmethystCluster;
            } else if name.ends_with("_button") {
                kind[x] = Kind::Button;
            } else if name.ends_with("_pressure_plate") {
                kind[x] = Kind::PressurePlate;
            } else if name.ends_with("lightning_rod") {
                kind[x] = Kind::LightningRod; // supported() refuses the randomly ticking ones
            } else if name.ends_with("copper_bulb") {
                kind[x] = Kind::CopperBulb; // supported() refuses the randomly ticking ones
            } else if name == "cake" || name.ends_with("candle_cake") {
                kind[x] = Kind::Inventory; // supported() refuses the randomly ticking ones
            } else if name.ends_with("copper_golem_statue") {
                kind[x] = Kind::Inventory; // supported() refuses the randomly ticking ones
            }
            if let Some(k) = inventory::InvKind::of(Block(x as u16)) {
                if k != inventory::InvKind::Dispenser {
                    kind[x] = Kind::Inventory;
                }
            }
        }
        let trapdoors = (0..crate::state::BLOCK_COUNT as u16)
            .map(Block)
            .filter(|x| x.name().ends_with("_trapdoor"))
            .collect();
        Kinds {
            kind,
            redstone_wire: b("redstone_wire"),
            redstone_block: b("redstone_block"),
            piston: b("piston"),
            sticky_piston: b("sticky_piston"),
            moving_piston: b("moving_piston"),
            piston_head: b("piston_head"),
            slime_block: b("slime_block"),
            honey_block: b("honey_block"),
            obsidian: b("obsidian"),
            hopper: b("hopper"),
            repeater: b("repeater"),
            comparator: b("comparator"),
            observer: b("observer"),
            redstone_wall_torch: b("redstone_wall_torch"),
            trapdoors,
            composter: b("composter"),
            mangrove_roots: b("mangrove_roots"),
            copper_bulbs: (0..crate::state::BLOCK_COUNT as u16).map(Block).filter(|x| x.name().ends_with("copper_bulb")).collect(),
            big_dripleaf: b("big_dripleaf"),
            big_dripleaf_stem: b("big_dripleaf_stem"),
            repeating_command_block: b("repeating_command_block"),
            chain_command_block: b("chain_command_block"),
            tripwire: b("tripwire"),
            tripwire_hook: b("tripwire_hook"),
            sculk_sensor: b("sculk_sensor"),
            calibrated_sculk_sensor: b("calibrated_sculk_sensor"),
            amethyst_block: b("amethyst_block"),
        }
    })
}

pub fn kind(state: BlockState) -> Kind {
    kinds().kind[state.block().0 as usize]
}

/// Whether the simulator ports this block's behaviour completely. Randomly ticking states are
/// refused: the harness runs random_tick_speed 3, and random ticks are not modelled; lava is the
/// exception, since its random tick needs a player nearby (fluid.rs). So are plain blocks with a
/// dynamic shape, whose support the tables (read with an empty level) may not hold; powder snow's
/// shape depends only on the collision context. Waterlogged states are admitted block by block
/// (liquid::waterlogged_ported).
pub fn supported(state: BlockState) -> bool {
    kind(state) != Kind::Unported
        && actuator::supported(state)
        && !(kind(state) == Kind::Plain && state.has_dynamic_shape() && state.block().name() != "powder_snow")
        && (!state.is_randomly_ticking() || kind(state) == Kind::Liquid)
        && (state.get("waterlogged") != Some("true") || liquid::waterlogged_ported(state))
}

/// Whether every game event the block can raise without entities is ported, so a sculk sensor
/// beside it hears what the game's would. A kind ported later is left out until its events are.
pub fn events_modelled(state: BlockState) -> bool {
    use Kind::*;
    matches!(
        kind(state),
        Plain | RedstoneWire | RedstoneBlock | Piston | StickyPiston | MovingPiston | PistonHead | Diode | Observer | Leaves
            | Trapdoor | Torch | Lamp | NoteBlock | Dispenser | Composter | CopperBulb | Roots | Log | Lever | Button
            | PressurePlate | Target | LightningRod | TripwireHook | Tripwire | SculkSensor | Shrieker | AmethystCluster
    )
}

/// BlockState.canSurvive: the ported canSurvive of the block's class where it overrides one,
/// else BlockBehaviour's default (true). A canSurvive not ported here panics.
pub fn can_survive(level: &Level, state: BlockState, pos: BlockPos) -> bool {
    if !state.block().overrides().iter().any(|m| m.starts_with("canSurvive@")) {
        return true;
    }
    match kind(state) {
        Kind::Diode => repeater::can_survive(level, pos),
        Kind::RedstoneWire => wire::can_survive(level, pos),
        Kind::Torch => torch::can_survive(level, pos, state),
        Kind::PistonHead => piston::head_can_survive(level, state, pos),
        Kind::PlainRule => plain::can_survive(level, state, pos),
        Kind::Lever | Kind::Button => inputs::attached_can_survive(level, pos, state),
        Kind::Door => actuator::door_can_survive(level, state, pos),
        Kind::Bell => actuator::bell_can_survive(level, state, pos),
        Kind::BigDripleaf => actuator::leaf_can_survive(level, pos),
        Kind::DripleafStem => actuator::stem_can_survive(level, state, pos),
        Kind::Rail | Kind::PoweredRail | Kind::DetectorRail => rail::can_support_rigid(level, pos.below()),
        _ => panic!("canSurvive of {} ({:?}) not ported", state.block().name(), state.block().overrides().iter().filter(|m| m.starts_with("canSurvive@")).collect::<Vec<_>>()),
    }
}

pub fn is_redstone_conductor(_level: &Level, state: BlockState, _pos: BlockPos) -> bool {
    // The table holds each state's predicate read with an empty level. Every block that
    // `supported` admits has a predicate of the state alone (pistons: NOT_EXTENDED_PISTON).
    state.is_redstone_conductor()
}

pub fn get_signal(level: &Level, state: BlockState, pos: BlockPos, d: Direction) -> i32 {
    match kind(state) {
        Kind::RedstoneWire => wire::get_signal(level, state, pos, d),
        Kind::RedstoneBlock => 15,
        Kind::Diode => repeater::get_signal(level, state, pos, d),
        Kind::Observer => observer::get_signal(state, d),
        Kind::Torch => torch::get_signal(state, d),
        Kind::Inventory => inventory::get_signal(level, state, pos),
        Kind::DetectorRail => rail::detector_signal(state),
        Kind::Lever | Kind::Button => inputs::attached_get_signal(state),
        Kind::PressurePlate => inputs::plate_signal(state),
        Kind::Target => state.get_int("power"),
        Kind::LightningRod => inputs::rod_get_signal(state),
        Kind::TripwireHook => inputs::hook_get_signal(state),
        Kind::SculkSensor => crate::vibration::sensor_get_signal(state, d),
        _ => 0,
    }
}

pub fn get_direct_signal(level: &Level, state: BlockState, pos: BlockPos, d: Direction) -> i32 {
    match kind(state) {
        Kind::RedstoneWire => wire::get_direct_signal(level, state, pos, d),
        Kind::Diode => repeater::get_signal(level, state, pos, d),
        Kind::Observer => observer::get_signal(state, d),
        Kind::Torch => torch::get_direct_signal(state, d),
        Kind::Inventory => inventory::get_direct_signal(state, d),
        Kind::DetectorRail => rail::detector_direct_signal(state, d),
        Kind::Lever | Kind::Button => inputs::attached_get_direct_signal(state, d),
        Kind::PressurePlate => inputs::plate_get_direct_signal(state, d),
        Kind::LightningRod => inputs::rod_get_direct_signal(state, d),
        Kind::TripwireHook => inputs::hook_get_direct_signal(state, d),
        Kind::SculkSensor => crate::vibration::sensor_get_direct_signal(state, d),
        _ => 0,
    }
}

/// BlockBehaviour.shouldRedstoneWireConnectTo.
pub fn should_redstone_wire_connect_to(state: BlockState, d: Option<Direction>) -> bool {
    match kind(state) {
        Kind::RedstoneWire => true,
        Kind::Diode if state.is(kinds().repeater) => {
            let f = state.get_dir("facing");
            Some(f) == d || Some(f.opposite()) == d
        }
        Kind::Observer => Some(state.get_dir("facing")) == d,
        _ => state.is_signal_source() && d.is_some(),
    }
}

pub fn neighbor_changed(level: &mut Level, state: BlockState, pos: BlockPos, block: Block, moved_by_piston: bool) {
    match kind(state) {
        Kind::RedstoneWire => wire::neighbor_changed(level, state, pos, block, moved_by_piston),
        Kind::Piston | Kind::StickyPiston => piston::neighbor_changed(level, state, pos),
        Kind::PistonHead => piston::head_neighbor_changed(level, state, pos, block),
        Kind::Diode => repeater::neighbor_changed(level, state, pos),
        Kind::Trapdoor => leaves::trapdoor_neighbor_changed(level, state, pos),
        Kind::Torch => torch::neighbor_changed(level, state, pos),
        Kind::Lamp => leaves::lamp_neighbor_changed(level, state, pos),
        Kind::NoteBlock => leaves::note_neighbor_changed(level, state, pos),
        Kind::Dispenser => container::dispenser_neighbor_changed(level, state, pos),
        Kind::CopperBulb => container::bulb_check_and_flip(level, state, pos),
        Kind::Liquid => liquid::liquid_on_place(level, state, pos),
        Kind::Sponge => liquid::sponge_try_absorb(level, pos),
        Kind::Inventory if state.is(kinds().hopper) => inventory::hopper_check_powered(level, state, pos),
        Kind::Inventory if state.block().name() == "crafter" => inventory::crafter_neighbor_changed(level, state, pos),
        Kind::Rail | Kind::PoweredRail | Kind::DetectorRail => rail::neighbor_changed(level, state, pos, block, moved_by_piston),
        Kind::Door => actuator::door_neighbor_changed(level, state, pos, block),
        Kind::FenceGate => actuator::gate_neighbor_changed(level, state, pos),
        Kind::Bell => actuator::bell_neighbor_changed(level, state, pos),
        Kind::Head => actuator::head_neighbor_changed(level, state, pos),
        Kind::BigDripleaf => actuator::leaf_neighbor_changed(level, state, pos),
        Kind::Tnt => actuator::tnt_neighbor_changed(level, pos),
        Kind::CommandBlock => actuator::command_neighbor_changed(level, state, pos),
        _ => {}
    }
}

pub fn update_shape(level: &mut Level, state: BlockState, pos: BlockPos, d: Direction, neighbor_pos: BlockPos, neighbor_state: BlockState) -> BlockState {
    if crate::fluid::water_tick_first(state) {
        liquid::schedule_if_waterlogged(level, state, pos);
    }
    match kind(state) {
        Kind::Liquid => liquid::liquid_update_shape(level, state, pos, d, neighbor_state),
        Kind::BubbleColumn => liquid::bubble_column_update_shape(level, state, pos, d, neighbor_state),
        Kind::RedstoneWire => wire::update_shape(level, state, pos, d, neighbor_pos, neighbor_state),
        Kind::PistonHead => piston::head_update_shape(level, state, pos, d),
        Kind::Diode => repeater::update_shape(level, state, pos, d, neighbor_state),
        Kind::Observer => observer::update_shape(level, state, pos, d),
        Kind::Torch => torch::update_shape(level, state, pos, d),
        Kind::NoteBlock => leaves::note_update_shape(level, state, pos, d),
        Kind::Leaves => leaves::leaves_update_shape(level, state, pos, neighbor_state),
        Kind::Inventory if state.has("type") && state.block().name().ends_with("chest") => inventory::chest_update_shape(state, d, neighbor_state),
        Kind::Inventory if state.block().name().ends_with("cake") => inventory::cake_update_shape(state, d, neighbor_state),
        Kind::PlainRule => plain::update_shape(level, state, pos, d, neighbor_pos, neighbor_state),
        Kind::Door => actuator::door_update_shape(level, state, pos, d, neighbor_state),
        Kind::FenceGate => actuator::gate_update_shape(level, state, pos, d, neighbor_state),
        Kind::Bell => actuator::bell_update_shape(level, state, pos, d, neighbor_state),
        Kind::BigDripleaf => actuator::leaf_update_shape(level, state, pos, d, neighbor_state),
        Kind::DripleafStem => actuator::stem_update_shape(level, state, pos, d),
        Kind::CreakingHeart => actuator::creaking_heart_update_shape(level, state, pos),
        // PotentSulfurBlock.validBlockState: dry without a water source above; with one it wakes.
        Kind::PotentSulfur => {
            if level.get_fluid_state(pos.above()).fluid == crate::fluid::Fluid::Water {
                unimplemented!("potent sulfur under water at {pos:?}");
            }
            state
        }
        Kind::Lever | Kind::Button => inputs::attached_update_shape(level, state, pos, d),
        Kind::PressurePlate => inputs::plate_update_shape(level, state, pos, d),
        Kind::TripwireHook => inputs::hook_update_shape(level, state, pos, d),
        Kind::Tripwire => inputs::string_update_shape(state, d, neighbor_state),
        Kind::AmethystCluster => inputs::cluster_update_shape(level, state, pos, d),
        _ => state,
    }
}

pub fn on_place(level: &mut Level, state: BlockState, pos: BlockPos, old: BlockState, moved_by_piston: bool) {
    match kind(state) {
        Kind::RedstoneWire => wire::on_place(level, state, pos, old, moved_by_piston),
        Kind::Piston | Kind::StickyPiston => piston::on_place(level, state, pos, old),
        Kind::Diode => repeater::on_place(level, state, pos),
        Kind::Observer => observer::on_place(level, state, pos, old),
        Kind::Torch => torch::on_place(level, state, pos),
        Kind::Composter => container::composter_on_place(level, state, pos),
        Kind::CopperBulb if !old.is(state.block()) => container::bulb_check_and_flip(level, state, pos),
        Kind::Liquid => liquid::liquid_on_place(level, state, pos),
        Kind::Sponge if !old.is(state.block()) => liquid::sponge_try_absorb(level, pos),
        Kind::Inventory if state.is(kinds().hopper) && !old.is(state.block()) => inventory::hopper_check_powered(level, state, pos),
        Kind::PlainRule => plain::on_place(level, state, pos),
        Kind::Rail | Kind::PoweredRail | Kind::DetectorRail => rail::on_place(level, state, pos, old, moved_by_piston),
        Kind::Tnt => actuator::tnt_on_place(level, state, pos, old),
        Kind::Target => inputs::target_on_place(level, state, pos, old),
        Kind::LightningRod => inputs::rod_on_place(level, state, pos, old),
        Kind::Tripwire => inputs::string_on_place(level, state, pos, old),
        Kind::SculkSensor => crate::vibration::sensor_on_place(level, state, pos, old),
        _ => {}
    }
}

/// getAnalogOutputSignal.
pub fn analog_output(level: &Level, state: BlockState, pos: BlockPos, d: Direction) -> i32 {
    match kind(state) {
        Kind::CommandBlock | Kind::CreakingHeart => actuator::analog_output(level, state, pos),
        _ => container::analog_output(level, state, pos, d),
    }
}

pub fn affect_neighbors_after_removal(level: &mut Level, state: BlockState, pos: BlockPos, moved_by_piston: bool) {
    match kind(state) {
        Kind::RedstoneWire => wire::affect_neighbors_after_removal(level, state, pos, moved_by_piston),
        Kind::PistonHead => piston::head_affect_neighbors_after_removal(level, state, pos),
        Kind::Diode => repeater::affect_neighbors_after_removal(level, state, pos, moved_by_piston),
        Kind::Observer => observer::affect_neighbors_after_removal(level, state, pos),
        Kind::Torch => torch::affect_neighbors_after_removal(level, state, pos, moved_by_piston),
        Kind::Inventory | Kind::Dispenser => inventory::affect_neighbors_after_removal(level, state, pos),
        Kind::Rail | Kind::PoweredRail | Kind::DetectorRail => rail::affect_neighbors_after_removal(level, state, pos, moved_by_piston),
        // Containers.updateNeighboursAfterDestroy
        Kind::CreakingHeart => level.update_neighbour_for_output_signal(pos, state.block()),
        Kind::Lever | Kind::Button => inputs::attached_affect_neighbors_after_removal(level, state, pos, moved_by_piston),
        Kind::PressurePlate => inputs::plate_affect_neighbors_after_removal(level, state, pos, moved_by_piston),
        Kind::LightningRod => inputs::rod_affect_neighbors_after_removal(level, state, pos),
        Kind::TripwireHook => inputs::hook_affect_neighbors_after_removal(level, state, pos, moved_by_piston),
        Kind::Tripwire => inputs::string_affect_neighbors_after_removal(level, state, pos, moved_by_piston),
        Kind::SculkSensor => crate::vibration::sensor_affect_neighbors_after_removal(level, state, pos),
        _ => {}
    }
}

pub fn update_indirect_neighbour_shapes(level: &mut Level, state: BlockState, pos: BlockPos, flags: i32, limit: i32) {
    if let Kind::RedstoneWire = kind(state) {
        wire::update_indirect_neighbour_shapes(level, state, pos, flags, limit)
    }
}

/// BlockState.tick for a scheduled tick.
pub fn tick(level: &mut Level, state: BlockState, pos: BlockPos) {
    match kind(state) {
        Kind::Diode => repeater::tick(level, state, pos),
        Kind::Observer => observer::tick(level, state, pos),
        Kind::Torch => torch::tick(level, state, pos),
        Kind::Lamp => leaves::lamp_tick(level, state, pos),
        Kind::Leaves => leaves::leaves_tick(level, state, pos),
        Kind::Dispenser => container::dispenser_tick(level, state, pos),
        Kind::Composter => container::composter_tick(level, state, pos),
        Kind::Liquid => liquid::liquid_tick(level, state, pos),
        Kind::BubbleColumn => liquid::bubble_column_tick(level, state, pos),
        Kind::Sponge => {}
        Kind::Cauldron => unimplemented!("a cauldron's tick (pointed dripstone filling it)"),
        Kind::PlainRule => plain::tick(level, state, pos),
        Kind::DetectorRail => rail::detector_tick(level, state, pos),
        Kind::CopperBulb | Kind::Roots | Kind::Rail | Kind::PoweredRail => {}
        Kind::BigDripleaf => actuator::leaf_tick(level, state, pos),
        Kind::DripleafStem => actuator::stem_tick(level, state, pos),
        Kind::CommandBlock => actuator::command_tick(level, state, pos),
        Kind::CreakingHeart => actuator::creaking_heart_tick(level, state, pos),
        Kind::Door | Kind::FenceGate | Kind::Bell | Kind::Head | Kind::Tnt | Kind::PotentSulfur => {}
        Kind::Button => inputs::button_tick(level, state, pos),
        Kind::PressurePlate => inputs::plate_tick(level, state, pos),
        Kind::Target => inputs::target_tick(level, state, pos),
        Kind::LightningRod => inputs::rod_tick(level, state, pos),
        Kind::TripwireHook => inputs::hook_tick(level, state, pos),
        Kind::Tripwire => inputs::string_tick(level, pos),
        Kind::Lever => {}
        Kind::SculkSensor => crate::vibration::sensor_tick(level, state, pos),
        Kind::AmethystCluster => {}
        Kind::Shrieker => unimplemented!("a shrieker's tick (scheduled only by a shriek a player causes)"),
        Kind::Inventory if state.block().name() == "crafter" => inventory::crafter_tick(level, pos),
        Kind::Inventory => unimplemented!("scheduled tick of {}", state.block().name()),
        Kind::Plain | Kind::RedstoneWire | Kind::RedstoneBlock | Kind::Piston | Kind::StickyPiston | Kind::MovingPiston | Kind::PistonHead | Kind::Trapdoor | Kind::Log | Kind::NoteBlock => {}
        Kind::Unported => unimplemented!("scheduled tick of {}", state.block().name()),
    }
}

pub fn trigger_event(level: &mut Level, state: BlockState, pos: BlockPos, a: i32, b: i32) {
    match kind(state) {
        Kind::Piston | Kind::StickyPiston => piston::trigger_event(level, state, pos, a, b),
        _ => {}
    }
}

/// Block.updateOrDestroy.
pub fn update_or_destroy(level: &mut Level, old: BlockState, new: BlockState, pos: BlockPos, flags: i32, limit: i32) {
    if new != old {
        if new.is_air() {
            level.destroy_block(pos, flags & 32 == 0, limit);
        } else {
            level.set_block(pos, new, flags & !32, limit);
        }
    }
}

/// Block.updateFromNeighbourShapes.
pub fn update_from_neighbour_shapes(level: &mut Level, state: BlockState, pos: BlockPos) -> BlockState {
    let mut s = state;
    for d in Direction::UPDATE_SHAPE_ORDER {
        let n = pos.relative(d);
        let ns = level.get_block_state(n);
        s = update_shape(level, s, pos, d, n, ns);
    }
    s
}

// Block-entity hooks: the moving piston's; containers arrive with their tier.
pub fn should_changed_state_keep_block_entity(_new: BlockState, _old: BlockState) -> bool {
    false
}
pub fn pre_remove_side_effects(level: &mut Level, be: usize, _pos: BlockPos, _old: BlockState) {
    if level.be_arena[be].piston.is_some() {
        piston::final_tick(level, be);
    }
    // Containers.dropContents, a jukebox's disc, a lectern's book: item entities. A shulker box
    // keeps its contents (its override does nothing; its item is a loot drop).
    let e = &level.be_arena[be];
    if let Some(i) = e.inv.as_ref().filter(|i| !i.is_empty()) {
        let lectern_without = i.kind == inventory::InvKind::Lectern && !e.state.get_bool("has_book");
        if i.kind != inventory::InvKind::Shulker && !lectern_without {
            level.items_dropped = true;
        }
    }
}
/// `instanceof BaseRailBlock`.
pub fn is_rail(b: Block) -> bool {
    rail::is_rail_block(b)
}
/// BlockEntity.isValidBlockState: the block entity type accepts the state's block.
pub fn block_entity_valid_for(be: &BlockEntity, state: BlockState) -> bool {
    be.state.block() == state.block()
}
pub fn new_block_entity(pos: BlockPos, state: BlockState) -> Option<BlockEntity> {
    if state.is(kinds().moving_piston) {
        return None; // MovingPistonBlock.newBlockEntity: its entity comes only from setBlockEntity
    }
    let sculk = crate::vibration::is_sensor(state).then(Box::default);
    let command = (kind(state) == Kind::CommandBlock).then(|| actuator::CommandData::new(state.is(kinds().chain_command_block)));
    Some(BlockEntity { sculk, command, ..BlockEntity::new(pos, state) })
}
/// BlockState.getTicker is non-null (on the server).
pub fn has_ticker(state: BlockState) -> bool {
    state.is(kinds().moving_piston) || crate::vibration::is_sensor(state) || inventory::has_ticker(state)
}
pub fn tick_block_entity(level: &mut Level, be: usize, pos: BlockPos, state: BlockState) {
    if level.be_arena[be].piston.is_some() {
        piston::tick_moving(level, be, pos);
    } else if level.be_arena[be].sculk.is_some() {
        crate::vibration::tick_listener(level, be);
    } else if level.be_arena[be].inv.is_some() {
        inventory::tick(level, be, pos, state);
    } else {
        unimplemented!("block entity ticker for {}", state.block().name());
    }
}
