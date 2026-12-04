// G3's CPU twin: g3.h compiled unchanged, on a case from `g3ref compile` and candidates from
// `g3ref draw`. Built with the case's box: -DG3_DX=.. -DG3_DY=.. -DG3_DZ=.. (g3_make.sh).
//
//   g3_twin props                                   every cell code with G3's properties (diff with g3ref props)
//   g3_twin probe CASE CANDS [--threads T]          the probe's outcome per draw, as `probe` prints it, and the rate
//   g3_twin verify CASE CANDS THREADS OUT           the 16-byte result of every candidate (kernel = twin: cmp)
//   g3_twin bench CASE CANDS THREADS [REPS]         candidates/s, with the probe's early exit
//   g3_twin script CASE OUT                         a recorded library test (g3ref script-compile): a frame
//                                                   hash after each command and each tick (g3ref script-judge)
//   g3_twin judge CASE CANDS OUT                    per frame hashes for the original door and every candidate,
//                                                   the whole schedule (twin = redsim: g3_judge.py)
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "g3.h"
#ifdef G3_TREE
#include "g3_tree.h"
#endif

static g3_case CASE;
static unsigned short *GROUND;
static g3_cand *CANDS;
static int *DRAW;
static long NCAND;
static int NOPS, (*OPS)[6];

static void die(const char *m) { fprintf(stderr, "%s\n", m); exit(2); }

static void load_case(const char *path) {
  FILE *f = fopen(path, "r");
  if (!f) die("case file");
  char w[64];
  int dx, dy, dz, n, code;
  memset(&CASE, 0, sizeof CASE);
  GROUND = calloc(G3_N, sizeof *GROUND);
  while (fscanf(f, "%63s", w) == 1) {
    if (!strcmp(w, "g3case")) { if (fscanf(f, "%d", &n) != 1) die("g3case"); }
    else if (!strcmp(w, "dims")) {
      if (fscanf(f, "%d %d %d", &dx, &dy, &dz) != 3) die("dims");
      if (dx != G3_DX || dy != G3_DY || dz != G3_DZ) die("the twin was built for another box: rebuild with this case's dims");
    } else if (!strcmp(w, "abs")) { if (fscanf(f, "%d %d %d", &CASE.ax, &CASE.ay, &CASE.az) != 3) die("abs"); }
    else if (!strcmp(w, "allow")) {
      if (fscanf(f, "%d %d %d %d %d %d", &CASE.lo[0], &CASE.hi[0], &CASE.lo[1], &CASE.hi[1], &CASE.lo[2], &CASE.hi[2]) != 6) die("allow");
    } else if (!strcmp(w, "flush")) { if (fscanf(f, "%d", &CASE.flush) != 1) die("flush"); }
    else if (!strcmp(w, "floor")) {
      if (fscanf(f, "%d %d", &code, &n) != 2) die("floor");
      for (int i = 0, c; i < n; i++) { if (fscanf(f, "%d", &c) != 1) die("floor"); GROUND[c] = (unsigned short)code; }
    } else if (!strcmp(w, "cmds")) {
      if (fscanf(f, "%d", &CASE.ncmd) != 1 || CASE.ncmd > G3_MAXCMD) die("cmds");
      for (int i = 0, c, v; i < CASE.ncmd; i++) {
        if (fscanf(f, "%d %d", &c, &v) != 2) die("cmd");
        CASE.cmd_cell[i] = (unsigned short)c; CASE.cmd_code[i] = (unsigned short)v;
      }
    } else if (!strcmp(w, "input")) { if (fscanf(f, "%d", &CASE.input) != 1) die("input"); }
    else if (!strcmp(w, "schedule")) { if (fscanf(f, "%d %d %d", &CASE.settle, &CASE.cycles, &CASE.half) != 3) die("schedule"); }
    else if (!strcmp(w, "watch")) {
      if (fscanf(f, "%d", &CASE.nwatch) != 1 || CASE.nwatch > G3_MAXWATCH) die("watch");
      for (int i = 0, c; i < CASE.nwatch; i++) { if (fscanf(f, "%d", &c) != 1) die("watch"); CASE.watch[i] = (unsigned short)c; }
    } else if (!strcmp(w, "alpha")) {
      if (fscanf(f, "%d", &CASE.nalpha) != 1 || CASE.nalpha > G3_MAXALPHA) die("alpha");
      for (int i = 0, c; i < CASE.nalpha; i++) { if (fscanf(f, "%d", &c) != 1) die("alpha"); CASE.alpha[i] = (unsigned short)c; }
    } else if (!strcmp(w, "ops")) {
      if (fscanf(f, "%d", &NOPS) != 1) die("ops");
      OPS = malloc((NOPS + 1) * sizeof *OPS);
      for (int i = 0; i < NOPS; i++)
        for (int j = 0; j < 6; j++) if (fscanf(f, "%d", &OPS[i][j]) != 1) die("op");
    } else die(w);
  }
  fclose(f);
  CASE.nframes = 1 + CASE.settle + CASE.cycles * 2 * (1 + CASE.half);
  CASE.nrows = CASE.cycles * 2 * CASE.half;
  if (CASE.nframes > G3_MAXFRAMES) die("schedule too long");
}

