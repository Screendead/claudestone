//! A moving piston's face support comes from its block entity. The retracting-base case is the
//! one the server showed (close_y12_probe, door_reset_west: dust on a retracting base stays);
//! the pushed-block cases are this port's reading of VoxelShape.getFaceShape, not server results.

use redsim::blocks::shape::{face_sturdy, Support};
use redsim::core::{BlockPos, Direction};
use redsim::level::{BlockEntity, Level, PistonData};
use redsim::state::BlockState;

fn st(s: &str) -> BlockState {
    BlockState::parse(s).unwrap()
}

fn moving(level: &mut Level, pos: BlockPos, moved: &str, direction: Direction, extending: bool, source: bool, progress: f32) -> BlockState {
    let state = st("moving_piston[facing=down]");
    level.set_block_flags(pos, state, 2 | 16 | 512);
    let piston = PistonData { moved_state: st(moved), direction, extending, source, progress, progress_o: progress, last_ticked: 0 };
    level.add_block_entity(BlockEntity { pos, state, removed: false, piston: Some(piston), output: 0, item: 0, sculk: None, command: None });
    state
}

#[test]
fn a_retracting_base_holds_up_what_sits_on_its_back() {
    let mut level = Level::new();
    let p = BlockPos::new(0, 64, 0);
    let s = moving(&mut level, p, "sticky_piston[facing=down]", Direction::Down, false, true, 0.0);
    assert!(face_sturdy(&level, p, s, Direction::Up, Support::Full));
    assert!(!face_sturdy(&level, p, s, Direction::Down, Support::Full));
    assert!(!face_sturdy(&level, p, s, Direction::North, Support::Full));
}

#[test]
fn a_pushed_block_supports_only_once_it_reaches_its_cell() {
    let mut level = Level::new();
    let p = BlockPos::new(0, 64, 0);
    let s = moving(&mut level, p, "stone", Direction::East, true, false, 0.0);
    assert!(!face_sturdy(&level, p, s, Direction::Up, Support::Full));
    let s = moving(&mut level, p, "stone", Direction::East, true, false, 0.5);
    assert!(face_sturdy(&level, p, s, Direction::West, Support::Full) && !face_sturdy(&level, p, s, Direction::Up, Support::Full));
    let s = moving(&mut level, p, "stone", Direction::East, true, false, 1.0);
    assert!(face_sturdy(&level, p, s, Direction::Up, Support::Full));
}

#[test]
fn no_block_entity_no_support() {
    let mut level = Level::new();
    let p = BlockPos::new(0, 64, 0);
    let s = st("moving_piston[facing=down]");
    level.set_block_flags(p, s, 2 | 16 | 512);
    assert!(!face_sturdy(&level, p, s, Direction::Up, Support::Full));
}
