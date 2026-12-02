//! The Kind table read from the classes (blocks/plain.rs, state/classes.rs).

use redsim::blocks::{kind, plain, supported, Kind};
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
    for n in ["spawner", "vault", "trial_spawner", "carved_pumpkin", "daylight_detector"] {
        assert_eq!(k(n), Kind::Unported, "{n}");
    }
    assert_eq!(k("water"), Kind::Liquid);
    for n in ["chest", "end_portal_frame", "hopper", "lectern", "cake"] {
        assert_eq!(k(n), Kind::Inventory, "{n}");
    }
}

#[test]
fn every_ported_class_still_has_its_overrides() {
    for (class, rule, _) in plain::PORTED {
        let blocks: Vec<_> = (0..redsim::state::BLOCK_COUNT as u16).map(Block).filter(|b| b.class_name() == *class).collect();
        assert!(!blocks.is_empty(), "no block of class {class}");
        for b in blocks {
            assert_eq!(plain::rule(b), Some(*rule), "{} ({class}): {:?}", b.name(), plain::relevant(b));
        }
    }
    for n in ["stone_stairs", "oak_fence", "nether_brick_fence", "glass_pane", "iron_bars", "cobblestone_wall", "podzol",
              "red_mushroom_block", "white_carpet", "moss_carpet", "torch", "wall_torch", "lantern", "ladder", "poppy",
              "oak_sign", "oak_wall_sign", "white_banner", "sand", "gravel", "anvil", "dragon_egg",
              "white_concrete_powder", "scaffolding", "dirt_path"] {
        assert_eq!(k(n), Kind::PlainRule, "{n}");
    }
}

#[test]
fn refusals_hold() {
    let s = |t: &str| BlockState::parse(t).unwrap();
    assert!(!supported(s("grass_block")), "randomly ticking");
    assert!(supported(s("smooth_stone_slab[waterlogged=true]")), "its updateShape schedules the water tick first");
    assert!(supported(s("stone_stairs[waterlogged=true]")), "so does StairBlock's");
    assert!(!supported(s("ladder[facing=north,waterlogged=true]")), "a ladder's water tick comes after its survival check");
    assert!(supported(s("stone_stairs")));
    assert!(supported(s("powder_snow")), "its shape depends only on the collision context");
    assert!(supported(s("scaffolding")));
}