static g3_level *new_level(void) {
  g3_level *L = calloc(1, sizeof *L);
  L->ndirty = -1;
  return L;
}

// The original door's doorway, row by row: the probe's reference.
static void reference(void) {
  g3_level *L = new_level();
  g3_cand none = {0};
  int row;
  g3_begin(L, &CASE, GROUND, &none);
  while (g3_advance(L, &CASE, &row))
    if (row >= 0) for (int w = 0; w < CASE.nwatch; w++) CASE.ref[row * G3_MAXWATCH + w] = (unsigned char)KIND(AT(L, CASE.watch[w]));
  if (L->flags) { fprintf(stderr, "the original door is flagged (%#x at frame %d)\n", L->flags, L->flag_frame); exit(1); }
  free(L);
}

static void load_cands(const char *path) {
  FILE *f = fopen(path, "r");
  if (!f) die("candidates file");
  long cap = 1 << 16;
  CANDS = malloc(cap * sizeof *CANDS);
  DRAW = malloc(cap * sizeof *DRAW);
  int d, k;
  while (fscanf(f, "%d %d", &d, &k) == 2) {
    if (NCAND == cap) { cap *= 2; CANDS = realloc(CANDS, cap * sizeof *CANDS); DRAW = realloc(DRAW, cap * sizeof *DRAW); }
    if (k > G3_MAXK) die("k too large");
    g3_cand *c = &CANDS[NCAND];
    c->k = k;
    for (int j = 0, a, b; j < k; j++) {
      if (fscanf(f, "%d %d", &a, &b) != 2) die("candidate");
      c->cmd[j] = (unsigned char)a; c->alpha[j] = (unsigned char)b;
    }
    DRAW[NCAND++] = d;
  }
  fclose(f);
}

static double now(void) {
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec + t.tv_nsec * 1e-9;
}

// ---- threads over the candidates, chunks of 64 ----
typedef struct { long lo, hi; g3_out *out; unsigned long long sum; long next; pthread_mutex_t *mu; long *cursor; } job;
static void *worker(void *arg) {
  job *j = arg;
  g3_level *L = new_level();
  for (;;) {
    pthread_mutex_lock(j->mu);
    long s = *j->cursor;
    *j->cursor += 64;
    pthread_mutex_unlock(j->mu);
    if (s >= j->hi) break;
    long e = s + 64 < j->hi ? s + 64 : j->hi;
    for (long i = s; i < e; i++) {
      g3_out o;
      g3_probe_one(L, &CASE, GROUND, &CANDS[i], &o);
      if (j->out) j->out[i] = o;
      j->sum += g3_check(&o, (unsigned long long)i);
    }
  }
  free(L);
  return 0;
}
static unsigned long long run_all(int threads, g3_out *out) {
  pthread_t th[256];
  job jobs[256];
  pthread_mutex_t mu = PTHREAD_MUTEX_INITIALIZER;
  long cursor = 0;
  unsigned long long sum = 0;
  for (int t = 0; t < threads; t++) {
    jobs[t] = (job){0, NCAND, out, 0, 0, &mu, &cursor};
    pthread_create(&th[t], 0, worker, &jobs[t]);
  }
  for (int t = 0; t < threads; t++) { pthread_join(th[t], 0); sum += jobs[t].sum; }
  return sum;
}

