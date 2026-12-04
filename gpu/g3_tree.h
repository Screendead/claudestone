// The pruned tree walk over one draw's holes (g3_search.py --walk tree), shared by the CUDA kernel and
// the CPU twin like g3.h, which must be included first with G3_TREE defined.
//
// A node is the build with some holes given letters and the rest PENDING (g3.h's G3_PENDING), run from a
// snapshot taken at a frame boundary. It runs until a verdict (the first doorway row that differs, or the
// end of the schedule), a flag, or the first access to a pending hole. On that access it branches: one
// child per letter of that hole, each resuming from the start of the frame in which the access came. A
// verdict stands for every completion of the holes still pending, since no pending cell was read or
// written up to and including the doorway row that decided it. The doorway check (g3_tree_row) is
// redsim's: a cell that is not pending and differs fails the row whatever the pending holes hold.
// Every letter the support rule allows makes a child, even one that leaves its pending holes no legal
// completion (a leaf that covers nothing), as redsim's walk has it.
//
// Support legality (redsim's semantics, probe --walk tree): every block with a canSurvive must survive
// where the build puts it, judged on the whole placed build. Per draw that is a domain per hole (the
// letters the fixed blocks allow: its own survival on them, theirs on it) and pair constraints between
// two holes (the block in hole dep survives only on some letters of hole sup), which the driver computes
// from redsim's table (g3support.py). A node stands for the legal completions of its pending holes,
// counted exactly (g3_count).
#ifndef G3_TREE
#error "g3_tree.h needs g3.h built with G3_TREE"
#endif
#define G3_DW ((G3_MAXALPHA + 31) / 32)
#define G3_NOLET 255
#ifndef G3_MAXPAIR
#define G3_MAXPAIR 32
#endif

typedef struct {
  int k, nalpha, npair;
  int cmd[G3_MAXK], cell[G3_MAXK];
  unsigned int unary[G3_MAXK][G3_DW];
  unsigned char dep[G3_MAXPAIR], sup[G3_MAXPAIR];
  unsigned int ok[G3_MAXPAIR][G3_MAXALPHA][G3_DW];    // per letter of dep: the letters of sup it survives on
  unsigned int okt[G3_MAXPAIR][G3_MAXALPHA][G3_DW];   // per letter of sup: the letters of dep that survive on it
  unsigned char cls[G3_MAXK][G3_MAXALPHA];            // letters of a hole alike in every pair it is in
} g3_draw;

typedef struct {
  unsigned char let[G3_MAXK];       // G3_NOLET while pending
  unsigned char path[G3_MAXK];      // the letters in the order the walk gave them: the canonical order
  int depth;
  unsigned int dom[G3_MAXK][G3_DW];
} g3_meta;

G3_FN int g3_has(const unsigned int *m, int a) { return (m[a >> 5] >> (a & 31)) & 1; }
G3_FN int g3_popc(const unsigned int *m) {
  int n = 0;
  for (int w = 0; w < G3_DW; w++) { unsigned int x = m[w]; while (x) { x &= x - 1; n++; } }
  return n;
}

G3_FN void g3_meta_root(g3_meta *M, const g3_draw *D) {
  M->depth = 0;
  for (int j = 0; j < G3_MAXK; j++) {
    M->let[j] = G3_NOLET; M->path[j] = G3_NOLET;
    for (int w = 0; w < G3_DW; w++) M->dom[j][w] = j < D->k ? D->unary[j][w] : 0;
  }
}

// Hole j gets letter a: the pending holes paired with it keep the letters that agree with it.
G3_FN void g3_assign(g3_meta *M, const g3_draw *D, int j, int a) {
  M->let[j] = (unsigned char)a;
  M->path[M->depth++] = (unsigned char)a;
  for (int p = 0; p < D->npair; p++) {
    if (D->dep[p] == j && M->let[D->sup[p]] == G3_NOLET)
      for (int w = 0; w < G3_DW; w++) M->dom[D->sup[p]][w] &= D->ok[p][a][w];
    if (D->sup[p] == j && M->let[D->dep[p]] == G3_NOLET)
      for (int w = 0; w < G3_DW; w++) M->dom[D->dep[p]][w] &= D->okt[p][a][w];
  }
}

