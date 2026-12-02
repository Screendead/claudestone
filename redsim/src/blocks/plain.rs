//! Blocks with no redstone role of their own that still act on the world: shapes that follow
//! their neighbours (stairs, fences, panes and bars, walls, snowy dirt, mushroom blocks), blocks
//! that break when their support goes (carpets, torches, lanterns, ladders, plants, signs,
//! banners), blocks that fall (sand, gravel, concrete powder, anvils, the dragon egg),
//! scaffolding, dirt paths and heads (powered by a signal). Which rule a block follows comes
//! from its class (state::classes); a fall would make an entity, which is not modelled, so it
//! is refused.

use super::shape::{face_sturdy, Support};
use crate::core::{BlockPos, Direction};
use crate::level::Level;
use crate::ticks::TickPriority;
use crate::state::classes::*;
use crate::state::{Block, BlockState};
use std::sync::OnceLock;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Rule {
    Stairs,
    Fence,
    Bars,
    Wall,
    Snowy,
    Mushroom,
    Carpet,
    Torch,
    WallTorch,
    Lantern,
    Ladder,
    Vegetation,
    StandingSign,
    WallSign,
    Banner,
    WallBanner,
    Falling,
    ConcretePowder,
    Scaffolding,
    Path,
    Skull,
}

/// The ported classes, the rule each follows, and the overrides it is ported for (as the
/// generated table names them; any it does not ignore). A class whose generated overrides
/// differ is left unported, so a new override is never followed silently.
pub const PORTED: &[(&str, Rule, &[&str])] = &[
    ("StairBlock", Rule::Stairs, &["updateShape@StairBlock"]),
    ("FenceBlock", Rule::Fence, &["connectsTo@FenceBlock", "updateShape@FenceBlock"]),
    ("IronBarsBlock", Rule::Bars, &["attachsTo@IronBarsBlock", "updateShape@IronBarsBlock"]),
    ("StainedGlassPaneBlock", Rule::Bars, &["attachsTo@IronBarsBlock", "updateShape@IronBarsBlock"]),
    ("WallBlock", Rule::Wall, &["connectsTo@WallBlock", "updateShape@WallBlock"]),
    ("SnowyBlock", Rule::Snowy, &["updateShape@SnowyBlock"]),
    ("GrassBlock", Rule::Snowy, &["updateShape@SnowyBlock"]),
    ("MyceliumBlock", Rule::Snowy, &["updateShape@SnowyBlock"]),
    ("HugeMushroomBlock", Rule::Mushroom, &["updateShape@HugeMushroomBlock"]),
    ("CarpetBlock", Rule::Carpet, &["canSurvive@CarpetBlock", "updateShape@CarpetBlock"]),
    ("WoolCarpetBlock", Rule::Carpet, &["canSurvive@CarpetBlock", "updateShape@CarpetBlock"]),
    ("TorchBlock", Rule::Torch, &["canSurvive@BaseTorchBlock", "updateShape@BaseTorchBlock"]),
    ("WallTorchBlock", Rule::WallTorch, &["canSurvive@BaseTorchBlock", "canSurvive@WallTorchBlock", "updateShape@BaseTorchBlock", "updateShape@WallTorchBlock"]),
    ("LanternBlock", Rule::Lantern, &["canSurvive@LanternBlock", "updateShape@LanternBlock"]),
    ("LadderBlock", Rule::Ladder, &["canAttachTo@LadderBlock", "canSurvive@LadderBlock", "updateShape@LadderBlock"]),
    ("FlowerBlock", Rule::Vegetation, &["canSurvive@VegetationBlock", "mayPlaceOn@VegetationBlock", "updateShape@VegetationBlock"]),
    ("BushBlock", Rule::Vegetation, &["canSurvive@VegetationBlock", "mayPlaceOn@VegetationBlock", "updateShape@VegetationBlock"]),
    ("TallGrassBlock", Rule::Vegetation, &["canSurvive@VegetationBlock", "mayPlaceOn@VegetationBlock", "updateShape@VegetationBlock"]),
    ("StandingSignBlock", Rule::StandingSign, &["canSurvive@StandingSignBlock", "updateShape@StandingSignBlock"]),
    ("WallSignBlock", Rule::WallSign, &["canSurvive@WallSignBlock", "updateShape@WallSignBlock"]),
    ("BannerBlock", Rule::Banner, &["canSurvive@BannerBlock", "updateShape@BannerBlock"]),
    ("WallBannerBlock", Rule::WallBanner, &["canSurvive@WallBannerBlock", "updateShape@WallBannerBlock"]),
    ("SandBlock", Rule::Falling, &["getDelayAfterPlace@FallingBlock", "onPlace@FallingBlock", "tick@FallingBlock", "updateShape@FallingBlock"]),
    ("ColoredFallingBlock", Rule::Falling, &["getDelayAfterPlace@FallingBlock", "onPlace@FallingBlock", "tick@FallingBlock", "updateShape@FallingBlock"]),
    ("AnvilBlock", Rule::Falling, &["getDelayAfterPlace@FallingBlock", "onPlace@FallingBlock", "tick@FallingBlock", "updateShape@FallingBlock"]),
    ("DragonEggBlock", Rule::Falling, &["getDelayAfterPlace@DragonEggBlock", "getDelayAfterPlace@FallingBlock", "onPlace@FallingBlock", "tick@FallingBlock", "updateShape@FallingBlock"]),
    ("ConcretePowderBlock", Rule::ConcretePowder, &["getDelayAfterPlace@FallingBlock", "onPlace@FallingBlock", "tick@FallingBlock", "updateShape@ConcretePowderBlock", "updateShape@FallingBlock"]),
    ("ScaffoldingBlock", Rule::Scaffolding, &["canSurvive@ScaffoldingBlock", "isBottom@ScaffoldingBlock", "onPlace@ScaffoldingBlock", "tick@ScaffoldingBlock", "updateShape@ScaffoldingBlock"]),
    ("PathBlock", Rule::Path, &["canSurvive@PathBlock", "tick@PathBlock", "turnToBaseBlock@PathBlock", "updateShape@PathBlock"]),
    ("SkullBlock", Rule::Skull, &["neighborChanged@AbstractSkullBlock"]),
    ("WallSkullBlock", Rule::Skull, &["neighborChanged@AbstractSkullBlock"]),
    ("PlayerHeadBlock", Rule::Skull, &["neighborChanged@AbstractSkullBlock"]),
    ("PlayerWallHeadBlock", Rule::Skull, &["neighborChanged@AbstractSkullBlock"]),
    ("PiglinWallSkullBlock", Rule::Skull, &["neighborChanged@AbstractSkullBlock"]),
    ("WitherSkullBlock", Rule::Skull, &["neighborChanged@AbstractSkullBlock"]),
    ("WitherWallSkullBlock", Rule::Skull, &["neighborChanged@AbstractSkullBlock"]),
];