static void props(void) {
  // the codes g3ref props enumerates, in its order, with the same fields
  static unsigned short v[2048];
  int n = 0;
  for (int k = 0; k < 10; k++) v[n++] = (unsigned short)k;
  for (int i = 0; i < 27; i++) for (int p = 0; p < 2; p++) v[n++] = (unsigned short)(K_NOTE | p << 8 | i << 9);
  for (int f = 0; f < 6; f++)
    for (int b = 0; b < 2; b++) {
      v[n++] = (unsigned short)(K_OBSERVER | f << 5 | b << 8);
      v[n++] = (unsigned short)(K_PISTON | f << 5 | b << 8);
      v[n++] = (unsigned short)(K_STICKY | f << 5 | b << 8);
      v[n++] = (unsigned short)(K_MOVING | f << 5 | b << 8);
      for (int sh = 0; sh < 2; sh++) v[n++] = (unsigned short)(K_HEAD | f << 5 | b << 8 | sh << 9);
    }
  for (int f = 2; f < 6; f++) {
    for (int bits = 0; bits < 16; bits++) v[n++] = (unsigned short)(K_REPEATER | f << 5 | bits << 8);
    for (int bits = 0; bits < 8; bits++) v[n++] = (unsigned short)(K_TRAPDOOR | f << 5 | bits << 8);
  }
  for (int p = 0; p < 16; p++) for (int conn = 0; conn < 81; conn++) v[n++] = (unsigned short)(K_WIRE | p << 5 | conn << 9);
  for (int b = 0; b < 2; b++) { v[n++] = (unsigned short)(K_TORCH | b << 8); v[n++] = (unsigned short)(K_LAMP | b << 8); }
  for (int f = 2; f < 6; f++) {
    for (int bits = 0; bits < 4; bits++) v[n++] = (unsigned short)(K_COMPARATOR | f << 5 | bits << 8);
    for (int b = 0; b < 2; b++) v[n++] = (unsigned short)(K_WTORCH | f << 5 | b << 8);
    for (int face = 0; face < 3; face++)
      for (int b = 0; b < 2; b++) {
        v[n++] = (unsigned short)(K_LEVER | f << 5 | b << 8 | face << 9);
        v[n++] = (unsigned short)(K_BUTTON | f << 5 | b << 8 | face << 9);
        v[n++] = (unsigned short)(K_WBUTTON | f << 5 | b << 8 | face << 9);
      }
  }
  for (int p = 0; p < 16; p++) v[n++] = (unsigned short)(K_TARGET | p << 8);
  for (int i = 0; i < 7; i++) v[n++] = (unsigned short)(K_PLAIN | 1 << 8 | i << 13);  // g3ref's PLAIN, in its order
  v[n++] = (unsigned short)(K_PLAIN | 7 << 8);
  for (int i = 0; i < 6; i++) v[n++] = (unsigned short)(K_PLAIN | 5 << 8 | i << 13);
  for (int i = 0; i < n; i++) {
    unsigned short c = v[i];
    int k = KIND(c), m[3] = {0, 0, 0};
    for (int s = 0; s < 3; s++) for (int d = 0; d < 6; d++) m[s] |= g3_sturdy_static(c, d, s) << d;
    printf("%u cond %d push %d unbreakable %d be %d full %d center %d rigid %d inst %d above 0 sticky %d source %d analog 0 fullbox %d\n",
           c, g3_conductor(c), g3_push_reaction(c), k == K_MOVING, k == K_MOVING || k == K_COMPARATOR, m[0], m[1], m[2],
           g3_instrument(c), g3_sticky_block(c), g3_source(c), g3_full_box(c));
  }
}

