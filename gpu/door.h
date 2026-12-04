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
//
// A firing candidate (fire set) runs piston events instead of toggles, as g1_fire_run does: its
// wiring is not modelled, so it has no drivers, and its doorway may hold slime or honey. A chain
// given a seed starts every restart from it, perturbed, and mutates it by compaction moves.
#include "g1.h"
#define D_SLOTS 16   // toggles per phase
#define D_FIRE 160   // piston events of a firing candidate, both phases

// Each phase lasts phase ticks; toggles and events fall in its first cmdt, then everything lands.
// drive: a firing candidate is scored as the driver commands a flat harness case places (door_eval's
// how 3), so every hit can be checked on the server; otherwise as piston events.
// mat, the doorway's blocks in a fresh candidate: 0 stone, 1 slime, 2 honey, 3 one of the three per
// candidate, 4 one per cell (3 and 4 add a move that redraws them). deep: seeded candidates pull each
// doorway edge cell that is not a corner with a two-stage puller (door_deep). Neither is scored, and
// at 0 neither draws, so the default chains are the ones before they existed.
typedef struct { int w, h, m, phase, cmdt, drive, mat, deep; } door_geo;
// Iterations without improvement before a chain restarts; random moves applied to a seed at a restart.
typedef struct { int miss, hit, perturb; } door_lim;