/// Overrides that do nothing in a world with no entities, players, weather, explosions,
/// random ticks or fluids (randomly ticking and waterlogged states are refused per state).
pub const IGNORED_METHODS: &[&str] = &["getFluidState", "randomTick", "isRandomlyTicking", "handlePrecipitation", "onExplosionHit", "wasExploded"];

/// Overrides read in the decompile and found to change nothing here: updateShape that only
/// schedules a waterlogged block's water tick; drops and spawns of blocks that nothing here
/// can break; block entities with no ticker on the server, or one that only reads (the
/// beacon's) or only checks a player (the sign's), and a scheduled tick only players start
/// (the ender chest's).
pub const IGNORED: &[&str] = &[
    "updateShape@SlabBlock",
    "updateShape@BarrierBlock",
    "updateShape@HeavyCoreBlock",
    "updateShape@LightBlock",
    "updateShape@WaterloggedTransparentBlock",
    "updateShape@ChainBlock",
    "updateShape@SignBlock",
    "updateShape@EnderChestBlock",
    "spawnAfterBreak@DropExperienceBlock",
    "spawnAfterBreak@InfestedBlock",
    "triggerEvent@BaseEntityBlock",
    "newBlockEntity@SignBlock",
    "getTicker@SignBlock",
    "newBlockEntity@AbstractBannerBlock",
    "newBlockEntity@AbstractSkullBlock",
    "getTicker@AbstractSkullBlock",
    "newBlockEntity@EnchantingTableBlock",
    "getTicker@EnchantingTableBlock",
    "newBlockEntity@EnderChestBlock",
    "getTicker@EnderChestBlock",
    "tick@EnderChestBlock",
    "newBlockEntity@BeaconBlock",
    "getTicker@BeaconBlock",
];

pub fn ignored(m: &str) -> bool {
    IGNORED.contains(&m) || IGNORED_METHODS.contains(&m.split('@').next().unwrap())
}

/// The overrides of `b` that matter here.
pub fn relevant(b: Block) -> Vec<&'static str> {
    b.overrides().iter().copied().filter(|m| !ignored(m)).collect()
}

