"""Column checks for extender_up4_compact_slice_glue_gaps: stacked upward sticky pistons with a honey block on
each piston head below the next piston. The extended state is reached in four moves; retraction does not
bring the load down with each piston, because a pulled sticky line stops at the first non-sticky block.

Local coordinates: column x=2, z=1; P1 at y=1; the floor plane is y=12 (block flush at rest). The four
floor cells touching the hole are obsidian: honey passing the floor level would drag quartz.
"""

S0 = "sticky_piston[facing=up,extended=false]"
S1 = "sticky_piston[facing=up,extended=true]"
HEAD = "piston_head[facing=up,type=sticky]"
FLOOR = 12
DRIVE_Y = [1, 4, 7, 10]  # P1..P4 base cells when extended


def column(extended: bool) -> dict:
    if extended:
        c = {}
        for y in DRIVE_Y:
            c[y], c[y + 1] = S1, HEAD
        for y in (3, 6, 9, 12, 13, 14, 15):
            c[y] = "honey_block"
        c[16] = "quartz_block"
    else:
        c = {1: S0, 2: "honey_block", 3: S0, 4: "honey_block", 5: S0, 6: "honey_block", 7: S0}
        for y in range(8, 12):
            c[y] = "honey_block"
        c[12] = "quartz_block"
        for y in range(13, 17):
            c[y] = "air"
    return c


def check(extended: bool, x: int = 2, z: int = 1) -> str:
    return "check: '" + " ".join(f"if block ~{x} ~{y} ~{z} {b}" for y, b in sorted(column(extended).items())) + "'"


if __name__ == "__main__":
    print(check(False))
    print(check(True))
