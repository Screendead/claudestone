//! Fluids: world/level/material (Fluid, FluidState, FlowingFluid, WaterFluid, LavaFluid), in the
//! overworld (no fast lava) with the default game rules (water converts to sources, lava does
//! not). Every block state's fluid state and the predicates the fluid code reads come from the
//! real classes (state/fluid_generated.rs, tools/gen_fluids.py).
//!
//! Lava ticks at random only to start fires, and only near a player (fire_spread_radius_around_player
//! is 128): with none on a satellite its random tick does nothing. Its spread delay draws a random
//! number when a flowing lava cell rises; that panics here.

use crate::core::{BlockPos, Direction};
use crate::level::Level;
use crate::state::fluid_generated as g;
use crate::state::{Block, BlockState};
use crate::ticks::TickPriority;
use std::sync::OnceLock;

/// Fluids' registry entries, in FLUID table order.
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Debug)]
pub enum Fluid {
    Empty,
    FlowingWater,
    Water,
    FlowingLava,
    Lava,
}

/// WaterFluid or LavaFluid: what `this` is in FlowingFluid's methods, apart from source/flowing.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Family {
    Water,
    Lava,
}

impl Fluid {
    pub fn family(self) -> Option<Family> {
        match self {
            Fluid::Empty => None,
            Fluid::FlowingWater | Fluid::Water => Some(Family::Water),
            Fluid::FlowingLava | Fluid::Lava => Some(Family::Lava),
        }
    }
    pub fn name(self) -> &'static str {
        ["empty", "flowing_water", "water", "flowing_lava", "lava"][self as usize]
    }
    /// Fluid.isSame.
    pub fn is_same(self, other: Fluid) -> bool {
        match self.family() {
            None => other == Fluid::Empty,
            f => other.family() == f,
        }
    }
    /// getTickDelay.
    pub fn tick_delay(self) -> i32 {
        match self.family() {
            Some(f) => f.tick_delay(),
            None => 0,
        }
    }
}

impl Family {
    pub fn source(self) -> Fluid {
        match self {
            Family::Water => Fluid::Water,
            Family::Lava => Fluid::Lava,
        }
    }
    pub fn flowing(self) -> Fluid {
        match self {
            Family::Water => Fluid::FlowingWater,
            Family::Lava => Fluid::FlowingLava,
        }
    }
    pub fn tick_delay(self) -> i32 {
        match self {
            Family::Water => 5,
            Family::Lava => 30,
        }
    }
    fn drop_off(self) -> i32 {
        match self {
            Family::Water => 1,
            Family::Lava => 2,
        }
    }
    fn slope_find_distance(self) -> i32 {
        match self {
            Family::Water => 4,
            Family::Lava => 2,
        }
    }
    /// The water_source_conversion and lava_source_conversion game rules, at their defaults.
    fn can_convert_to_source(self) -> bool {
        self == Family::Water
    }
}

/// A FluidState: its type, amount (8 for a source) and FALLING.
#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug)]
pub struct FluidState {
    pub fluid: Fluid,
    pub amount: i32,
    pub falling: bool,
}

struct Legacy {
    water: Block,
    lava: Block,
}

fn legacy_blocks() -> &'static Legacy {
    static L: OnceLock<Legacy> = OnceLock::new();
    L.get_or_init(|| Legacy { water: Block::by_name("water").unwrap(), lava: Block::by_name("lava").unwrap() })
}

impl FluidState {
    pub const EMPTY: FluidState = FluidState { fluid: Fluid::Empty, amount: 0, falling: false };

