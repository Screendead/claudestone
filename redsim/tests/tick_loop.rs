//! The tick loop's queues on their own: LevelTicks order and dedupe, willTickThisTick, and
//! the block-event FIFO with its dedupe.

use redsim::core::BlockPos;
use redsim::level::Level;
use redsim::state::Block;
use redsim::ticks::{LevelTicks, TickPriority};

fn stone() -> Block {
    Block::by_name("stone").unwrap()
}

#[test]
fn due_ticks_run_by_priority_then_scheduling_order() {
    let mut t = LevelTicks::default();
    let (a, b, c, d) = (BlockPos::new(0, 0, 0), BlockPos::new(1, 0, 0), BlockPos::new(2, 0, 0), BlockPos::new(3, 0, 0));
    t.schedule(stone(), a, 10, TickPriority::Normal, 0);
    t.schedule(stone(), b, 10, TickPriority::High, 1);
    t.schedule(stone(), c, 10, TickPriority::Normal, 2);
    t.schedule(stone(), d, 11, TickPriority::ExtremelyHigh, 3);
    t.schedule(stone(), a, 10, TickPriority::ExtremelyHigh, 4); // same (pos, type) queued: dropped
    assert!(t.has_scheduled_tick(a, stone()));
    let due = t.collect(10, 65536);
    assert_eq!(due, vec![(b, stone()), (a, stone()), (c, stone())]);
    assert!(!t.has_scheduled_tick(a, stone()), "a collected tick leaves the dedupe set");
    assert!(t.will_tick_this_tick(c, stone()));
    t.mark_run(b, stone());
    assert!(!t.will_tick_this_tick(b, stone()) && t.will_tick_this_tick(a, stone()));
    t.cleanup_after_tick();
    assert!(!t.will_tick_this_tick(a, stone()));
    assert_eq!(t.collect(11, 65536), vec![(d, stone())]);
}

#[test]
fn block_events_are_a_deduplicated_fifo_run_in_the_tick() {
    let mut level = Level::new();
    let (p, q) = (BlockPos::new(0, 64, 0), BlockPos::new(5, 64, 0));
    let air = Block::by_name("air").unwrap();
    level.block_event(p, stone(), 0, 1);
    level.block_event(q, stone(), 0, 1);
    level.block_event(p, stone(), 0, 1); // equal event already queued: dropped
    level.block_event(p, stone(), 1, 1);
    assert_eq!(level.block_events.iter().map(|e| (e.pos, e.a)).collect::<Vec<_>>(), vec![(p, 0), (q, 0), (p, 1)]);
    let _ = air;
    level.tick(); // stone is not there, so each event is dropped unrun; the queue drains
    assert!(level.block_events.is_empty());
    assert_eq!(level.game_time, 1);
}
