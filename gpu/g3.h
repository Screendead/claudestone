// G3, S0: the 26.3 server's tick on a dense 3D box, for a probe case (scripts/probe) of a door built
// from plain blocks, redstone blocks, pistons and sticky pistons (slime, honey, spit, 0-tick),
// observers, repeaters, note blocks and iron trapdoors. Shared verbatim by the CUDA kernel
// (g3_gpu.py, NVRTC) and the CPU twin (g3_twin.c). redsim is the judge (redsim/src/bin/g3ref.rs).
//
// Ported from redsim, which is ported from the server: Level.setBlock and LevelChunk.setBlockState
// with their flags, CollectingNeighborUpdater (shape and neighbour updates in the game's depth-first
// order), LevelTicks (due ticks by priority, then by the order they were scheduled; one per block
// and position; willTickThisTick), block events in queue order (an equal pending event is not
// queued twice), block-entity tickers in list order (a moving block lands in the tick two after its
// move starts), PistonBaseBlock and PistonStructureResolver whole, with moveBlocks' vacated cells in
// java.util.HashMap order of their absolute BlockPos.
//
// Not followed, so flagged (the candidate is run again on redsim; nothing is guessed):
//   - a block state G3 has no code for (dust, torches, comparators: S1)
//   - a write outside the box's writable part, or any queue past its capacity
//   - a repeater's support read from a moving piston (its shape comes from the block entity)
//   - a bin of nine in the vacated-cell HashMap (Java resizes it)
// Note-block block events only play a sound, and no game event has a listener, so neither is kept.
//
// Cell code (u16): bits 0-4 kind; 5-7 facing (Direction.get3DDataValue: down, up, north, south,
// west, east); kind-specific bits from 8:
//   note block: 8 powered, 9-13 instrument (redsim's INSTRUMENTS order)
//   observer: 8 powered;  piston, sticky piston: 8 extended
//   piston head: 8 sticky, 9 short;  moving piston: 8 sticky, 9-15 its block-entity slot (127: none)
//   repeater: 8 powered, 9 locked, 10-11 delay - 1;  iron trapdoor: 8 powered, 9 open, 10 top half
#ifndef G3_FN
#define G3_FN static inline
#endif
// The large functions: NVRTC inlining all of them into each kernel runs out of memory.
#ifndef G3_BIG
#define G3_BIG G3_FN
#endif
#if !defined(G3_DX) || !defined(G3_DY) || !defined(G3_DZ)
#error "G3_DX, G3_DY and G3_DZ give the box (g3ref compile prints them)"
#endif
#define G3_DXZ (G3_DX * G3_DZ)
#define G3_N (G3_DXZ * G3_DY)
#define G3_MAXST 96
#define G3_MAXEV 32
#define G3_MAXBE 96
#define G3_NOBE 127
#define G3_MAXTK 128
#define G3_MAXU 64
#define G3_MAXDIRTY 1024
#define G3_MAXCMD 128
#define G3_MAXWATCH 16
#define G3_MAXALPHA 96
#define G3_MAXFRAMES 512
#define G3_MAXK 4

enum { K_AIR, K_STONE, K_SANDSTONE, K_CONCRETE, K_QUARTZ, K_GLASS, K_OBSIDIAN, K_SLIME, K_HONEY, K_RBLOCK,
       K_NOTE, K_OBSERVER, K_PISTON, K_STICKY, K_HEAD, K_MOVING, K_REPEATER, K_TRAPDOOR, K_COUNT };
enum { D_DOWN, D_UP, D_NORTH, D_SOUTH, D_WEST, D_EAST };
enum { PR_EXTREMELY_HIGH = -3, PR_VERY_HIGH = -2, PR_HIGH = -1, PR_NORMAL = 0 };
enum { F_UNSUPPORTED = 1, F_OUTSIDE = 2, F_OVERFLOW = 4, F_MOVING_SUPPORT = 8, F_HASH_BIN = 16, F_OVERDUE = 32 };
#define G3_UNSUPPORTED 0xFFFF

#define KIND(c) ((c) & 31)
#define FACE(c) (((c) >> 5) & 7)
#define BIT(c, n) (((c) >> (n)) & 1)
#define SETBIT(c, n, v) ((unsigned short)(((c) & ~(1u << (n))) | ((unsigned)(v) << (n))))
#define MOV_SLOT(c) (((c) >> 9) & 127)
#define CANON(c) ((unsigned short)(KIND(c) == K_MOVING ? ((c) & 0x1FF) : (c)))

// ---- the case and one candidate's level ------------------------------------------------------
typedef struct {
  int ax, ay, az;                     // absolute position of cell 0
  int lo[3], hi[3];                   // the writable part, inclusive, in cell coordinates (x, y, z)
  int flush, ncmd, input, settle, cycles, half, nwatch, nalpha;
  unsigned short cmd_cell[G3_MAXCMD], cmd_code[G3_MAXCMD];
  unsigned short watch[G3_MAXWATCH];
  unsigned short alpha[G3_MAXALPHA];
  int nframes;                        // 1 + settle + cycles * 2 * (1 + half)
  int nrows;                          // cycles * 2 * half: the doorway rows the probe compares
  unsigned char ref[G3_MAXFRAMES * G3_MAXWATCH];   // the original door's doorway kinds, per row
} g3_case;

typedef struct { int k; unsigned char cmd[G3_MAXK], alpha[G3_MAXK]; } g3_cand;

typedef struct { int trig, sub; unsigned short cell; signed char prio; unsigned char blk; } g3_st;
typedef struct { unsigned short cell; unsigned char blk, a, b; } g3_ev;
typedef struct { int last; unsigned short cell, moved; unsigned char dir, ext, src, prog, prog_o, removed, used, refs; } g3_be;
typedef struct { unsigned short cell; signed char bound; unsigned char mapped; } g3_tk;
// An update: 0 shape (dir, pos, npos, nstate, flags, limit), 1 simple (pos), 2 multi (pos = source, dir = skip, idx)
typedef struct { unsigned char type, dir, idx, pad; unsigned short pos, npos, nstate; short flags, limit; } g3_upd;

typedef struct {
  unsigned short c[G3_N];
  int t, sub, handling, flags, flag_frame, frame;
  int nst, nrun, ev_head, nev, ntk, npend, ticking, nfree;
  g3_st st[G3_MAXST];
  g3_st run[G3_MAXST];
  unsigned char run_done[G3_MAXST];
  g3_ev ev[G3_MAXEV];
  g3_be be[G3_MAXBE];
  unsigned char freel[G3_MAXBE];
  g3_tk tk[G3_MAXTK], pend[G3_MAXTK];
  int ucount, nstack, nadded;
  g3_upd stack[G3_MAXU], added[G3_MAXU];
  int ndirty;
  unsigned short dirty[G3_MAXDIRTY];
  // the run's progress (g3_begin / g3_advance)
  int phase_cycle, phase_half, phase_tick, row, result;
} g3_level;

