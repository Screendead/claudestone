# redsim (local only, never pushed)

A literal Rust port of the 26.3 server's redstone and piston logic, derived from the
decompile in `../mc-src-26.3/` (Vineflower 1.12.0 of server.jar SHA-256 d052f14d...be64).
It contains code derived from Mojang's, so it has no remote and never goes in the public repo.

- `py/javahash.py`: Java HashSet/HashMap<BlockPos> iteration order.
- `py/m0_locational.py`: the M0 gate. Predicts the winning piston of every test in
  `library/mechanics/dust_update_order_locational` at a given plot origin.
