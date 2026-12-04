// G3: the 26.3 server's tick on a dense 3D box, for a probe case (scripts/probe) of a door built
// from plain blocks, redstone blocks, pistons and sticky pistons (slime, honey, spit, 0-tick),
// observers, repeaters, comparators, redstone dust, torches, lamps, targets, levers, buttons, note
// blocks and iron trapdoors. Shared verbatim by the CUDA kernel (g3_gpu.py, NVRTC) and the CPU twin
// (g3_twin.c). redsim is the judge (redsim/src/bin/g3ref.rs).
//
// Ported from redsim, which is ported from the server: Level.setBlock and LevelChunk.setBlockState
// with their flags, CollectingNeighborUpdater (shape and neighbour updates in the game's depth-first
// order), LevelTicks (due ticks by priority, then by the order they were scheduled; one per block
// and position; willTickThisTick), block events in queue order (an equal pending event is not
// queued twice), block-entity tickers in list order (a moving block lands in the tick two after its
// move starts), PistonBaseBlock and PistonStructureResolver whole, with moveBlocks' vacated cells in
// java.util.HashMap order of their absolute BlockPos. Dust is the legacy evaluator
// (DefaultRedstoneWireEvaluator) with its java.util.HashSet of seven positions in the same order;
// torches keep the level's list of recent toggles for burnout.
//
// Not followed, so flagged (the candidate is run again on redsim; nothing is guessed):
//   - a block state G3 has no code for
//   - a write outside the box's writable part, or any queue past its capacity
//   - a face of a moving piston whose moved block has a collision shape redsim does not list
//   - a bin of nine in the vacated-cell HashMap (Java resizes it)
// Note-block block events only play a sound, and no game event has a listener, so neither is kept.
//
// Cell code (u16): bits 0-4 kind; 5-7 facing (Direction.get3DDataValue: down, up, north, south,
// west, east); kind-specific bits from 8:
//   note block: 8 powered, 9-13 instrument (redsim's INSTRUMENTS order)
//   observer: 8 powered;  piston, sticky piston: 8 extended
//   piston head: 8 sticky, 9 short;  moving piston: 8 sticky, 9-15 its block-entity slot (127: none)
//   repeater: 8 powered, 9 locked, 10-11 delay - 1;  iron trapdoor: 8 powered, 9 open, 10 top half
//   dust: 5-8 power (no facing), 9-15 north + 3 east + 9 south + 27 west (0 none, 1 side, 2 up)
//   torch, wall torch, lamp: 8 lit;  target: 8-11 power
//   comparator: 8 powered, 9 subtract, 10-13 its block entity's output signal
//   lever, buttons: 8 powered, 9-10 face (floor, wall, ceiling)
//   plain (any other full solid conductor): 8-12 instrument, 13-15 which block of that instrument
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
#ifndef G3_MAXST
#define G3_MAXST 96
#endif
#ifndef G3_MAXEV
#define G3_MAXEV 32
#endif
#ifndef G3_MAXBE
#define G3_MAXBE 96
#endif
#define G3_NOBE 127
#if G3_MAXBE >= G3_NOBE
#error "block-entity slots are bytes, and G3_NOBE marks none"
#endif
#ifndef G3_MAXTK
#define G3_MAXTK 128
#endif
#ifndef G3_MAXU
#define G3_MAXU 256
#endif
#ifndef G3_MAXTOG
#define G3_MAXTOG 32
#endif
#ifndef G3_MAXDIRTY
#define G3_MAXDIRTY 1024
#endif
#define G3_MAXCMD 128
#define G3_MAXWATCH 16
#define G3_MAXALPHA 96
#define G3_MAXFRAMES 512
#ifndef G3_MAXK
#define G3_MAXK 4
#endif

enum { K_AIR, K_STONE, K_SANDSTONE, K_CONCRETE, K_QUARTZ, K_GLASS, K_OBSIDIAN, K_SLIME, K_HONEY, K_RBLOCK,
       K_NOTE, K_OBSERVER, K_PISTON, K_STICKY, K_HEAD, K_MOVING, K_REPEATER, K_TRAPDOOR, K_WIRE, K_TORCH,
       K_WTORCH, K_COMPARATOR, K_LAMP, K_TARGET, K_LEVER, K_BUTTON, K_WBUTTON, K_PLAIN, K_COUNT };
#define K_BARRIER 31  // only between the two writes of a clone onto itself
enum { D_DOWN, D_UP, D_NORTH, D_SOUTH, D_WEST, D_EAST };
enum { PR_EXTREMELY_HIGH = -3, PR_VERY_HIGH = -2, PR_HIGH = -1, PR_NORMAL = 0 };
enum { F_UNSUPPORTED = 1, F_OUTSIDE = 2, F_OVERFLOW = 4, F_MOVING_SHAPE = 8, F_HASH_BIN = 16, F_OVERDUE = 32, F_PENDING = 64 };
enum { S_FULL, S_CENTER, S_RIGID };
#define G3_UNSUPPORTED 0xFFFF

#define KIND(c) ((c) & 31)
#define FACE(c) (((c) >> 5) & 7)
#define BIT(c, n) (((c) >> (n)) & 1)
#define SETBIT(c, n, v) ((unsigned short)(((c) & ~(1u << (n))) | ((unsigned)(v) << (n))))
#define MOV_SLOT(c) (((c) >> 9) & 127)
#define G3_OUT_MASK (15u << 10)
#define CMP_OUT(c) (((c) >> 10) & 15)
// The block state alone: a moving piston's slot and a comparator's output live in block entities.
#define CANON(c) ((unsigned short)(KIND(c) == K_MOVING ? ((c) & 0x1FF) : KIND(c) == K_COMPARATOR ? ((c) & ~G3_OUT_MASK) : (c)))
// The state and its block entity's data, as the frame hash sees a cell.
#define VIEW(c) ((unsigned short)(KIND(c) == K_MOVING ? ((c) & 0x1FF) : (c)))
#define WPOW(c) (((c) >> 5) & 15)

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
// An update: 0 shape (dir, pos, npos, nstate, flags, limit), 1 simple (pos), 2 multi (pos = source, dir = skip, idx),
// 3 full (pos, nstate: the state read when it was queued)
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
  int nosig;                          // Level.shouldSignal is false (dust reading its neighbours)
  int ntog;                           // RedstoneTorchBlock.RECENT_TOGGLES: position and game time
  unsigned short tog_cell[G3_MAXTOG];
  int tog_t[G3_MAXTOG];
  // the run's progress (g3_begin / g3_advance)
  int phase_cycle, phase_half, phase_tick, row, result;
