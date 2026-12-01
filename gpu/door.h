// Door screen on G1: a W x H doorway in a vertical wall plane, with a margin of M cells, holding a
// mechanism of pistons, sticky pistons, slime, honey and stone. A candidate is a closed rest board
// and two toggle schedules; the evaluator runs open then close as one timeline with G1's own steps
// (g1_command, g1_qc, g1_event, g1_land, g1_qc, in g1_run's order). Shared verbatim by the CUDA
// kernel (door_gpu.py) and the CPU twins (door_twin.c, doorlib.c).
//
// The closed board: the doorway all stone, every other region cell drawn; a piston may rest extended
// with its head, and then its driver is on (a redstone block behind it), so at rest a piston is
// extended exactly when it is driven. A toggle sets the driver behind its cell if there is none and
// clears it otherwise. A hit: nothing flagged; after the open phase nothing is moving and every
// doorway cell is air; after the close phase every cell and driver equals the closed board.
//
// Geometry: region rows 1..h+2m and cols 1..w+2m inside G1's obsidian ring, doorway rows m+1..m+h
// and cols m+1..m+w. Row is y (facing 0 is down), so the doorway's bottom row is the floor.
#include "g1.h"
#define D_SLOTS 16   // toggles per phase
#define D_PHASE 16   // ticks per phase: toggles at phase ticks 0..D_CMDT-1, then everything lands
#define D_CMDT 12

typedef struct { int w, h, m; } door_geo;
typedef struct { int miss, hit; } door_lim;  // iterations without improvement before a chain restarts

// A closed board's cells are rest values (< 64), so one byte each.
typedef struct {
  unsigned char cell[G1_CELLS];
  unsigned char no, nc, mirror, pad;
  unsigned char ot[D_SLOTS], oc[D_SLOTS], ct[D_SLOTS], cc[D_SLOTS];  // tick and cell of each toggle
} door_cand;

// open_t: ticks from the first open toggle to the frame from which the doorway stays air; close_t:
// from the first close toggle to the frame from which every cell and driver stays closed (track only).
typedef struct {
  int flags, flag_tick, hit, door_left, moving, mismatch, open_t, close_t, box, r0, c0, r1, c1, pistons, blocks, energy;
} door_res;

G1_FN int d_region(const door_geo *g, int i) {
  int r = i / G1_N, c = i % G1_N;
  return r >= 1 && c >= 1 && r <= g->h + 2 * g->m && c <= g->w + 2 * g->m;
}
G1_FN int d_door(const door_geo *g, int i) {
  int r = i / G1_N, c = i % G1_N;
  return r > g->m && c > g->m && r <= g->m + g->h && c <= g->m + g->w;
}
G1_FN int d_head_of(unsigned short v) {
  int f = C_FACE(v);
  return K_HEAD | f << 3 | (C_KIND(v) == K_STICKY ? C_EXT : 0);
}

// The closed board made consistent: doorway stone, an extended piston keeps its head and has no
// piston under it or retracts, a head without its extended base goes.
G1_FN void door_fix(const door_geo *g, door_cand *d) {
  unsigned char *c = d->cell;
  for (int i = 0; i < G1_CELLS; i++)
    if (d_door(g, i)) c[i] = K_STONE;
  for (int i = 0; i < G1_CELLS; i++) {
    unsigned short v = c[i];
    if (!d_region(g, i) || !g1_any_piston(v) || !(v & C_EXT)) continue;
    int h = i + g1_step(C_FACE(v));
    // a driven piston above a piston quasi-powers it, which the model flags at once
    if (!d_region(g, h) || d_door(g, h) || c[h] != d_head_of(v) || g1_any_piston(c[i - G1_N])) c[i] = (unsigned char)(v & ~C_EXT);
  }
  for (int i = 0; i < G1_CELLS; i++) {
    unsigned short v = c[i];
    if (!d_region(g, i) || C_KIND(v) != K_HEAD) continue;
    int f = C_FACE(v), base = i - g1_step(f);
    unsigned short bv = c[base];
    if (!d_region(g, base) || !g1_any_piston(bv) || !(bv & C_EXT) || C_FACE(bv) != f || d_head_of(bv) != v) c[i] = K_AIR;
  }
}