// The legal completions of the pending holes: with no pair between two pending holes, the product of
// their domains; else the sum over the letters of one hole in such a pair, a class of alike letters
// counted once.
G3_BIG unsigned long long g3_count(const g3_meta *M, const g3_draw *D) {
  int x = -1;
  for (int p = 0; p < D->npair && x < 0; p++)
    if (M->let[D->dep[p]] == G3_NOLET && M->let[D->sup[p]] == G3_NOLET) x = D->dep[p];
  if (x < 0) {
    unsigned long long n = 1;
    for (int j = 0; j < D->k; j++) if (M->let[j] == G3_NOLET) n *= (unsigned long long)g3_popc(M->dom[j]);
    return n;
  }
  unsigned char rep[G3_MAXALPHA], seen[G3_MAXALPHA], mult[G3_MAXALPHA];
  int ns = 0;
  for (int c = 0; c < D->nalpha; c++) seen[c] = 255;
  for (int a = 0; a < D->nalpha; a++) {
    if (!g3_has(M->dom[x], a)) continue;
    int c = D->cls[x][a];
    if (seen[c] == 255) { seen[c] = (unsigned char)ns; rep[ns] = (unsigned char)a; mult[ns] = 0; ns++; }
    mult[seen[c]]++;
  }
  unsigned long long total = 0;
  for (int s = 0; s < ns; s++) {
    g3_meta m = *M;
    g3_assign(&m, D, x, rep[s]);
    total += mult[s] * g3_count(&m, D);
  }
  return total;
}