#ifdef G3_TREE
  int touch;                          // the pending cell touched first (F_PENDING)
  unsigned int dbit[(G3_N + 31) / 32];  // the cells in dirty: a cell is listed once, so a snapshot is the list
#endif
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
  return k == K_STONE || k == K_SANDSTONE || k == K_CONCRETE || k == K_QUARTZ || k == K_OBSIDIAN || k == K_SLIME || k == K_NOTE
      || k == K_LAMP || k == K_TARGET || k == K_PLAIN;
}
// PushReaction: 0 normal, 2 destroy, 3 block.
G3_FN int g3_push_reaction(unsigned short c) {
  int k = KIND(c);
  if (k == K_OBSIDIAN || k == K_PISTON || k == K_STICKY || k == K_HEAD || k == K_MOVING) return 3;
  return k == K_REPEATER || (k >= K_WIRE && k <= K_COMPARATOR) || (k >= K_LEVER && k <= K_WBUTTON) ? 2 : 0;
}
G3_FN int g3_source(unsigned short c) {
  int k = KIND(c);
  return k == K_RBLOCK || k == K_OBSERVER || k == K_REPEATER || (k >= K_WIRE && k <= K_COMPARATOR) || (k >= K_TARGET && k <= K_WBUTTON);
}
G3_FN int g3_is_diode(unsigned short c) { return KIND(c) == K_REPEATER || KIND(c) == K_COMPARATOR; }
// Every collision shape here is a full block, but for these (and air, dust, torches, levers, buttons).
G3_FN int g3_full_box(unsigned short c) {
  int k = KIND(c);
  if (k == K_AIR || k == K_HONEY || k == K_HEAD || k == K_MOVING || k == K_REPEATER || k == K_TRAPDOOR || k == K_COMPARATOR) return 0;
  if (k >= K_WIRE && k <= K_WTORCH) return 0;
  if (k >= K_LEVER && k <= K_WBUTTON) return 0;
  if (k == K_PISTON || k == K_STICKY) return !BIT(c, 8);
  return 1;
}
// BlockState.isFaceSturdy(face, support) of a state on its own (a moving piston's: g3_sturdy).
G3_FN int g3_sturdy_static(unsigned short c, int face, int support) {
  int k = KIND(c), f = FACE(c);
  if (g3_full_box(c)) return 1;
  switch (k) {
  case K_HONEY: return support == S_CENTER && face == D_DOWN;
  case K_PISTON: case K_STICKY:  // extended: the base, 12 deep
    if (support != S_CENTER) return face == g3_opp(f);
    return f == D_DOWN ? face == D_UP : face != f;
  case K_HEAD:
    if (face == f) return 1;
    return support == S_CENTER && f < 2 && face == g3_opp(f);
  case K_REPEATER: case K_COMPARATOR: return face == D_DOWN;
  case K_TRAPDOOR:
    if (BIT(c, 9)) return face == g3_opp(f);
    return face == (BIT(c, 10) ? D_UP : D_DOWN);
  default: return 0;
  }
}
G3_FN int g3_instrument(unsigned short c) {
  int k = KIND(c);
  if (k == K_PLAIN) return (c >> 8) & 31;
  if (k == K_GLASS) return 4;
  if (k == K_NOTE) return 2;
  return (k >= K_STONE && k <= K_QUARTZ) || k == K_OBSIDIAN || k == K_OBSERVER ? 1 : 0;
}
G3_FN int g3_sticky_block(unsigned short c) { return KIND(c) == K_SLIME || KIND(c) == K_HONEY; }
G3_FN int g3_is_piston(unsigned short c) { return KIND(c) == K_PISTON || KIND(c) == K_STICKY; }

// ---- cells ----------------------------------------------------------------------------------
// Every read or write of a cell's state goes through AT. RAW is for what is not the game: placing the
// build, resetting, snapshots and frame hashes.
#define RAW(L, i) ((L)->c[i])
#ifdef G3_TREE
// The tree walk (g3_tree.h): a hole not yet given a letter holds G3_PENDING, a code no block has. The
// first access to one, unless a flag came first, stops the run with F_PENDING: what it did next would
// depend on the letter.
#define G3_PENDING 30
G3_FN unsigned short *g3_cell(g3_level *L, int i) {
  if (L->c[i] == G3_PENDING && !L->flags) { L->flags = F_PENDING; L->touch = i; }
  return &L->c[i];
}
#define AT(L, i) (*g3_cell((L), (i)))
#else
#define AT(L, i) RAW(L, i)
#endif
G3_FN void g3_coords(int i, int *x, int *y, int *z) {
  *x = i % G3_DX; *z = (i / G3_DX) % G3_DZ; *y = i / G3_DXZ;
}
G3_FN int g3_inside(const g3_case *C, int i) {
  int x, y, z;
  g3_coords(i, &x, &y, &z);
  return x >= C->lo[0] && x <= C->hi[0] && y >= C->lo[1] && y <= C->hi[1] && z >= C->lo[2] && z <= C->hi[2];
}
G3_FN void g3_write_raw(g3_level *L, int i, unsigned short v) {
#ifdef G3_TREE
  if (!((L->dbit[i >> 5] >> (i & 31)) & 1)) {
    L->dbit[i >> 5] |= 1u << (i & 31);
#endif
  if (L->ndirty < G3_MAXDIRTY) L->dirty[L->ndirty++] = (unsigned short)i;
  else L->ndirty = G3_MAXDIRTY + 1;  // reset copies the whole box
#ifdef G3_TREE
  }
#endif
  RAW(L, i) = v;
}
G3_FN void g3_write(g3_level *L, int i, unsigned short v) {
#ifdef G3_TREE
  (void)g3_cell(L, i);
#endif
  g3_write_raw(L, i, v);
}