G1_FN void door_sort(unsigned char *t, unsigned char *c, int n) {  // stable: a tick's order is its event order
  for (int i = 1; i < n; i++)
    for (int j = i; j > 0 && t[j - 1] > t[j]; j--) {
      unsigned char a = t[j]; t[j] = t[j - 1]; t[j - 1] = a;
      a = c[j]; c[j] = c[j - 1]; c[j - 1] = a;
    }
}
// The close schedule a mirrored candidate runs: the open toggles in reverse, at mirrored ticks.
G1_FN void door_mirror(const door_cand *d, unsigned char *t, unsigned char *c) {
  int n = d->no, last = n ? d->ot[n - 1] : 0;
  for (int j = 0; j < n; j++) { t[j] = (unsigned char)(last - d->ot[n - 1 - j]); c[j] = d->oc[n - 1 - j]; }
}

G1_FN int d_cell(const door_geo *g, unsigned long long *s) {
  return (1 + g1_below(s, g->h + 2 * g->m)) * G1_N + 1 + g1_below(s, g->w + 2 * g->m);
}
G1_FN int d_free_cell(const door_geo *g, unsigned long long *s) {  // a region cell outside the doorway
  for (;;) { int i = d_cell(g, s); if (!d_door(g, i)) return i; }
}
G1_FN int d_piston_cell(const door_geo *g, const door_cand *d, unsigned long long *s) {
  for (int k = 0; k < 32; k++) { int i = d_cell(g, s); if (g1_any_piston(d->cell[i])) return i; }
  return d_cell(g, s);
}
// air, stone, slime, honey, piston, sticky piston, out of 100
G1_FN void d_put(const door_geo *g, door_cand *d, int i, int air, unsigned long long *s) {
  int r = g1_below(s, 100), v;
  if (r < air) v = K_AIR;
  else {
    r = g1_below(s, 100);
    v = r < 18 ? K_STONE : r < 38 ? K_SLIME : r < 50 ? K_HONEY : r < 68 ? K_PISTON : K_STICKY;
  }
  if (v == K_PISTON || v == K_STICKY) {
    v |= g1_below(s, 4) << 3;
    if (g1_below(s, 2)) {
      int h = i + g1_step(C_FACE(v));
      if (d_region(g, h) && !d_door(g, h)) { v |= C_EXT; d->cell[h] = (unsigned char)d_head_of((unsigned short)v); }
    }
  }
  d->cell[i] = (unsigned char)v;
}

// A fresh candidate. Half are seeded: each doorway edge cell gets, with chance 7/8, an extended
// sticky piston two cells out facing it, toggled in the first ticks, as the simplest door pulls it.
G1_FN void door_init(const door_geo *g, door_cand *d, unsigned long long *s) {
  int seeded = g1_below(s, 2);
  for (int i = 0; i < G1_CELLS; i++) d->cell[i] = d_region(g, i) ? K_AIR : K_OBS;
  for (int i = 0; i < G1_CELLS; i++)
    if (d_region(g, i) && !d_door(g, i)) d_put(g, d, i, seeded ? 94 : 60, s);
  d->no = 0;
  if (seeded)
    for (int i = 0; i < G1_CELLS; i++) {
      if (!d_door(g, i)) continue;
      // top and bottom rows pull up and down, so side pullers never stack (QC); the rest pull sideways
      int r = i / G1_N, f = r == g->m + 1 ? 0 : r == g->m + g->h ? 1 : 2 + g1_below(s, 2);
      if (f >= 2 && d_door(g, i + g1_step(f))) f ^= 1;
      int o = i + g1_step(f), pp = o + g1_step(f);
      if (d_door(g, o) || !d_region(g, pp) || g1_below(s, 8) == 0) continue;
      d->cell[pp] = (unsigned char)(K_STICKY | g1_opp(f) << 3 | C_EXT);
      d->cell[o] = (unsigned char)d_head_of(d->cell[pp]);
      if (d->no < D_SLOTS) { d->ot[d->no] = (unsigned char)g1_below(s, 3); d->oc[d->no++] = (unsigned char)pp; }
    }
  door_fix(g, d);
  int extra = seeded ? g1_below(s, 2) : 1 + g1_below(s, 4);
  for (int k = 0; k < extra && d->no < D_SLOTS; k++) {
    d->ot[d->no] = (unsigned char)g1_below(s, 4); d->oc[d->no++] = (unsigned char)d_piston_cell(g, d, s);
  }
  d->mirror = g1_below(s, 4) != 0;
  d->nc = d->mirror ? 0 : (unsigned char)(1 + g1_below(s, 4));
  for (int k = 0; k < d->nc; k++) { d->ct[k] = (unsigned char)g1_below(s, 4); d->cc[k] = (unsigned char)d_piston_cell(g, d, s); }
  for (int k = d->no; k < D_SLOTS; k++) d->ot[k] = d->oc[k] = 0;
  for (int k = d->nc; k < D_SLOTS; k++) d->ct[k] = d->cc[k] = 0;
  d->pad = 0;
  door_sort(d->ot, d->oc, d->no);
  door_sort(d->ct, d->cc, d->nc);
}