#ifdef G3_TREE
// ---- the tree walk (g3_tree.h) ------------------------------------------------------------------------
// tree CASE DRAWS [THREADS] [hash]: DRAWS is g3_search.py's binary file, per draw an int32 draw number
// and the g3_draw struct. Per draw: a header line, the doorway-row histogram of the legal candidates that
// fail, then one line per hit and per flagged leaf in the walk's canonical order (by the letters along
// its path), then "end".
static int NDRAW, *DRAWNO, HASH;
static g3_draw *DRAWS;
static void load_draws(const char *path) {
  FILE *f = fopen(path, "rb");
  if (!f) die("draws file");
  int cap = 64, d;
  DRAWS = malloc(cap * sizeof *DRAWS);
  DRAWNO = malloc(cap * sizeof *DRAWNO);
  while (fread(&d, 4, 1, f) == 1) {
    if (NDRAW == cap) { cap *= 2; DRAWS = realloc(DRAWS, cap * sizeof *DRAWS); DRAWNO = realloc(DRAWNO, cap * sizeof *DRAWNO); }
    if (fread(&DRAWS[NDRAW], sizeof *DRAWS, 1, f) != 1) die("draws file: short record (g3_draw's layout differs?)");
    if (DRAWS[NDRAW].nalpha != CASE.nalpha || DRAWS[NDRAW].k > G3_MAXK || DRAWS[NDRAW].npair > G3_MAXPAIR) die("draws file: not this case");
    DRAWNO[NDRAW++] = d;
  }
  fclose(f);
}
static void tree_check_case(void) {
  for (int a = 0; a < CASE.nalpha; a++) if (CASE.alpha[a] == G3_UNSUPPORTED) die("tree: a letter G3 has no code for would be covered unrun; refused");
  for (int i = 0; i < CASE.ncmd; i++)
    for (int j = 0; j < i; j++) if (CASE.cmd_cell[i] == CASE.cmd_cell[j]) die("tree: two build commands set one cell");
}

