from types import SimpleNamespace

from scripts.grade import components


def door(blocks, fixtures=()):
    return SimpleNamespace(fixtures=set(fixtures), build=SimpleNamespace(blocks=blocks, entities=[]))


def test_repeaters_in_the_wiring_bar_the_only_categories():
    # Door rules 2.1.6 items 10 and 11: quartz-like blocks, pistons and dust plus torches, or redstone blocks.
    torch = door({(0, 0, 0): "minecraft:sticky_piston[facing=up]", (1, 0, 0): "minecraft:redstone_wire",
                  (2, 0, 0): "minecraft:redstone_torch", (3, 0, 0): "minecraft:repeater[facing=east]",
                  (4, 0, 0): "minecraft:repeater[facing=west]"}, fixtures={(4, 0, 0)})
    block = door({(0, 0, 0): "minecraft:piston[facing=up]", (1, 0, 0): "minecraft:redstone_block",
                  (2, 0, 0): "minecraft:repeater[facing=east]"})
    assert "TORCH AND DUST ONLY" not in components(torch)[0]
    assert "REDSTONE BLOCK ONLY" not in components(block)[0]


def test_the_fixture_input_repeater_does_not_bar_the_only_categories():
    torch = door({(0, 0, 0): "minecraft:sticky_piston[facing=up]", (1, 0, 0): "minecraft:redstone_wire",
                  (2, 0, 0): "minecraft:redstone_torch", (4, 0, 0): "minecraft:repeater[facing=west]"},
                 fixtures={(4, 0, 0)})
    assert "TORCH AND DUST ONLY" in components(torch)[0]