    /// BlockState.getFluidState.
    pub fn of(state: BlockState) -> FluidState {
        let v = g::FLUID[state.0 as usize];
        let fluid = [Fluid::Empty, Fluid::FlowingWater, Fluid::Water, Fluid::FlowingLava, Fluid::Lava][(v & 7) as usize];
        FluidState { fluid, amount: (v >> 3 & 15) as i32, falling: v >> 7 != 0 }
    }
    pub fn is_empty(self) -> bool {
        self.fluid == Fluid::Empty
    }
    pub fn is_source(self) -> bool {
        matches!(self.fluid, Fluid::Water | Fluid::Lava)
    }
    pub fn is_water(self) -> bool {
        self.fluid.family() == Some(Family::Water)
    }
    pub fn is_lava(self) -> bool {
        self.fluid.family() == Some(Family::Lava)
    }
    pub fn is_full(self) -> bool {
        self.amount == 8
    }
    /// getOwnHeight.
    pub fn own_height(self) -> f32 {
        if self.is_empty() { 0.0 } else { self.amount as f32 / 9.0 }
    }
    /// getHeight: 1 under the same fluid.
    pub fn height(self, level: &Level, pos: BlockPos) -> f32 {
        if self.is_empty() {
            0.0
        } else if self.fluid.is_same(level.get_fluid_state(pos.above()).fluid) {
            1.0
        } else {
            self.own_height()
        }
    }
    /// FlowingFluid.getFlowing(amount, falling).
    pub fn flowing(f: Family, amount: i32, falling: bool) -> FluidState {
        FluidState { fluid: f.flowing(), amount, falling }
    }
    /// FlowingFluid.getSource(falling).
    pub fn source(f: Family, falling: bool) -> FluidState {
        FluidState { fluid: f.source(), amount: 8, falling }
    }
    /// createLegacyBlock (FlowingFluid.getLegacyLevel).
    pub fn create_legacy_block(self) -> BlockState {
        let Some(f) = self.fluid.family() else { return BlockState::AIR };
        let level = if self.is_source() { 0 } else { 8 - self.amount.min(8) + if self.falling { 8 } else { 0 } };
        let b = match f {
            Family::Water => legacy_blocks().water,
            Family::Lava => legacy_blocks().lava,
        };
        b.default_state().set_int("level", level)
    }
    /// canBeReplacedWith (EmptyFluid, WaterFluid, LavaFluid).
    pub fn can_be_replaced_with(self, level: &Level, pos: BlockPos, other: Fluid, d: Direction) -> bool {
        match self.fluid.family() {
            None => true,
            Some(Family::Water) => d == Direction::Down && other.family() != Some(Family::Water),
            Some(Family::Lava) => self.height(level, pos) >= 0.44444445 && other.family() == Some(Family::Water),
        }
    }
}

// --- per-state predicates (FLUID_FLAGS bits, in tools/gen_fluids.py's FLAG_COLUMNS order) ---

fn flag(state: BlockState, bit: u32) -> bool {
    g::FLUID_FLAGS[state.0 as usize] >> bit & 1 != 0
}
/// BlockState.isSolid (legacySolid).
pub fn is_solid(state: BlockState) -> bool {
    flag(state, 0)
}
/// BlockState.canBeReplaced().
pub fn can_be_replaced(state: BlockState) -> bool {
    flag(state, 1)
}
/// BlockState.canBeReplaced(fluid) for a source.
pub fn can_be_replaced_by(state: BlockState, f: Family) -> bool {
    flag(state, if f == Family::Water { 2 } else { 3 })
}
/// BlockState.liquid().
pub fn is_liquid(state: BlockState) -> bool {
    flag(state, 4)
}
pub fn ignited_by_lava(state: BlockState) -> bool {
    flag(state, 5)
}
/// The block is a LiquidBlockContainer.
pub fn is_container(state: BlockState) -> bool {
    flag(state, 6)
}
/// LiquidBlockContainer.canPlaceLiquid with no user (false for a block that is no container).
pub fn can_place_liquid(state: BlockState, f: Fluid) -> bool {
    match f {
        Fluid::Empty => false, // no container's canPlaceLiquid admits EMPTY
        Fluid::Water => flag(state, 7),
        Fluid::FlowingWater => flag(state, 8),
        Fluid::Lava => flag(state, 9),
        Fluid::FlowingLava => flag(state, 10),
    }
}
/// The block is a BucketPickup.
pub fn is_bucket_pickup(state: BlockState) -> bool {
    flag(state, 11)
}
fn dynamic_shape(state: BlockState) -> bool {
    flag(state, 12)
}
fn has_offset(state: BlockState) -> bool {
    flag(state, 13)
}
/// getCollisionShape(level, pos) is Shapes.block() (the instance).
fn collision_is_block(state: BlockState) -> bool {
    flag(state, 14)
}
fn collision_is_empty(state: BlockState) -> bool {
    flag(state, 15)
}
fn tag(state: BlockState, bit: u32) -> bool {
    g::FLUID_TAGS[state.0 as usize] >> bit & 1 != 0
}
pub fn washed_away_by_fluids(state: BlockState) -> bool {
    tag(state, 0)
}
pub fn enables_bubble_column_drag_down(state: BlockState) -> bool {
    tag(state, 1)
}
pub fn enables_bubble_column_push_up(state: BlockState) -> bool {
    tag(state, 2)
}
/// Its block's updateShape starts by scheduling a water tick when waterlogged (FLUID_TAGS bit 3).
pub fn water_tick_first(state: BlockState) -> bool {
    tag(state, 3)
}