// Java's HashMap<BlockPos, BlockState> iteration order (and HashSet) for up to 12 keys (table of 16).
G3_FN int g3_bucket(const g3_case *C, int i) {
  int x, y, z;
  g3_coords(i, &x, &y, &z);
  unsigned int h = (unsigned int)((C->ay + y) + (C->az + z) * 31) * 31u + (unsigned int)(C->ax + x);
  h ^= h >> 16;
  return (int)(h & 15);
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
G3_FN int g3_be_at(g3_level *L, int pos) {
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

// ---- face support, a moving piston's from its block entity (redsim blocks/shape.rs) --------------
// Boxes in 16ths of a block; a moved box may reach outside the cell.
typedef struct { signed char lo[3], hi[3]; } g3_box;
G3_FN int g3_coord(int d) { return d < 2 ? 1 : d < 4 ? 2 : 0; }  // x, y, z index of a direction's axis
G3_FN g3_box g3_faced(int facing, int d0, int d1, int c0, int c1) {
  g3_box b;
  for (int i = 0; i < 3; i++) { b.lo[i] = (signed char)c0; b.hi[i] = (signed char)c1; }
  int a = g3_coord(facing);
  if (facing & 1) { b.lo[a] = (signed char)(16 - d1); b.hi[a] = (signed char)(16 - d0); }
  else { b.lo[a] = (signed char)d0; b.hi[a] = (signed char)d1; }
  return b;
}
// The collision boxes redsim lists for a moved state; any other shape flags.
G3_FN int g3_collision_boxes(g3_level *L, unsigned short c, g3_box *out) {
  int k = KIND(c), f = FACE(c);
  if (k == K_AIR) return 0;
  if ((k == K_PISTON || k == K_STICKY) && BIT(c, 8)) { out[0] = g3_faced(f, 4, 16, 0, 16); return 1; }
  if (k == K_HEAD) { out[0] = g3_faced(f, 0, 4, 0, 16); out[1] = g3_faced(f, 4, BIT(c, 9) ? 16 : 20, 6, 10); return 2; }
  if (k == K_HONEY) { g3_box b = {{1, 0, 1}, {15, 15, 15}}; out[0] = b; return 1; }
  if (g3_full_box(c)) { g3_box b = {{0, 0, 0}, {16, 16, 16}}; out[0] = b; return 1; }
  g3_flag(L, F_MOVING_SHAPE);
  return 0;
}
G3_FN int g3_face_supports(const g3_box *bx, int n, int face, int support) {
  int a = g3_coord(face), u = a == 0 ? 1 : 0, v = a == 2 ? 1 : 2;
  int r[3][4], m = 0;
  for (int i = 0; i < n; i++) {
    int in = (face & 1) ? (bx[i].lo[a] < 16 && bx[i].hi[a] >= 16) : (bx[i].lo[a] <= 0 && bx[i].hi[a] > 0);
    if (in) { r[m][0] = bx[i].lo[u]; r[m][1] = bx[i].lo[v]; r[m][2] = bx[i].hi[u]; r[m][3] = bx[i].hi[v]; m++; }
  }
  int t0 = 0, t1 = 0, t2 = 16, t3 = 16, i0 = 0, i1 = 0, i2 = 0, i3 = 0;
  if (support == S_CENTER) {
    t0 = u == 1 ? 0 : 7; t2 = u == 1 ? 10 : 9;
    t1 = v == 1 ? 0 : 7; t3 = v == 1 ? 10 : 9;
  } else if (support == S_RIGID) {  // the face less its inner column
    i0 = u == 1 ? 0 : 2; i2 = u == 1 ? 16 : 14;
    i1 = v == 1 ? 0 : 2; i3 = v == 1 ? 16 : 14;
  }
  for (int iu = t0; iu < t2; iu++)
    for (int iv = t1; iv < t3; iv++) {
      if (iu >= i0 && iu < i2 && iv >= i1 && iv < i3) continue;
      int hit = 0;
      for (int j = 0; j < m && !hit; j++) hit = r[j][0] <= iu && iu < r[j][2] && r[j][1] <= iv && iv < r[j][3];
      if (!hit) return 0;
    }
  return 1;
}
G3_BIG int g3_moving_sturdy(g3_level *L, int pos, int face, int support) {
  int s = g3_be_at(L, pos);
  if (s < 0) return 0;
  const g3_be *e = &L->be[s];
  g3_box bx[4];
  int n = 0, dir = e->dir, kind = KIND(e->moved);
  if (!e->ext && e->src && (kind == K_PISTON || kind == K_STICKY)) n += g3_collision_boxes(L, SETBIT(e->moved, 8, 1), bx);
  unsigned short mv = e->moved;
  if (e->src) mv = (unsigned short)(K_HEAD | dir << 5 | (e->ext != (e->prog == 2)) << 9);
  int m = g3_collision_boxes(L, mv, bx + n);
  int off = e->ext ? e->prog * 8 - 16 : 16 - e->prog * 8, a = g3_coord(dir), sg = (dir & 1) ? off : -off;
  for (int i = n; i < n + m; i++) { bx[i].lo[a] = (signed char)(bx[i].lo[a] + sg); bx[i].hi[a] = (signed char)(bx[i].hi[a] + sg); }
  return g3_face_supports(bx, n + m, face, support);
}
G3_FN int g3_sturdy(g3_level *L, int pos, unsigned short c, int face, int support) {
  return KIND(c) == K_MOVING ? g3_moving_sturdy(L, pos, face, support) : g3_sturdy_static(c, face, support);
}

// ---- dust's connections (RedstoneWireBlock) ------------------------------------------------------
G3_FN int g3_hidx(int d) { return d == D_NORTH ? 0 : d == D_EAST ? 1 : d == D_SOUTH ? 2 : 3; }
G3_FN int g3_pow3(int h) { return h == 0 ? 1 : h == 1 ? 3 : h == 2 ? 9 : 27; }
G3_FN int g3_wside(unsigned short c, int d) { int h = g3_hidx(d); return ((c >> 9) / g3_pow3(h)) % 3; }
G3_FN unsigned short g3_wset(unsigned short c, int d, int v) {
  int h = g3_hidx(d), conn = c >> 9;
  conn += (v - (conn / g3_pow3(h)) % 3) * g3_pow3(h);
  return (unsigned short)((c & 0x1FF) | conn << 9);
}
#define G3_HORIZ(i) ((i) == 0 ? D_NORTH : (i) == 1 ? D_EAST : (i) == 2 ? D_SOUTH : D_WEST)  // Direction.Plane.HORIZONTAL
G3_FN unsigned short g3_wire_of(int power, int conn) { return (unsigned short)(K_WIRE | power << 5 | conn << 9); }
G3_FN int g3_wire_cross(unsigned short c) { for (int i = 0; i < 4; i++) if (!g3_wside(c, G3_HORIZ(i))) return 0; return 1; }
G3_FN int g3_wire_dot(unsigned short c) { return (c >> 9) == 0; }
// BlockBehaviour.shouldRedstoneWireConnectTo; d < 0: null.
G3_FN int g3_connects(unsigned short c, int d) {
  int k = KIND(c);
  if (k == K_WIRE) return 1;
  if (k == K_REPEATER) return d >= 0 && (FACE(c) == d || FACE(c) == g3_opp(d));
  if (k == K_OBSERVER) return d >= 0 && FACE(c) == d;
  return d >= 0 && g3_source(c);
}
G3_FN int g3_wire_survives_on(g3_level *L, int pos, unsigned short c) { return g3_sturdy(L, pos, c, D_UP, S_FULL); }
G3_FN int g3_wire_side_up(g3_level *L, int pos, int d, int up) {
  int rp = pos + g3_step(d);
  unsigned short rs = AT(L, rp);
  if (up) {
    int placeable = KIND(rs) == K_TRAPDOOR || g3_wire_survives_on(L, rp, rs);
    if (placeable && KIND(AT(L, rp + g3_step(D_UP))) == K_WIRE)
      return g3_sturdy(L, rp, rs, g3_opp(d), S_FULL) ? 2 : 1;
  }
  if (!g3_connects(rs, d) && (g3_conductor(rs) || KIND(AT(L, rp + g3_step(D_DOWN))) != K_WIRE)) return 0;
  return 1;
}
G3_FN int g3_wire_side(g3_level *L, int pos, int d) {
  return g3_wire_side_up(L, pos, d, !g3_conductor(AT(L, pos + g3_step(D_UP))));
}
G3_BIG unsigned short g3_wire_connections(g3_level *L, unsigned short st, int pos) {
  int was_dot = g3_wire_dot(st), up = !g3_conductor(AT(L, pos + g3_step(D_UP))), conn = 0;
  for (int i = 0; i < 4; i++) conn += g3_wire_side_up(L, pos, G3_HORIZ(i), up) * g3_pow3(i);
  unsigned short s = g3_wire_of(WPOW(st), conn);
  if (was_dot && g3_wire_dot(s)) return s;
  int n = g3_wside(s, D_NORTH) != 0, so = g3_wside(s, D_SOUTH) != 0, e = g3_wside(s, D_EAST) != 0, w = g3_wside(s, D_WEST) != 0;
  int ns_empty = !n && !so, ew_empty = !e && !w;
  if (!w && ns_empty) s = g3_wset(s, D_WEST, 1);
  if (!e && ns_empty) s = g3_wset(s, D_EAST, 1);
  if (!n && ew_empty) s = g3_wset(s, D_NORTH, 1);
  if (!so && ew_empty) s = g3_wset(s, D_SOUTH, 1);
  return s;
}

// ---- signals (SignalGetter) -----------------------------------------------------------------
G3_FN int g3_attached_dir(unsigned short c) {  // FaceAttachedHorizontalDirectionalBlock.getConnectedDirection
  int face = (c >> 9) & 3;
  return face == 2 ? D_DOWN : face == 0 ? D_UP : FACE(c);
}
// getSignal of the block at pos, toward d (d: from the block reading to this one).
G3_FN int g3_block_signal(g3_level *L, unsigned short c, int pos, int d) {
  switch (KIND(c)) {
  case K_RBLOCK: return 15;
  case K_OBSERVER: case K_REPEATER: return FACE(c) == d && BIT(c, 8) ? 15 : 0;
  case K_COMPARATOR: return FACE(c) == d && BIT(c, 8) ? CMP_OUT(c) : 0;
  case K_WIRE: {
    if (L->nosig || d == D_DOWN) return 0;
    int p = WPOW(c);
    if (p == 0) return 0;
    if (d != D_UP && !g3_wside(g3_wire_connections(L, c, pos), g3_opp(d))) return 0;
    return p;
  }
  case K_TORCH: return d != D_UP && BIT(c, 8) ? 15 : 0;
  case K_WTORCH: return FACE(c) != d && BIT(c, 8) ? 15 : 0;
  case K_TARGET: return (c >> 8) & 15;
  case K_LEVER: case K_BUTTON: case K_WBUTTON: return BIT(c, 8) ? 15 : 0;
  default: return 0;
  }
}
G3_FN int g3_direct(g3_level *L, int pos, int d) {
  unsigned short c = AT(L, pos);
  switch (KIND(c)) {
  case K_OBSERVER: case K_REPEATER: case K_COMPARATOR: case K_WIRE: return g3_block_signal(L, c, pos, d);
  case K_TORCH: case K_WTORCH: return d == D_DOWN ? g3_block_signal(L, c, pos, d) : 0;
  case K_LEVER: case K_BUTTON: case K_WBUTTON: return BIT(c, 8) && g3_attached_dir(c) == d ? 15 : 0;
  default: return 0;
  }
}
// Level.getSignal: the block's own signal, and through a conductor the strongest direct signal into it.
G3_FN int g3_signal(g3_level *L, int pos, int d) {
  unsigned short c = AT(L, pos);
  int s = g3_block_signal(L, c, pos, d);
  if (s < 15 && g3_conductor(c)) {
    // getDirectSignalTo: D, U, N, S, W, E
    for (int e = 0; e < 6 && s < 15; e++) {
      int t = g3_direct(L, pos + g3_step(e), e);
      if (t > s) s = t;
    }
  }
  return s;
}
G3_FN int g3_has_neighbor_signal(g3_level *L, int pos) {
  for (int d = 0; d < 6; d++) if (g3_signal(L, pos + g3_step(d), d) > 0) return 1;
  return 0;
}
G3_FN int g3_best_neighbor_signal(g3_level *L, int pos) {
  int best = 0;
  for (int d = 0; d < 6; d++) {
    int s = g3_signal(L, pos + g3_step(d), d);
    if (s >= 15) return 15;
    if (s > best) best = s;
  }
  return best;
}
// PistonBaseBlock.getNeighborSignal, quasi-connectivity included.
G3_FN int g3_piston_signal(g3_level *L, int pos, int push) {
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
G3_BIG void g3_wire_indirect(g3_level *L, const g3_case *C, unsigned short st, int pos, int fl, int limit);

G3_BIG int g3_set_block(g3_level *L, const g3_case *C, int pos, unsigned short st, int fl, int limit) {
  unsigned short old = AT(L, pos);
  if (CANON(old) == CANON(st)) return 0;
  if (!g3_inside(C, pos)) { g3_flag(L, F_OUTSIDE); return 0; }
  int moving_old = KIND(old) == K_MOVING, moving_new = KIND(st) == K_MOVING;
  unsigned short nv = st;
  if (moving_new) nv = (unsigned short)((st & 0x1FF) | (moving_old ? (old & 0xFE00) : G3_NOBE << 9));
  else if (KIND(st) == K_COMPARATOR)  // the block entity stays while the block does; a new one reads 0
    nv = (unsigned short)((st & ~G3_OUT_MASK) | (KIND(old) == K_COMPARATOR ? (old & G3_OUT_MASK) : 0));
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
    if (!(fl & 16) && limit > 0) {
      int nf = fl & ~33;
      if (KIND(old) == K_WIRE) g3_wire_indirect(L, C, old, pos, nf, limit - 1);
      g3_update_neighbour_shapes(L, C, st, pos, nf, limit - 1);
      if (KIND(st) == K_WIRE) g3_wire_indirect(L, C, st, pos, nf, limit - 1);
    }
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
G3_FN void g3_update_six(g3_level *L, const g3_case *C, int pos) {
  for (int d = 0; d < 6; d++) g3_update_neighbors(L, C, pos + g3_step(d), -1);
}
G3_FN int g3_head_fits(unsigned short arm, unsigned short base) {
  int want = BIT(arm, 8) ? K_STICKY : K_PISTON;
  return KIND(base) == want && BIT(base, 8) && FACE(base) == FACE(arm);
}
G3_FN int g3_head_survives(g3_level *L, unsigned short st, int pos) {
  unsigned short base = AT(L, pos - g3_step(FACE(st)));
  return g3_head_fits(st, base) || (KIND(base) == K_MOVING && FACE(base) == FACE(st));
}

// diodes (DiodeBlock, RepeaterBlock, ComparatorBlock)
G3_FN int g3_diode_survives_on(g3_level *L, int below, unsigned short c) { return g3_sturdy(L, below, c, D_UP, S_RIGID); }
G3_FN int g3_diode_side(g3_level *L, int pos, int d, int diodes_only) {  // getControlInputSignal
  int p = pos + g3_step(d);
  unsigned short s = AT(L, p);
  if (diodes_only) return g3_is_diode(s) ? g3_direct(L, p, d) : 0;
  if (KIND(s) == K_RBLOCK) return 15;
  if (KIND(s) == K_WIRE) return WPOW(s);
  return g3_source(s) ? g3_direct(L, p, d) : 0;
}
G3_FN int g3_diode_alternate(g3_level *L, int pos, unsigned short st) {
  int cw = g3_clockwise(FACE(st)), only = KIND(st) == K_REPEATER;
  int a = g3_diode_side(L, pos, cw, only), b = g3_diode_side(L, pos, g3_opp(cw), only);
  return a > b ? a : b;
}
G3_FN int g3_repeater_locked(g3_level *L, int pos, unsigned short st) { return g3_diode_alternate(L, pos, st) > 0; }
// The input; no block here has an analog output, so a comparator reads what a repeater does.
G3_FN int g3_diode_input(g3_level *L, int pos, unsigned short st) {
  int d = FACE(st), t = pos + g3_step(d);
  int in = g3_signal(L, t, d);
  if (in >= 15) return in;
  unsigned short ts = AT(L, t);
  if (KIND(ts) == K_WIRE && WPOW(ts) > in) in = WPOW(ts);
  return in;
}
G3_FN int g3_diode_should_on(g3_level *L, int pos, unsigned short st) {
  int in = g3_diode_input(L, pos, st);
  if (KIND(st) == K_REPEATER) return in > 0;
  if (in == 0) return 0;
  int side = g3_diode_alternate(L, pos, st);
  return in > side || (in == side && !BIT(st, 9));
}
G3_FN int g3_comparator_output(g3_level *L, int pos, unsigned short st) {
  int in = g3_diode_input(L, pos, st);
  if (in == 0) return 0;
  int side = g3_diode_alternate(L, pos, st);
  return side > in ? 0 : BIT(st, 9) ? in - side : in;
}
G3_FN int g3_diode_prioritize(g3_level *L, int pos, unsigned short st) {
  int d = g3_opp(FACE(st));
  unsigned short o = AT(L, pos + g3_step(d));
  return g3_is_diode(o) && FACE(o) != d;
}
G3_FN int g3_repeater_delay(unsigned short st) { return ((((st) >> 10) & 3) + 1) * 2; }
G3_BIG void g3_comparator_refresh(g3_level *L, const g3_case *C, int pos, unsigned short st) {
  int out = g3_comparator_output(L, pos, st), old = CMP_OUT(AT(L, pos));
  g3_write(L, pos, (unsigned short)((AT(L, pos) & ~G3_OUT_MASK) | out << 10));
  if (old != out || !BIT(st, 9)) {
    int on = g3_diode_should_on(L, pos, st), is = BIT(st, 8);
    if (is && !on) g3_set_block(L, C, pos, SETBIT(st, 8, 0), 2, 512);
    else if (!is && on) g3_set_block(L, C, pos, SETBIT(st, 8, 1), 2, 512);
    g3_update_in_front(L, C, pos, st);
  }
}

// torches (RedstoneTorchBlock, RedstoneWallTorchBlock)
G3_FN int g3_torch_has_signal(g3_level *L, int pos, unsigned short st) {
  if (KIND(st) == K_WTORCH) {
    int o = g3_opp(FACE(st));
    return g3_signal(L, pos + g3_step(o), o) > 0;
  }
  return g3_signal(L, pos + g3_step(D_DOWN), D_DOWN) > 0;
}
G3_FN int g3_torch_survives(g3_level *L, int pos, unsigned short st) {
  if (KIND(st) == K_WTORCH) {
    int f = FACE(st), p = pos + g3_step(g3_opp(f));
    return g3_sturdy(L, p, AT(L, p), f, S_FULL);
  }
  int b = pos + g3_step(D_DOWN);
  return g3_sturdy(L, b, AT(L, b), D_UP, S_CENTER);
}
G3_FN int g3_torch_too_often(g3_level *L, int pos, int add) {
  if (add) {
    if (L->ntog >= G3_MAXTOG) g3_flag(L, F_OVERFLOW);
    else { L->tog_cell[L->ntog] = (unsigned short)pos; L->tog_t[L->ntog] = L->t; L->ntog++; }
  }
  int n = 0;
  for (int i = 0; i < L->ntog; i++) n += L->tog_cell[i] == pos;
  return n >= 8;
}
G3_BIG void g3_torch_tick(g3_level *L, const g3_case *C, int pos, unsigned short st) {
  int sig = g3_torch_has_signal(L, pos, st), drop = 0;
  while (drop < L->ntog && L->t - L->tog_t[drop] > 60) drop++;
  if (drop) {
    for (int i = drop; i < L->ntog; i++) { L->tog_cell[i - drop] = L->tog_cell[i]; L->tog_t[i - drop] = L->tog_t[i]; }
    L->ntog -= drop;
  }
  if (BIT(st, 8)) {
    if (sig) {
      g3_set_block(L, C, pos, SETBIT(st, 8, 0), 3, 512);
      if (g3_torch_too_often(L, pos, 1)) g3_schedule(L, pos, KIND(AT(L, pos)), 160, PR_NORMAL);
    }
  } else if (!sig && !g3_torch_too_often(L, pos, 0)) {
    g3_set_block(L, C, pos, SETBIT(st, 8, 1), 3, 512);
  }
}

// levers and buttons (FaceAttachedHorizontalDirectionalBlock)
G3_FN int g3_attached_survives(g3_level *L, int pos, unsigned short st) {
  int d = g3_opp(g3_attached_dir(st)), p = pos + g3_step(d);
  return g3_sturdy(L, p, AT(L, p), g3_opp(d), S_FULL);
}
G3_FN void g3_attached_updates(g3_level *L, const g3_case *C, int pos, unsigned short st) {
  g3_update_neighbors(L, C, pos, -1);
  g3_update_neighbors(L, C, pos + g3_step(g3_opp(g3_attached_dir(st))), -1);
}

// dust (RedstoneWireBlock, DefaultRedstoneWireEvaluator)
G3_BIG unsigned short g3_wire_update_shape(g3_level *L, unsigned short st, int pos, int d, unsigned short nstate) {
  if (d == D_DOWN) return g3_wire_survives_on(L, pos + g3_step(D_DOWN), nstate) ? st : (unsigned short)K_AIR;
  if (d == D_UP) return g3_wire_connections(L, st, pos);
  int c = g3_wire_side(L, pos, d);
  if ((c != 0) == (g3_wside(st, d) != 0) && !g3_wire_cross(st)) return g3_wset(st, d, c);
  return g3_wire_connections(L, g3_wset(g3_wire_of(WPOW(st), 40), d, c), pos);  // 40: side on all four
}
G3_BIG void g3_wire_indirect(g3_level *L, const g3_case *C, unsigned short st, int pos, int fl, int limit) {
  for (int i = 0; i < 4; i++) {
    int d = G3_HORIZ(i), od = g3_opp(d), bp = pos + g3_step(d);
    if (g3_wside(st, d) && KIND(AT(L, bp)) != K_WIRE) {
      int lo = bp + g3_step(D_DOWN), hi = bp + g3_step(D_UP);
      if (KIND(AT(L, lo)) == K_WIRE) { int np = lo + g3_step(od); g3_shape_changed(L, C, od, lo, np, AT(L, np), fl, limit); }
      if (KIND(AT(L, hi)) == K_WIRE) { int np = hi + g3_step(od); g3_shape_changed(L, C, od, hi, np, AT(L, np), fl, limit); }
    }
  }
}
G3_FN int g3_wire_incoming(g3_level *L, int pos) {
  int w = 0, up_cond = g3_conductor(AT(L, pos + g3_step(D_UP)));
  for (int i = 0; i < 4; i++) {
    int np = pos + g3_step(G3_HORIZ(i)), t;
    unsigned short ns = AT(L, np);
    if (KIND(ns) == K_WIRE && WPOW(ns) > w) w = WPOW(ns);
    int cond = g3_conductor(ns);
    unsigned short o = cond ? (up_cond ? (unsigned short)K_AIR : AT(L, np + g3_step(D_UP))) : AT(L, np + g3_step(D_DOWN));
    t = KIND(o) == K_WIRE ? WPOW(o) : 0;
    if (t > w) w = t;
  }
  return w > 0 ? w - 1 : 0;
}
G3_BIG void g3_wire_update_power(g3_level *L, const g3_case *C, int pos, unsigned short st) {
  L->nosig = 1;
  int target = g3_best_neighbor_signal(L, pos);
  L->nosig = 0;
  if (target < 15) { int w = g3_wire_incoming(L, pos); if (w > target) target = w; }
  if (WPOW(st) == target) return;
  if (AT(L, pos) == st) g3_set_block(L, C, pos, (unsigned short)((st & ~(15u << 5)) | target << 5), 2, 512);
  // the HashSet of pos and its six neighbours, iterated in bin order (insertion order within a bin)
  int cell[7], bin[7];
  cell[0] = pos;
  for (int d = 0; d < 6; d++) cell[d + 1] = pos + g3_step(d);
  for (int i = 0; i < 7; i++) bin[i] = g3_bucket(C, cell[i]);
  for (int b = 0; b < 16; b++)
    for (int i = 0; i < 7; i++)
      if (bin[i] == b) g3_update_neighbors(L, C, cell[i], -1);
}
G3_FN void g3_wire_corner(g3_level *L, const g3_case *C, int pos) {
  if (KIND(AT(L, pos)) != K_WIRE) return;
  g3_update_neighbors(L, C, pos, -1);
  g3_update_six(L, C, pos);
}
G3_BIG void g3_wire_neighbouring_wires(g3_level *L, const g3_case *C, int pos) {
  for (int i = 0; i < 4; i++) g3_wire_corner(L, C, pos + g3_step(G3_HORIZ(i)));
  for (int i = 0; i < 4; i++) {
    int t = pos + g3_step(G3_HORIZ(i));
    g3_wire_corner(L, C, t + g3_step(g3_conductor(AT(L, t)) ? D_UP : D_DOWN));
  }
}

G3_BIG void g3_check_if_extend(g3_level *L, const g3_case *C, int pos, unsigned short st);

G3_BIG unsigned short g3_update_shape(g3_level *L, unsigned short st, int pos, int d, unsigned short nstate) {
  switch (KIND(st)) {
  case K_HEAD:
    return (g3_opp(d) == FACE(st) && !g3_head_survives(L, st, pos)) ? (unsigned short)K_AIR : st;
  case K_REPEATER: case K_COMPARATOR:
    if (d == D_DOWN && !g3_diode_survives_on(L, pos + g3_step(D_DOWN), nstate)) return K_AIR;
    if (KIND(st) == K_REPEATER && g3_axis(d) != g3_axis(FACE(st))) return SETBIT(st, 9, g3_repeater_locked(L, pos, st));
    return st;
  case K_OBSERVER:
    if (FACE(st) == d && !BIT(st, 8) && !g3_has_scheduled(L, pos, K_OBSERVER)) g3_schedule(L, pos, K_OBSERVER, 2, PR_NORMAL);
    return st;
  case K_NOTE:
    if (d == D_UP || d == D_DOWN)
      return (unsigned short)((st & ~(31u << 9)) | (unsigned)g3_instrument(AT(L, pos + g3_step(D_DOWN))) << 9);
    return st;
  case K_WIRE:
    return g3_wire_update_shape(L, st, pos, d, nstate);
  case K_TORCH: case K_WTORCH: {
    int support = KIND(st) == K_WTORCH ? g3_opp(d) == FACE(st) : d == D_DOWN;
    return support && !g3_torch_survives(L, pos, st) ? (unsigned short)K_AIR : st;
  }
  case K_LEVER: case K_BUTTON: case K_WBUTTON:
    return g3_opp(g3_attached_dir(st)) == d && !g3_attached_survives(L, pos, st) ? (unsigned short)K_AIR : st;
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
  case K_REPEATER: case K_COMPARATOR: {
    int k = KIND(st), below = pos + g3_step(D_DOWN);
    if (!g3_diode_survives_on(L, below, AT(L, below))) {
      g3_set_block(L, C, pos, K_AIR, 3, 512);
      g3_update_six(L, C, pos);
      return;
    }
    if (k == K_COMPARATOR) {
      if (!g3_will_tick_this_tick(L, pos, K_COMPARATOR)) {
        int out = g3_comparator_output(L, pos, st);
        if (out != CMP_OUT(AT(L, pos)) || BIT(st, 8) != g3_diode_should_on(L, pos, st))
          g3_schedule(L, pos, K_COMPARATOR, 2, g3_diode_prioritize(L, pos, st) ? PR_HIGH : PR_NORMAL);
      }
      return;
    }
    if (g3_repeater_locked(L, pos, st)) return;
    int on = BIT(st, 8), should = g3_diode_should_on(L, pos, st);
    if (on != should && !g3_will_tick_this_tick(L, pos, K_REPEATER)) {
      int prio = g3_diode_prioritize(L, pos, st) ? PR_EXTREMELY_HIGH : on ? PR_VERY_HIGH : PR_HIGH;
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
  case K_WIRE: {
    int below = pos + g3_step(D_DOWN);
    if (g3_wire_survives_on(L, below, AT(L, below))) g3_wire_update_power(L, C, pos, st);
    else g3_set_block(L, C, pos, K_AIR, 3, 512);
    return;
  }
  case K_TORCH: case K_WTORCH:
    if (BIT(st, 8) == g3_torch_has_signal(L, pos, st) && !g3_will_tick_this_tick(L, pos, KIND(st)))
      g3_schedule(L, pos, KIND(st), 2, PR_NORMAL);
    return;
  case K_LAMP: {
    int lit = BIT(st, 8);
    if (lit != g3_has_neighbor_signal(L, pos)) {
      if (lit) g3_schedule(L, pos, K_LAMP, 4, PR_NORMAL);
      else g3_set_block(L, C, pos, SETBIT(st, 8, 1), 2, 512);
    }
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
  case K_REPEATER: case K_COMPARATOR:
    if (!moved) g3_update_in_front(L, C, pos, old);
    return;
  case K_OBSERVER:
    if (BIT(old, 8) && g3_has_scheduled(L, pos, K_OBSERVER)) g3_update_in_front(L, C, pos, SETBIT(old, 8, 0));
    return;
  case K_WIRE:
    if (!moved) {
      g3_update_six(L, C, pos);
      g3_wire_update_power(L, C, pos, old);
      g3_wire_neighbouring_wires(L, C, pos);
    }
    return;
  case K_TORCH: case K_WTORCH:
    if (!moved) g3_update_six(L, C, pos);
    return;
  case K_LEVER: case K_BUTTON: case K_WBUTTON:
    if (!moved && BIT(old, 8)) g3_attached_updates(L, C, pos, old);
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
  case K_REPEATER: case K_COMPARATOR:
    g3_update_in_front(L, C, pos, st);
    return;
  case K_OBSERVER:
    if (KIND(old) != K_OBSERVER && BIT(st, 8) && !g3_has_scheduled(L, pos, K_OBSERVER)) {
      unsigned short ns = SETBIT(st, 8, 0);
      g3_set_block(L, C, pos, ns, 18, 512);
      g3_update_in_front(L, C, pos, ns);
    }
    return;
  case K_WIRE:
    if (KIND(old) != K_WIRE) {
      g3_wire_update_power(L, C, pos, st);
      g3_update_neighbors(L, C, pos + g3_step(D_UP), -1);
      g3_update_neighbors(L, C, pos + g3_step(D_DOWN), -1);
      g3_wire_neighbouring_wires(L, C, pos);
    }
    return;
  case K_TORCH: case K_WTORCH:
    g3_update_six(L, C, pos);
    return;
  case K_TARGET:
    if (KIND(old) != K_TARGET && ((st >> 8) & 15) && !g3_has_scheduled(L, pos, K_TARGET))
      g3_set_block(L, C, pos, (unsigned short)(st & ~(15u << 8)), 18, 512);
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
G3_BIG int g3_add_line(g3_res *r, g3_level *L, int start, int dir);
G3_FN int g3_branch(g3_res *r, g3_level *L, int from) {
  unsigned short fs = AT(L, from);
  for (int d = 0; d < 6; d++) {
    if (g3_axis(d) == g3_axis(r->push)) continue;
    int np = from + g3_step(d);
    if (g3_can_stick(AT(L, np), fs) && !g3_add_line(r, L, np, d)) return 0;
  }
  return 1;
}
G3_BIG int g3_add_line(g3_res *r, g3_level *L, int start, int dir) {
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
G3_BIG int g3_resolve(g3_res *r, g3_level *L, int ppos, int dir, int extending) {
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
    if (KIND(gone[j]) == K_WIRE) g3_wire_indirect(L, C, gone[j], r.destroy[j], 2, 512);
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
  if (u.type == 3) {
    g3_neighbor_changed(L, C, u.nstate, u.pos);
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
  switch (KIND(st)) {
  case K_OBSERVER:
    if (BIT(st, 8)) g3_set_block(L, C, pos, SETBIT(st, 8, 0), 2, 512);
    else { g3_set_block(L, C, pos, SETBIT(st, 8, 1), 2, 512); g3_schedule(L, pos, K_OBSERVER, 2, PR_NORMAL); }
    g3_update_in_front(L, C, pos, st);
    return;
  case K_REPEATER: {
    if (g3_repeater_locked(L, pos, st)) return;
    int on = BIT(st, 8), should = g3_diode_should_on(L, pos, st);
    if (on && !should) g3_set_block(L, C, pos, SETBIT(st, 8, 0), 2, 512);
    else if (!on) {
      g3_set_block(L, C, pos, SETBIT(st, 8, 1), 2, 512);
      if (!should) g3_schedule(L, pos, K_REPEATER, g3_repeater_delay(st), PR_VERY_HIGH);
    }
    return;
  }
  case K_COMPARATOR:
    g3_comparator_refresh(L, C, pos, st);
    return;
  case K_TORCH: case K_WTORCH:
    g3_torch_tick(L, C, pos, st);
    return;
  case K_LAMP:
    if (BIT(st, 8) && !g3_has_neighbor_signal(L, pos)) g3_set_block(L, C, pos, SETBIT(st, 8, 0), 2, 512);
    return;
  case K_BUTTON: case K_WBUTTON:
    if (BIT(st, 8)) {
      g3_set_block(L, C, pos, SETBIT(st, 8, 0), 3, 512);
      g3_attached_updates(L, C, pos, st);
    }
    return;
  case K_TARGET:
    if ((st >> 8) & 15) g3_set_block(L, C, pos, (unsigned short)(st & ~(15u << 8)), 3, 512);
    return;
  default:
    return;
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
  L->ucount = 0; L->nstack = 0; L->nadded = 0; L->nosig = 0; L->ntog = 0;
  L->nfree = G3_MAXBE;
  for (int s = 0; s < G3_MAXBE; s++) { L->freel[s] = (unsigned char)(G3_MAXBE - 1 - s); L->be[s].used = 0; L->be[s].refs = 0; L->be[s].removed = 1; }
}
// The level back to the ground (floor and flush); the whole box the first time (ndirty < 0).
G3_BIG void g3_reset(g3_level *L, const unsigned short *ground) {
#ifdef G3_TREE
  if (L->ndirty < 0 || L->ndirty > G3_MAXDIRTY) for (int w = 0; w < (G3_N + 31) / 32; w++) L->dbit[w] = 0;
  else for (int j = 0; j < L->ndirty; j++) L->dbit[L->dirty[j] >> 5] &= ~(1u << (L->dirty[j] & 31));
#endif
  if (L->ndirty < 0 || L->ndirty > G3_MAXDIRTY) for (int i = 0; i < G3_N; i++) RAW(L, i) = ground[i];
  else for (int j = 0; j < L->ndirty; j++) RAW(L, L->dirty[j]) = ground[L->dirty[j]];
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
// ---- the harness's commands (redsim commands.rs), for library specs' scripts ---------------------
// Level.updateNeighbourForOutputSignal, from a comparator's block entity changing (setChanged).
G3_FN void g3_output_signal_update(g3_level *L, const g3_case *C, int pos) {
  for (int i = 0; i < 4; i++) {
    int d = G3_HORIZ(i), rp = pos + g3_step(d);
    unsigned short st = AT(L, rp);
    if (KIND(st) != K_COMPARATOR && g3_conductor(st)) { rp += g3_step(d); st = AT(L, rp); }
    if (KIND(st) == K_COMPARATOR) {
      g3_upd u; u.type = 3; u.dir = 0; u.idx = 0; u.pad = 0; u.pos = (unsigned short)rp; u.npos = 0; u.nstate = st; u.flags = 0; u.limit = 0;
      g3_add(L, C, u);
    }
  }
}
// ServerLevel.updateNeighboursOnBlockSet.
G3_FN void g3_on_block_set(g3_level *L, const g3_case *C, int pos, unsigned short old) {
  if (KIND(AT(L, pos)) != KIND(old)) g3_affect_after_removal(L, C, old, pos, 0);
  g3_update_neighbors(L, C, pos, -1);
}
// `setblock`: BlockInput.place, the properties the command names (mask: dust's N, E, S, W sides, a
// repeater's locked, a note block's instrument) kept over the shape updates; out >= 0 loads a
// comparator's OutputSignal.
G3_BIG int g3_cmd_setblock(g3_level *L, const g3_case *C, int pos, unsigned short code, int strict, int mask, int out) {
  unsigned short old = AT(L, pos), st = code;
  if (!strict) {
    st = g3_from_neighbour_shapes(L, code, pos);
    if (KIND(st) == K_AIR) st = code;
    else if (KIND(st) == K_WIRE) { for (int i = 0; i < 4; i++) if (mask >> i & 1) st = g3_wset(st, G3_HORIZ(i), g3_wside(code, G3_HORIZ(i))); }
    else if (KIND(st) == K_REPEATER && (mask & 16)) st = SETBIT(st, 9, BIT(code, 9));
    else if (KIND(st) == K_NOTE && (mask & 32)) st = (unsigned short)((st & ~(31u << 9)) | (code & (31u << 9)));
  }
  int affected = g3_set_block(L, C, pos, st, strict ? 818 : 258, 512);
  if (out >= 0 && KIND(AT(L, pos)) == K_COMPARATOR && CMP_OUT(AT(L, pos)) != out) {
    g3_write(L, pos, (unsigned short)((AT(L, pos) & ~G3_OUT_MASK) | out << 10));
    affected = 1;
    g3_output_signal_update(L, C, pos);
  }
  if (affected && !strict) g3_on_block_set(L, C, pos, old);
  return affected;
}
// `clone <p> <p> <p> replace force`: the block through a barrier and back, its block entity's data
// reloaded, then the command's update.
G3_BIG void g3_cmd_clone_self(g3_level *L, const g3_case *C, int pos) {
  unsigned short x = AT(L, pos);
  if (KIND(x) == K_MOVING) { g3_flag(L, F_UNSUPPORTED); return; }
  if (!g3_inside(C, pos)) { g3_flag(L, F_OUTSIDE); return; }
  g3_write(L, pos, K_BARRIER);
  g3_set_block(L, C, pos, CANON(x), 2, 512);
  if (KIND(x) == K_COMPARATOR && KIND(AT(L, pos)) == K_COMPARATOR) {
    g3_write(L, pos, (unsigned short)((AT(L, pos) & ~G3_OUT_MASK) | (x & G3_OUT_MASK)));
    g3_output_signal_update(L, C, pos);
  }
  g3_set_block(L, C, pos, CANON(x), 2, 512);
  g3_on_block_set(L, C, pos, x);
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
    g3_write_raw(L, C->cmd_cell[i], code);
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
G3_FN int g3_row_differs(g3_level *L, const g3_case *C, int row) {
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
G3_FN unsigned long long g3_frame_hash_masked(g3_level *L, const g3_case *C, const int *skip, int nskip) {
  unsigned long long h = 0x6A09E667F3BCC909ULL;
  for (int y = C->lo[1]; y <= C->hi[1]; y++)
    for (int z = C->lo[2]; z <= C->hi[2]; z++)
      for (int x = C->lo[0]; x <= C->hi[0]; x++) {
        int i = (y * G3_DZ + z) * G3_DX + x, skipped = 0;
        for (int j = 0; j < nskip; j++) skipped |= skip[j] == i;
        unsigned short c = RAW(L, i);
        if (!c || skipped) continue;
        h = g3_mix(h ^ ((unsigned long long)VIEW(c) | (unsigned long long)i << 16));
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
G3_FN unsigned long long g3_frame_hash(g3_level *L, const g3_case *C) { return g3_frame_hash_masked(L, C, 0, 0); }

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