/// The rule of a ported block, None for any other.
pub fn rule(b: Block) -> Option<Rule> {
    static R: OnceLock<Vec<Option<Rule>>> = OnceLock::new();
    R.get_or_init(|| {
        (0..crate::state::BLOCK_COUNT as u16)
            .map(|i| {
                let b = Block(i);
                let (_, rule, methods) = PORTED.iter().find(|(c, _, _)| *c == b.class_name())?;
                (relevant(b) == *methods).then_some(*rule)
            })
            .collect()
    })[b.0 as usize]
}

fn rule_of(state: BlockState) -> Rule {
    rule(state.block()).unwrap_or_else(|| panic!("{} has no plain rule", state.block().name()))
}

/// Block.isExceptionForConnection.
fn exception_for_connection(s: BlockState) -> bool {
    let n = s.block().name();
    s.is_tagged(IS_LEAVES) || s.is_tagged(SHULKER_BOXES) || matches!(n, "barrier" | "carved_pumpkin" | "jack_o_lantern" | "melon" | "pumpkin")
}

/// FenceGateBlock.connectsToDirection.
fn gate_connects(s: BlockState, d: Direction) -> bool {
    s.is_tagged(IS_FENCE_GATE) && s.get_dir("facing").axis() == d.clockwise().axis()
}

/// Block.canSupportCenter.
fn can_support_center(level: &Level, pos: BlockPos, d: Direction) -> bool {
    let s = level.get_block_state(pos);
    !(d == Direction::Down && s.is_tagged(UNSTABLE_BOTTOM_CENTER)) && face_sturdy(level, pos, s, d, Support::Center)
}

fn sturdy(level: &Level, pos: BlockPos, d: Direction) -> bool {
    face_sturdy(level, pos, level.get_block_state(pos), d, Support::Full)
}

// ---- shapes ---------------------------------------------------------------------------------

/// StairBlock.getStairsShape.
fn stairs_shape(level: &Level, state: BlockState, pos: BlockPos) -> &'static str {
    let facing = state.get_dir("facing");
    let half = state.get("half");
    let can_take = |d: Direction| {
        let n = level.get_block_state(pos.relative(d));
        !n.is_tagged(IS_STAIR) || n.get_dir("facing") != facing || n.get("half") != half
    };
    let behind = level.get_block_state(pos.relative(facing));
    if behind.is_tagged(IS_STAIR) && behind.get("half") == half {
        let bf = behind.get_dir("facing");
        if bf.axis() != facing.axis() && can_take(bf.opposite()) {
            return if bf == facing.counter_clockwise() { "outer_left" } else { "outer_right" };
        }
    }
    let front = level.get_block_state(pos.relative(facing.opposite()));
    if front.is_tagged(IS_STAIR) && front.get("half") == half {
        let ff = front.get_dir("facing");
        if ff.axis() != facing.axis() && can_take(ff) {
            return if ff == facing.counter_clockwise() { "inner_left" } else { "inner_right" };
        }
    }
    "straight"
}

/// FenceBlock.connectsTo.
fn fence_connects(fence: BlockState, s: BlockState, face_solid: bool, d: Direction) -> bool {
    let same = s.is_tagged(FENCES) && s.is_tagged(WOODEN_FENCES) == fence.is_tagged(WOODEN_FENCES);
    !exception_for_connection(s) && face_solid || same || gate_connects(s, d)
}

/// IronBarsBlock.attachsTo.
fn bars_attach(s: BlockState, face_solid: bool) -> bool {
    !exception_for_connection(s) && face_solid || s.is_tagged(IS_IRON_BARS) || s.is_tagged(WALLS)
}

/// WallBlock.connectsTo.
fn wall_connects(s: BlockState, face_solid: bool, d: Direction) -> bool {
    s.is_tagged(WALLS) || !exception_for_connection(s) && face_solid || s.is_tagged(IS_IRON_BARS) || gate_connects(s, d)
}

/// WallBlock.updateShape(level, state, topPos, topNeighbour, north, east, south, west).
fn wall_update(state: BlockState, top: BlockState, connected: [bool; 4]) -> BlockState {
    if top.has_dynamic_shape() {
        unimplemented!("a wall under {}, whose collision shape the tables do not hold", top.block().name());
    }
    let mut s = state;
    for (d, c) in Direction::HORIZONTAL.into_iter().zip(connected) {
        let side = if !c { "none" } else if top.wall_covers(Some(d)) { "tall" } else { "low" };
        s = s.set(d.name(), side);
    }
    let raise = if top.is_tagged(IS_WALL) && top.get_bool("up") {
        true
    } else {
        let side = |d: Direction| s.get(d.name()).unwrap();
        let none = |d: Direction| side(d) == "none";
        let (n, so, w, e) = (none(Direction::North), none(Direction::South), none(Direction::West), none(Direction::East));
        let corner = n && so && w && e || n != so || w != e;
        if corner {
            true
        } else {
            let tall = |d: Direction| side(d) == "tall";
            let high = tall(Direction::North) && tall(Direction::South) || tall(Direction::East) && tall(Direction::West);
            !high && (top.is_tagged(WALL_POST_OVERRIDE) || top.wall_covers(None))
        }
    };
    s.set_bool("up", raise)
}