// A closed board's cells are rest values (< 64), so one byte each.
typedef struct {
  unsigned char cell[G1_CELLS];
  unsigned char no, nc, mirror, pad;
  unsigned char ot[D_SLOTS], oc[D_SLOTS], ct[D_SLOTS], cc[D_SLOTS];  // tick and cell of each toggle
  unsigned char fire, nf, fpad0, fpad1;
  unsigned char ft[D_FIRE], fc[D_FIRE], fk[D_FIRE];  // global tick, cell, 0 extend or 1 retract, in run order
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
    if (d_door(g, i) && c[i] != K_SLIME && c[i] != K_HONEY) c[i] = K_STONE;
  for (int i = 0; i < G1_CELLS; i++) {
    unsigned short v = c[i];
    if (!d_region(g, i) || !g1_any_piston(v) || !(v & C_EXT)) continue;
    int h = i + g1_step(C_FACE(v));
    // a driven piston above a piston quasi-powers it, which the model flags at once
    if (!d_region(g, h) || d_door(g, h) || c[h] != d_head_of(v) || (!d->fire && g1_any_piston(c[i - G1_N])))
      c[i] = (unsigned char)(v & ~C_EXT);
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

G1_FN int d_mat(unsigned long long *s) { return K_STONE + g1_below(s, 3); }
G1_FN void d_doorway(const door_geo *g, door_cand *d, unsigned long long *s) {
  if (!g->mat) return;
  int one = g->mat < 3 ? K_STONE + g->mat : d_mat(s);
  for (int i = 0; i < G1_CELLS; i++)
    if (d_door(g, i)) d->cell[i] = (unsigned char)(g->mat == 4 ? d_mat(s) : one);
}

// A two-stage puller on the line out of doorway edge cell i (facing f outward), cells o1..o4 from the
// doorway: sticky I at o2 and sticky O at o4, both extended and driven, aimed at the doorway. I off
// pulls the edge block to o1; O off then pulls I back to o3, and I on, I off fetches the block on to
// o2, or, once the edge block has left the line, the block behind it. Returns I's cell, or -1.
G1_FN int door_deep(const door_geo *g, door_cand *d, int i, int f) {
  int st = g1_step(f), o[5];
  for (int k = 1; k <= 4; k++) {
    o[k] = i + k * st;
    if (!d_region(g, o[k]) || d_door(g, o[k])) return -1;
  }
  for (int k = 2; k <= 4; k += 2) {
    d->cell[o[k]] = (unsigned char)(K_STICKY | g1_opp(f) << 3 | C_EXT);
    d->cell[o[k - 1]] = (unsigned char)d_head_of(d->cell[o[k]]);
  }
  return o[2];
}
G1_FN int d_tick(const door_geo *g, int t) { return t < g->cmdt ? t : g->cmdt - 1; }

// A fresh candidate. Half are seeded: each doorway edge cell gets, with chance 7/8, an extended
// sticky piston two cells out facing it, toggled in the first ticks, as the simplest door pulls it.
G1_FN void door_init(const door_geo *g, door_cand *d, unsigned long long *s) {
  int seeded = g1_below(s, 2);
  d->fire = d->nf = d->fpad0 = d->fpad1 = 0;
  for (int k = 0; k < D_FIRE; k++) d->ft[k] = d->fc[k] = d->fk[k] = 0;
  for (int i = 0; i < G1_CELLS; i++) d->cell[i] = d_region(g, i) ? K_AIR : K_OBS;
  for (int i = 0; i < G1_CELLS; i++)
    if (d_region(g, i) && !d_door(g, i)) d_put(g, d, i, seeded ? 94 : 60, s);
  d->no = 0;
  int carrier[4 * D_SLOTS], ncar = 0;
  if (seeded)
    for (int i = 0; i < G1_CELLS; i++) {
      if (!d_door(g, i)) continue;
      // top and bottom rows pull up and down, so side pullers never stack (QC); the rest pull sideways
      int r = i / G1_N, cc = i % G1_N;
      if (g->deep && (r == g->m + 1 || r == g->m + g->h) != (cc == g->m + 1 || cc == g->m + g->w)) {
        int f = r == g->m + 1 ? 0 : r == g->m + g->h ? 1 : cc == g->m + 1 ? 2 : 3;
        if (g1_below(s, 8) == 0) continue;
        int at = door_deep(g, d, i, f);
        if (at < 0) continue;
        if (f >= 2) carrier[ncar++] = at;
        if (d->no < D_SLOTS) { d->ot[d->no] = (unsigned char)g1_below(s, 3); d->oc[d->no++] = (unsigned char)at; }
        continue;
      }
      int f = r == g->m + 1 ? 0 : r == g->m + g->h ? 1 : 2 + g1_below(s, 2);
      if (f >= 2 && d_door(g, i + g1_step(f))) f ^= 1;
      int o = i + g1_step(f), pp = o + g1_step(f);
      if (d_door(g, o) || !d_region(g, pp) || g1_below(s, 8) == 0) continue;
      d->cell[pp] = (unsigned char)(K_STICKY | g1_opp(f) << 3 | C_EXT);
      d->cell[o] = (unsigned char)d_head_of(d->cell[pp]);
      if (d->no < D_SLOTS) { d->ot[d->no] = (unsigned char)g1_below(s, 3); d->oc[d->no++] = (unsigned char)pp; }
    }
  // One side line runs the whole two-stage pull. On a line above or below the doorway, once O has
  // pulled I against itself the upper one's driver quasi-powers the lower, so no close restores it.
  if (ncar && d->no + 3 <= D_SLOTS) {
    int at = carrier[g1_below(s, ncar)], f = C_FACE(d->cell[at]), t = 0;
    for (int k = 0; k < d->no; k++) if (d->oc[k] == at) t = d->ot[k];
    int o3 = at - g1_step(f), o4 = o3 - g1_step(f);
    // 3 apart: a command in the tick a move lands runs before the landing
    t += 3; d->ot[d->no] = (unsigned char)d_tick(g, t); d->oc[d->no++] = (unsigned char)o4;
    for (int k = 0; k < 2; k++) { t += 3; d->ot[d->no] = (unsigned char)d_tick(g, t); d->oc[d->no++] = (unsigned char)o3; }
  }
  d_doorway(g, d, s);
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
    t[at] = (unsigned char)g1_below(s, g->cmdt); c[at] = (unsigned char)d_piston_cell(g, d, s);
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
      t[at] = (unsigned char)(nt < 0 ? 0 : nt >= g->cmdt ? g->cmdt - 1 : nt);
    } else if (op == 3) c[at] = (unsigned char)d_piston_cell(g, d, s);
    else if (at + 1 < *n) {  // swap with the next one, ticks kept in place
      unsigned char a = c[at]; c[at] = c[at + 1]; c[at + 1] = a;
    }
  }
  door_sort(t, c, *n);
}

