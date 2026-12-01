"""Differential testing against the real server: cases are placed at fixed absolute
coordinates, a tick function captures every cell of each case's box into storage on every
tick of a sprint, and the frames are compared with a subject (a simulator) cell by cell.

A case is a dict, kept as canonical JSON:

    origin   [x, y, z]: world position of the case's (0, 0, 0). A case is never moved: dust
             updates walk a hash set of positions, so the same blocks elsewhere are another case.
    blocks   [[x, y, z, state], ...], sorted
    place    "strict" (setblock ... strict, no updates) or "all" (Build.to_commands's update pass)
    inputs   [[tick, x, y, z, state, strict], ...]: a setblock issued by the tick function
             before the level tick with that number
    ticks    level ticks to run; frames 0..ticks, frame k taken before level tick k and its inputs
    box      [[x0, y0, z0], [x1, y1, z1]], inclusive: the cells captured, none below the world's
             surface. A block in the one-cell shell around it marks the case escaped.
"""
