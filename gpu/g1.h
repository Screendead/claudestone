// G1, the schedule evaluator: pistons, slime and honey on a horizontal plane, tick by tick, as the
// 26.3 server moves them (PistonBaseBlock.checkIfExtend/triggerEvent/moveBlocks,
// PistonStructureResolver, PistonMovingBlockEntity.tick/finalTick). Shared verbatim by the CUDA
// kernel (g1_gpu.py, NVRTC) and the CPU twin (g1_twin.c, g1lib.c).
//
// Power comes only from drivers: a redstone block set by command in the layer under a piston's
// cell before the level tick (the harness's inputs), and set to air to switch it off. Anything
// the model does not follow sets a flag and ends the run; a flagged run is never scored.
//   - a driver set under a cell that is not an idle piston, or cleared under one that is not extended
//   - a powered piston that cannot extend: the server would retry it on any later neighbour update
//   - a pending piston moved, or blocked, before its event runs
//   - a short-pulse retraction (event 2) with nothing to spit
//   - a spit while the piston's own head has landed (it would go when the base lands, by a shape update)
//   - on a vertical plane, a piston (resting or moving) under a cell whose driver is on: the
//     driver, behind the cell above, quasi-powers it, and it would fire on its next neighbour update
// Every other piston stays unpowered, so the neighbour updates the model leaves out change nothing.
//
// Board: G1_N x G1_N cells, index row * G1_N + col; the caller rings the layout with obsidian, so no
// step from a cell the model reads leaves the board. Facings 0..3 step -row, +row, -col, +col and
// are in the order of Direction.values(), which the resolver's branching follows:
//   horizontal plane (col x, row z): north, south, west, east; drivers in the layer below
//   vertical plane (row y, col x or z): down, up, west, east or down, up, north, south; drivers in
//   the layer behind
// Nothing else in the model depends on the plane.
#ifndef G1_FN
#define G1_FN static inline
#endif
#define G1_N 16
#define G1_CELLS (G1_N * G1_N)
#define G1_MAXCMD 96
#define G1_MAXEV 16
#define G1_MAXDRV 16

enum { K_AIR = 0, K_OBS, K_STONE, K_SLIME, K_HONEY, K_PISTON, K_STICKY, K_HEAD };
// A cell: bits 0-2 kind, 3-4 facing, 5 extended (pistons) or sticky (heads), 6 moving.
// A moving cell (moving_piston) keeps the moved block in bits 0-5 and adds its piston's facing
// (8-9), extending (10), source (11) and the tick it started, mod 16 (12-15).
#define C_EXT 0x20
#define C_MOV 0x40
#define C_KIND(v) ((v) & 7)
#define C_FACE(v) (((v) >> 3) & 3)
#define C_BLOCK(v) ((v) & 0x3F)
#define M_FACE(v) (((v) >> 8) & 3)
#define M_EXTENDING(v) (((v) >> 10) & 1)
#define M_SOURCE(v) (((v) >> 11) & 1)
#define M_START(v) (((v) >> 12) & 15)

enum { F_ON_NOT_IDLE = 1, F_BLOCKED_POWER = 2, F_OFF_NOT_EXT = 4, F_PENDING_MOVED = 8, F_BLOCKED_EVENT = 16,
       F_SHORT_NO_SPIT = 32, F_OVERFLOW = 64, F_SPIT_BESIDE_HEAD = 128, F_QC = 256 };

typedef struct {
  unsigned short c[G1_CELLS];
  unsigned char drv[G1_CELLS];   // driver under the cell: 0 none, else 1 + the tick it goes off (generator)
  int t, flags, flag_tick;
  int moved, branched, events;   // blocks set moving, sticky branches that added blocks, piston events run
} g1_board;

typedef struct { unsigned char tick, cell, on; } g1_cmd;