G1_FN void d_sched(const door_geo *g, const door_cand *d, unsigned char *t, unsigned char *c, unsigned char *n,
                   unsigned long long *s) {
  int op = g1_below(s, 5);
  if (op == 0 && *n < D_SLOTS) {  // add at a random place in the list: the sort keeps it there among its tick
    int at = g1_below(s, *n + 1);
    for (int k = *n; k > at; k--) { t[k] = t[k - 1]; c[k] = c[k - 1]; }
    t[at] = (unsigned char)g1_below(s, D_CMDT); c[at] = (unsigned char)d_piston_cell(g, d, s);
    (*n)++;
  } else if (op == 1 && *n > 1) {
    int at = g1_below(s, *n);
    for (int k = at; k + 1 < *n; k++) { t[k] = t[k + 1]; c[k] = c[k + 1]; }
    (*n)--;
    t[*n] = c[*n] = 0;
  } else if (*n) {
    int at = g1_below(s, *n);
    if (op == 2) {
      int nt = t[at] + (g1_below(s, 2) ? 1 : -1) * (1 + g1_below(s, 2));
      t[at] = (unsigned char)(nt < 0 ? 0 : nt >= D_CMDT ? D_CMDT - 1 : nt);
    } else if (op == 3) c[at] = (unsigned char)d_piston_cell(g, d, s);
    else if (at + 1 < *n) {  // swap with the next one, ticks kept in place
      unsigned char a = c[at]; c[at] = c[at + 1]; c[at + 1] = a;
    }
  }
  door_sort(t, c, *n);
}

G1_FN void door_mutate(const door_geo *g, door_cand *d, unsigned long long *s) {
  int op = g1_below(s, 100);
  if (op < 45) {
    int i = d_free_cell(g, s);
    unsigned short v = d->cell[i];
    if (op < 12 && g1_any_piston(v)) {
      if (g1_below(s, 2)) v = (unsigned short)((v & ~0x38) | g1_below(s, 4) << 3 | (v & C_EXT));
      else v ^= C_EXT;
      if (v & C_EXT) {
        int h = i + g1_step(C_FACE(v));
        if (d_region(g, h) && !d_door(g, h)) d->cell[h] = (unsigned char)d_head_of(v);
      }
      d->cell[i] = (unsigned char)v;
    } else d_put(g, d, i, op < 25 ? 100 : 35, s);
    door_fix(g, d);
  } else if (op < 70) d_sched(g, d, d->ot, d->oc, &d->no, s);
  else if (op < 94) {
    if (d->mirror) d_sched(g, d, d->ot, d->oc, &d->no, s);
    else d_sched(g, d, d->ct, d->cc, &d->nc, s);
  } else {
    if (d->mirror) { door_mirror(d, d->ct, d->cc); d->nc = d->no; door_sort(d->ct, d->cc, d->nc); }
    else { for (int k = 0; k < D_SLOTS; k++) d->ct[k] = d->cc[k] = 0; d->nc = 0; }
    d->mirror ^= 1;
  }
}