/// A collision shape as getCollisionShape(level, pos) gives it: a state's own (from the tables), or
/// a moving piston's, built from its block entity.
enum Shape {
    State(BlockState),
    Boxes(Vec<[i16; 6]>),
}

impl Shape {
    fn is_block(&self) -> bool {
        // Shapes.or and VoxelShape.move never give the Shapes.block() instance back; a full cube
        // of boxes is still full on every face, so it occludes the same.
        matches!(self, Shape::State(s) if collision_is_block(*s))
    }
    fn is_empty(&self) -> bool {
        match self {
            Shape::State(s) => collision_is_empty(*s),
            Shape::Boxes(b) => b.is_empty(),
        }
    }
    /// The slice Shapes.mergedFaceOccludes takes toward `d`: the boxes that reach that face,
    /// projected onto it, if the shape reaches it at all (1/32 cells, bit u*32+v).
    fn face(&self, d: Direction) -> [u64; 16] {
        let boxes = match self {
            Shape::State(s) => {
                let set = g::FACE_SETS[g::FACE_SET[s.0 as usize] as usize];
                return g::FACE_MASKS[set[d.data3d() as usize] as usize];
            }
            Shape::Boxes(b) => b,
        };
        let (axis, positive) = match d {
            Direction::Down => (1, false),
            Direction::Up => (1, true),
            Direction::North => (2, false),
            Direction::South => (2, true),
            Direction::West => (0, false),
            Direction::East => (0, true),
        };
        let (u, v) = match axis {
            0 => (1, 2),
            1 => (0, 2),
            _ => (0, 1),
        };
        let mut out = [0u64; 16];
        let edge = if positive { boxes.iter().map(|b| b[3 + axis]).max() } else { boxes.iter().map(|b| b[axis]).min() };
        if edge != Some(if positive { 32 } else { 0 }) {
            return out;
        }
        for b in boxes.iter().filter(|b| if positive { b[3 + axis] == 32 } else { b[axis] == 0 }) {
            for i in b[u].max(0)..b[3 + u].min(32) {
                for j in b[v].max(0)..b[3 + v].min(32) {
                    let k = (i * 32 + j) as usize;
                    out[k >> 6] |= 1 << (k & 63);
                }
            }
        }
        out
    }
}

fn boxes_of(state: BlockState) -> &'static [[i16; 6]] {
    g::SHAPES[g::SHAPE[state.0 as usize] as usize]
}

/// BlockState.getCollisionShape(level, pos). Of the blocks with a dynamic shape, powder snow and
/// scaffolding depend only on the collision context (empty here) and the moving piston is
/// ported; the rest read the level.
fn collision_shape(level: &Level, pos: BlockPos, state: BlockState) -> Shape {
    let k = crate::blocks::kinds();
    if state.is(k.moving_piston) {
        return moving_piston_shape(level, pos);
    }
    let name = state.block().name();
    if (dynamic_shape(state) && name != "powder_snow" && name != "scaffolding") || (has_offset(state) && !collision_is_empty(state)) {
        unimplemented!("fluid next to {}: its collision shape depends on the level", state.to_string_full());
    }
    Shape::State(state)
}