G1_FN int g1_step(int d) { return d == 0 ? -G1_N : d == 1 ? G1_N : d == 2 ? -1 : 1; }
G1_FN int g1_opp(int d) { return d ^ 1; }
G1_FN int g1_air(unsigned short v) { return v == K_AIR; }
G1_FN int g1_sticky(unsigned short v) { return !(v & C_MOV) && (C_KIND(v) == K_SLIME || C_KIND(v) == K_HONEY); }
G1_FN int g1_is_piston(unsigned short v) { return !(v & C_MOV) && (C_KIND(v) == K_PISTON || C_KIND(v) == K_STICKY); }
// A piston block, resting or moving.
G1_FN int g1_any_piston(unsigned short v) { return C_KIND(v) == K_PISTON || C_KIND(v) == K_STICKY; }
G1_FN int g1_pushable(unsigned short v) {
  if (v & C_MOV) return 0;
  int k = C_KIND(v);
  if (k == K_OBS || k == K_HEAD) return 0;
  if (k == K_PISTON || k == K_STICKY) return !(v & C_EXT);
  return 1;
}
G1_FN int g1_can_stick(unsigned short a, unsigned short b) {
  int sa = g1_sticky(a), sb = g1_sticky(b);
  if (sa && sb && C_KIND(a) != C_KIND(b)) return 0;
  return sa || sb;
}

typedef struct { g1_board *b; int ppos, push, n; unsigned char list[12]; } g1_res;

G1_FN int g1_index(const g1_res *r, int pos) {
  for (int i = 0; i < r->n; i++) if (r->list[i] == pos) return i;
  return -1;
}
G1_FN int g1_line(g1_res *r, int start);
G1_FN int g1_branch(g1_res *r, int from) {
  unsigned short fs = r->b->c[from];
  int before = r->n;
  for (int d = 0; d < 4; d++) {
    if ((d >> 1) == (r->push >> 1)) continue;
    int nb = from + g1_step(d);
    if (g1_can_stick(r->b->c[nb], fs) && !g1_line(r, nb)) return 0;
  }
  if (r->n > before) r->b->branched++;
  return 1;
}
// addBlockLine; the connection direction only matters for PUSH_ONLY blocks, which the model has none of.
G1_FN int g1_line(g1_res *r, int start) {
  const unsigned short *c = r->b->c;
  unsigned short v = c[start];
  if (g1_air(v) || !g1_pushable(v) || start == r->ppos || g1_index(r, start) >= 0) return 1;
  int s = g1_step(r->push), cnt = 1;
  if (cnt + r->n > 12) return 0;
  while (g1_sticky(v)) {
    int pos = start - s * cnt;
    unsigned short prev = v;
    v = c[pos];
    if (g1_air(v) || !g1_can_stick(prev, v) || !g1_pushable(v) || pos == r->ppos) break;
    if (++cnt + r->n > 12) return 0;
  }
  int added = 0;
  for (int i = cnt - 1; i >= 0; i--) { r->list[r->n++] = (unsigned char)(start - s * i); added++; }
  for (int i = 1;; i++) {
    int pos = start + s * i, coll = g1_index(r, pos);
    if (coll >= 0) {
      unsigned char tmp[12];
      int m = 0, n = r->n;
      for (int j = 0; j < coll; j++) tmp[m++] = r->list[j];
      for (int j = n - added; j < n; j++) tmp[m++] = r->list[j];
      for (int j = coll; j < n - added; j++) tmp[m++] = r->list[j];
      for (int j = 0; j < n; j++) r->list[j] = tmp[j];
      for (int j = 0; j <= coll + added; j++)
        if (g1_sticky(c[r->list[j]]) && !g1_branch(r, r->list[j])) return 0;
      return 1;
    }
    v = c[pos];
    if (g1_air(v)) return 1;
    if (!g1_pushable(v) || pos == r->ppos) return 0;
    if (r->n >= 12) return 0;
    r->list[r->n++] = (unsigned char)pos;
    added++;
  }
}
G1_FN int g1_resolve(g1_res *r, g1_board *b, int ppos, int dir, int extending) {
  r->b = b; r->ppos = ppos; r->n = 0;
  r->push = extending ? dir : g1_opp(dir);
  int start = extending ? ppos + g1_step(dir) : ppos + 2 * g1_step(dir);
  if (!g1_pushable(b->c[start])) return 0;
  if (!g1_line(r, start)) return 0;
  for (int i = 0; i < r->n; i++)
    if (g1_sticky(b->c[r->list[i]]) && !g1_branch(r, r->list[i])) return 0;
  return 1;
}