// ---- running a node -------------------------------------------------------------------------------
enum { G3_FAIL, G3_PASS, G3_FLAGGED, G3_BRANCH, G3_STOPPED };
// A node's doorway check of row `row`, as redsim's tree walk makes it (a harness read: no touch): 1 if a
// watched cell that is not pending differs from the original door, whatever the pending holes hold; else
// -1 - w for the first pending watched cell w, whose hole the walk branches on; else 0.
G3_FN int g3_tree_row(const g3_level *L, const g3_case *C, int row) {
  int first = -1;
  for (int w = 0; w < C->nwatch; w++) {
    unsigned short c = RAW(L, C->watch[w]);
    if (c == G3_PENDING) { if (first < 0) first = w; }
    else if (KIND(c) != C->ref[row * G3_MAXWATCH + w]) return 1;
  }
  return first < 0 ? 0 : -1 - first;
}
// Runs frames from the level as it is. With stop >= 0, returns G3_STOPPED after that many frames (the
// start of a branching frame, found by an earlier run of the same node). *row: the row that differs;
// *hole: the hole to branch on (touched first in the frame, or the doorway's first pending cell);
// *frames: frames completed before the verdict's or the branch's frame ended (a branch's frame is not
// counted: the child resumes before it).
G3_BIG int g3_node_run(g3_level *L, const g3_case *C, const g3_draw *D, int stop, int *row, int *hole, int *frames) {
  int n = 0, r;
  for (;;) {
    if (stop >= 0 && n == stop) { *frames = n; return G3_STOPPED; }
    if (!g3_advance(L, C, &r)) break;
    int cell = -1;
    if (L->flags & F_PENDING) cell = L->touch;
    else if (r >= 0 && !L->flags) {
      int v = g3_tree_row(L, C, r);
      if (v == 1) { *row = r; *frames = n + 1; return G3_FAIL; }
      if (v < 0) cell = C->watch[-1 - v];
    }
    if (cell >= 0) {
      *hole = -1;
      for (int j = 0; j < D->k; j++) if (D->cell[j] == cell) *hole = j;
      *frames = n;
      return G3_BRANCH;
    }
    n++;
  }
  *frames = n;
  return L->flags ? G3_FLAGGED : G3_PASS;
}
// ---- snapshots at frame boundaries -----------------------------------------------------------------
// Everything a level carries from one frame to the next; its cells as the ones written since the ground
// (g3_write_raw lists each once in a tree build). The queues of a frame in progress are empty here.
#ifndef G3_SNAPC
#define G3_SNAPC 384
#endif
typedef struct {
  int t, sub, frame, nst, ev_head, nev, ntk, npend, nfree, ntog, ndirty, phase_cycle, phase_half, phase_tick, row;
  g3_st st[G3_MAXST];
  g3_ev ev[G3_MAXEV];
  g3_be be[G3_MAXBE];
  unsigned char freel[G3_MAXBE];
  g3_tk tk[G3_MAXTK], pend[G3_MAXTK];
  unsigned short tog_cell[G3_MAXTOG];
  int tog_t[G3_MAXTOG];
  unsigned short cell[G3_SNAPC], val[G3_SNAPC];
} g3_snap;
// 0 if the level has written more cells than a snapshot holds.
G3_BIG int g3_snap_save(const g3_level *L, g3_snap *S) {
  if (L->ndirty < 0 || L->ndirty > G3_SNAPC) return 0;
  S->t = L->t; S->sub = L->sub; S->frame = L->frame; S->nst = L->nst; S->ev_head = L->ev_head; S->nev = L->nev; S->ntk = L->ntk;
  S->npend = L->npend; S->nfree = L->nfree; S->ntog = L->ntog; S->ndirty = L->ndirty; S->phase_cycle = L->phase_cycle;
  S->phase_half = L->phase_half; S->phase_tick = L->phase_tick; S->row = L->row;
  for (int i = 0; i < L->nst; i++) S->st[i] = L->st[i];
  for (int i = 0; i < G3_MAXEV; i++) S->ev[i] = L->ev[i];
  for (int i = 0; i < G3_MAXBE; i++) { S->be[i] = L->be[i]; S->freel[i] = L->freel[i]; }
  for (int i = 0; i < L->ntk; i++) S->tk[i] = L->tk[i];
  for (int i = 0; i < L->npend; i++) S->pend[i] = L->pend[i];
  for (int i = 0; i < L->ntog; i++) { S->tog_cell[i] = L->tog_cell[i]; S->tog_t[i] = L->tog_t[i]; }
  for (int i = 0; i < L->ndirty; i++) { S->cell[i] = L->dirty[i]; S->val[i] = RAW(L, L->dirty[i]); }
  return 1;
}
G3_BIG void g3_snap_load(g3_level *L, const g3_snap *S, const unsigned short *ground) {
  g3_reset(L, ground);
  L->t = S->t; L->sub = S->sub; L->frame = S->frame; L->nst = S->nst; L->ev_head = S->ev_head; L->nev = S->nev; L->ntk = S->ntk;
  L->npend = S->npend; L->nfree = S->nfree; L->ntog = S->ntog; L->phase_cycle = S->phase_cycle; L->phase_half = S->phase_half;
  L->phase_tick = S->phase_tick; L->row = S->row; L->result = -1;
  for (int i = 0; i < S->nst; i++) L->st[i] = S->st[i];
  for (int i = 0; i < G3_MAXEV; i++) L->ev[i] = S->ev[i];
  for (int i = 0; i < G3_MAXBE; i++) { L->be[i] = S->be[i]; L->freel[i] = S->freel[i]; }
  for (int i = 0; i < S->ntk; i++) L->tk[i] = S->tk[i];
  for (int i = 0; i < S->npend; i++) L->pend[i] = S->pend[i];
  for (int i = 0; i < S->ntog; i++) { L->tog_cell[i] = S->tog_cell[i]; L->tog_t[i] = S->tog_t[i]; }
  for (int i = 0; i < S->ndirty; i++) g3_write_raw(L, S->cell[i], S->val[i]);
}

// Gives hole j its letter in the level (the build was placed strict, so a raw write is the placement).
G3_FN void g3_place_letter(g3_level *L, const g3_case *C, const g3_draw *D, int j, int a) {
  RAW(L, D->cell[j]) = C->alpha[a];
}

// Places the build with hole j given letter let[j], or PENDING where let[j] is G3_NOLET (frame 0).
G3_BIG void g3_begin_holes(g3_level *L, const g3_case *C, const unsigned short *ground, const g3_draw *D, const unsigned char *let) {
  g3_cand none;
  none.k = 0;
  g3_begin(L, C, ground, &none);
  for (int j = 0; j < D->k; j++) RAW(L, D->cell[j]) = let[j] == G3_NOLET ? (unsigned short)G3_PENDING : C->alpha[let[j]];
}

