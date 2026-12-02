//! The Kind table read from the classes (blocks/plain.rs, state/classes.rs).

use redsim::blocks::{kind, supported, Kind};
use redsim::state::{Block, BlockState};

fn k(name: &str) -> Kind {
    kind(Block::by_name(name).unwrap().default_state())
}

#[test]
fn plain_blocks_follow_from_their_classes() {
    // Plain before the table was generated, by name or by suffix.
    for n in [
        "air", "stone", "smooth_stone", "cobblestone", "obsidian", "glass", "white_concrete", "quartz_block", "dirt",
        "bedrock", "white_wool", "sandstone", "oak_planks", "iron_block", "terracotta", "glowstone", "sea_lantern",
        "barrier", "slime_block", "honey_block", "heavy_core", "smooth_stone_slab", "lime_glazed_terracotta",
        "lime_stained_glass", "red_concrete",
    ] {
        assert_eq!(k(n), Kind::Plain, "{n}");
    }
    for n in [
        "lime_wool", "orange_wool", "crying_obsidian", "reinforced_deepslate", "tinted_glass", "amethyst_block",
        "iron_ore", "deepslate_diamond_ore", "infested_stone", "mud", "hay_block", "pumpkin", "melon", "soul_sand",
        "magma_block", "waxed_copper_block", "iron_chain", "waxed_copper_chain", "quartz_pillar", "enchanting_table", "ender_chest",
        "beacon", "moss_block", "waxed_copper_grate",
    ] {
        assert_eq!(k(n), Kind::Plain, "{n}");
    }
    for n in ["spawner", "vault", "trial_spawner", "chest", "carved_pumpkin", "end_portal_frame", "daylight_detector"] {
        assert_eq!(k(n), Kind::Unported, "{n}");
    }
    assert_eq!(k("water"), Kind::Liquid);
}

#[test]
fn refusals_hold() {
    let s = |t: &str| BlockState::parse(t).unwrap();
    assert!(!supported(s("grass_block")), "randomly ticking");
    assert!(supported(s("smooth_stone_slab[waterlogged=true]")), "its updateShape schedules the water tick first");
    assert!(!supported(s("oak_stairs[waterlogged=true]")), "stairs are not ported");
    assert!(supported(s("stone_bricks")));
    assert!(!supported(s("scaffolding")), "a plain block with a dynamic shape");
    assert!(supported(s("powder_snow")), "its shape depends only on the collision context");
}