G3_FN void g3_flag(g3_level *L, int f) {
  if (!L->flags) L->flag_frame = L->frame;
  L->flags |= f;
}

// ---- directions -----------------------------------------------------------------------------
G3_FN int g3_step(int d) {
  int m = d < 2 ? G3_DXZ : d < 4 ? G3_DX : 1;
  return (d & 1) ? m : -m;
}
G3_FN int g3_opp(int d) { return d ^ 1; }
G3_FN int g3_axis(int d) { return d >> 1; }
G3_FN int g3_update_order(int i) { return (i + 4) % 6; }                  // W, E, D, U, N, S
G3_FN int g3_shape_order(int i) { return i < 2 ? i + 4 : i < 4 ? i : i - 4; }  // W, E, N, S, D, U
G3_FN int g3_clockwise(int d) { return d == D_NORTH ? D_EAST : d == D_EAST ? D_SOUTH : d == D_SOUTH ? D_WEST : D_NORTH; }

// ---- per-state properties (checked against redsim by `g3_twin props` and `g3ref props`) ---------
G3_FN int g3_conductor(unsigned short c) {
  int k = KIND(c);
  return k == K_STONE || k == K_SANDSTONE || k == K_CONCRETE || k == K_QUARTZ || k == K_OBSIDIAN || k == K_SLIME || k == K_NOTE;
}
// PushReaction: 0 normal, 2 destroy, 3 block.
G3_FN int g3_push_reaction(unsigned short c) {
  int k = KIND(c);
  if (k == K_OBSIDIAN || k == K_PISTON || k == K_STICKY || k == K_HEAD || k == K_MOVING) return 3;
  return k == K_REPEATER ? 2 : 0;
}
G3_FN int g3_rigid_up(unsigned short c) {
  int k = KIND(c);
  if (k == K_AIR || k == K_HONEY || k == K_REPEATER || k == K_MOVING) return 0;
  if (k == K_PISTON || k == K_STICKY) return !BIT(c, 8) || FACE(c) == D_DOWN;
  if (k == K_HEAD) return FACE(c) == D_UP;
  if (k == K_TRAPDOOR) return BIT(c, 10) && !BIT(c, 9);
  return 1;
}
G3_FN int g3_instrument(unsigned short c) {
  int k = KIND(c);
  if (k == K_GLASS) return 4;
  if (k == K_NOTE) return 2;
  return (k >= K_STONE && k <= K_QUARTZ) || k == K_OBSIDIAN || k == K_OBSERVER ? 1 : 0;
}
G3_FN int g3_sticky_block(unsigned short c) { return KIND(c) == K_SLIME || KIND(c) == K_HONEY; }
G3_FN int g3_is_piston(unsigned short c) { return KIND(c) == K_PISTON || KIND(c) == K_STICKY; }

// ---- cells ----------------------------------------------------------------------------------
#define AT(L, i) ((L)->c[i])
G3_FN void g3_coords(int i, int *x, int *y, int *z) {
  *x = i % G3_DX; *z = (i / G3_DX) % G3_DZ; *y = i / G3_DXZ;
}
G3_FN int g3_inside(const g3_case *C, int i) {
  int x, y, z;
  g3_coords(i, &x, &y, &z);
  return x >= C->lo[0] && x <= C->hi[0] && y >= C->lo[1] && y <= C->hi[1] && z >= C->lo[2] && z <= C->hi[2];
}
G3_FN void g3_write(g3_level *L, int i, unsigned short v) {
  if (L->ndirty < G3_MAXDIRTY) L->dirty[L->ndirty++] = (unsigned short)i;
  else L->ndirty = G3_MAXDIRTY + 1;  // reset copies the whole box
  AT(L, i) = v;
}

// ---- scheduled ticks ------------------------------------------------------------------------
G3_FN int g3_has_scheduled(const g3_level *L, int cell, int blk) {
  for (int i = 0; i < L->nst; i++) if (L->st[i].cell == cell && L->st[i].blk == blk) return 1;
  return 0;
}
G3_FN void g3_schedule(g3_level *L, int cell, int blk, int delay, int prio) {
  int sub = L->sub++;
  if (g3_has_scheduled(L, cell, blk)) return;
  if (L->nst >= G3_MAXST) { g3_flag(L, F_OVERFLOW); return; }
  g3_st *s = &L->st[L->nst++];
  s->trig = L->t + delay; s->sub = sub; s->cell = (unsigned short)cell; s->prio = (signed char)prio; s->blk = (unsigned char)blk;
}
G3_FN int g3_will_tick_this_tick(const g3_level *L, int cell, int blk) {
  for (int i = 0; i < L->nrun; i++) if (!L->run_done[i] && L->run[i].cell == cell && L->run[i].blk == blk) return 1;
  return 0;
}

// ---- block entities (moving pistons) and their tickers ---------------------------------------
G3_FN int g3_be_at(const g3_level *L, int pos) {
  unsigned short c = AT(L, pos);
  if (KIND(c) != K_MOVING) return -1;
  int s = MOV_SLOT(c);
  if (s == G3_NOBE || L->be[s].removed) return -1;
  return s;
}
G3_FN void g3_be_release(g3_level *L, int s) {
  if (s < 0 || !L->be[s].used || !L->be[s].removed || L->be[s].refs) return;
  L->be[s].used = 0;
  L->freel[L->nfree++] = (unsigned char)s;
}
G3_FN g3_tk *g3_ticker_at(g3_level *L, int pos) {
  for (int i = 0; i < L->ntk; i++) if (L->tk[i].mapped && L->tk[i].cell == pos) return &L->tk[i];
  for (int i = 0; i < L->npend; i++) if (L->pend[i].mapped && L->pend[i].cell == pos) return &L->pend[i];
  return 0;
}
G3_FN void g3_unbind(g3_level *L, g3_tk *w) {
  int s = w->bound;
  w->bound = -1;
  if (s >= 0) { L->be[s].refs--; g3_be_release(L, s); }
}
G3_FN void g3_bind(g3_level *L, g3_tk *w, int s) {
  int old = w->bound;
  w->bound = (signed char)s;
  L->be[s].refs++;
  if (old >= 0) { L->be[old].refs--; g3_be_release(L, old); }
}
// LevelChunk.updateBlockEntityTicker: a position with a ticker keeps its slot in the list.
G3_BIG void g3_update_ticker(g3_level *L, int s) {
  int pos = L->be[s].cell;
  g3_tk *w = g3_ticker_at(L, pos);
  if (w) { g3_bind(L, w, s); return; }
  g3_tk *list = L->ticking ? L->pend : L->tk;
  int *n = L->ticking ? &L->npend : &L->ntk;
  if (*n >= G3_MAXTK) { g3_flag(L, F_OVERFLOW); return; }
  w = &list[(*n)++];
  w->cell = (unsigned short)pos; w->mapped = 1; w->bound = -1;
  g3_bind(L, w, s);
}
// LevelChunk.removeBlockEntity.
G3_BIG void g3_remove_be(g3_level *L, int pos) {
  unsigned short c = AT(L, pos);
  if (KIND(c) == K_MOVING && MOV_SLOT(c) != G3_NOBE) {
    int s = MOV_SLOT(c);
    AT(L, pos) = (unsigned short)(c | G3_NOBE << 9);
    L->be[s].removed = 1;
    g3_be_release(L, s);
  }
  g3_tk *w = g3_ticker_at(L, pos);
  if (w) { w->mapped = 0; g3_unbind(L, w); }
}
// Level.setBlockEntity with a new PistonMovingBlockEntity (newMovingBlockEntity).
G3_BIG void g3_new_moving(g3_level *L, int pos, unsigned short moved, int dir, int ext, int src) {
  if (!L->nfree) { g3_flag(L, F_OVERFLOW); return; }
  int s = L->freel[--L->nfree];
  g3_be *e = &L->be[s];
  e->cell = (unsigned short)pos; e->moved = moved; e->dir = (unsigned char)dir; e->ext = (unsigned char)ext;
  e->src = (unsigned char)src; e->prog = 0; e->prog_o = 0; e->last = 0; e->removed = 0; e->used = 1; e->refs = 0;
  unsigned short c = AT(L, pos);
  if (KIND(c) == K_MOVING) {  // LevelChunk.setBlockEntity; otherwise the game logs a warning
    int prev = MOV_SLOT(c);
    AT(L, pos) = (unsigned short)((c & 0x1FF) | s << 9);
    if (prev != G3_NOBE && prev != s) { L->be[prev].removed = 1; g3_be_release(L, prev); }
  }
  g3_update_ticker(L, s);
}

