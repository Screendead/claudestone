"""Search-size probe: take k working cells out of a door that works, and count how many
assignments of those cells restore its behaviour, and how many candidates a search tries first.

`case.py` turns a door spec into a case for the Rust searcher (redsim/src/bin/probe.rs): the
build's commands, the input, the schedule and the doorway cells whose blocks must match the
original door on every tick. `server.py` checks the searcher's hits on a Docker satellite. See
`python -m scripts.probe --help`.
"""