// ---- the metamorphic gate -------------------------------------------------------------------------
// One test: a random full candidate of the draw, a random nonempty set P of its holes made pending. If
// that run reaches a verdict without touching P, the candidate itself and one with random other letters
// in P must reach the same verdict in the same frame, through the same frames (every writable cell but
// P's, block entities included, hashed every frame).
typedef struct { unsigned long long hash; short outcome; unsigned short flags; short frames; unsigned short diffs; } g3_mres;
G3_FN unsigned long long g3_rand(unsigned long long *s) {
  *s += G3_GOLDEN;
  return g3_mix(*s);
}
// outcome: -1 pass, >= 0 the row that differs, -2 flagged, -3 touched a pending hole.
G3_BIG void g3_trace_run(g3_level *L, const g3_case *C, const int *mask, int nmask, int last, short *outcome, short *frames, unsigned long long *h) {
  int r;
  *outcome = -1;
  *h = g3_frame_hash_masked(L, C, mask, nmask);
  while ((last < 0 || L->frame < last) && g3_advance(L, C, &r)) {
    if (L->flags & F_PENDING) { *outcome = -3; break; }
    *h = g3_mix(*h ^ g3_frame_hash_masked(L, C, mask, nmask));
    if (r >= 0 && !L->flags) {
      int v = g3_tree_row(L, C, r);
      if (v == 1) { *outcome = (short)r; break; }
      if (v < 0) { *outcome = -3; break; }
    }
  }
  if (*outcome == -1 && (L->flags & ~F_PENDING)) *outcome = -2;
  *frames = (short)L->frame;
}
G3_BIG void g3_meta_test(g3_level *L, const g3_case *C, const unsigned short *ground, const g3_draw *D, unsigned long long seed, g3_mres *o) {
  unsigned long long s = seed;
  unsigned char let[G3_MAXK], pend[G3_MAXK];
  int mask[G3_MAXK], nmask = 0, pm = 0;
  for (int j = 0; j < D->k; j++) let[j] = (unsigned char)(g3_rand(&s) % (unsigned long long)C->nalpha);
  while (!pm) pm = (int)(g3_rand(&s) & ((1u << D->k) - 1));
  for (int j = 0; j < D->k; j++) {
    pend[j] = (pm >> j) & 1 ? (unsigned char)G3_NOLET : let[j];
    if ((pm >> j) & 1) mask[nmask++] = D->cell[j];
  }
  short out0, fr0;
  unsigned long long h0;
  g3_begin_holes(L, C, ground, D, pend);
  g3_trace_run(L, C, mask, nmask, -1, &out0, &fr0, &h0);
  o->outcome = out0; o->frames = fr0; o->hash = h0; o->flags = (unsigned short)L->flags; o->diffs = 0;
  if (out0 == -3) return;
  for (int rep = 0; rep < 2; rep++) {
    if (rep) for (int j = 0; j < D->k; j++) if ((pm >> j) & 1) let[j] = (unsigned char)(g3_rand(&s) % (unsigned long long)C->nalpha);
    short out1, fr1;
    unsigned long long h1;
    g3_begin_holes(L, C, ground, D, let);
    g3_trace_run(L, C, mask, nmask, fr0, &out1, &fr1, &h1);
    if (out1 != out0 || fr1 != fr0 || h1 != h0) o->diffs++;
  }
}

// ---- the verdict hash (probe's --verdict-hash): every legal candidate's verdict, summed ----------------
// code: the row that differs, G3_VPASS, or redsim's refused. idx: hole 0's letter least significant.
#define G3_VPASS (1ULL << 32)
G3_FN unsigned long long g3_vhash(unsigned long long idx, unsigned long long code) {
  return g3_mix((idx ^ code * 0xD6E8FEB86659FD93ULL) + G3_GOLDEN);
}
// The sum over the legal completions of a leaf's pending holes (the space below 2^64).
G3_BIG unsigned long long g3_leaf_hash(const g3_meta *M, const g3_draw *D, unsigned long long code) {
  int x = -1;
  for (int j = 0; j < D->k && x < 0; j++) if (M->let[j] == G3_NOLET) x = j;
  if (x < 0) {
    unsigned long long idx = 0;
    for (int j = D->k - 1; j >= 0; j--) idx = idx * (unsigned long long)D->nalpha + M->let[j];
    return g3_vhash(idx, code);
  }
  unsigned long long sum = 0;
  for (int a = 0; a < D->nalpha; a++) {
    if (!g3_has(M->dom[x], a)) continue;
    g3_meta m = *M;
    g3_assign(&m, D, x, a);
    sum += g3_leaf_hash(&m, D, code);
  }
  return sum;
}
