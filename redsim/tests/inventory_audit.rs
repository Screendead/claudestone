//! Every override of the blocks inventory.rs handles, from the class table, as a check that each
//! is one the port reads (or refuses): a new override in a later version shows up here.

use redsim::blocks::{kind, plain, Kind};
use redsim::state::Block;

#[test]
fn inventory_blocks_overrides_are_known() {
    let known = [
        "getAnalogOutputSignal", "hasAnalogOutputSignal", "newBlockEntity", "getTicker", "affectNeighborsAfterRemoval",
        "updateShape", "neighborChanged", "onPlace", "tick", "getSignal", "getDirectSignal", "isSignalSource", "triggerEvent",
        "canSurvive", "getStateForPlacement", "useWithoutItem", "useItemOn", "setPlacedBy", "playerWillDestroy", "playerDestroy",
        "getCloneItemStack", "getShape", "getCollisionShape", "getMenuProvider", "isPathfindable", "rotate", "mirror",
        "getRenderShape", "spawnAfterBreak", "entityInside", "attack", "useShapeForLightOcclusion", "getOcclusionShape",
        "getInteractionShape", "getBlockSupportShape", "getVisualShape", "skipRendering", "getDrops", "ownSignal",
        "onProjectileHit", "animateTick", "codec", "createBlockStateDefinition", "propagatesSkylightDown", "getLightBlock",
        // A statue keeps its block entity across copper stages; it holds nothing read here.
        "shouldChangedStateKeepBlockEntity",
    ];
    let mut unknown = Vec::new();
    for x in 0..redsim::state::BLOCK_COUNT as u16 {
        let b = Block(x);
        if !matches!(kind(b.default_state()), Kind::Inventory | Kind::Dispenser) {
            continue;
        }
        for m in plain::relevant(b) {
            if !known.contains(&m.split('@').next().unwrap()) {
                unknown.push(format!("{} {m}", b.name()));
            }
        }
    }
    assert!(unknown.is_empty(), "{unknown:?}");
}
