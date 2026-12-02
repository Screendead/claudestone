//! Dense u16 block states. Ids are the game's own (Block.BLOCK_STATE_REGISTRY, as in the data
//! report); within a block the properties are sorted by name and the last varies fastest.

pub(crate) mod fluid_generated;
pub mod classes;
mod generated;

pub use generated::{BLOCK_COUNT, STATE_COUNT};
use generated::{BLOCKS, FLAGS, HARDNESS, INSTRUMENT, INSTRUMENTS, PROPERTIES, PUSH, STURDY, STURDY_CENTER, STURDY_RIGID};
use crate::core::Direction;
use std::collections::HashMap;
use std::sync::OnceLock;

/// NoteBlockInstrument.worksAboveNoteBlock, by serialized name.
pub fn instrument_works_above(name: &str) -> bool {
    INSTRUMENTS.iter().any(|&(n, above)| n == name && above)
}

/// A block type: index into the generated block table.
#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug, PartialOrd, Ord)]
pub struct Block(pub u16);

/// A block state id.
#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug, PartialOrd, Ord)]
pub struct BlockState(pub u16);

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum PushReaction {
    PushPull,
    Push,
    Popped,
    Immoveable,
    IgnoreEntity,
}

struct Index {
    block_of: Vec<u16>,
    by_name: HashMap<&'static str, u16>,
}

fn index() -> &'static Index {
    static I: OnceLock<Index> = OnceLock::new();
    I.get_or_init(|| {
        let mut block_of = vec![0u16; STATE_COUNT];
        let mut by_name = HashMap::new();
        for (b, &(name, base, count, _, _)) in BLOCKS.iter().enumerate() {
            for s in base..base + count {
                block_of[s as usize] = b as u16;
            }
            by_name.insert(name, b as u16);
        }
        Index { block_of, by_name }
    })
}

impl Block {
    /// The most-derived class of the block ("Block" for Block itself).
    pub fn class_name(self) -> &'static str {
        classes::CLASSES[classes::BLOCK_CLASS[self.0 as usize] as usize]
    }
    /// The behaviour methods its classes override, as "method@DeclaringClass".
    pub fn overrides(self) -> &'static [&'static str] {
        classes::OVERRIDE_SETS[classes::BLOCK_OVERRIDES[self.0 as usize] as usize]
    }
    /// Whether the block is in every tag or class of `mask` (classes::FENCES, IS_STAIR, ...).
    pub fn is_tagged(self, mask: u16) -> bool {
        classes::BLOCK_TAGS[self.0 as usize] & mask == mask
    }
    pub fn by_name(name: &str) -> Option<Block> {
        index().by_name.get(name.strip_prefix("minecraft:").unwrap_or(name)).map(|&b| Block(b))
    }
    pub fn name(self) -> &'static str {
        BLOCKS[self.0 as usize].0
    }
    pub fn default_state(self) -> BlockState {
        BlockState(BLOCKS[self.0 as usize].3)
    }
    fn props(self) -> &'static [u16] {
        BLOCKS[self.0 as usize].4
    }
    /// The block's property named `name`, with its stride in the id.
    fn prop(self, name: &str) -> Option<(usize, usize)> {
        let (_, _, count, _, props) = BLOCKS[self.0 as usize];
        let mut stride = count as usize;
        for &p in props {
            let (pname, values) = PROPERTIES[p as usize];
            stride /= values.len();
            if pname == name {
                return Some((p as usize, stride));
            }
        }
        None
    }
}

impl BlockState {
    pub const AIR: BlockState = BlockState(0);

    pub fn block(self) -> Block {
        Block(index().block_of[self.0 as usize])
    }
    pub fn is(self, b: Block) -> bool {
        self.block() == b
    }
    fn flag(self, bit: u8) -> bool {
        FLAGS[self.0 as usize] >> bit & 1 != 0
    }
    pub fn is_air(self) -> bool {
        self.flag(0)
    }
    /// The state's static isRedstoneConductor (read with an empty level).
    pub fn is_redstone_conductor(self) -> bool {
        self.flag(1)
    }
    pub fn is_signal_source(self) -> bool {
        self.flag(2)
    }
    pub fn has_analog_output_signal(self) -> bool {
        self.flag(3)
    }
    pub fn has_block_entity(self) -> bool {
        self.flag(4)
    }
    pub fn is_randomly_ticking(self) -> bool {
        self.flag(5)
    }
    pub fn is_solid_render(self) -> bool {
        self.flag(6)
    }
    /// isCollisionShapeFullBlock read with an empty level.
    pub fn is_collision_shape_full_block(self) -> bool {
        self.flag(7)
    }
    pub fn push_reaction(self) -> PushReaction {
        [PushReaction::PushPull, PushReaction::Push, PushReaction::Popped, PushReaction::Immoveable, PushReaction::IgnoreEntity]
            [PUSH[self.0 as usize] as usize]
    }
    pub fn destroy_speed(self) -> f32 {
        HARDNESS[self.0 as usize]
    }
    /// isFaceSturdy(FULL) read with an empty level.
    pub fn is_face_sturdy(self, d: Direction) -> bool {
        STURDY[self.0 as usize] >> d.data3d() & 1 != 0
    }
    /// isFaceSturdy(CENTER) read with an empty level.
    pub fn is_face_sturdy_center(self, d: Direction) -> bool {
        STURDY_CENTER[self.0 as usize] >> d.data3d() & 1 != 0
    }
    /// isFaceSturdy(RIGID) read with an empty level.
    pub fn is_face_sturdy_rigid(self, d: Direction) -> bool {
        STURDY_RIGID[self.0 as usize] >> d.data3d() & 1 != 0
    }
    fn shape_flag(self, bit: u16) -> bool {
        classes::STATE_SHAPE[self.0 as usize] >> bit & 1 != 0
    }
    /// isSolid (the legacy solid flag signs, banners and paths read).
    pub fn is_solid(self) -> bool {
        self.shape_flag(0)
    }
    pub fn can_be_replaced(self) -> bool {
        self.shape_flag(1)
    }
    pub fn is_liquid(self) -> bool {
        self.shape_flag(2)
    }
    /// The block's shapes depend on more than its state, so the tables (read with an empty
    /// level) may not hold.
    pub fn has_dynamic_shape(self) -> bool {
        self.shape_flag(3)
    }
    /// WallBlock.isCovered of this state's collision shape's down face, for the post test
    /// (None) or the wall test toward a horizontal direction.
    pub fn wall_covers(self, side: Option<Direction>) -> bool {
        self.shape_flag(4 + match side {
            None => 0,
            Some(Direction::North) => 1,
            Some(Direction::East) => 2,
            Some(Direction::South) => 3,
            Some(Direction::West) => 4,
            Some(d) => panic!("wall test toward {d:?}"),
        })
    }
    pub fn is_tagged(self, mask: u16) -> bool {
        self.block().is_tagged(mask)
    }
    /// instrument(): its serialized name and worksAboveNoteBlock.
    pub fn instrument(self) -> (&'static str, bool) {
        INSTRUMENTS[INSTRUMENT[self.0 as usize] as usize]
    }