fn wall_update_shape(level: &Level, state: BlockState, pos: BlockPos, d: Direction, neighbor_pos: BlockPos, neighbor: BlockState) -> BlockState {
    let connected = |side: Direction| state.get(side.name()) != Some("none");
    match d {
        Direction::Down => state,
        Direction::Up => wall_update(state, neighbor, Direction::HORIZONTAL.map(connected)),
        _ => {
            let c = Direction::HORIZONTAL.map(|side| {
                if side == d {
                    wall_connects(neighbor, face_sturdy(level, neighbor_pos, neighbor, d.opposite(), Support::Full), d.opposite())
                } else {
                    connected(side)
                }
            });
            wall_update(state, level.get_block_state(pos.above()), c)
        }
    }
}

// ---- support ----------------------------------------------------------------------------------

/// canSurvive of the blocks that break when their support goes.
fn can_survive(level: &Level, state: BlockState, pos: BlockPos) -> bool {
    let facing = || state.get_dir("facing");
    match rule_of(state) {
        Rule::Carpet => !level.get_block_state(pos.below()).is_air(),
        Rule::Torch => can_support_center(level, pos.below(), Direction::Up),
        Rule::WallTorch | Rule::Ladder => sturdy(level, pos.relative(facing().opposite()), facing()),
        Rule::Lantern => {
            let d = if state.get_bool("hanging") { Direction::Up } else { Direction::Down };
            can_support_center(level, pos.relative(d), d.opposite())
        }
        Rule::Vegetation => level.get_block_state(pos.below()).is_tagged(SUPPORTS_VEGETATION),
        Rule::StandingSign | Rule::Banner => level.get_block_state(pos.below()).is_solid(),
        Rule::WallSign | Rule::WallBanner => level.get_block_state(pos.relative(facing().opposite())).is_solid(),
        Rule::Path => {
            let above = level.get_block_state(pos.above());
            !above.is_solid() || above.is_tagged(IS_FENCE_GATE)
        }
        Rule::Scaffolding => scaffolding_distance(level, pos) < 7,
        r => panic!("canSurvive of {r:?}"),
    }
}

/// The side of the block its support is on, for the blocks that check only that side's
/// updates (None: every update).
fn support_side(state: BlockState) -> Option<Direction> {
    match rule_of(state) {
        Rule::Carpet | Rule::Vegetation => None,
        Rule::Torch | Rule::StandingSign | Rule::Banner => Some(Direction::Down),
        Rule::WallTorch | Rule::Ladder | Rule::WallSign | Rule::WallBanner => Some(state.get_dir("facing").opposite()),
        Rule::Lantern => Some(if state.get_bool("hanging") { Direction::Up } else { Direction::Down }),
        r => panic!("support side of {r:?}"),
    }
}

// ---- gravity, scaffolding, paths ------------------------------------------------------------

/// FallingBlock.isFree.
fn is_free(s: BlockState) -> bool {
    s.is_air() || s.is_tagged(FIRE) || s.is_liquid() || s.can_be_replaced()
}

fn delay_after_place(state: BlockState) -> i32 {
    if state.block().name() == "dragon_egg" { 5 } else { 2 }
}

/// ConcretePowderBlock.canSolidify: the state's fluid is water. Only a waterlogged state can
/// hold one here (water itself is not ported).
fn can_solidify(s: BlockState) -> bool {
    s.get("waterlogged") == Some("true")
}

/// ConcretePowderBlock.touchesLiquid, with its first read of the block's own cell.
fn touches_liquid(level: &Level, pos: BlockPos) -> bool {
    let mut test = pos;
    for d in Direction::VALUES {
        let here = level.get_block_state(test);
        if d != Direction::Down || can_solidify(here) {
            test = pos.relative(d);
            let s = level.get_block_state(test);
            if can_solidify(s) && !face_sturdy(level, pos, s, d.opposite(), Support::Full) {
                return true;
            }
        }
    }
    false
}

