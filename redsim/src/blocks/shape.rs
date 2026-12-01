//! Face support of a moving piston. Its support shape is its collision shape
//! (BlockBehaviour.getBlockSupportShape, then PistonMovingBlockEntity.getCollisionShape), which
//! depends on the block entity; the block has dynamicShape, so the game caches nothing and the
//! state tables (read with an empty level) cannot hold it. Shapes are unions of boxes in block units.
//! Only moved blocks whose collision shape is listed here are modelled; any other panics.

use super::kinds;
use crate::core::{BlockPos, Direction};
use crate::level::Level;
use crate::state::BlockState;

type Aabb = [f64; 6];

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Support {
    Full,
    Center,
    Rigid,
}

fn axis(d: Direction) -> usize {
    match d {
        Direction::West | Direction::East => 0,
        Direction::Down | Direction::Up => 1,
        Direction::North | Direction::South => 2,
    }
}

fn positive(d: Direction) -> bool {
    matches!(d, Direction::Up | Direction::South | Direction::East)
}

/// A box given as depth [d0, d1] from the face toward `facing` and a centred square cross
/// section [c0, c1] (16ths), turned to face `facing` (Shapes.rotateAll of a north shape).
fn faced(facing: Direction, d0: f64, d1: f64, c0: f64, c1: f64) -> Aabb {
    let a = axis(facing);
    let (lo, hi) = if positive(facing) { (16.0 - d1, 16.0 - d0) } else { (d0, d1) };
    let mut b = [c0 / 16.0, c0 / 16.0, c0 / 16.0, c1 / 16.0, c1 / 16.0, c1 / 16.0];
    b[a] = lo / 16.0;
    b[a + 3] = hi / 16.0;
    b
}

fn collision_boxes(state: BlockState) -> Vec<Aabb> {
    let k = kinds();
    if state.is_air() {
        return vec![];
    }
    if (state.is(k.piston) || state.is(k.sticky_piston)) && state.get_bool("extended") {
        return vec![faced(state.get_dir("facing"), 4.0, 16.0, 0.0, 16.0)];
    }
    if state.is(k.piston_head) {
        let f = state.get_dir("facing");
        let arm = if state.get_bool("short") { 16.0 } else { 20.0 };
        return vec![faced(f, 0.0, 4.0, 0.0, 16.0), faced(f, 4.0, arm, 6.0, 10.0)];
    }
    if state.is_collision_shape_full_block() {
        return vec![[0.0, 0.0, 0.0, 1.0, 1.0, 1.0]];
    }
    if state.block().name().ends_with("_slab") {
        return match state.get("type") {
            Some("bottom") => vec![[0.0, 0.0, 0.0, 1.0, 0.5, 1.0]],
            Some("top") => vec![[0.0, 0.5, 0.0, 1.0, 1.0, 1.0]],
            _ => vec![[0.0, 0.0, 0.0, 1.0, 1.0, 1.0]],
        };
    }
    if state.is(k.honey_block) {
        // HoneyBlock.SHAPE: Block.column(14, 0, 15).
        return vec![[1.0 / 16.0, 0.0, 1.0 / 16.0, 15.0 / 16.0, 15.0 / 16.0, 15.0 / 16.0]];
    }
    if k.trapdoors.contains(&state.block()) {
        // TrapDoorBlock.SHAPES: Block.boxZ(16, 13, 16) turned to the side the door lies against.
        let side = if state.get_bool("open") {
            state.get_dir("facing")
        } else if state.get("half") == Some("top") {
            Direction::Down
        } else {
            Direction::Up
        };
        return vec![faced(side, 13.0, 16.0, 0.0, 16.0)];
    }
    unimplemented!("the collision shape of a moving {}", state.block().name())
}