    /// The value of property `name` as its string, if the block has it.
    pub fn get(self, name: &str) -> Option<&'static str> {
        let b = self.block();
        let (p, stride) = b.prop(name)?;
        let values = PROPERTIES[p].1;
        let base = BLOCKS[b.0 as usize].1;
        Some(values[(self.0 - base) as usize / stride % values.len()])
    }
    pub fn get_int(self, name: &str) -> i32 {
        self.get(name).unwrap_or_else(|| panic!("{} has no {name}", self.block().name())).parse().unwrap()
    }
    pub fn get_bool(self, name: &str) -> bool {
        self.get(name).unwrap_or_else(|| panic!("{} has no {name}", self.block().name())) == "true"
    }
    pub fn get_dir(self, name: &str) -> Direction {
        Direction::by_name(self.get(name).unwrap()).unwrap()
    }
    /// setValue: panics if the block lacks the property or value, as Java throws.
    pub fn set(self, name: &str, value: &str) -> BlockState {
        let b = self.block();
        let (p, stride) = b.prop(name).unwrap_or_else(|| panic!("{} has no {name}", b.name()));
        let values = PROPERTIES[p].1;
        let base = BLOCKS[b.0 as usize].1 as usize;
        let rel = self.0 as usize - base;
        let cur = rel / stride % values.len();
        let new = values.iter().position(|v| *v == value).unwrap_or_else(|| panic!("{name}={value}"));
        BlockState((base + rel - cur * stride + new * stride) as u16)
    }
    pub fn set_int(self, name: &str, v: i32) -> BlockState {
        self.set(name, &v.to_string())
    }
    pub fn set_bool(self, name: &str, v: bool) -> BlockState {
        self.set(name, if v { "true" } else { "false" })
    }
    pub fn has(self, name: &str) -> bool {
        self.block().prop(name).is_some()
    }

    /// Parse `minecraft:piston[facing=east]` (unlisted properties take the default's values).
    pub fn parse(s: &str) -> Option<BlockState> {
        let (name, props) = match s.split_once('[') {
            Some((n, p)) => (n, p.strip_suffix(']')?),
            None => (s, ""),
        };
        let mut st = Block::by_name(name.trim())?.default_state();
        for kv in props.split(',').filter(|kv| !kv.is_empty()) {
            let (k, v) = kv.split_once('=')?;
            if !st.has(k.trim()) {
                return None;
            }
            st = st.set(k.trim(), v.trim());
        }
        Some(st)
    }

    /// `name[k=v,...]` with every property, in id order.
    pub fn to_string_full(self) -> String {
        let b = self.block();
        let props: Vec<String> = b
            .props()
            .iter()
            .map(|&p| format!("{}={}", PROPERTIES[p as usize].0, self.get(PROPERTIES[p as usize].0).unwrap()))
            .collect();
        if props.is_empty() { b.name().to_string() } else { format!("{}[{}]", b.name(), props.join(",")) }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ids_and_properties_round_trip() {
        assert_eq!(STATE_COUNT, 35723);
        assert_eq!(BlockState::AIR.block().name(), "air");
        let w = BlockState::parse("redstone_wire[east=up,north=up,power=0,south=up,west=side]").unwrap();
        assert_eq!(w.0, 5568);
        assert_eq!(w.set_int("power", 7).get_int("power"), 7);
        assert_eq!(w.set_int("power", 7).set_int("power", 0), w);
        let p = BlockState::parse("piston[extended=true,facing=east]").unwrap();
        assert_eq!(p.0, 2374);
        assert_eq!(p.push_reaction(), PushReaction::Immoveable);
        for id in 0..STATE_COUNT as u16 {
            let s = BlockState(id);
            assert_eq!(BlockState::parse(&s.to_string_full()), Some(s), "{}", s.to_string_full());
        }
        assert!(Block::by_name("smooth_stone").unwrap().default_state().is_redstone_conductor());
        assert!(Block::by_name("redstone_block").unwrap().default_state().is_signal_source());
    }
}