/// PistonMovingBlockEntity.getCollisionShape (no entity is moving, so NOCLIP is unset).
fn moving_piston_shape(level: &Level, pos: BlockPos) -> Shape {
    let k = crate::blocks::kinds();
    let Some(d) = level.block_entities.get(&pos).map(|&id| &level.be_arena[id]).filter(|be| !be.removed).and_then(|be| be.piston) else {
        return Shape::Boxes(Vec::new());
    };
    let base = d.moved_state.is(k.piston) || d.moved_state.is(k.sticky_piston);
    let mut boxes: Vec<[i16; 6]> = if !d.extending && d.source && base {
        boxes_of(d.moved_state.set_bool("extended", true)).to_vec()
    } else {
        Vec::new()
    };
    let state = if d.source {
        k.piston_head.default_state().set("facing", d.direction.name()).set_bool("short", d.extending != (1.0 - d.progress < 0.25))
    } else {
        d.moved_state
    };
    let extended = if d.extending { d.progress - 1.0 } else { 1.0 - d.progress };
    let units = extended * 32.0;
    assert!(units.fract() == 0.0, "a moving piston at progress {}", d.progress);
    let (sx, sy, sz) = d.direction.step();
    let off = [sx as i16 * units as i16, sy as i16 * units as i16, sz as i16 * units as i16];
    boxes.extend(boxes_of(state).iter().map(|b| [b[0] + off[0], b[1] + off[1], b[2] + off[2], b[3] + off[0], b[4] + off[1], b[5] + off[2]]));
    Shape::Boxes(boxes)
}

/// FlowingFluid.canPassThroughWall, from `source_pos` toward its neighbour on side `d`.
pub fn can_pass_through_wall(level: &Level, d: Direction, source_pos: BlockPos, source: BlockState, target: BlockState) -> bool {
    let target_shape = collision_shape(level, source_pos.relative(d), target);
    if target_shape.is_block() {
        return false;
    }
    let source_shape = collision_shape(level, source_pos, source);
    if source_shape.is_block() {
        return false;
    }
    if source_shape.is_empty() && target_shape.is_empty() {
        return true;
    }
    // !Shapes.mergedFaceOccludes: the two slices together do not cover the face.
    let (a, b) = (source_shape.face(d), target_shape.face(d.opposite()));
    !a.iter().zip(b.iter()).all(|(x, y)| x | y == u64::MAX)
}

/// FlowingFluid.canHoldAnyFluid.
fn can_hold_any_fluid(state: BlockState) -> bool {
    is_container(state) || washed_away_by_fluids(state)
}

/// FlowingFluid.canHoldSpecificFluid.
fn can_hold_specific_fluid(state: BlockState, f: Fluid) -> bool {
    if is_container(state) { can_place_liquid(state, f) } else { true }
}

fn can_hold_fluid(state: BlockState, f: Fluid) -> bool {
    can_hold_any_fluid(state) && can_hold_specific_fluid(state, f)
}

fn is_source_of(f: Family, fs: FluidState) -> bool {
    fs.fluid.family() == Some(f) && fs.is_source()
}

/// FlowingFluid.canMaybePassThrough.
fn can_maybe_pass_through(level: &Level, f: Family, source_pos: BlockPos, source_state: BlockState, d: Direction, test_state: BlockState, test_fluid: FluidState) -> bool {
    !is_source_of(f, test_fluid) && can_hold_any_fluid(test_state) && can_pass_through_wall(level, d, source_pos, source_state, test_state)
}

#[allow(clippy::too_many_arguments)]
fn can_pass_through(level: &Level, f: Family, fluid: Fluid, source_pos: BlockPos, source_state: BlockState, d: Direction, test_state: BlockState, test_fluid: FluidState) -> bool {
    can_maybe_pass_through(level, f, source_pos, source_state, d, test_state, test_fluid) && can_hold_specific_fluid(test_state, fluid)
}

/// FlowingFluid.isWaterHole.
fn is_water_hole(level: &Level, f: Family, top_pos: BlockPos, top_state: BlockState, bottom_state: BlockState) -> bool {
    // Read in the other order from the game's: both are pure, and the shape is the only part that
    // can be refused, so it is read only when it decides.
    (FluidState::of(bottom_state).fluid.family() == Some(f) || can_hold_fluid(bottom_state, f.flowing()))
        && can_pass_through_wall(level, Direction::Down, top_pos, top_state, bottom_state)
}

