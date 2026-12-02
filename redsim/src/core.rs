//! net.minecraft.core: BlockPos (Vec3i hashCode/equals) and Direction with the game's orders.

use crate::javahash::JavaHash;

#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug, PartialOrd, Ord)]
pub struct BlockPos {
    pub x: i32,
    pub y: i32,
    pub z: i32,
}

impl BlockPos {
    pub const fn new(x: i32, y: i32, z: i32) -> Self {
        BlockPos { x, y, z }
    }
    pub fn relative(self, d: Direction) -> Self {
        let (dx, dy, dz) = d.step();
        BlockPos::new(self.x + dx, self.y + dy, self.z + dz)
    }
    pub fn relative_n(self, d: Direction, n: i32) -> Self {
        let (dx, dy, dz) = d.step();
        BlockPos::new(self.x + dx * n, self.y + dy * n, self.z + dz * n)
    }
    pub fn above(self) -> Self {
        self.relative(Direction::Up)
    }
    pub fn below(self) -> Self {
        self.relative(Direction::Down)
    }
}

impl JavaHash for BlockPos {
    /// Vec3i.hashCode: (y + z * 31) * 31 + x, int arithmetic.
    fn java_hash_code(&self) -> i32 {
        self.y.wrapping_add(self.z.wrapping_mul(31)).wrapping_mul(31).wrapping_add(self.x)
    }
}

/// Declared in Direction.values() order; the discriminant is get3DDataValue().
#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug)]
#[repr(u8)]
pub enum Direction {
    Down = 0,
    Up = 1,
    North = 2,
    South = 3,
    West = 4,
    East = 5,
}

use Direction::*;

impl Direction {
    /// Direction.values().
    pub const VALUES: [Direction; 6] = [Down, Up, North, South, West, East];
    /// NeighborUpdater.UPDATE_ORDER.
    pub const UPDATE_ORDER: [Direction; 6] = [West, East, Down, Up, North, South];
    /// BlockBehaviour.UPDATE_SHAPE_ORDER.
    pub const UPDATE_SHAPE_ORDER: [Direction; 6] = [West, East, North, South, Down, Up];
    /// Direction.Plane.HORIZONTAL.
    pub const HORIZONTAL: [Direction; 4] = [North, East, South, West];
    /// Direction.Plane.VERTICAL.
    pub const VERTICAL: [Direction; 2] = [Up, Down];

    pub const fn step(self) -> (i32, i32, i32) {
        match self {
            Down => (0, -1, 0),
            Up => (0, 1, 0),
            North => (0, 0, -1),
            South => (0, 0, 1),
            West => (-1, 0, 0),
            East => (1, 0, 0),
        }
    }
    pub const fn opposite(self) -> Direction {
        match self {
            Down => Up,
            Up => Down,
            North => South,
            South => North,
            West => East,
            East => West,
        }
    }
    /// getClockWise about the Y axis (horizontal directions only).
    pub fn clockwise(self) -> Direction {
        match self {
            North => East,
            East => South,
            South => West,
            West => North,
            d => panic!("getClockWise of {d:?}"),
        }
    }
    pub fn counter_clockwise(self) -> Direction {
        self.clockwise().opposite()
    }
    pub const fn is_horizontal(self) -> bool {
        !matches!(self, Up | Down)
    }
    /// The axis: 0 x, 1 y, 2 z.
    pub const fn axis(self) -> u8 {
        match self {
            West | East => 0,
            Down | Up => 1,
            North | South => 2,
        }
    }
    pub const fn data3d(self) -> u8 {
        self as u8
    }
    pub fn from_3d(v: u8) -> Direction {
        Self::VALUES[v as usize]
    }
    pub const fn name(self) -> &'static str {
        match self {
            Down => "down",
            Up => "up",
            North => "north",
            South => "south",
            West => "west",
            East => "east",
        }
    }
    pub fn by_name(s: &str) -> Option<Direction> {
        Some(match s {
            "down" => Down,
            "up" => Up,
            "north" => North,
            "south" => South,
            "west" => West,
            "east" => East,
            _ => return None,
        })
    }
}