// ---- firing candidates: compaction moves --------------------------------------------------------
G1_FN void d_fire_sort(door_cand *d) {  // stable by tick: a tick's order is its event order
  for (int i = 1; i < d->nf; i++)
    for (int j = i; j > 0 && d->ft[j - 1] > d->ft[j]; j--) {
      unsigned char a = d->ft[j]; d->ft[j] = d->ft[j - 1]; d->ft[j - 1] = a;
      a = d->fc[j]; d->fc[j] = d->fc[j - 1]; d->fc[j - 1] = a;
      a = d->fk[j]; d->fk[j] = d->fk[j - 1]; d->fk[j - 1] = a;
    }
}
G1_FN void d_fire_drop(door_cand *d, int at) {
  for (int k = at; k + 1 < d->nf; k++) { d->ft[k] = d->ft[k + 1]; d->fc[k] = d->fc[k + 1]; d->fk[k] = d->fk[k + 1]; }
  d->nf--;
  d->ft[d->nf] = d->fc[d->nf] = d->fk[d->nf] = 0;
}
// Every event of cell a goes to cell b, or is dropped when b < 0.
G1_FN void d_fire_retarget(door_cand *d, int a, int b) {
  for (int k = d->nf - 1; k >= 0; k--)
    if (d->fc[k] == a) { if (b < 0) d_fire_drop(d, k); else d->fc[k] = (unsigned char)b; }
}
G1_FN int d_any_cell(const door_geo *g, const door_cand *d, unsigned long long *s, int want) {  // want: 0 block, 1 piston
  for (int k = 0; k < 64; k++) {
    int i = d_free_cell(g, s);
    unsigned short v = d->cell[i];
    if (want ? g1_any_piston(v) : (v == K_STONE || v == K_SLIME || v == K_HONEY || v == K_OBS)) return i;
  }
  return -1;
}
// A phase's event ticks: phase * P .. phase * P + cmdt - 1.
G1_FN int d_clamp_tick(const door_geo *g, int ph, int t) {
  int lo = ph * g->phase, hi = lo + g->cmdt - 1;
  return t < lo ? lo : t > hi ? hi : t;
}
G1_FN void door_mutate_fire(const door_geo *g, door_cand *d, unsigned long long *s) {
  int op = g1_below(s, 100);
  if (op < 14) {  // delete a block
    int i = d_any_cell(g, d, s, 0);
    if (i >= 0) d->cell[i] = K_AIR;
  } else if (op < 22) {  // delete a piston: its events go to another piston, or go
    int i = d_any_cell(g, d, s, 1);
    if (i >= 0) {
      d->cell[i] = K_AIR;
      int j = g1_below(s, 2) ? d_any_cell(g, d, s, 1) : -1;
      d_fire_retarget(d, i, j);
    }
  } else if (op < 34) {  // move a piston (and its head) one cell toward the doorway
    int i = d_any_cell(g, d, s, 1);
    if (i >= 0) {
      int r = i / G1_N, c = i % G1_N, cr2 = 2 * g->m + g->h + 1, cc2 = 2 * g->m + g->w + 1;  // doorway centre, doubled
      int dr = 2 * r < cr2 ? 1 : 2 * r > cr2 ? -1 : 0, dc = 2 * c < cc2 ? 1 : 2 * c > cc2 ? -1 : 0;
      int st = (dr && dc) ? (g1_below(s, 2) ? dr * G1_N : dc) : dr ? dr * G1_N : dc;
      unsigned short v = d->cell[i];
      int hd = (v & C_EXT) ? i + g1_step(C_FACE(v)) : -1, ni = i + st, nh = hd >= 0 ? ni + g1_step(C_FACE(v)) : -1;
      d->cell[i] = K_AIR;
      if (hd >= 0) d->cell[hd] = K_AIR;
      int ok = st && d_region(g, ni) && !d_door(g, ni) && d->cell[ni] == K_AIR
               && (nh < 0 || (d_region(g, nh) && !d_door(g, nh) && d->cell[nh] == K_AIR));
      int bi = ok ? ni : i, bh = ok ? nh : hd;
      d->cell[bi] = (unsigned char)v;
      if (bh >= 0) d->cell[bh] = (unsigned char)d_head_of(v);
      if (ok) d_fire_retarget(d, i, ni);
    }
  } else if (op < 46) {  // stone, slime and honey swap, so one block can carry its neighbours
    int i = d_cell(g, s);
    unsigned short v = d->cell[i];
    if (v == K_STONE || v == K_SLIME || v == K_HONEY) {
      int k = g1_below(s, 2);
      d->cell[i] = (unsigned char)(v == K_STONE ? (k ? K_SLIME : K_HONEY) : v == K_SLIME ? (k ? K_STONE : K_HONEY) : (k ? K_STONE : K_SLIME));
    }
  } else if (op < 54) {  // merge two events of a kind into one tick
    if (d->nf > 1) {
      int a = g1_below(s, d->nf), b = g1_below(s, d->nf);
      if (a != b && d->fk[a] == d->fk[b] && d->ft[a] / g->phase == d->ft[b] / g->phase) d->ft[b] = d->ft[a];
    }
  } else if (op < 62) {  // drop a firing: an event and the next one of its cell
    if (d->nf) {
      int a = g1_below(s, d->nf), c = d->fc[a];
      d_fire_drop(d, a);
      for (int k = a; k < d->nf; k++) if (d->fc[k] == c) { d_fire_drop(d, k); break; }
    }
  } else if (op < 80) {  // shift an event by one or two ticks within its phase
    if (d->nf) {
      int a = g1_below(s, d->nf), t = d->ft[a] + (g1_below(s, 2) ? 1 : -1) * (1 + g1_below(s, 2));
      d->ft[a] = (unsigned char)d_clamp_tick(g, d->ft[a] / g->phase, t);
    }
  } else if (op < 90) {  // swap an event with the next one, ticks kept in place
    if (d->nf > 1) {
      int a = g1_below(s, d->nf - 1);
      unsigned char x = d->fc[a]; d->fc[a] = d->fc[a + 1]; d->fc[a + 1] = x;
      x = d->fk[a]; d->fk[a] = d->fk[a + 1]; d->fk[a + 1] = x;
    }
  } else if (op < 95) {  // a block back
    int i = d_free_cell(g, s);
    if (d->cell[i] == K_AIR) d->cell[i] = (unsigned char)(K_STONE + g1_below(s, 3));
  } else {  // retarget one event to another piston
    int j = d_any_cell(g, d, s, 1);
    if (d->nf && j >= 0) d->fc[g1_below(s, d->nf)] = (unsigned char)j;
  }
  door_fix(g, d);
  d_fire_sort(d);
}