// ---- the neighbour updater ------------------------------------------------------------------
G3_BIG void g3_run_updates(g3_level *L, const g3_case *C);
G3_FN void g3_add(g3_level *L, const g3_case *C, g3_upd u) {
  int running = L->ucount > 0;
  L->ucount++;
  if (running) {
    if (L->nadded >= G3_MAXU) g3_flag(L, F_OVERFLOW); else L->added[L->nadded++] = u;
  } else {
    if (L->nstack >= G3_MAXU) g3_flag(L, F_OVERFLOW); else L->stack[L->nstack++] = u;
    g3_run_updates(L, C);
  }
}
G3_FN void g3_shape_changed(g3_level *L, const g3_case *C, int dir, int pos, int npos, unsigned short nstate, int fl, int limit) {
  g3_upd u; u.type = 0; u.dir = (unsigned char)dir; u.idx = 0; u.pad = 0; u.pos = (unsigned short)pos;
  u.npos = (unsigned short)npos; u.nstate = nstate; u.flags = (short)fl; u.limit = (short)limit;
  g3_add(L, C, u);
}
G3_FN void g3_neighbor_changed_at(g3_level *L, const g3_case *C, int pos) {
  g3_upd u; u.type = 1; u.dir = 0; u.idx = 0; u.pad = 0; u.pos = (unsigned short)pos; u.npos = 0; u.nstate = 0; u.flags = 0; u.limit = 0;
  g3_add(L, C, u);
}
// updateNeighborsAt, or ...ExceptFromFacing with skip >= 0.
G3_FN void g3_update_neighbors(g3_level *L, const g3_case *C, int pos, int skip) {
  g3_upd u; u.type = 2; u.dir = (unsigned char)(skip < 0 ? 7 : skip); u.idx = (unsigned char)(g3_update_order(0) == skip ? 1 : 0);
  u.pad = 0; u.pos = (unsigned short)pos; u.npos = 0; u.nstate = 0; u.flags = 0; u.limit = 0;
  g3_add(L, C, u);
}
G3_FN void g3_update_neighbour_shapes(g3_level *L, const g3_case *C, unsigned short state, int pos, int fl, int limit) {
  for (int i = 0; i < 6; i++) {
    int d = g3_shape_order(i);
    g3_shape_changed(L, C, g3_opp(d), pos + g3_step(d), pos, state, fl, limit);
  }
}

// ---- signals (SignalGetter) -----------------------------------------------------------------
G3_FN int g3_direct_signal(unsigned short c, int d) {
  int k = KIND(c);
  return ((k == K_OBSERVER || k == K_REPEATER) && FACE(c) == d && BIT(c, 8)) ? 15 : 0;
}
G3_FN int g3_signal(const g3_level *L, int pos, int d) {
  unsigned short c = AT(L, pos);
  int s = KIND(c) == K_RBLOCK ? 15 : g3_direct_signal(c, d);
  if (s < 15 && g3_conductor(c)) {
    // getDirectSignalTo: D, U, N, S, W, E
    for (int e = 0; e < 6 && s < 15; e++) {
      int t = g3_direct_signal(AT(L, pos + g3_step(e)), e);
      if (t > s) s = t;
    }
  }
  return s;
}
G3_FN int g3_has_neighbor_signal(const g3_level *L, int pos) {
  for (int d = 0; d < 6; d++) if (g3_signal(L, pos + g3_step(d), d) > 0) return 1;
  return 0;
}
// PistonBaseBlock.getNeighborSignal, quasi-connectivity included.
G3_FN int g3_piston_signal(const g3_level *L, int pos, int push) {
  for (int d = 0; d < 6; d++) if (d != push && g3_signal(L, pos + g3_step(d), d) > 0) return 1;
  if (g3_signal(L, pos, D_DOWN) > 0) return 1;
  int above = pos + g3_step(D_UP);
  for (int d = 0; d < 6; d++) if (d != D_DOWN && g3_signal(L, above + g3_step(d), d) > 0) return 1;
  return 0;
}

// ---- Level.setBlock -------------------------------------------------------------------------
G3_BIG int g3_set_block(g3_level *L, const g3_case *C, int pos, unsigned short st, int fl, int limit);
G3_BIG void g3_affect_after_removal(g3_level *L, const g3_case *C, unsigned short old, int pos, int moved);
G3_BIG void g3_on_place(g3_level *L, const g3_case *C, unsigned short st, int pos, unsigned short old);
G3_BIG void g3_final_tick(g3_level *L, const g3_case *C, int s);