/// FlowingFluid.getNewLiquid.
pub fn get_new_liquid(level: &Level, f: Family, pos: BlockPos, state: BlockState) -> FluidState {
    let mut highest = 0;
    let mut sources = 0;
    for d in Direction::HORIZONTAL {
        let rp = pos.relative(d);
        let bs = level.get_block_state(rp);
        let fs = FluidState::of(bs);
        if fs.fluid.family() == Some(f) && can_pass_through_wall(level, d, pos, state, bs) {
            if fs.is_source() {
                sources += 1;
            }
            highest = highest.max(fs.amount);
        }
    }
    if sources >= 2 && f.can_convert_to_source() {
        let below = level.get_block_state(pos.below());
        if is_solid(below) || is_source_of(f, FluidState::of(below)) {
            return FluidState::source(f, false);
        }
    }
    let above_pos = pos.above();
    let above = level.get_block_state(above_pos);
    let above_fluid = FluidState::of(above);
    if !above_fluid.is_empty() && above_fluid.fluid.family() == Some(f) && can_pass_through_wall(level, Direction::Up, pos, state, above) {
        return FluidState::flowing(f, 8, true);
    }
    let amount = highest - f.drop_off();
    if amount <= 0 { FluidState::EMPTY } else { FluidState::flowing(f, amount, false) }
}

/// FlowingFluid.getSlopeDistance. SpreadContext's caches only memoise reads of a level that
/// does not change while it is used, so they are left out.
fn get_slope_distance(level: &Level, f: Family, pos: BlockPos, pass: i32, from: Direction, state: BlockState) -> i32 {
    let mut lowest = 1000;
    for d in Direction::HORIZONTAL {
        if d == from {
            continue;
        }
        let test_pos = pos.relative(d);
        let test_state = level.get_block_state(test_pos);
        let test_fluid = FluidState::of(test_state);
        if can_pass_through(level, f, f.flowing(), pos, state, d, test_state, test_fluid) {
            if is_hole(level, f, test_pos, test_state) {
                return pass;
            }
            if pass < f.slope_find_distance() {
                let v = get_slope_distance(level, f, test_pos, pass + 1, d.opposite(), test_state);
                if v < lowest {
                    lowest = v;
                }
            }
        }
    }
    lowest
}

/// SpreadContext.isHole.
fn is_hole(level: &Level, f: Family, pos: BlockPos, state: BlockState) -> bool {
    is_water_hole(level, f, pos, state, level.get_block_state(pos.below()))
}

/// FlowingFluid.getSpread: candidates in Plane.HORIZONTAL order, the result an EnumMap, so
/// iterated in Direction ordinal order.
fn get_spread(level: &Level, f: Family, pos: BlockPos, state: BlockState) -> Vec<(Direction, FluidState)> {
    let mut lowest = 1000;
    let mut result: [Option<FluidState>; 6] = [None; 6];
    for d in Direction::HORIZONTAL {
        let test_pos = pos.relative(d);
        let test_state = level.get_block_state(test_pos);
        let test_fluid = FluidState::of(test_state);
        if can_maybe_pass_through(level, f, pos, state, d, test_state, test_fluid) {
            let new_fluid = get_new_liquid(level, f, test_pos, test_state);
            if can_hold_specific_fluid(test_state, new_fluid.fluid) {
                let distance = if is_hole(level, f, test_pos, test_state) {
                    0
                } else {
                    get_slope_distance(level, f, test_pos, 1, d.opposite(), test_state)
                };
                if distance < lowest {
                    result = [None; 6];
                }
                if distance <= lowest {
                    if test_fluid.can_be_replaced_with(level, test_pos, new_fluid.fluid, d) {
                        result[d.data3d() as usize] = Some(new_fluid);
                    }
                    lowest = distance;
                }
            }
        }
    }
    Direction::VALUES.iter().filter_map(|&d| result[d.data3d() as usize].map(|fs| (d, fs))).collect()
}

fn source_neighbor_count(level: &Level, f: Family, pos: BlockPos) -> i32 {
    Direction::HORIZONTAL.iter().filter(|&&d| is_source_of(f, level.get_fluid_state(pos.relative(d)))).count() as i32
}

/// FlowingFluid.spread.
fn spread(level: &mut Level, f: Family, pos: BlockPos, state: BlockState, fs: FluidState) {
    if fs.is_empty() {
        return;
    }
    let below_pos = pos.below();
    let below = level.get_block_state(below_pos);
    let below_fluid = FluidState::of(below);
    if can_maybe_pass_through(level, f, pos, state, Direction::Down, below, below_fluid) {
        let new_below = get_new_liquid(level, f, below_pos, below);
        if below_fluid.can_be_replaced_with(level, below_pos, new_below.fluid, Direction::Down) && can_hold_specific_fluid(below, new_below.fluid) {
            spread_to(level, f, below_pos, below, Direction::Down, new_below);
            if source_neighbor_count(level, f, pos) >= 3 {
                spread_to_sides(level, f, pos, fs, state);
            }
            return;
        }
    }
    if fs.is_source() || !is_water_hole(level, f, pos, state, below) {
        spread_to_sides(level, f, pos, fs, state);
    }
}

