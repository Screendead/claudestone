//! M0's locational result through the simulator's own path: the harness's load commands
//! (setblock, then the clone-onto-itself pass) and the drive's setblock, at the observed plot
//! origins. The first queued piston event is the one that wins.

use redsim::core::BlockPos;
use redsim::fixture::{Fixture, Step};

const FIXTURE: &str = include_str!("fixtures/dust_update_order_locational.txt");

/// Observed runs (see py/m0_locational.py): origin -> whether each test's named piston won.
const OBSERVED: &[((i32, i32, i32), &[(&str, bool)])] = &[
    ((128, 56, 128), &[("d0:", true), ("d90:", true), ("d180:", true), ("d270:", true), ("far0:", true)]),
    ((240, 56, -96), &[("d0:", false), ("d90:", false), ("d180:", false), ("d270:", false), ("far0:", true)]),
    // Predicted blind, then run on dsat2 on 2026-12-01 (py/predictions/mechanics_4.txt, py/runs/).
    ((370, 56, -270), &[("d0:", false), ("d90:", false), ("d180:", true), ("d270:", true), ("far0:", true)]),
];

/// From the spec's checks: (test prefix, the piston that must end extended, the other one).
const PISTONS: &[(&str, (i32, i32, i32), (i32, i32, i32))] = &[
    ("d0:", (6, 1, 0), (2, 1, 0)),
    ("d90:", (14, 1, 6), (14, 1, 2)),
    ("d180:", (24, 1, 3), (28, 1, 3)),
    ("d270:", (33, 1, 2), (33, 1, 6)),
    ("far0:", (2, 1, 12), (6, 1, 12)),
];

#[test]
fn first_piston_event_matches_both_observed_runs() {
    let fx = Fixture::parse(FIXTURE);
    // The spec's control copies hold repeaters, whose diode logic is not ported yet. Unpowered
    // and with no input, a repeater placed or cloned only sends neighbour updates that change
    // nothing, so they are left in place as plain blocks; the tests below never reach them.
    let unsupported = fx.unsupported_blocks();
    assert_eq!(unsupported, vec!["repeater".to_string()], "blocks this test does not cover");
    let mut checked = 0;
    for &((ox, oy, oz), outcomes) in OBSERVED {
        let origin = BlockPos::new(ox, oy, oz);
        let loaded = fx.load(origin);
        assert!(loaded.block_events.is_empty(), "the load queued piston events");
        for &(prefix, won) in outcomes {
            let (name, steps) = fx.tests.iter().find(|(n, _)| n.starts_with(prefix)).unwrap();
            let Step::Drive(input, on) = &steps[0] else { panic!() };
            let mut level = fx.load(origin);
            fx.drive(&mut level, origin, input, *on);
            let (_, named, other) = PISTONS.iter().find(|p| p.0 == prefix).unwrap();
            let rel = |p: BlockPos| (p.x - ox, p.y - oy, p.z - oz);
            let firsts: Vec<_> = level.block_events.iter().map(|e| rel(e.pos)).collect();
            assert_eq!(firsts.len(), 2, "{name} at {origin:?}: events {firsts:?}");
            let want = if won { *named } else { *other };
            assert_eq!(firsts[0], want, "{name} at {origin:?}: events {firsts:?}");
            checked += 1;
        }
    }
    assert_eq!(checked, 15);
}