G3_BIG int g3_set_block(g3_level *L, const g3_case *C, int pos, unsigned short st, int fl, int limit) {
  unsigned short old = AT(L, pos);
  if (CANON(old) == CANON(st)) return 0;
  if (!g3_inside(C, pos)) { g3_flag(L, F_OUTSIDE); return 0; }
  int moving_old = KIND(old) == K_MOVING, moving_new = KIND(st) == K_MOVING;
  unsigned short nv = moving_new ? (unsigned short)((st & 0x1FF) | (moving_old ? (old & 0xFE00) : G3_NOBE << 9)) : st;
  g3_write(L, pos, nv);
  int changed = KIND(old) != KIND(st), moved = fl & 64;
  if (changed && moving_old) {
    if (!(fl & 256) && MOV_SLOT(old) != G3_NOBE && !L->be[MOV_SLOT(old)].removed) g3_final_tick(L, C, MOV_SLOT(old));
    // removeBlockEntity, with the map entry the old state held
    int s = MOV_SLOT(old);
    if (KIND(AT(L, pos)) == K_MOVING) AT(L, pos) = (unsigned short)(AT(L, pos) | G3_NOBE << 9);
    if (s != G3_NOBE) { L->be[s].removed = 1; g3_be_release(L, s); }
    g3_tk *w = g3_ticker_at(L, pos);
    if (w) { w->mapped = 0; g3_unbind(L, w); }
  }
  if (changed && ((fl & 1) || moved)) g3_affect_after_removal(L, C, old, pos, moved != 0);
  if (KIND(AT(L, pos)) != KIND(st)) return 0;
  if (!(fl & 512)) g3_on_place(L, C, st, pos, old);
  if (CANON(AT(L, pos)) == CANON(st)) {
    if (fl & 1) g3_update_neighbors(L, C, pos, -1);
    if (!(fl & 16) && limit > 0) g3_update_neighbour_shapes(L, C, st, pos, fl & ~33, limit - 1);
  }
  return 1;
}
G3_FN int g3_destroy_block(g3_level *L, const g3_case *C, int pos, int limit) {
  if (KIND(AT(L, pos)) == K_AIR) return 0;
  return g3_set_block(L, C, pos, K_AIR, 3, limit);
}
G3_FN void g3_update_or_destroy(g3_level *L, const g3_case *C, unsigned short old, unsigned short nw, int pos, int fl, int limit) {
  if (CANON(nw) == CANON(old)) return;
  if (KIND(nw) == K_AIR) g3_destroy_block(L, C, pos, limit);
  else g3_set_block(L, C, pos, nw, fl & ~32, limit);
}

// ---- blocks ---------------------------------------------------------------------------------
G3_FN void g3_update_in_front(g3_level *L, const g3_case *C, int pos, unsigned short st) {
  int d = FACE(st), opp = pos + g3_step(g3_opp(d));
  g3_neighbor_changed_at(L, C, opp);
  g3_update_neighbors(L, C, opp, d);
}
G3_FN int g3_head_fits(unsigned short arm, unsigned short base) {
  int want = BIT(arm, 8) ? K_STICKY : K_PISTON;
  return KIND(base) == want && BIT(base, 8) && FACE(base) == FACE(arm);
}
G3_FN int g3_head_survives(const g3_level *L, unsigned short st, int pos) {
  unsigned short base = AT(L, pos - g3_step(FACE(st)));
  return g3_head_fits(st, base) || (KIND(base) == K_MOVING && FACE(base) == FACE(st));
}
// A repeater's support: isFaceSturdy(UP, RIGID) of the block below.
G3_FN int g3_repeater_support(g3_level *L, unsigned short below) {
  if (KIND(below) == K_MOVING) { g3_flag(L, F_MOVING_SUPPORT); return 1; }
  return g3_rigid_up(below);
}
G3_FN int g3_repeater_locked(const g3_level *L, int pos, unsigned short st) {
  int cw = g3_clockwise(FACE(st));
  int a = pos + g3_step(cw), b = pos + g3_step(g3_opp(cw));
  unsigned short sa = AT(L, a), sb = AT(L, b);
  return (KIND(sa) == K_REPEATER && g3_direct_signal(sa, cw) > 0) || (KIND(sb) == K_REPEATER && g3_direct_signal(sb, g3_opp(cw)) > 0);
}
G3_FN int g3_repeater_input(const g3_level *L, int pos, unsigned short st) {
  int d = FACE(st);
  return g3_signal(L, pos + g3_step(d), d) > 0;
}
G3_FN int g3_repeater_delay(unsigned short st) { return ((((st) >> 10) & 3) + 1) * 2; }

G3_BIG void g3_check_if_extend(g3_level *L, const g3_case *C, int pos, unsigned short st);

G3_FN unsigned short g3_update_shape(g3_level *L, unsigned short st, int pos, int d, unsigned short nstate) {
  switch (KIND(st)) {
  case K_HEAD:
    return (g3_opp(d) == FACE(st) && !g3_head_survives(L, st, pos)) ? (unsigned short)K_AIR : st;
  case K_REPEATER:
    if (d == D_DOWN && !g3_repeater_support(L, nstate)) return K_AIR;
    if (g3_axis(d) != g3_axis(FACE(st))) return SETBIT(st, 9, g3_repeater_locked(L, pos, st));
    return st;
  case K_OBSERVER:
    if (FACE(st) == d && !BIT(st, 8) && !g3_has_scheduled(L, pos, K_OBSERVER)) g3_schedule(L, pos, K_OBSERVER, 2, PR_NORMAL);
    return st;
  case K_NOTE:
    if (d == D_UP || d == D_DOWN)
      return (unsigned short)((st & ~(31u << 9)) | (unsigned)g3_instrument(AT(L, pos + g3_step(D_DOWN))) << 9);
    return st;
  default:
    return st;
  }
}
G3_FN unsigned short g3_from_neighbour_shapes(g3_level *L, unsigned short st, int pos) {
  for (int i = 0; i < 6; i++) {
    int d = g3_shape_order(i);
    st = g3_update_shape(L, st, pos, d, AT(L, pos + g3_step(d)));
  }
  return st;
}

G3_BIG void g3_neighbor_changed(g3_level *L, const g3_case *C, unsigned short st, int pos) {
  switch (KIND(st)) {
  case K_PISTON: case K_STICKY:
    g3_check_if_extend(L, C, pos, st);
    return;
  case K_HEAD:
    if (g3_head_survives(L, st, pos)) g3_neighbor_changed_at(L, C, pos - g3_step(FACE(st)));
    return;
  case K_REPEATER: {
    if (!g3_repeater_support(L, AT(L, pos + g3_step(D_DOWN)))) {
      g3_set_block(L, C, pos, K_AIR, 3, 512);
      for (int d = 0; d < 6; d++) g3_update_neighbors(L, C, pos + g3_step(d), -1);
      return;
    }
    if (g3_repeater_locked(L, pos, st)) return;
    int on = BIT(st, 8), should = g3_repeater_input(L, pos, st);
    if (on != should && !g3_will_tick_this_tick(L, pos, K_REPEATER)) {
      int od = g3_opp(FACE(st));
      unsigned short o = AT(L, pos + g3_step(od));
      int prio = (KIND(o) == K_REPEATER && FACE(o) != od) ? PR_EXTREMELY_HIGH : on ? PR_VERY_HIGH : PR_HIGH;
      g3_schedule(L, pos, K_REPEATER, g3_repeater_delay(st), prio);
    }
    return;
  }
  case K_TRAPDOOR: {
    int sig = g3_has_neighbor_signal(L, pos);
    if (sig != BIT(st, 8)) {
      unsigned short s = st;
      if (BIT(s, 9) != sig) s = SETBIT(s, 9, sig);
      g3_set_block(L, C, pos, SETBIT(s, 8, sig), 2, 512);
    }
    return;
  }
  case K_NOTE: {
    int sig = g3_has_neighbor_signal(L, pos);
    if (sig != BIT(st, 8)) g3_set_block(L, C, pos, SETBIT(st, 8, sig), 3, 512);
    return;
  }
  default:
    return;
  }
}