G1_FN void door_mutate(const door_geo *g, door_cand *d, unsigned long long *s) {
  if (d->fire) { door_mutate_fire(g, d, s); return; }
  if (g->mat >= 3 && g1_below(s, 16) == 0) {
    if (g->mat == 3) {
      int v = d_mat(s);
      for (int i = 0; i < G1_CELLS; i++) if (d_door(g, i)) d->cell[i] = (unsigned char)v;
    } else d->cell[(g->m + 1 + g1_below(s, g->h)) * G1_N + g->m + 1 + g1_below(s, g->w)] = (unsigned char)d_mat(s);
    return;
  }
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
// tick's inputs, 0..2 * phase, or up to the tick a flag was raised in. how (0 in a search): bit 0 runs
// a firing candidate's events as driver commands (extend on, retract off), as a harness case places
// them; bit 1 lays the plane flat (no quasi-connectivity).
#ifndef D_INLINE
#ifdef __CUDACC__
#define D_INLINE __device__ static __forceinline__
#else
#define D_INLINE static inline __attribute__((always_inline))
#endif
#endif
// door_eval's body; fire, drivers and vertical as door_eval derives them from how.
D_INLINE void door_run(const door_geo *g, const door_cand *d, door_res *r, int track, unsigned short *frames,
                       unsigned char *fdrv, int fire, int drivers, int vertical) {
  g1_board b;
  g1_params p;
  p.vertical = vertical;
  int P = g->phase;
  unsigned char ts[2][D_SLOTS], cs[2][D_SLOTS];
  int n[2] = {d->no, d->mirror ? d->no : d->nc}, first[2] = {-1, -1};
  if (d->fire) {
    n[0] = n[1] = 0;
    for (int k = d->nf - 1; k >= 0; k--) { int ph = d->ft[k] >= P; first[ph] = d->ft[k] - ph * P; }
  } else {
    for (int k = 0; k < d->no; k++) { ts[0][k] = d->ot[k]; cs[0][k] = d->oc[k]; }
    if (d->mirror) door_mirror(d, ts[1], cs[1]);
    else for (int k = 0; k < d->nc; k++) { ts[1][k] = d->ct[k]; cs[1][k] = d->cc[k]; }
    for (int ph = 0; ph < 2; ph++) if (n[ph]) first[ph] = ts[ph][0];
  }
  r->pistons = 0; r->blocks = 0;
  for (int i = 0; i < G1_CELLS; i++) {
    b.c[i] = d->cell[i];
    r->blocks += d_region(g, i) && b.c[i] != K_AIR;
    b.drv[i] = drivers && g1_any_piston(b.c[i]) && (b.c[i] & C_EXT);
    r->pistons += g1_any_piston(b.c[i]);
  }
  b.t = 0; b.flags = 0; b.flag_tick = -1; b.moved = 0; b.branched = 0; b.events = 0;
  int wh = g->w * g->h, r0 = g->m + 1, c0 = g->m + 1, r1 = g->m + g->h, c1 = g->m + g->w, fe = 0;
  // bad0, bad1: the last frame with a doorway cell filled, or with the board unlike the closed one
  int bad0 = first[0] > 0 ? first[0] : 0, bad1 = first[1] > 0 ? first[1] : 0;
  r->door_left = wh;
  r->moving = 1; r->mismatch = G1_CELLS;
  g1_qc(&b, &p);  // the closed board's own drivers, before any command can clear them
  for (int ph = 0; ph < 2 && !b.flags; ph++) {
    for (int t = 0; t < P && !b.flags; t++) {
      b.t = ph * P + t;
      if (frames) for (int i = 0; i < G1_CELLS; i++) { frames[b.t * G1_CELLS + i] = b.c[i]; fdrv[b.t * G1_CELLS + i] = b.drv[i] != 0; }
      if (track && ph == 0 && t == 0)
        for (int i = 0; i < G1_CELLS; i++)
          if (d_region(g, i) && b.c[i] != K_AIR) {
            int rr = i / G1_N, cc = i % G1_N;
            if (rr < r0) r0 = rr; if (rr > r1) r1 = rr; if (cc < c0) c0 = cc; if (cc > c1) c1 = cc;
          }
      while (fe < d->nf && d->ft[fe] < b.t) fe++;
      if (fire) {
        for (; fe < d->nf && d->ft[fe] == b.t && !b.flags; fe++)
          if (!g1_fire_one(&b, d->fc[fe], d->fk[fe])) break;
        if (!b.flags) g1_land(&b);
      } else {
        g1_events q;
        q.n = 0;
        if (d->fire) {
          for (; fe < d->nf && d->ft[fe] == b.t && !b.flags; fe++) g1_command(&b, &q, d->fc[fe], !d->fk[fe], 0);
        } else {
          for (int k = 0; k < n[ph] && !b.flags; k++)
            if (ts[ph][k] == t) g1_command(&b, &q, cs[ph][k], !b.drv[cs[ph][k]], 0);
        }
        g1_qc(&b, &p);
        for (int e = 0; e < q.n && !b.flags; e++) g1_event(&b, q.cell[e], q.kind[e], q.state[e]);
        if (!b.flags) g1_land(&b);
        g1_qc(&b, &p);
      }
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
          if (b.c[i] != d->cell[i] || (b.drv[i] != 0) != (drivers && g1_any_piston(d->cell[i]) && (d->cell[i] & C_EXT))) same = 0;
        }
        if (ph == 1 && !same) bad1 = t + 1;
      }
    }
    if (b.flags) break;
    int mov = 0, left = 0, mis = 0;
    for (int i = 0; i < G1_CELLS; i++) {
      mov += (b.c[i] & C_MOV) != 0;
      left += d_door(g, i) && b.c[i] != K_AIR;
      mis += b.c[i] != d->cell[i] || (b.drv[i] != 0) != (drivers && g1_any_piston(d->cell[i]) && (d->cell[i] & C_EXT));
    }
    if (ph == 0) { r->door_left = left; r->moving = mov; }
    else r->mismatch = mis;
  }
  if (frames && !b.flags)
    for (int i = 0; i < G1_CELLS; i++) { frames[2 * P * G1_CELLS + i] = b.c[i]; fdrv[2 * P * G1_CELLS + i] = b.drv[i] != 0; }
  r->flags = b.flags; r->flag_tick = b.flag_tick;
  r->hit = !b.flags && r->door_left == 0 && r->moving == 0 && r->mismatch == 0;
  r->open_t = first[0] >= 0 ? bad0 + 1 - first[0] : 0;
  r->close_t = first[1] >= 0 ? bad1 + 1 - first[1] : 0;
  r->r0 = r0; r->c0 = c0; r->r1 = r1; r->c1 = c1;
  r->box = track ? (r1 - r0 + 1) * (c1 - c0 + 1) : 0;
}