fn spread_to_sides(level: &mut Level, f: Family, pos: BlockPos, fs: FluidState, state: BlockState) {
    let mut neighbor = fs.amount - f.drop_off();
    if fs.falling {
        neighbor = 7;
    }
    if neighbor > 0 {
        for (d, new_fluid) in get_spread(level, f, pos, state) {
            let np = pos.relative(d);
            let ns = level.get_block_state(np);
            spread_to(level, f, np, ns, d, new_fluid);
        }
    }
}

/// FlowingFluid.spreadTo, with LavaFluid's override (lava falling into water makes stone).
fn spread_to(level: &mut Level, f: Family, pos: BlockPos, state: BlockState, d: Direction, target: FluidState) {
    if f == Family::Lava && d == Direction::Down && level.get_fluid_state(pos).is_water() {
        if crate::blocks::kind(state) == crate::blocks::Kind::Liquid {
            level.set_block_and_update(pos, Block::by_name("stone").unwrap().default_state());
        }
        return; // fizz: a level event
    }
    if is_container(state) {
        crate::blocks::liquid::place_liquid(level, pos, state, target);
    } else {
        // beforeDestroyingBlock: water drops the block's items (entities, which a hopper could
        // take: Level::items_dropped), lava fizzes.
        if f == Family::Water && !state.is_air() && !is_liquid(state) {
            level.items_dropped |= level.block_drops;
        }
        level.set_block_and_update(pos, target.create_legacy_block());
    }
}

/// LavaFluid.getSpreadDelay (WaterFluid's is its tick delay).
fn spread_delay(level: &Level, f: Family, pos: BlockPos, old: FluidState, new: FluidState) -> i32 {
    let delay = f.tick_delay();
    if f == Family::Lava && !old.is_empty() && !new.is_empty() && !old.falling && !new.falling && new.height(level, pos) > old.height(level, pos) {
        unimplemented!("lava rising at {pos:?}: its spread delay is random");
    }
    delay
}

/// FlowingFluid.tick, from ServerLevel.tickFluid.
pub fn tick(level: &mut Level, pos: BlockPos, mut state: BlockState, mut fs: FluidState) {
    let f = fs.fluid.family().expect("a tick of the empty fluid");
    if !fs.is_source() {
        let current = level.get_block_state(pos);
        let new = get_new_liquid(level, f, pos, current);
        let delay = spread_delay(level, f, pos, fs, new);
        if new.is_empty() {
            fs = new;
            state = BlockState::AIR;
            level.set_block_and_update(pos, state);
        } else if new != fs {
            fs = new;
            state = fs.create_legacy_block();
            level.set_block_and_update(pos, state);
            level.schedule_fluid_tick(pos, fs.fluid, delay, TickPriority::Normal);
        }
    }
    spread(level, f, pos, state, fs);
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The face slices computed from a state's boxes are the ones the JVM computed from its shape.
    #[test]
    fn faces_from_boxes_match_the_tables() {
        for id in 0..crate::state::STATE_COUNT as u16 {
            let s = BlockState(id);
            let boxes = Shape::Boxes(boxes_of(s).to_vec());
            for d in Direction::VALUES {
                assert_eq!(boxes.face(d), Shape::State(s).face(d), "{} {:?}", s.to_string_full(), d);
            }
            assert_eq!(boxes.is_empty(), collision_is_empty(s), "{}", s.to_string_full());
        }
    }

    #[test]
    fn legacy_blocks_round_trip() {
        for id in 0..crate::state::STATE_COUNT as u16 {
            let fs = FluidState::of(BlockState(id));
            // A falling source (a copper grate's water) comes back as a still one: getLegacyLevel drops it.
            if !fs.is_empty() && !(fs.is_source() && fs.falling) {
                assert_eq!(FluidState::of(fs.create_legacy_block()), fs, "{}", BlockState(id).to_string_full());
            }
        }
    }
}