// One open-close run. With track, the box of every non-air cell in every frame (and the doorway)
// and the close time are measured too. Frames as g1_run writes them: board and drivers before each
// tick's inputs, 0..2 * D_PHASE, or up to the tick a flag was raised in.
G1_FN void door_eval(const door_geo *g, const door_cand *d, door_res *r, int track, unsigned short *frames,
                     unsigned char *fdrv) {
  g1_board b;
  g1_params p;
  p.vertical = 1;
  unsigned char ts[2][D_SLOTS], cs[2][D_SLOTS];
  int n[2] = {d->no, d->mirror ? d->no : d->nc};
  for (int k = 0; k < d->no; k++) { ts[0][k] = d->ot[k]; cs[0][k] = d->oc[k]; }
  if (d->mirror) door_mirror(d, ts[1], cs[1]);
  else for (int k = 0; k < d->nc; k++) { ts[1][k] = d->ct[k]; cs[1][k] = d->cc[k]; }
  r->pistons = 0; r->blocks = 0;
  for (int i = 0; i < G1_CELLS; i++) {
    b.c[i] = d->cell[i];
    r->blocks += d_region(g, i) && b.c[i] != K_AIR;
    b.drv[i] = g1_any_piston(b.c[i]) && (b.c[i] & C_EXT);
    r->pistons += g1_any_piston(b.c[i]);
  }
  b.t = 0; b.flags = 0; b.flag_tick = -1; b.moved = 0; b.branched = 0; b.events = 0;
  int wh = g->w * g->h, r0 = g->m + 1, c0 = g->m + 1, r1 = g->m + g->h, c1 = g->m + g->w;
  // bad0, bad1: the last frame with a doorway cell filled, or with the board unlike the closed one
  int bad0 = n[0] ? ts[0][0] : 0, bad1 = n[1] ? ts[1][0] : 0;
  r->door_left = wh;
  r->moving = 1; r->mismatch = G1_CELLS;
  g1_qc(&b, &p);  // the closed board's own drivers, before any command can clear them
  for (int ph = 0; ph < 2 && !b.flags; ph++) {
    for (int t = 0; t < D_PHASE && !b.flags; t++) {
      b.t = ph * D_PHASE + t;
      if (frames) for (int i = 0; i < G1_CELLS; i++) { frames[b.t * G1_CELLS + i] = b.c[i]; fdrv[b.t * G1_CELLS + i] = b.drv[i] != 0; }
      if (track && ph == 0 && t == 0)
        for (int i = 0; i < G1_CELLS; i++)
          if (d_region(g, i) && b.c[i] != K_AIR) {
            int rr = i / G1_N, cc = i % G1_N;
            if (rr < r0) r0 = rr; if (rr > r1) r1 = rr; if (cc < c0) c0 = cc; if (cc > c1) c1 = cc;
          }
      g1_events q;
      q.n = 0;
      for (int k = 0; k < n[ph] && !b.flags; k++)
        if (ts[ph][k] == t) g1_command(&b, &q, cs[ph][k], !b.drv[cs[ph][k]], 0);
      g1_qc(&b, &p);
      for (int e = 0; e < q.n && !b.flags; e++) g1_event(&b, q.cell[e], q.kind[e], q.state[e]);
      if (!b.flags) g1_land(&b);
      g1_qc(&b, &p);
      if (b.flags) break;
      if (ph == 0) {
        for (int i = 0; i < G1_CELLS; i++)
          if (d_door(g, i) && b.c[i] != K_AIR) { bad0 = t + 1; break; }
      }
      if (track) {
        int same = 1;
        for (int i = 0; i < G1_CELLS; i++) {
          if (!d_region(g, i)) continue;
          if (b.c[i] != K_AIR) {
            int rr = i / G1_N, cc = i % G1_N;
            if (rr < r0) r0 = rr; if (rr > r1) r1 = rr; if (cc < c0) c0 = cc; if (cc > c1) c1 = cc;
          }
          if (b.c[i] != d->cell[i] || (b.drv[i] != 0) != (g1_any_piston(d->cell[i]) && (d->cell[i] & C_EXT))) same = 0;
        }
        if (ph == 1 && !same) bad1 = t + 1;
      }
    }
    if (b.flags) break;
    int mov = 0, left = 0, mis = 0;
    for (int i = 0; i < G1_CELLS; i++) {
      mov += (b.c[i] & C_MOV) != 0;
      left += d_door(g, i) && b.c[i] != K_AIR;
      mis += b.c[i] != d->cell[i] || (b.drv[i] != 0) != (g1_any_piston(d->cell[i]) && (d->cell[i] & C_EXT));
    }
    if (ph == 0) { r->door_left = left; r->moving = mov; }
    else r->mismatch = mis;
  }
  if (frames && !b.flags)
    for (int i = 0; i < G1_CELLS; i++) { frames[2 * D_PHASE * G1_CELLS + i] = b.c[i]; fdrv[2 * D_PHASE * G1_CELLS + i] = b.drv[i] != 0; }
  r->flags = b.flags; r->flag_tick = b.flag_tick;
  r->hit = !b.flags && r->door_left == 0 && r->moving == 0 && r->mismatch == 0;
  r->open_t = n[0] ? bad0 + 1 - ts[0][0] : 0;
  r->close_t = n[1] ? bad1 + 1 - ts[1][0] : 0;
  r->r0 = r0; r->c0 = c0; r->r1 = r1; r->c1 = c1;
  r->box = track ? (r1 - r0 + 1) * (c1 - c0 + 1) : 0;
}