// Lower is better. A hit: 8 per box cell, 4 per piston, 2 per block (so idle blocks go, and the box
// can shrink after them), 1 per open and close tick. A miss, above
// every hit: 32 per doorway cell left, 8 per cell not restored, 16 if anything still moves when open.
G1_FN void door_eval(const door_geo *g, const door_cand *d, door_res *r, int track, unsigned short *frames,
                     unsigned char *fdrv, int how) {
  // A toggle candidate on a standing plane, the search's common case, gets its own copy with these
  // known at compile time: on the 3090 the copy with them read at run time costs 3x the rate.
  if (!d->fire && !how) door_run(g, d, r, track, frames, fdrv, 0, 1, 1);
  else door_run(g, d, r, track, frames, fdrv, d->fire && !(how & 1), !d->fire || (how & 1), !(how & 2));
}

G1_FN int door_score(const door_geo *g, const door_cand *d, door_res *r) {
  int how = d->fire && g->drive ? 3 : 0;
  door_eval(g, d, r, 0, 0, 0, how);
  if (r->hit) door_eval(g, d, r, 1, 0, 0, how);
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
// With a seed, a restart takes it after L->perturb random moves instead of a fresh candidate.
G1_FN int door_chain_step(const door_geo *g, const door_lim *L, const door_cand *seed, door_chain *ch, door_res *r) {
  int limit = ch->best_hit != D_NONE ? L->hit : L->miss, take = 1, hit;
  if (ch->stale >= limit) {
    if (seed) {
      ch->cur = *seed;
      for (int k = 0; k < L->perturb; k++) door_mutate(g, &ch->cur, &ch->s);
    } else door_init(g, &ch->cur, &ch->s);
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