G1_FN unsigned short g1_mov(unsigned short block, int face, int extending, int source, int t) {
  return (unsigned short)(C_BLOCK(block) | C_MOV | face << 8 | extending << 10 | source << 11 | (t & 15) << 12);
}
// Block.updateFromNeighbourShapes for what can land: only a head can lose its support (its base).
G1_FN unsigned short g1_settle(const g1_board *b, int pos, unsigned short v) {
  if (C_KIND(v) != K_HEAD) return v;
  int f = C_FACE(v);
  unsigned short base = b->c[pos - g1_step(f)];
  int want = (v & C_EXT) ? K_STICKY : K_PISTON;
  if (base & C_MOV) return M_FACE(base) == f ? v : K_AIR;  // PistonHeadBlock.canSurvive
  return (C_KIND(base) == want && (base & C_EXT) && C_FACE(base) == f) ? v : K_AIR;
}
G1_FN void g1_final(g1_board *b, int pos) {
  unsigned short v = b->c[pos];
  if (!(v & C_MOV)) return;
  b->c[pos] = M_SOURCE(v) ? K_AIR : g1_settle(b, pos, C_BLOCK(v));
}
G1_FN int g1_move(g1_board *b, int ppos, int dir, int extending) {
  int arm = ppos + g1_step(dir);
  if (!extending && !(b->c[arm] & C_MOV) && C_KIND(b->c[arm]) == K_HEAD) b->c[arm] = K_AIR;
  g1_res r;
  if (!g1_resolve(&r, b, ppos, dir, extending)) return 0;
  int s = g1_step(r.push), n = r.n;
  unsigned short st[12];
  unsigned char del[12];
  for (int i = 0; i < n; i++) { st[i] = b->c[r.list[i]]; del[i] = 1; }
  for (int i = n - 1; i >= 0; i--) {
    int dst = r.list[i] + s;
    for (int j = 0; j < n; j++) if (r.list[j] == dst) del[j] = 0;
    b->c[dst] = g1_mov(st[i], dir, extending, 0, b->t);
  }
  if (extending) {
    for (int j = 0; j < n; j++) if (r.list[j] == arm) del[j] = 0;
    int sticky = C_KIND(b->c[ppos]) == K_STICKY;
    b->c[arm] = g1_mov((unsigned short)(K_HEAD | dir << 3 | (sticky ? C_EXT : 0)), dir, 1, 1, b->t);
  }
  for (int j = 0; j < n; j++) if (del[j]) b->c[r.list[j]] = K_AIR;
  b->moved += n;
  return 1;
}
G1_FN void g1_flag(g1_board *b, int f) {
  if (!b->flags) b->flag_tick = b->t;
  b->flags |= f;
}

// Events of one tick, in the order they were queued: cell, and 0 extend, 1 retract, 2 short retract.
typedef struct { int n; unsigned char cell[G1_MAXEV], kind[G1_MAXEV]; unsigned short state[G1_MAXEV]; } g1_events;

