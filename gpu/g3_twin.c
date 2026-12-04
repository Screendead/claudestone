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