/// ScaffoldingBlock.getDistance.
fn scaffolding_distance(level: &Level, pos: BlockPos) -> i32 {
    let below_pos = pos.below();
    let below = level.get_block_state(below_pos);
    let mut distance = 7;
    if below.block().name() == "scaffolding" {
        distance = below.get_int("distance");
    } else if face_sturdy(level, below_pos, below, Direction::Up, Support::Full) {
        return 0;
    }
    for d in Direction::HORIZONTAL {
        let s = level.get_block_state(pos.relative(d));
        if s.block().name() == "scaffolding" {
            distance = distance.min(s.get_int("distance") + 1);
            if distance == 1 {
                break;
            }
        }
    }
    distance
}

fn fall(state: BlockState) -> ! {
    unimplemented!("{} falls: falling block entities are not modelled", state.block().name())
}

// ---- dispatch -----------------------------------------------------------------------------------

pub fn update_shape(level: &mut Level, state: BlockState, pos: BlockPos, d: Direction, neighbor_pos: BlockPos, neighbor: BlockState) -> BlockState {
    match rule_of(state) {
        Rule::Stairs => {
            if d.is_horizontal() { state.set("shape", stairs_shape(level, state, pos)) } else { state }
        }
        Rule::Fence => {
            if d.is_horizontal() {
                let solid = face_sturdy(level, neighbor_pos, neighbor, d.opposite(), Support::Full);
                state.set_bool(d.name(), fence_connects(state, neighbor, solid, d.opposite()))
            } else {
                state
            }
        }
        Rule::Bars => {
            if d.is_horizontal() {
                state.set_bool(d.name(), bars_attach(neighbor, face_sturdy(level, neighbor_pos, neighbor, d.opposite(), Support::Full)))
            } else {
                state
            }
        }
        Rule::Wall => wall_update_shape(level, state, pos, d, neighbor_pos, neighbor),
        Rule::Snowy => {
            if d == Direction::Up { state.set_bool("snowy", neighbor.is_tagged(SNOW)) } else { state }
        }
        Rule::Mushroom => {
            if neighbor.is(state.block()) { state.set_bool(d.name(), false) } else { state }
        }
        Rule::Falling => {
            level.schedule_tick(pos, state.block(), delay_after_place(state), TickPriority::Normal);
            state
        }
        Rule::ConcretePowder => {
            if touches_liquid(level, pos) {
                let concrete = state.block().name().strip_suffix("_powder").unwrap();
                Block::by_name(concrete).unwrap().default_state()
            } else {
                level.schedule_tick(pos, state.block(), delay_after_place(state), TickPriority::Normal);
                state
            }
        }
        Rule::Scaffolding => {
            level.schedule_tick(pos, state.block(), 1, TickPriority::Normal);
            state
        }
        Rule::Path => {
            if d == Direction::Up && !can_survive(level, state, pos) {
                level.schedule_tick(pos, state.block(), 1, TickPriority::Normal);
            }
            state
        }
        Rule::Skull => state,
        _ => {
            if support_side(state).is_none_or(|s| s == d) && !can_survive(level, state, pos) {
                BlockState::AIR
            } else {
                state
            }
        }
    }
}

pub fn on_place(level: &mut Level, state: BlockState, pos: BlockPos) {
    match rule_of(state) {
        Rule::Falling | Rule::ConcretePowder => level.schedule_tick(pos, state.block(), delay_after_place(state), TickPriority::Normal),
        Rule::Scaffolding => level.schedule_tick(pos, state.block(), 1, TickPriority::Normal),
        _ => {}
    }
}

pub fn tick(level: &mut Level, state: BlockState, pos: BlockPos) {
    match rule_of(state) {
        Rule::Falling | Rule::ConcretePowder => {
            if is_free(level.get_block_state(pos.below())) && pos.y >= crate::level::MIN_Y {
                fall(state);
            }
        }
        Rule::Scaffolding => {
            let distance = scaffolding_distance(level, pos);
            let bottom = distance > 0 && !level.get_block_state(pos.below()).is(state.block());
            let new = state.set_int("distance", distance).set_bool("bottom", bottom);
            if distance == 7 {
                if state.get_int("distance") == 7 {
                    fall(new);
                }
                level.destroy_block(pos, true, crate::level::flags::UPDATE_LIMIT);
            } else if state != new {
                level.set_block_and_update(pos, new);
            }
        }
        Rule::Path => {
            level.set_block_and_update(pos, Block::by_name("dirt").unwrap().default_state());
        }
        _ => {}
    }
}

/// AbstractSkullBlock.neighborChanged.
pub fn neighbor_changed(level: &mut Level, state: BlockState, pos: BlockPos) {
    if rule_of(state) == Rule::Skull {
        let signal = level.has_neighbor_signal(pos);
        if signal != state.get_bool("powered") {
            level.set_block_flags(pos, state.set_bool("powered", signal), 2);
        }
    }
}
