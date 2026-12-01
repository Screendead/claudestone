//! The nine structure-resolver checks of scripts/door2/verdict/t_resolver.py, on the ported
//! PistonStructureResolver. Blocks are placed with flags that skip neighbours and onPlace, so
//! nothing fires; the source is a sticky piston at the origin facing up (y 64 here).

use redsim::blocks::piston::Resolver;
use redsim::core::{BlockPos, Direction};
use redsim::level::Level;
use redsim::state::BlockState;

const QUIET: i32 = 2 | 16 | 512;

fn st(s: &str) -> BlockState {
    BlockState::parse(s).unwrap_or_else(|| panic!("{s}"))
}

fn p(x: i32, y: i32, z: i32) -> BlockPos {
    BlockPos::new(x, 64 + y, z)
}

fn world(blocks: &[((i32, i32, i32), &str)]) -> Level {
    let mut level = Level::new();
    level.set_block_flags(p(0, 0, 0), st("sticky_piston[facing=up]"), QUIET);
    for &((x, y, z), s) in blocks {
        level.set_block_flags(p(x, y, z), st(s), QUIET);
    }
    level
}

/// The blocks to push, sorted, or None when the move is refused.
fn resolve(level: &Level, extending: bool) -> Option<Vec<(i32, i32, i32)>> {
    let mut r = Resolver::new(level, p(0, 0, 0), Direction::Up, extending);
    if !r.resolve(level) {
        return None;
    }
    let mut v: Vec<_> = r.to_push.iter().map(|q| (q.x, q.y - 64, q.z)).collect();
    v.sort();
    Some(v)
}

#[test]
fn back_drag_stops_after_the_first_non_sticky_block() {
    let w = world(&[((0, 2, 0), "slime_block"), ((0, 3, 0), "quartz_block"), ((0, 4, 0), "quartz_block")]);
    assert_eq!(resolve(&w, false), Some(vec![(0, 2, 0), (0, 3, 0)]));
}

#[test]
fn a_branch_takes_a_retracted_piston_and_skips_extended_and_moving_ones() {
    let w = world(&[
        ((0, 2, 0), "slime_block"),
        ((1, 2, 0), "sticky_piston[facing=east]"),
        ((-1, 2, 0), "sticky_piston[facing=west,extended=true]"),
        ((0, 2, 1), "moving_piston[facing=up]"),
    ]);
    assert_eq!(resolve(&w, false), Some(vec![(0, 2, 0), (1, 2, 0)]));
}

#[test]
fn slime_and_honey_do_not_stick_and_slime_sticks_to_slime() {
    let w = world(&[((0, 2, 0), "slime_block"), ((1, 2, 0), "honey_block"), ((-1, 2, 0), "slime_block")]);
    assert_eq!(resolve(&w, false), Some(vec![(-1, 2, 0), (0, 2, 0)]));
}

fn limit(n: usize) -> Option<Vec<(i32, i32, i32)>> {
    let mut blocks: Vec<((i32, i32, i32), &str)> = (-1..4).map(|z| ((0, 1, z), "slime_block")).collect();
    let cells: Vec<(i32, i32, i32)> = [1, -1].iter().flat_map(|&x| (-1..4).map(move |z| (x, 1, z))).collect();
    blocks.extend(cells[..n].iter().map(|&c| (c, "quartz_block")));
    resolve(&world(&blocks), true)
}

#[test]
fn five_slime_and_seven_quartz_make_twelve_and_move() {
    assert_eq!(limit(7).map(|v| v.len()), Some(12));
}

#[test]
fn five_slime_and_eight_quartz_make_thirteen_and_are_refused() {
    assert_eq!(limit(8), None);
}

#[test]
fn a_branch_blocked_by_obsidian_fails_the_whole_move() {
    let w = world(&[((0, 1, 0), "slime_block"), ((1, 1, 0), "quartz_block"), ((1, 2, 0), "obsidian")]);
    assert_eq!(resolve(&w, true), None);
}

#[test]
fn obsidian_beside_slime_is_skipped() {
    let w = world(&[((0, 1, 0), "slime_block"), ((1, 1, 0), "obsidian")]);
    assert_eq!(resolve(&w, true), Some(vec![(0, 1, 0)]));
}

#[test]
fn a_dragged_slime_pushes_a_retracted_piston_in_its_line() {
    let w = world(&[((0, 2, 0), "slime_block"), ((1, 2, 0), "slime_block"), ((1, 1, 0), "sticky_piston[facing=up]")]);
    assert_eq!(resolve(&w, false), Some(vec![(0, 2, 0), (1, 1, 0), (1, 2, 0)]));
}

#[test]
fn a_push_does_not_drag_back_past_the_pusher() {
    let w = world(&[((0, 1, 0), "slime_block")]);
    assert_eq!(resolve(&w, true), Some(vec![(0, 1, 0)]));
}