G3_BIG void g3_affect_after_removal(g3_level *L, const g3_case *C, unsigned short old, int pos, int moved) {
  switch (KIND(old)) {
  case K_HEAD: {
    int base = pos - g3_step(FACE(old));
    if (g3_head_fits(old, AT(L, base))) g3_destroy_block(L, C, base, 512);
    return;
  }
  case K_REPEATER:
    if (!moved) g3_update_in_front(L, C, pos, old);
    return;
  case K_OBSERVER:
    if (BIT(old, 8) && g3_has_scheduled(L, pos, K_OBSERVER)) g3_update_in_front(L, C, pos, SETBIT(old, 8, 0));
    return;
  default:
    return;
  }
}

G3_BIG void g3_on_place(g3_level *L, const g3_case *C, unsigned short st, int pos, unsigned short old) {
  switch (KIND(st)) {
  case K_PISTON: case K_STICKY:
    if (KIND(old) != KIND(st)) g3_check_if_extend(L, C, pos, st);
    return;
  case K_REPEATER:
    g3_update_in_front(L, C, pos, st);
    return;
  case K_OBSERVER:
    if (KIND(old) != K_OBSERVER && BIT(st, 8) && !g3_has_scheduled(L, pos, K_OBSERVER)) {
      unsigned short ns = SETBIT(st, 8, 0);
      g3_set_block(L, C, pos, ns, 18, 512);
      g3_update_in_front(L, C, pos, ns);
    }
    return;
  default:
    return;
  }
}

// ---- pistons --------------------------------------------------------------------------------
// PistonBaseBlock.isPushable (the world's height limits are far from any box).
G3_FN int g3_pushable(unsigned short c, int dir, int allow_destroy, int conn) {
  int k = KIND(c);
  if (k == K_AIR) return 1;
  if (k == K_PISTON || k == K_STICKY) return !BIT(c, 8);
  int pr = g3_push_reaction(c);
  if (pr == 3) return 0;
  if (pr == 2) return allow_destroy;
  if (pr == 1) return dir == conn;
  return 1;
}
G3_FN int g3_can_stick(unsigned short a, unsigned short b) {
  if (KIND(a) == K_HONEY && KIND(b) == K_SLIME) return 0;
  if (KIND(a) == K_SLIME && KIND(b) == K_HONEY) return 0;
  return g3_sticky_block(a) || g3_sticky_block(b);
}

typedef struct { int ppos, push, pdir, n, nd; unsigned short list[13], destroy[13]; } g3_res;

G3_FN int g3_res_index(const g3_res *r, int pos) {
  for (int i = 0; i < r->n; i++) if (r->list[i] == pos) return i;
  return -1;
}
G3_BIG int g3_add_line(g3_res *r, const g3_level *L, int start, int dir);
G3_FN int g3_branch(g3_res *r, const g3_level *L, int from) {
  unsigned short fs = AT(L, from);
  for (int d = 0; d < 6; d++) {
    if (g3_axis(d) == g3_axis(r->push)) continue;
    int np = from + g3_step(d);
    if (g3_can_stick(AT(L, np), fs) && !g3_add_line(r, L, np, d)) return 0;
  }
  return 1;
}
G3_BIG int g3_add_line(g3_res *r, const g3_level *L, int start, int dir) {
  unsigned short next = AT(L, start);
  if (KIND(next) == K_AIR) return 1;
  if (!g3_pushable(next, r->push, 0, dir)) return 1;
  if (start == r->ppos) return 1;
  if (g3_res_index(r, start) >= 0) return 1;
  int s = g3_step(r->push), cnt = 1;
  if (cnt + r->n > 12) return 0;
  while (g3_sticky_block(next)) {
    int pos = start - s * cnt;
    unsigned short prev = next;
    next = AT(L, pos);
    if (KIND(next) == K_AIR || !g3_can_stick(prev, next) || !g3_pushable(next, r->push, 0, g3_opp(r->push)) || pos == r->ppos) break;
    if (++cnt + r->n > 12) return 0;
  }
  int added = 0;
  for (int i = cnt - 1; i >= 0; i--) { r->list[r->n++] = (unsigned short)(start - s * i); added++; }
  for (int i = 1;; i++) {
    int pos = start + s * i, coll = g3_res_index(r, pos);
    if (coll >= 0) {
      unsigned short tmp[13];
      int m = 0, n = r->n;
      for (int j = 0; j < coll; j++) tmp[m++] = r->list[j];
      for (int j = n - added; j < n; j++) tmp[m++] = r->list[j];
      for (int j = coll; j < n - added; j++) tmp[m++] = r->list[j];
      for (int j = 0; j < n; j++) r->list[j] = tmp[j];
      for (int j = 0; j <= coll + added; j++)
        if (g3_sticky_block(AT(L, r->list[j])) && !g3_branch(r, L, r->list[j])) return 0;
      return 1;
    }
    next = AT(L, pos);
    if (KIND(next) == K_AIR) return 1;
    if (!g3_pushable(next, r->push, 1, r->push) || pos == r->ppos) return 0;
    if (g3_push_reaction(next) == 2) {
      if (r->nd >= 13) return 0;
      r->destroy[r->nd++] = (unsigned short)pos;
      return 1;
    }
    if (r->n >= 12) return 0;
    r->list[r->n++] = (unsigned short)pos;
    added++;
  }
}
G3_BIG int g3_resolve(g3_res *r, const g3_level *L, int ppos, int dir, int extending) {
  r->ppos = ppos; r->pdir = dir; r->n = 0; r->nd = 0;
  r->push = extending ? dir : g3_opp(dir);
  int start = extending ? ppos + g3_step(dir) : ppos + 2 * g3_step(dir);
  unsigned short next = AT(L, start);
  if (!g3_pushable(next, r->push, 0, dir)) {
    if (extending && g3_push_reaction(next) == 2) { r->destroy[r->nd++] = (unsigned short)start; return 1; }
    return 0;
  }
  if (!g3_add_line(r, L, start, r->push)) return 0;
  for (int i = 0; i < r->n; i++)
    if (g3_sticky_block(AT(L, r->list[i])) && !g3_branch(r, L, r->list[i])) return 0;
  return 1;
}

