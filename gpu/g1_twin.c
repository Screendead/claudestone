// G1's CPU twin of g1_gpu.py: the same g1.h on T pthreads, door-sized schedules from (seed, id).
//   g1_twin verify N T out.bin   writes the 32-byte result of ids 0..N-1
//   g1_twin bench N T            times N schedules; prints the rate and the order-free checksum
// The profile is fixed at compile time, as in the kernel: door (flat), or -DG1_PROFILE=G1_WALL.
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "g1.h"
#define SEED 0x5EEDULL
#ifndef G1_PROFILE
#define G1_PROFILE G1_DOOR
#endif
static const g1_params P = G1_PROFILE;
static unsigned long long N; static int T; static g1_out *OUT;
typedef struct { int k; unsigned long long sum, flagged, moved, branched, cmds; } job;
static void *run(void *arg) {
  job *j = arg; unsigned long long lo = N * j->k / T, hi = N * (j->k + 1) / T;
  for (unsigned long long i = lo; i < hi; i++) {
    g1_out o;
    g1_one(&P, SEED, i, &o);
    if (OUT) OUT[i] = o;
    j->sum += g1_check(&o, i);
    j->flagged += (o.flags & 0xFF00FF) != 0; j->moved += o.moved != 0; j->branched += o.branched != 0; j->cmds += o.cmds;
  }
  return 0;
}
int main(int argc, char **argv) {
  if (argc < 4) { fprintf(stderr, "g1_twin verify|bench N T [out.bin]\n"); return 2; }
  int verify = !strcmp(argv[1], "verify"); N = (unsigned long long)atof(argv[2]); T = atoi(argv[3]);
  if (verify) OUT = malloc(sizeof(g1_out) * N);
  pthread_t th[256]; job jb[256];
  struct timespec a, b; clock_gettime(CLOCK_MONOTONIC, &a);
  for (int k = 0; k < T; k++) { memset(&jb[k], 0, sizeof jb[k]); jb[k].k = k; pthread_create(&th[k], 0, run, &jb[k]); }
  job s = {0};
  for (int k = 0; k < T; k++) {
    pthread_join(th[k], 0);
    s.sum += jb[k].sum; s.flagged += jb[k].flagged; s.moved += jb[k].moved; s.branched += jb[k].branched; s.cmds += jb[k].cmds;
  }
  clock_gettime(CLOCK_MONOTONIC, &b);
  double dt = (b.tv_sec - a.tv_sec) + (b.tv_nsec - a.tv_nsec) * 1e-9;
  if (verify) { FILE *f = fopen(argv[4], "wb"); fwrite(OUT, sizeof(g1_out), N, f); fclose(f); }
  printf("twin %s %s: %llu schedules, %d threads, %.3fs, %.4g schedules/s, checksum %016llx; flagged %.4f, moved %.4f,"
         " branched %.4f, commands %.2f each\n", argv[1], P.vertical ? "wall" : "door", N, T, dt, N / dt, s.sum, (double)s.flagged / N, (double)s.moved / N,
         (double)s.branched / N, (double)s.cmds / N);
  return 0;
}