/// PistonMovingBlockEntity.getCollisionShape, outside entity movement (NOCLIP unset).
fn moving_piston_boxes(level: &Level, pos: BlockPos) -> Vec<Aabb> {
    let d = match level.block_entities.get(&pos) {
        Some(&id) if !level.be_arena[id].removed => match level.be_arena[id].piston {
            Some(d) => d,
            None => return vec![],
        },
        _ => return vec![],
    };
    let k = kinds();
    let mut boxes = vec![];
    let base = d.moved_state.is(k.piston) || d.moved_state.is(k.sticky_piston);
    if !d.extending && d.source && base {
        boxes.extend(collision_boxes(d.moved_state.set_bool("extended", true)));
    }
    let moving = if d.source {
        let short = d.extending != (1.0 - d.progress < 0.25);
        k.piston_head.default_state().set("facing", d.direction.name()).set_bool("short", short)
    } else {
        d.moved_state
    };
    let off = (if d.extending { d.progress - 1.0 } else { 1.0 - d.progress }) as f64;
    let (dx, dy, dz) = d.direction.step();
    for mut b in collision_boxes(moving) {
        for (i, s) in [dx, dy, dz].into_iter().enumerate() {
            b[i] += off * s as f64;
            b[i + 3] += off * s as f64;
        }
        boxes.push(b);
    }
    boxes
}

/// VoxelShape.getFaceShape then the support test: the boxes crossing the slice just inside the
/// face, projected onto the face, must cover the support type's region.
fn face_supports(boxes: &[Aabb], face: Direction, support: Support) -> bool {
    let a = axis(face);
    let at = if positive(face) { 0.9999999 } else { 1.0e-7 };
    let (u, v) = match a {
        0 => (1, 2),
        1 => (0, 2),
        _ => (0, 1),
    };
    let rects: Vec<[f64; 4]> = boxes.iter().filter(|b| b[a] <= at && at < b[a + 3]).map(|b| [b[u], b[v], b[u + 3], b[v + 3]]).collect();
    // Target regions in (u, v): the whole face, the centre column (Block.column(2, 0, 10)), or
    // the block minus Block.column(12, 0, 16).
    let targets: Vec<[f64; 4]> = match support {
        Support::Full => vec![[0.0, 0.0, 1.0, 1.0]],
        Support::Center => {
            let span = |axis: usize| if axis == 1 { (0.0, 10.0 / 16.0) } else { (7.0 / 16.0, 9.0 / 16.0) };
            let (su, sv) = (span(u), span(v));
            vec![[su.0, sv.0, su.1, sv.1]]
        }
        Support::Rigid => {
            let inner = |axis: usize| if axis == 1 { (0.0, 1.0) } else { (2.0 / 16.0, 14.0 / 16.0) };
            let (iu, iv) = (inner(u), inner(v));
            // The ring: every part of the face outside the inner column.
            let mut t = vec![];
            for (u0, u1) in [(0.0, iu.0), (iu.0, iu.1), (iu.1, 1.0)] {
                for (v0, v1) in [(0.0, iv.0), (iv.0, iv.1), (iv.1, 1.0)] {
                    let inside = (u0, u1) == iu && (v0, v1) == iv;
                    if !inside && u1 > u0 && v1 > v0 {
                        t.push([u0, v0, u1, v1]);
                    }
                }
            }
            t
        }
    };
    targets.iter().all(|t| covered(&rects, *t))
}

fn covered(rects: &[[f64; 4]], t: [f64; 4]) -> bool {
    let mut us = vec![t[0], t[2]];
    let mut vs = vec![t[1], t[3]];
    for r in rects {
        us.extend([r[0], r[2]]);
        vs.extend([r[1], r[3]]);
    }
    let clip = |xs: &mut Vec<f64>, lo: f64, hi: f64| {
        xs.retain(|x| *x >= lo && *x <= hi);
        xs.sort_by(f64::total_cmp);
        xs.dedup();
    };
    clip(&mut us, t[0], t[2]);
    clip(&mut vs, t[1], t[3]);
    for w in us.windows(2) {
        for h in vs.windows(2) {
            let (cu, cv) = ((w[0] + w[1]) / 2.0, (h[0] + h[1]) / 2.0);
            if !rects.iter().any(|r| r[0] <= cu && cu < r[2] && r[1] <= cv && cv < r[3]) {
                return false;
            }
        }
    }
    true
}

/// BlockState.isFaceSturdy(level, pos, face, support).
pub fn face_sturdy(level: &Level, pos: BlockPos, state: BlockState, face: Direction, support: Support) -> bool {
    if state.is(kinds().moving_piston) {
        return face_supports(&moving_piston_boxes(level, pos), face, support);
    }
    match support {
        Support::Full => state.is_face_sturdy(face),
        Support::Center => state.is_face_sturdy_center(face),
        Support::Rigid => state.is_face_sturdy_rigid(face),
    }
}