G3_FN void g3_block_event(g3_level *L, int pos, int blk, int a, int b) {
  for (int i = 0; i < L->nev; i++) {
    const g3_ev *e = &L->ev[(L->ev_head + i) % G3_MAXEV];
    if (e->cell == pos && e->blk == blk && e->a == a && e->b == b) return;
  }
  if (L->nev >= G3_MAXEV) { g3_flag(L, F_OVERFLOW); return; }
  g3_ev *e = &L->ev[(L->ev_head + L->nev++) % G3_MAXEV];
  e->cell = (unsigned short)pos; e->blk = (unsigned char)blk; e->a = (unsigned char)a; e->b = (unsigned char)b;
}

G3_BIG void g3_check_if_extend(g3_level *L, const g3_case *C, int pos, unsigned short st) {
  int dir = FACE(st), extend = g3_piston_signal(L, pos, dir);
  if (extend && !BIT(st, 8)) {
    g3_res r;
    if (g3_resolve(&r, L, pos, dir, 1)) g3_block_event(L, pos, KIND(st), 0, dir);
  } else if (!extend && BIT(st, 8)) {
    int two = pos + 2 * g3_step(dir), ev = 1;
    unsigned short p = AT(L, two);
    if (KIND(p) == K_MOVING && FACE(p) == dir) {
      int s = g3_be_at(L, two);
      if (s >= 0 && L->be[s].ext && (L->be[s].prog_o < 1 || L->t == L->be[s].last || L->handling)) ev = 2;
    }
    g3_block_event(L, pos, KIND(st), ev, dir);
  }
}

// Java's HashMap<BlockPos, BlockState> iteration order for up to 12 keys (table of 16).
G3_FN int g3_bucket(const g3_case *C, int i) {
  int x, y, z;
  g3_coords(i, &x, &y, &z);
  unsigned int h = (unsigned int)((C->ay + y) + (C->az + z) * 31) * 31u + (unsigned int)(C->ax + x);
  h ^= h >> 16;
  return (int)(h & 15);
}

G3_BIG int g3_move_blocks(g3_level *L, const g3_case *C, int ppos, int dir, int extending, int sticky) {
  int arm = ppos + g3_step(dir);
  if (!extending && KIND(AT(L, arm)) == K_HEAD) g3_set_block(L, C, arm, K_AIR, 276, 512);
  g3_res r;
  if (!g3_resolve(&r, L, ppos, dir, extending)) return 0;
  int n = r.n, push = extending ? dir : g3_opp(dir), ps = g3_step(push);
  unsigned short shapes[13], gone[13];
  unsigned char vac[13];  // still in deleteAfterMove
  int bins[16];
  for (int b = 0; b < 16; b++) bins[b] = 0;
  for (int i = 0; i < n; i++) {
    shapes[i] = AT(L, r.list[i]);
    vac[i] = 1;
    if (++bins[g3_bucket(C, r.list[i])] >= 9) g3_flag(L, F_HASH_BIN);
  }
  for (int j = r.nd - 1; j >= 0; j--) { gone[j] = AT(L, r.destroy[j]); g3_set_block(L, C, r.destroy[j], K_AIR, 18, 512); }
  for (int i = n - 1; i >= 0; i--) {
    int p = r.list[i] + ps;
    for (int j = 0; j < n; j++) if (r.list[j] == p) vac[j] = 0;
    unsigned short actual = (unsigned short)(K_MOVING | dir << 5);
    g3_set_block(L, C, p, actual, 324, 512);
    g3_new_moving(L, p, shapes[i], dir, extending, 0);
  }
  if (extending) {
    for (int j = 0; j < n; j++) if (r.list[j] == arm) vac[j] = 0;
    unsigned short head = (unsigned short)(K_HEAD | dir << 5 | (sticky ? 1 : 0) << 8);
    unsigned short moving = (unsigned short)(K_MOVING | dir << 5 | (sticky ? 1 : 0) << 8);
    g3_set_block(L, C, arm, moving, 324, 512);
    g3_new_moving(L, arm, head, dir, 1, 1);
  }
  for (int b = 0; b < 16; b++)
    for (int j = 0; j < n; j++)
      if (vac[j] && g3_bucket(C, r.list[j]) == b) g3_set_block(L, C, r.list[j], K_AIR, 82, 512);
  for (int b = 0; b < 16; b++)
    for (int j = 0; j < n; j++)
      if (vac[j] && g3_bucket(C, r.list[j]) == b) g3_update_neighbour_shapes(L, C, K_AIR, r.list[j], 2, 512);
  for (int j = r.nd - 1; j >= 0; j--) {
    g3_affect_after_removal(L, C, gone[j], r.destroy[j], 0);
    g3_update_neighbors(L, C, r.destroy[j], -1);
  }
  for (int i = n - 1; i >= 0; i--) g3_update_neighbors(L, C, r.list[i], -1);
  if (extending) g3_update_neighbors(L, C, arm, -1);
  return 1;
}

G3_BIG void g3_final_tick(g3_level *L, const g3_case *C, int s) {
  g3_be *e = &L->be[s];
  if (e->prog_o >= 2) return;
  e->prog = 2; e->prog_o = 2;
  int pos = e->cell, src = e->src;
  unsigned short moved = e->moved;
  g3_remove_be(L, pos);
  e->removed = 1;
  g3_be_release(L, s);
  if (KIND(AT(L, pos)) == K_MOVING) {
    unsigned short ns = src ? (unsigned short)K_AIR : g3_from_neighbour_shapes(L, moved, pos);
    g3_set_block(L, C, pos, ns, 3, 512);
    g3_neighbor_changed_at(L, C, pos);
  }
}

G3_BIG void g3_trigger_event(g3_level *L, const g3_case *C, unsigned short st, int pos, int b0, int b1) {
  int dir = FACE(st), sticky = KIND(st) == K_STICKY;
  unsigned short ext_state = SETBIT(st, 8, 1);
  int extend = g3_piston_signal(L, pos, dir);
  if (extend && (b0 == 1 || b0 == 2)) { g3_set_block(L, C, pos, ext_state, 2, 512); return; }
  if (!extend && b0 == 0) return;
  if (b0 == 0) {
    if (!g3_move_blocks(L, C, pos, dir, 1, sticky)) return;
    g3_set_block(L, C, pos, ext_state, 67, 512);
    return;
  }
  int arm = pos + g3_step(dir);
  int s = g3_be_at(L, arm);
  if (s >= 0) g3_final_tick(L, C, s);
  unsigned short moving = (unsigned short)(K_MOVING | dir << 5 | sticky << 8);
  g3_set_block(L, C, pos, moving, 276, 512);
  g3_new_moving(L, pos, (unsigned short)(KIND(st) | (b1 & 7) << 5), dir, 0, 1);
  g3_update_neighbors(L, C, pos, -1);
  g3_update_neighbour_shapes(L, C, moving, pos, 2, 512);
  if (sticky) {
    int two = pos + 2 * g3_step(dir), piece = 0;
    unsigned short ms = AT(L, two);
    if (KIND(ms) == K_MOVING) {
      int t = g3_be_at(L, two);
      if (t >= 0 && L->be[t].dir == dir && L->be[t].ext) { g3_final_tick(L, C, t); piece = 1; }
    }
    if (!piece) {
      if (b0 != 1 || KIND(ms) == K_AIR || !g3_pushable(ms, g3_opp(dir), 0, dir)
          || (g3_push_reaction(ms) != 0 && !g3_is_piston(ms)))
        g3_set_block(L, C, arm, K_AIR, 3, 512);
      else
        g3_move_blocks(L, C, pos, dir, 0, sticky);
    }
  } else {
    g3_set_block(L, C, arm, K_AIR, 3, 512);
  }
}