// A driver set or cleared by command: the piston's neighbour update (checkIfExtend).
G1_FN void g1_command(g1_board *b, g1_events *q, int cell, int on, int off_tick) {
  unsigned short v = b->c[cell];
  if (q->n >= G1_MAXEV) { g1_flag(b, F_OVERFLOW); return; }
  if (on) {
    if (b->drv[cell] || !g1_is_piston(v) || (v & C_EXT)) { g1_flag(b, F_ON_NOT_IDLE); return; }
    b->drv[cell] = (unsigned char)(1 + off_tick);
    g1_res r;
    if (!g1_resolve(&r, b, cell, C_FACE(v), 1)) { g1_flag(b, F_BLOCKED_POWER); return; }
    q->cell[q->n] = (unsigned char)cell; q->kind[q->n] = 0; q->state[q->n++] = v;
  } else {
    if (!b->drv[cell] || !g1_is_piston(v) || !(v & C_EXT)) { g1_flag(b, F_OFF_NOT_EXT); return; }
    b->drv[cell] = 0;
    int d = C_FACE(v);
    unsigned short two = b->c[cell + 2 * g1_step(d)];
    int kind = ((two & C_MOV) && M_FACE(two) == d && M_EXTENDING(two)) ? 2 : 1;
    q->cell[q->n] = (unsigned char)cell; q->kind[q->n] = (unsigned char)kind; q->state[q->n++] = v;
  }
}
G1_FN void g1_event(g1_board *b, int cell, int kind, unsigned short was) {
  unsigned short v = b->c[cell];
  int d = C_FACE(was);
  b->events++;
  if (kind == 0) {
    if (v != was) { g1_flag(b, F_PENDING_MOVED); return; }
    if (!g1_move(b, cell, d, 1)) { g1_flag(b, F_BLOCKED_EVENT); return; }
    b->c[cell] = v | C_EXT;
    return;
  }
  if (v != was) { g1_flag(b, F_PENDING_MOVED); return; }
  int arm = cell + g1_step(d), two = cell + 2 * g1_step(d);
  if (b->c[arm] & C_MOV) g1_final(b, arm);
  int sticky = C_KIND(v) == K_STICKY;
  b->c[cell] = g1_mov((unsigned short)(v & ~C_EXT), d, 0, 1, b->t);
  if (!sticky) { b->c[arm] = K_AIR; return; }
  unsigned short m = b->c[two];
  if ((m & C_MOV) && M_FACE(m) == d && M_EXTENDING(m)) {
    if (!(b->c[arm] & C_MOV) && C_KIND(b->c[arm]) == K_HEAD) { g1_flag(b, F_SPIT_BESIDE_HEAD); return; }
    g1_final(b, two);
    return;
  }
  if (kind == 2) { g1_flag(b, F_SHORT_NO_SPIT); return; }
  if (g1_air(m) || !g1_pushable(m)) { b->c[arm] = K_AIR; return; }
  g1_move(b, cell, d, 0);  // a blocked pull has already cleared the head, and moves nothing
}
// PistonMovingBlockEntity.tick: a moving cell lands in the tick two after it started.
G1_FN void g1_land(g1_board *b) {
  for (int i = 0; i < G1_CELLS; i++) {
    unsigned short v = b->c[i];
    if ((v & C_MOV) && ((b->t - M_START(v)) & 15) >= 2) b->c[i] = g1_settle(b, i, C_BLOCK(v));
  }
}

// ---- random layouts and schedules -------------------------------------------------------------
#define G1_GOLDEN 0x9E3779B97F4A7C15ULL
G1_FN unsigned long long g1_mix(unsigned long long z) {
  z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
  z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
  return z ^ (z >> 31);
}
G1_FN unsigned long long g1_next(unsigned long long *s) { *s += G1_GOLDEN; return g1_mix(*s); }
G1_FN int g1_below(unsigned long long *s, int n) { return (int)(((g1_next(s) >> 32) * (unsigned long long)n) >> 32); }

typedef struct { int w, h, ticks, quiet, p_on, max_len; unsigned char weight[7]; int vertical; } g1_params;
// Door-sized: a 12 x 11 interior, 40 ticks, lying flat (door) or standing (wall). g1.py's PROFILES
// holds the same numbers.
#define G1_DOOR {12, 11, 40, 8, 128, 6, {40, 16, 12, 12, 10, 10, 0}, 0}
#define G1_WALL {12, 11, 40, 8, 128, 6, {40, 16, 12, 12, 10, 10, 0}, 1}

// On a vertical plane a live driver quasi-powers the cell under its own.
G1_FN void g1_qc(g1_board *b, const g1_params *p) {
  if (!p->vertical || b->flags) return;
  for (int i = G1_N; i < G1_CELLS; i++)
    if (b->drv[i] && g1_any_piston(b->c[i - G1_N])) { g1_flag(b, F_QC); return; }
}