// Lower is better. A hit: 8 per box cell, 4 per piston, 2 per block (so idle blocks go, and the box
// can shrink after them), 1 per open and close tick. A miss, above
// every hit: 32 per doorway cell left, 8 per cell not restored, 16 if anything still moves when open.
G1_FN int door_score(const door_geo *g, const door_cand *d, door_res *r) {
  door_eval(g, d, r, 0, 0, 0);
  if (r->hit) door_eval(g, d, r, 1, 0, 0);
  int wh = g->w * g->h;
  if (r->flags) r->energy = 4096 + 32 * wh + 1024;
  else if (!r->hit) r->energy = 4096 + 32 * r->door_left + 8 * (r->mismatch < 64 ? r->mismatch : 64) + (r->moving ? 16 : 0);
  else r->energy = 8 * r->box + 4 * r->pistons + 2 * r->blocks + r->open_t + r->close_t;
  return r->energy;
}

// ---- annealing chains -----------------------------------------------------------------------------
// A chain is a pure function of (seed, id) and its iteration count. A worse candidate is taken with
// chance 2^-(dE / 4), integers only, so the kernel and the twins agree bit for bit.
typedef struct {
  door_cand cur;
  unsigned long long s;
  int e, best, best_hit, stale;
  unsigned int evals, hits, found, restarts;
} door_chain;
#define D_NONE 0x7FFFFFFF

G1_FN void door_chain_init(door_chain *ch, unsigned long long seed, unsigned long long id) {
  ch->s = g1_mix(seed ^ (id * G1_GOLDEN));
  ch->e = ch->best = ch->best_hit = D_NONE;
  ch->stale = D_NONE;
  ch->evals = ch->hits = ch->found = ch->restarts = 0;
  for (int i = 0; i < (int)sizeof(door_cand); i++) ((unsigned char *)&ch->cur)[i] = 0;
}
// One iteration. Returns 1 when the chain has just taken a hit better than any since its last
// restart; the caller records ch->cur, whose result is in *r. hits counts evaluations that hit.
G1_FN int door_chain_step(const door_geo *g, const door_lim *L, door_chain *ch, door_res *r) {
  int limit = ch->best_hit != D_NONE ? L->hit : L->miss, take = 1, hit;
  if (ch->stale >= limit) {
    door_init(g, &ch->cur, &ch->s);
    ch->e = ch->best = door_score(g, &ch->cur, r);
    ch->best_hit = D_NONE; ch->stale = 0; ch->restarts++;
    hit = r->hit;
  } else {
    door_cand nx = ch->cur;
    door_mutate(g, &nx, &ch->s);
    int e = door_score(g, &nx, r), de = e - ch->e;
    hit = r->hit;
    take = de <= 0 || ((de >> 2) < 16 && g1_below(&ch->s, 65536) < (65536 >> (de >> 2)));
    if (take) { ch->cur = nx; ch->e = e; }
    if (ch->e < ch->best) { ch->best = ch->e; ch->stale = 0; } else ch->stale++;
  }
  ch->evals++;
  ch->hits += hit;
  if (!take || !hit) return 0;
  if (ch->best_hit == D_NONE) ch->found++;
  if (ch->e >= ch->best_hit) return 0;
  ch->best_hit = ch->e;
  return 1;
}

G1_FN unsigned long long door_hash(const door_cand *d) {
  unsigned long long h = 0x6A09E667F3BCC909ULL;
  const unsigned char *p = (const unsigned char *)d;
  for (int i = 0; i < (int)sizeof(door_cand); i++) h = g1_mix(h ^ p[i] ^ (unsigned long long)i << 20);
  return h;
}
// The 32-byte verify result of a chain.
typedef struct { unsigned long long hash, s; int e, best_hit; unsigned int hits, found; } door_out;
G1_FN void door_out_of(const door_chain *ch, door_out *o) {
  o->hash = door_hash(&ch->cur); o->s = ch->s; o->e = ch->e; o->best_hit = ch->best_hit; o->hits = ch->hits; o->found = ch->found;
}