// PistonMovingBlockEntity.tick, without entities.
G3_BIG void g3_tick_moving(g3_level *L, const g3_case *C, int s) {
  g3_be *e = &L->be[s];
  int pos = e->cell;
  e->last = L->t;
  e->prog_o = e->prog;
  if (e->prog_o >= 2) {
    unsigned short moved = e->moved;
    g3_remove_be(L, pos);
    e->removed = 1;
    g3_be_release(L, s);
    if (KIND(AT(L, pos)) == K_MOVING) {
      unsigned short ns = g3_from_neighbour_shapes(L, moved, pos);
      if (KIND(ns) == K_AIR) {
        g3_set_block(L, C, pos, moved, 340, 512);
        g3_update_or_destroy(L, C, moved, ns, pos, 3, 512);
      } else {
        g3_set_block(L, C, pos, ns, 67, 512);
        g3_neighbor_changed_at(L, C, pos);
      }
    }
  } else {
    e->prog = (unsigned char)(e->prog + 1 > 2 ? 2 : e->prog + 1);
  }
}

// ---- the updater's loop (CollectingNeighborUpdater.runUpdates) ------------------------------
G3_BIG int g3_run_next(g3_level *L, const g3_case *C, int i) {
  g3_upd u = L->stack[i];
  if (u.type == 0) {
    unsigned short cur = AT(L, u.pos);
    unsigned short nw = g3_update_shape(L, cur, u.pos, u.dir, u.nstate);
    g3_update_or_destroy(L, C, cur, nw, u.pos, u.flags, u.limit);
    return 0;
  }
  if (u.type == 1) {
    g3_neighbor_changed(L, C, AT(L, u.pos), u.pos);
    return 0;
  }
  int d = g3_update_order(u.idx), idx = u.idx + 1;
  int np = u.pos + g3_step(d);
  g3_neighbor_changed(L, C, AT(L, np), np);
  if (idx < 6 && g3_update_order(idx) == u.dir) idx++;
  L->stack[i].idx = (unsigned char)idx;
  return idx < 6;
}
G3_BIG void g3_run_updates(g3_level *L, const g3_case *C) {
  while ((L->nstack > 0 || L->nadded > 0) && !L->flags) {
    for (int j = L->nadded - 1; j >= 0; j--) {
      if (L->nstack >= G3_MAXU) { g3_flag(L, F_OVERFLOW); break; }
      L->stack[L->nstack++] = L->added[j];
    }
    L->nadded = 0;
    if (L->flags) break;
    int top = L->nstack - 1;
    while (L->nadded == 0 && !L->flags) {
      if (!g3_run_next(L, C, top)) { L->nstack--; break; }
    }
  }
  L->nstack = 0; L->nadded = 0; L->ucount = 0;
}

// ---- the level tick (ServerLevel.tick) --------------------------------------------------------
G3_BIG void g3_tick_block(g3_level *L, const g3_case *C, unsigned short st, int pos) {
  if (KIND(st) == K_OBSERVER) {
    if (BIT(st, 8)) g3_set_block(L, C, pos, SETBIT(st, 8, 0), 2, 512);
    else { g3_set_block(L, C, pos, SETBIT(st, 8, 1), 2, 512); g3_schedule(L, pos, K_OBSERVER, 2, PR_NORMAL); }
    g3_update_in_front(L, C, pos, st);
    return;
  }
  // repeater
  if (g3_repeater_locked(L, pos, st)) return;
  int on = BIT(st, 8), should = g3_repeater_input(L, pos, st);
  if (on && !should) g3_set_block(L, C, pos, SETBIT(st, 8, 0), 2, 512);
  else if (!on) {
    g3_set_block(L, C, pos, SETBIT(st, 8, 1), 2, 512);
    if (!should) g3_schedule(L, pos, K_REPEATER, g3_repeater_delay(st), PR_VERY_HIGH);
  }
}

G3_BIG void g3_tick(g3_level *L, const g3_case *C) {
  L->handling = 1;
  L->t++;
  // collect the due ticks, by (priority, sub)
  int m = 0;
  for (int i = 0; i < L->nst; i++) {
    if (L->st[i].trig < L->t) g3_flag(L, F_OVERDUE);
    if (L->st[i].trig == L->t) {
      g3_st s = L->st[i];
      int j = m++;
      while (j > 0 && (L->run[j - 1].prio > s.prio || (L->run[j - 1].prio == s.prio && L->run[j - 1].sub > s.sub))) {
        L->run[j] = L->run[j - 1];
        j--;
      }
      L->run[j] = s;
    } else {
      L->st[i - m] = L->st[i];
    }
  }
  L->nst -= m;
  L->nrun = m;
  for (int j = 0; j < m; j++) L->run_done[j] = 0;
  for (int j = 0; j < m && !L->flags; j++) {
    L->run_done[j] = 1;
    unsigned short st = AT(L, L->run[j].cell);
    if (KIND(st) == L->run[j].blk) g3_tick_block(L, C, st, L->run[j].cell);
  }
  L->nrun = 0;
  // block events, in queue order
  while (L->nev > 0 && !L->flags) {
    g3_ev e = L->ev[L->ev_head];
    L->ev_head = (L->ev_head + 1) % G3_MAXEV;
    L->nev--;
    unsigned short st = AT(L, e.cell);
    if (KIND(st) == e.blk) g3_trigger_event(L, C, st, e.cell, e.a, e.b);
  }
  L->handling = 0;
  // block entities
  L->ticking = 1;
  for (int j = 0; j < L->npend; j++) {
    if (L->ntk >= G3_MAXTK) { g3_flag(L, F_OVERFLOW); break; }
    L->tk[L->ntk++] = L->pend[j];
  }
  L->npend = 0;
  int i = 0;
  while (i < L->ntk && !L->flags) {
    g3_tk *w = &L->tk[i];
    if (w->bound < 0 || L->be[w->bound].removed) {
      if (w->bound >= 0) { L->be[w->bound].refs--; g3_be_release(L, w->bound); }
      for (int j = i + 1; j < L->ntk; j++) L->tk[j - 1] = L->tk[j];
      L->ntk--;
      continue;
    }
    int s = w->bound;
    if (KIND(AT(L, L->be[s].cell)) == K_MOVING) g3_tick_moving(L, C, s);
    i++;
  }
  L->ticking = 0;
}