// A w x h interior at (1..w, 1..h), ringed with obsidian; cells off the ring are obsidian too.
G1_FN void g1_layout(g1_board *b, const g1_params *p, unsigned long long *s) {
  int tot = 0;
  for (int k = 0; k < 7; k++) tot += p->weight[k];
  for (int i = 0; i < G1_CELLS; i++) {
    int x = i % G1_N, z = i / G1_N;
    b->drv[i] = 0;
    if (x < 1 || z < 1 || x > p->w || z > p->h) { b->c[i] = K_OBS; continue; }
    int r = g1_below(s, tot), k = 0;
    while (r >= p->weight[k]) r -= p->weight[k++];
    // weights: air, stone, slime, honey, piston, sticky piston, obsidian
    unsigned short v = (unsigned short)(k == 0 ? K_AIR : k == 6 ? K_OBS : k + 1);
    if (v == K_PISTON || v == K_STICKY) v |= (unsigned short)(g1_below(s, 4) << 3);
    b->c[i] = v;
  }
  b->t = 0; b->flags = 0; b->flag_tick = -1; b->moved = 0; b->branched = 0; b->events = 0;
}

// Runs `ticks` level ticks. With cmds_in, replays those commands (sorted by tick); otherwise draws
// the schedule from s as it goes: each tick, drivers due go off, then with chance p_on/256 one idle
// piston that can extend now (up to four tries) goes on for 1..max_len ticks, until `quiet` ticks
// before the end. Generated commands are written to cmds_out when it is given. With frames, the
// board and drivers before each tick's inputs (frames 0..ticks) are written there.
G1_FN int g1_run(g1_board *b, const g1_params *p, unsigned long long *s, const g1_cmd *cmds_in, int ncmd,
                 g1_cmd *cmds_out, unsigned short *frames, unsigned char *fdrv) {
  int nout = 0, at = 0;
  for (b->t = 0; b->t < p->ticks && !b->flags; b->t++) {
    int t = b->t;
    if (frames) for (int i = 0; i < G1_CELLS; i++) { frames[t * G1_CELLS + i] = b->c[i]; fdrv[t * G1_CELLS + i] = b->drv[i] != 0; }
    g1_events q;
    q.n = 0;
    if (cmds_in) {
      while (at < ncmd && cmds_in[at].tick < t) at++;
      for (; at < ncmd && cmds_in[at].tick == t && !b->flags; at++) g1_command(b, &q, cmds_in[at].cell, cmds_in[at].on, 0);
    } else {
      for (int i = 0; i < G1_CELLS && !b->flags; i++)
        if (b->drv[i] && b->drv[i] - 1 == t) {
          if (nout >= G1_MAXCMD) { g1_flag(b, F_OVERFLOW); break; }
          if (cmds_out) { cmds_out[nout].tick = (unsigned char)t; cmds_out[nout].cell = (unsigned char)i; cmds_out[nout].on = 0; }
          nout++;
          g1_command(b, &q, i, 0, 0);
        }
      if (!b->flags && t < p->ticks - p->quiet && g1_below(s, 256) < p->p_on) {
        for (int k = 0; k < 4; k++) {
          int i = (1 + g1_below(s, p->h)) * G1_N + 1 + g1_below(s, p->w);
          unsigned short v = b->c[i];
          g1_res r;
          if (!g1_is_piston(v) || (v & C_EXT) || b->drv[i] || (p->vertical && g1_any_piston(b->c[i - G1_N]))
              || !g1_resolve(&r, b, i, C_FACE(v), 1)) continue;
          if (nout >= G1_MAXCMD) { g1_flag(b, F_OVERFLOW); break; }
          if (cmds_out) { cmds_out[nout].tick = (unsigned char)t; cmds_out[nout].cell = (unsigned char)i; cmds_out[nout].on = 1; }
          nout++;
          g1_command(b, &q, i, 1, t + 1 + g1_below(s, p->max_len));
          break;
        }
      }
    }
    g1_qc(b, p);
    for (int e = 0; e < q.n && !b->flags; e++) g1_event(b, q.cell[e], q.kind[e], q.state[e]);
    if (!b->flags) g1_land(b);
    g1_qc(b, p);
  }
  if (frames && !b->flags)
    for (int i = 0; i < G1_CELLS; i++) { frames[p->ticks * G1_CELLS + i] = b->c[i]; fdrv[p->ticks * G1_CELLS + i] = b->drv[i] != 0; }
  return nout;
}

