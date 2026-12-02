// G2's CPU twin of g2_gpu.py: the same g2.h on T pthreads, wiring cases from (seed, id).
//   g2_twin verify N T out.bin   writes the 48-byte result of ids 0..N-1
//   g2_twin bench N T            times N cases; prints the rate and the order-free checksum
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "g2.h"
#define SEED 0x5EEDULL
static const g2_params P = G2_BASE;
static unsigned long long N; static int T; static g2_out *OUT;
typedef struct { int k; unsigned long long sum, flagged, lamp, dust, cmds; } job;
static void *run(void *arg) {
  job *j = arg; unsigned long long lo = N * j->k / T, hi = N * (j->k + 1) / T;
  for (unsigned long long i = lo; i < hi; i++) {
    g2_out o;
    g2_one(&P, SEED, i, &o);
    if (OUT) OUT[i] = o;
    j->sum += g2_check(&o, i);
    j->flagged += (o.flags & 0xFFFF) != 0; j->lamp += o.lamp != 0; j->dust += o.dust != 0; j->cmds += o.cmds;
  }
  return 0;
}
int main(int argc, char **argv) {
  if (argc < 4) { fprintf(stderr, "g2_twin verify|bench N T [out.bin]\n"); return 2; }
  int verify = !strcmp(argv[1], "verify"); N = (unsigned long long)atof(argv[2]); T = atoi(argv[3]);
  if (verify) OUT = calloc(N, sizeof(g2_out));
  pthread_t th[256]; job jb[256];
  struct timespec a, b; clock_gettime(CLOCK_MONOTONIC, &a);
  for (int k = 0; k < T; k++) { memset(&jb[k], 0, sizeof jb[k]); jb[k].k = k; pthread_create(&th[k], 0, run, &jb[k]); }
  job s = {0};
  for (int k = 0; k < T; k++) {
    pthread_join(th[k], 0);
    s.sum += jb[k].sum; s.flagged += jb[k].flagged; s.lamp += jb[k].lamp; s.dust += jb[k].dust; s.cmds += jb[k].cmds;
  }
  clock_gettime(CLOCK_MONOTONIC, &b);
  double dt = (b.tv_sec - a.tv_sec) + (b.tv_nsec - a.tv_nsec) * 1e-9;
  if (verify) { FILE *f = fopen(argv[4], "wb"); fwrite(OUT, sizeof(g2_out), N, f); fclose(f); }
  printf("twin %s: %llu cases, %d threads, %.3fs, %.4g cases/s, checksum %016llx; flagged %.4f, a lamp changed %.4f,"
         " dust changed %.4f, commands %.2f each\n", argv[1], N, T, dt, N / dt, s.sum, (double)s.flagged / N,
         (double)s.lamp / N, (double)s.dust / N, (double)s.cmds / N);
  return 0;
}
