// The door screen's CPU twin of door_gpu.py verify: the same door.h on T pthreads.
//   door_twin N ITERS T out.bin W H M [MISS HIT [PHASE CMDT [SEED.bin PERTURB [DRIVE]]]] [mat=K] [deep=K]
//       chains 0..N-1 of SEED, ITERS iterations each; writes their 32-byte door_out records. SEED.bin is
//       a door_cand (door.py's Cand) every restart starts from.
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "door.h"
#define SEED 0x5EEDULL
static unsigned long long N; static int T, ITERS; static door_geo G = {0, 0, 0, 16, 12, 0, 0, 0}; static door_lim L = {1000, 8000, 0}; static door_cand SEEDC, *SC; static door_out *OUT;
typedef struct { int k; unsigned long long hits, found; } job;
static void *run(void *arg) {
  job *j = arg;
  for (unsigned long long i = N * j->k / T; i < N * (j->k + 1) / T; i++) {
    door_chain ch; door_res r;
    door_chain_init(&ch, SEED, i);
    for (int k = 0; k < ITERS; k++) door_chain_step(&G, &L, SC, &ch, &r);
    door_out_of(&ch, &OUT[i]);
    j->hits += ch.hits; j->found += ch.found;
  }
  return 0;
}
int main(int argc, char **argv) {
  int k0 = 1;
  for (int k = 1; k < argc; k++) {  // mat= and deep= anywhere; the rest are positional
    if (!strncmp(argv[k], "mat=", 4)) G.mat = atoi(argv[k] + 4);
    else if (!strncmp(argv[k], "deep=", 5)) G.deep = atoi(argv[k] + 5);
    else argv[k0++] = argv[k];
  }
  argc = k0;
  if (argc < 8) { fprintf(stderr, "door_twin N ITERS T out.bin W H M [MISS HIT [PHASE CMDT [SEED.bin PERTURB [DRIVE]]]] [mat=K] [deep=K]\n"); return 2; }
  N = (unsigned long long)atof(argv[1]); ITERS = atoi(argv[2]); T = atoi(argv[3]);
  G.w = atoi(argv[5]); G.h = atoi(argv[6]); G.m = atoi(argv[7]);
  if (argc > 9) { L.miss = atoi(argv[8]); L.hit = atoi(argv[9]); }
  if (argc > 11) { G.phase = atoi(argv[10]); G.cmdt = atoi(argv[11]); }
  if (argc > 13) {
    FILE *sf = fopen(argv[12], "rb");
    if (!sf || fread(&SEEDC, sizeof SEEDC, 1, sf) != 1) { fprintf(stderr, "cannot read a door_cand from %s\n", argv[12]); return 2; }
    fclose(sf); SC = &SEEDC; L.perturb = atoi(argv[13]);
    if (argc > 14) G.drive = atoi(argv[14]);
  }
  OUT = malloc(sizeof(door_out) * N);
  pthread_t th[256]; job jb[256];
  struct timespec a, b; clock_gettime(CLOCK_MONOTONIC, &a);
  for (int k = 0; k < T; k++) { memset(&jb[k], 0, sizeof jb[k]); jb[k].k = k; pthread_create(&th[k], 0, run, &jb[k]); }
  unsigned long long hits = 0, found = 0;
  for (int k = 0; k < T; k++) { pthread_join(th[k], 0); hits += jb[k].hits; found += jb[k].found; }
  clock_gettime(CLOCK_MONOTONIC, &b);
  double dt = (b.tv_sec - a.tv_sec) + (b.tv_nsec - a.tv_nsec) * 1e-9;
  FILE *f = fopen(argv[4], "wb"); fwrite(OUT, sizeof(door_out), N, f); fclose(f);
  printf("door twin %dx%d m%d phase %d mat %d deep %d: %llu chains x %d iterations, %d threads, %.3fs, %.4g candidates/s; hit evaluations %llu, chains that hit %llu\n",
         G.w, G.h, G.m, G.phase, G.mat, G.deep, N, ITERS, T, dt, N * (double)ITERS / dt, hits, found);
  return 0;
}