typedef struct {
  unsigned long long covered, filtered, flagged, nodes, leaves, branches, frames, vhash, hist[G3_MAXFRAMES];
  char *buf;
  size_t len;
  FILE *out;
} tstats;
static void tree_leaf(const char *what, unsigned long long n, const g3_meta *m, const g3_draw *D, tstats *st) {
  fprintf(st->out, "%s %llu", what, n);
  for (int j = 0; j < D->k; j++) fprintf(st->out, " %d", m->let[j] == G3_NOLET ? -1 : m->let[j]);
  for (int j = 0; j < D->k; j++)
    for (int w = 0; w < G3_DW; w++) fprintf(st->out, " %x", m->let[j] == G3_NOLET ? m->dom[j][w] : 0);
  fprintf(st->out, "\n");
}
// One node: from `snap`, hole h (none: -1) given letter a. Children in letter order: the canonical order.
static void tree_node(g3_level *L, const g3_snap *snap, g3_meta m, const g3_draw *D, int h, int a, tstats *st) {
  if (h >= 0) g3_assign(&m, D, h, a);
  unsigned long long n = g3_count(&m, D);
  g3_snap_load(L, snap, GROUND);
  if (h >= 0) g3_place_letter(L, &CASE, D, h, a);
  int row = -1, hole = -1, fr = 0, f0 = L->frame;
  int r = g3_node_run(L, &CASE, D, -1, &row, &hole, &fr);
  st->nodes++;
  st->frames += (unsigned long long)(L->frame - f0);
  if (r != G3_BRANCH) st->leaves++;
  else st->branches++;
  if (r == G3_FAIL) {
    st->hist[row] += n; st->covered += n;
    if (HASH) st->vhash += g3_leaf_hash(&m, D, (unsigned long long)row);
    return;
  }
  if (r == G3_PASS) {
    st->covered += n;
    if (HASH) st->vhash += g3_leaf_hash(&m, D, G3_VPASS);
    if (n) tree_leaf("hit", n, &m, D, st);
    return;
  }
  if (r == G3_FLAGGED) { st->flagged += n; if (n) tree_leaf("flag", n, &m, D, st); return; }
  if (hole < 0 || m.let[hole] != G3_NOLET) die("tree: touched a cell that is not a pending hole");
  g3_snap_load(L, snap, GROUND);
  if (h >= 0) g3_place_letter(L, &CASE, D, h, a);
  int r2 = g3_node_run(L, &CASE, D, fr, &row, &hole, &fr);
  if (r2 != G3_STOPPED || L->flags) die("tree: the rerun to the branching frame did not stop clean");
  st->frames += (unsigned long long)fr;
  g3_snap *child = malloc(sizeof *child);
  if (!g3_snap_save(L, child)) {  // more cells written than a snapshot holds: redsim takes the node
    st->flagged += n;
    if (n) tree_leaf("flag", n, &m, D, st);
  } else {
    for (int b = 0; b < CASE.nalpha; b++) if (g3_has(m.dom[hole], b)) tree_node(L, child, m, D, hole, b, st);
  }
  free(child);
}
typedef struct { int next; pthread_mutex_t mu; tstats *st; } tjob;
static tjob TJOB;
static void *tree_worker(void *arg) {
  (void)arg;
  g3_level *L = new_level(), *root = new_level();
  g3_snap *rs = malloc(sizeof *rs);
  for (;;) {
    pthread_mutex_lock(&TJOB.mu);
    int i = TJOB.next++;
    pthread_mutex_unlock(&TJOB.mu);
    if (i >= NDRAW) break;
    tstats *st = &TJOB.st[i];
    const g3_draw *D = &DRAWS[i];
    st->out = open_memstream(&st->buf, &st->len);
    unsigned char pend[G3_MAXK];
    for (int j = 0; j < D->k; j++) pend[j] = G3_NOLET;
    g3_begin_holes(root, &CASE, GROUND, D, pend);
    g3_meta m;
    g3_meta_root(&m, D);
    unsigned long long space = 1;
    for (int j = 0; j < D->k; j++) space *= (unsigned long long)CASE.nalpha;
    st->filtered = space - g3_count(&m, D);
    if (!g3_snap_save(root, rs)) die("tree: the build alone has more cells than a snapshot holds (G3_SNAPC)");
    tree_node(L, rs, m, D, -1, -1, st);
    fclose(st->out);
  }
  free(L); free(root); free(rs);
  return 0;
}
static void tree_main(int argc, char **argv) {
  if (argc < 4) die("tree CASE DRAWS [THREADS] [hash]");
  load_case(argv[2]);
  load_draws(argv[3]);
  reference();
  tree_check_case();
  int threads = argc > 4 ? atoi(argv[4]) : 1;
  HASH = argc > 5 && !strcmp(argv[5], "hash");
  TJOB.next = 0;
  pthread_mutex_init(&TJOB.mu, 0);
  TJOB.st = calloc(NDRAW, sizeof *TJOB.st);
  double t0 = now();
  pthread_t th[256];
  for (int t = 0; t < threads; t++) pthread_create(&th[t], 0, tree_worker, 0);
  for (int t = 0; t < threads; t++) pthread_join(th[t], 0);
  double dt = now() - t0;
  unsigned long long cov = 0, nodes = 0;
  for (int i = 0; i < NDRAW; i++) {
    tstats *st = &TJOB.st[i];
    printf("draw %d nodes %llu leaves %llu branches %llu frames %llu covered %llu filtered %llu flagged %llu vhash %llu\nhist", DRAWNO[i],
           st->nodes, st->leaves, st->branches, st->frames, st->covered, st->filtered, st->flagged, st->vhash);
    for (int r = 0; r < CASE.nrows; r++) printf(" %llu", st->hist[r]);
    printf("\n");
    fwrite(st->buf, 1, st->len, stdout);
    printf("end\n");
    cov += st->covered;
    nodes += st->nodes;
  }
  fprintf(stderr, "tree: %d draws, %llu nodes, %llu covered in %.3f s on %d threads: %.4g covered/s\n", NDRAW, nodes, cov, dt, threads, cov / dt);
}
// meta CASE DRAWS N SEED [OUT]: the metamorphic gate (g3_meta_test), test t on draw t mod the draws.
static void meta_main(int argc, char **argv) {
  if (argc < 6) die("meta CASE DRAWS N SEED [OUT]");
  load_case(argv[2]);
  load_draws(argv[3]);
  reference();
  long n = atol(argv[4]);
  unsigned long long seed = strtoull(argv[5], 0, 0);
  g3_mres *res = malloc(n * sizeof *res);
  g3_level *L = new_level();
  long touched = 0, verdicts = 0, diffs = 0, bad = 0;
  double t0 = now();
  for (long t = 0; t < n; t++) {
    g3_meta_test(L, &CASE, GROUND, &DRAWS[t % NDRAW], g3_mix(seed ^ (unsigned long long)t * G3_GOLDEN), &res[t]);
    if (res[t].outcome == -3) touched++;
    else { verdicts++; diffs += res[t].diffs; bad += res[t].diffs > 0; }
  }
  double dt = now() - t0;
  if (argc > 6) { FILE *o = fopen(argv[6], "wb"); fwrite(res, sizeof *res, n, o); fclose(o); }
  printf("meta: %ld tests, %ld touched a pending hole, %ld verdicts with pending holes, %ld completions differ (%ld tests), %.1f s\n",
         n, touched, verdicts, diffs, bad, dt);
}
#endif