// Replays a firing schedule instead of drivers: piston events (tick, cell, 0 extend or 1 retract) in
// the order the server ran them, each tick's before its landings. A retraction is short (2) when its
// push is still moving, as checkIfExtend decides. An event on a cell that is not a piston in the
// state it needs raises the flag its command would have. Frames as g1_run writes them.
typedef struct { unsigned short tick; unsigned char cell, kind; } g1_fire;
// One piston event of a firing schedule (0 extend, 1 retract); returns 0 once a flag is raised.
G1_FN int g1_fire_one(g1_board *b, int cell, int kind) {
  unsigned short v = b->c[cell];
  if (!g1_is_piston(v)) { g1_flag(b, F_PENDING_MOVED); return 0; }
  if (!kind) {
    if (v & C_EXT) { g1_flag(b, F_ON_NOT_IDLE); return 0; }
    g1_event(b, cell, 0, v);
    return !b->flags;
  }
  if (!(v & C_EXT)) { g1_flag(b, F_OFF_NOT_EXT); return 0; }
  int d = C_FACE(v);
  unsigned short two = b->c[cell + 2 * g1_step(d)];
  g1_event(b, cell, ((two & C_MOV) && M_FACE(two) == d && M_EXTENDING(two)) ? 2 : 1, v);
  return !b->flags;
}
G1_FN void g1_fire_run(g1_board *b, int ticks, const g1_fire *ev, int nev, unsigned short *frames, unsigned char *fdrv) {
  int at = 0;
  for (b->t = 0; b->t < ticks && !b->flags; b->t++) {
    int t = b->t;
    if (frames) for (int i = 0; i < G1_CELLS; i++) { frames[t * G1_CELLS + i] = b->c[i]; fdrv[t * G1_CELLS + i] = 0; }
    while (at < nev && ev[at].tick < t) at++;
    for (; at < nev && ev[at].tick == t && !b->flags; at++)
      if (!g1_fire_one(b, ev[at].cell, ev[at].kind)) break;
    if (!b->flags) g1_land(b);
  }
  if (frames && !b->flags)
    for (int i = 0; i < G1_CELLS; i++) { frames[ticks * G1_CELLS + i] = b->c[i]; fdrv[ticks * G1_CELLS + i] = 0; }
}

G1_FN unsigned long long g1_hash(const g1_board *b) {
  unsigned long long h = 0x6A09E667F3BCC909ULL;
  for (int i = 0; i < G1_CELLS; i++) h = g1_mix(h ^ ((unsigned long long)b->c[i] << 1 | (b->drv[i] != 0)) ^ (unsigned long long)i << 20);
  return h;
}
// One schedule from (seed, id): layout, generated run, and a 32-byte result:
// final-board hash, flags' low byte | flag tick << 8 | flags' high byte << 16, commands, blocks moved,
// branches, events.
typedef struct { unsigned long long hash; unsigned int flags, cmds, moved, branched, events, pad; } g1_out;
G1_FN void g1_one(const g1_params *p, unsigned long long seed, unsigned long long id, g1_out *o) {
  g1_board b;
  unsigned long long s = g1_mix(seed ^ (id * G1_GOLDEN));
  g1_layout(&b, p, &s);
  int n = g1_run(&b, p, &s, 0, 0, 0, 0, 0);
  o->hash = g1_hash(&b);
  o->flags = (unsigned)(b.flags & 0xFF) | (unsigned)(b.flag_tick & 0xFF) << 8 | (unsigned)(b.flags >> 8) << 16;
  o->cmds = (unsigned)n; o->moved = (unsigned)b.moved; o->branched = (unsigned)b.branched; o->events = (unsigned)b.events;
  o->pad = 0;
}
G1_FN unsigned long long g1_check(const g1_out *o, unsigned long long id) {
  return g1_mix(o->hash ^ id * G1_GOLDEN ^ (unsigned long long)o->flags << 32 ^ (unsigned long long)o->moved << 48 ^ o->branched);
}