// ---- one candidate --------------------------------------------------------------------------
G3_FN void g3_clear(g3_level *L) {
  L->t = 0; L->sub = 0; L->handling = 0; L->flags = 0; L->flag_frame = -1; L->frame = 0;
  L->nst = 0; L->nrun = 0; L->ev_head = 0; L->nev = 0; L->ntk = 0; L->npend = 0; L->ticking = 0;
  L->ucount = 0; L->nstack = 0; L->nadded = 0;
  L->nfree = G3_MAXBE;
  for (int s = 0; s < G3_MAXBE; s++) { L->freel[s] = (unsigned char)(G3_MAXBE - 1 - s); L->be[s].used = 0; L->be[s].refs = 0; L->be[s].removed = 1; }
}
// The level back to the ground (floor and flush); the whole box the first time (ndirty < 0).
G3_BIG void g3_reset(g3_level *L, const unsigned short *ground) {
  if (L->ndirty < 0 || L->ndirty > G3_MAXDIRTY) for (int i = 0; i < G3_N; i++) AT(L, i) = ground[i];
  else for (int j = 0; j < L->ndirty; j++) AT(L, L->dirty[j]) = ground[L->dirty[j]];
  L->ndirty = 0;
  g3_clear(L);
}
G3_BIG void g3_input(g3_level *L, const g3_case *C, int on) {
  int pos = C->input;
  unsigned short old = AT(L, pos), st = on ? (unsigned short)K_RBLOCK : (unsigned short)K_AIR;
  // BlockInput.place with flags 258, then updateNeighboursOnBlockSet
  st = g3_from_neighbour_shapes(L, st, pos);
  if (!g3_set_block(L, C, pos, st, 258, 512)) return;
  if (KIND(AT(L, pos)) != KIND(old)) g3_affect_after_removal(L, C, old, pos, 0);
  g3_update_neighbors(L, C, pos, -1);
}
// Places the build with the candidate's substitutions (setblock ... strict: raw writes) at frame 0.
G3_BIG void g3_begin(g3_level *L, const g3_case *C, const unsigned short *ground, const g3_cand *k) {
  g3_reset(L, ground);
  L->t = C->flush;
  L->frame = 0;
  for (int i = 0; i < C->ncmd; i++) {
    unsigned short code = C->cmd_code[i];
    for (int j = 0; j < k->k; j++) if (k->cmd[j] == i) code = C->alpha[k->alpha[j]];
    if (code == G3_UNSUPPORTED) { g3_flag(L, F_UNSUPPORTED); break; }
    g3_write(L, C->cmd_cell[i], code);
  }
  L->phase_cycle = 0; L->phase_half = 0; L->phase_tick = -1 - C->settle; L->row = 0; L->result = -1;
}
// The next frame. Returns 0 once the schedule is over (or the run is flagged). Sets *row to the
// doorway row this frame is (a tick of a cycle), else -1.
G3_BIG int g3_advance(g3_level *L, const g3_case *C, int *row) {
  *row = -1;
  if (L->flags || L->phase_cycle >= C->cycles) return 0;
  L->frame++;
  if (L->phase_tick < -1) { g3_tick(L, C); L->phase_tick++; return 1; }
  if (L->phase_tick == -1) { g3_input(L, C, L->phase_half == 0); L->phase_tick = 0; return 1; }
  g3_tick(L, C);
  *row = L->row++;
  if (++L->phase_tick == C->half) {
    L->phase_tick = -1;
    if (++L->phase_half == 2) { L->phase_half = 0; L->phase_cycle++; }
  }
  return 1;
}
// The probe's test of one row: the doorway's blocks against the original door's.
G3_FN int g3_row_differs(const g3_level *L, const g3_case *C, int row) {
  for (int w = 0; w < C->nwatch; w++)
    if (KIND(AT(L, C->watch[w])) != C->ref[row * G3_MAXWATCH + w]) return 1;
  return 0;
}

#define G3_GOLDEN 0x9E3779B97F4A7C15ULL
G3_FN unsigned long long g3_mix(unsigned long long z) {
  z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
  z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
  return z ^ (z >> 31);
}
// The frame hash g3ref computes: every writable cell's code, and a moving piston's block entity.
G3_FN unsigned long long g3_frame_hash(const g3_level *L, const g3_case *C) {
  unsigned long long h = 0x6A09E667F3BCC909ULL;
  for (int y = C->lo[1]; y <= C->hi[1]; y++)
    for (int z = C->lo[2]; z <= C->hi[2]; z++)
      for (int x = C->lo[0]; x <= C->hi[0]; x++) {
        int i = (y * G3_DZ + z) * G3_DX + x;
        unsigned short c = AT(L, i);
        if (!c) continue;
        h = g3_mix(h ^ ((unsigned long long)CANON(c) | (unsigned long long)i << 16));
        if (KIND(c) == K_MOVING) {
          int s = g3_be_at(L, i);
          if (s >= 0) {
            const g3_be *e = &L->be[s];
            unsigned long long v = (unsigned long long)CANON(e->moved) | (unsigned long long)e->ext << 16 | (unsigned long long)e->src << 17
                                   | (unsigned long long)e->prog << 18 | (unsigned long long)e->prog_o << 20 | (unsigned long long)e->dir << 22;
            h = g3_mix(h ^ v ^ 1ULL << 63);
          }
        }
      }
  return h;
}

// The probe's outcome of one candidate: -1 works, else the first row that differs; -2 flagged first.
// 16-byte result: final-state hash, outcome, flags, flag frame, frames run.
typedef struct { unsigned long long hash; short outcome; unsigned short flags; short flag_frame; unsigned short frames; } g3_out;
G3_FN void g3_probe_one(g3_level *L, const g3_case *C, const unsigned short *ground, const g3_cand *k, g3_out *o) {
  g3_begin(L, C, ground, k);
  int row, outcome = -1;
  while (g3_advance(L, C, &row)) {
    if (row >= 0 && !L->flags && g3_row_differs(L, C, row)) { outcome = row; break; }
  }
  if (L->flags) outcome = -2;
  o->outcome = (short)outcome;
  o->flags = (unsigned short)L->flags;
  o->flag_frame = (short)L->flag_frame;
  o->frames = (unsigned short)L->frame;
  o->hash = g3_frame_hash(L, C);
}
G3_FN unsigned long long g3_check(const g3_out *o, unsigned long long id) {
  return g3_mix(o->hash ^ id * G3_GOLDEN ^ (unsigned long long)(unsigned short)o->outcome << 32 ^ (unsigned long long)o->flags << 48 ^ o->frames);
}