int main(int argc, char **argv) {
  if (argc < 2) die("usage: g3_twin {props | probe | verify | bench | judge} ...");
  if (!strcmp(argv[1], "props")) { props(); return 0; }
  if (!strcmp(argv[1], "script")) {
    if (argc < 4) die("script CASE OUT");
    load_case(argv[2]);
    g3_level *L = new_level();
    g3_reset(L, GROUND);
    L->t = CASE.flush;
    long nf = 0;
    for (int i = 0; i < NOPS; i++) nf += OPS[i][0] == 2 ? OPS[i][1] : 1;
    unsigned long long *h = malloc((nf + 1) * sizeof *h);
    long f = 0;
    for (int i = 0; i < NOPS && !L->flags; i++) {
      int *o = OPS[i];
      L->frame = (int)f;
      if (o[0] == 0) g3_cmd_setblock(L, &CASE, o[1], (unsigned short)o[2], o[3], o[4], o[5]);
      else if (o[0] == 1) g3_cmd_clone_self(L, &CASE, o[1]);
      else {
        for (int n = 0; n < o[1] && !L->flags; n++) { L->frame = (int)f; g3_tick(L, &CASE); if (!L->flags) h[f++] = g3_frame_hash(L, &CASE); }
        continue;
      }
      if (!L->flags) h[f++] = g3_frame_hash(L, &CASE);
    }
    for (; f < nf; f++) h[f] = 0xFFFFFFFFFFFFFFFEULL;
    FILE *out = fopen(argv[3], "wb");
    fwrite(h, 8, nf, out);
    fclose(out);
    if (L->flags) fprintf(stderr, "%s: %ld frames, flagged %#x at frame %d\n", argv[3], nf, L->flags, L->flag_frame);
    else fprintf(stderr, "%s: %ld frames\n", argv[3], nf);
    return 0;
  }
#ifdef G3_TREE
  if (!strcmp(argv[1], "sizes")) { printf("g3_draw %zu\n", sizeof(g3_draw)); return 0; }
  if (!strcmp(argv[1], "tree")) { tree_main(argc, argv); return 0; }
  if (!strcmp(argv[1], "meta")) { meta_main(argc, argv); return 0; }
#endif
  if (argc < 4) die("CASE CANDS");
  load_case(argv[2]);
  load_cands(argv[3]);
  reference();
  const char *mode = argv[1];
  if (!strcmp(mode, "judge")) {
    if (argc < 5) die("judge CASE CANDS OUT");
    FILE *o = fopen(argv[4], "wb");
    g3_level *L = new_level();
    long flagged = 0, by_flag[8] = {0};
    for (long i = -1; i < NCAND; i++) {
      g3_cand none = {0};
      const g3_cand *k = i < 0 ? &none : &CANDS[i];
      unsigned long long h[G3_MAXFRAMES];
      int row, f = 0;
      g3_begin(L, &CASE, GROUND, k);
      h[f++] = g3_frame_hash(L, &CASE);
      while (g3_advance(L, &CASE, &row)) h[f++] = g3_frame_hash(L, &CASE);
      if (L->flags) {
        flagged++;
        for (int b = 0; b < 8; b++) by_flag[b] += (L->flags >> b) & 1;
        for (int j = L->flag_frame; j < CASE.nframes; j++) h[j] = 0xFFFFFFFFFFFFFFFEULL;
      }
      if (f != CASE.nframes && !L->flags) die("frame count");
      fwrite(h, 8, CASE.nframes, o);
    }
    fclose(o);
    fprintf(stderr, "%s: %ld runs (the original door first) x %d frames, %ld flagged (by flag bit:", argv[4], NCAND + 1, CASE.nframes, flagged);
    for (int b = 0; b < 8; b++) fprintf(stderr, " %ld", by_flag[b]);
    fprintf(stderr, ")\n");
    return 0;
  }
  if (!strcmp(mode, "probe")) {
    int threads = 1;
    for (int i = 4; i + 1 < argc; i++) if (!strcmp(argv[i], "--threads")) threads = atoi(argv[i + 1]);
    g3_out *out = malloc(NCAND * sizeof *out);
    double t0 = now();
    run_all(threads, out);
    double dt = now() - t0;
    long *fail = calloc(CASE.nrows + 1, sizeof *fail);
    for (long i = 0; i < NCAND;) {
      long j = i, hits = 0, flagged = 0, first = -1;
      memset(fail, 0, (CASE.nrows + 1) * sizeof *fail);
      for (; j < NCAND && DRAW[j] == DRAW[i]; j++) {
        if (out[j].outcome == -1) { hits++; if (first < 0) first = j - i; }
        else if (out[j].outcome == -2) flagged++;
        else fail[out[j].outcome]++;
      }
      printf("{\"draw\":%d,\"evaluated\":%ld,\"first_hit\":", DRAW[i], j - i);
      if (first < 0) printf("null"); else printf("%ld", first);
      printf(",\"hits\":%ld,\"flagged\":%ld,\"fail_tick\":[", hits, flagged);
      for (int r = 0; r <= CASE.nrows; r++) printf("%s%ld", r ? "," : "", fail[r]);
      printf("]}\n");
      i = j;
    }
    fprintf(stderr, "%ld candidates in %.3f s on %d threads: %.1f/s\n", NCAND, dt, threads, NCAND / dt);
    return 0;
  }
  if (!strcmp(mode, "verify")) {
    if (argc < 6) die("verify CASE CANDS THREADS OUT");
    g3_out *out = malloc(NCAND * sizeof *out);
    unsigned long long sum = run_all(atoi(argv[4]), out);
    FILE *o = fopen(argv[5], "wb");
    fwrite(out, sizeof *out, NCAND, o);
    fclose(o);
    long fl = 0, hits = 0;
    for (long i = 0; i < NCAND; i++) { fl += out[i].outcome == -2; hits += out[i].outcome == -1; }
    printf("verify: %ld candidates, checksum %016llx, hits %ld, flagged %ld\n", NCAND, sum, hits, fl);
    return 0;
  }
  if (!strcmp(mode, "bench")) {
    if (argc < 5) die("bench CASE CANDS THREADS [REPS]");
    int threads = atoi(argv[4]), reps = argc > 5 ? atoi(argv[5]) : 3;
    for (int r = 0; r < reps; r++) {
      double t0 = now();
      unsigned long long sum = run_all(threads, 0);
      double dt = now() - t0;
      printf("bench: %ld candidates, %d threads, %.3f s, %.4g/s, checksum %016llx\n", NCAND, threads, dt, NCAND / dt, sum);
      fflush(stdout);
    }
    return 0;
  }
  die("unknown mode");
}
