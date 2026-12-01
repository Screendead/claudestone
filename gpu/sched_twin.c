// CPU twin of sched_gpu.py: the same sched.h, on T pthreads.
//   sched_twin verify N T out.bin   writes N final boards (ids 0..N-1)
//   sched_twin bench N T            times N schedules, prints rate and the order-free checksum
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "sched.h"
#define SEED 0x5EEDULL
static unsigned char L[256 * 8], LL[256]; static int P;
static unsigned long long START, N, *OUT; static int T;
typedef struct { int k; unsigned long long sum, applied; } job;
static void *run(void *arg) {
  job *j = arg; unsigned long long lo = N * j->k / T, hi = N * (j->k + 1) / T, sum = 0; int ap = 0; unsigned long long apt = 0;
  for (unsigned long long i = lo; i < hi; i++) {
    unsigned long long b = sched_replay(START, L, LL, P, SEED, i, &ap);
    if (OUT) OUT[i] = b;
    sum += sched_mix(b ^ i);
    if (ap > 1 << 30) { apt += ap; ap = 0; }
  }
  j->sum = sum; j->applied = apt + ap; return 0;
}
int main(int argc, char **argv) {
  int verify = !strcmp(argv[1], "verify"); N = (unsigned long long)atof(argv[2]); T = atoi(argv[3]);
  int dx[4] = {1, -1, 0, 0}, dy[4] = {0, 0, 1, -1};
  for (int c = 0; c < 64; c++) for (int d = 0; d < 4; d++) {
    int x = c % 8, y = c / 8, n = 0;
    while (x >= 0 && x < 8 && y >= 0 && y < 8) { L[P * 8 + n++] = y * 8 + x; x += dx[d]; y += dy[d]; }
    if (n >= 2) LL[P++] = n;
  }
  int cells[] = {0, 3, 13, 17, 18, 31, 32, 36, 43, 47, 48, 53, 54, 57};
  for (int i = 0; i < 14; i++) START |= 1ULL << cells[i];
  if (verify) OUT = malloc(8 * N);
  pthread_t th[256]; job jb[256];
  struct timespec a, b; clock_gettime(CLOCK_MONOTONIC, &a);
  for (int k = 0; k < T; k++) { jb[k].k = k; pthread_create(&th[k], 0, run, &jb[k]); }
  unsigned long long sum = 0, applied = 0;
  for (int k = 0; k < T; k++) { pthread_join(th[k], 0); sum += jb[k].sum; applied += jb[k].applied; }
  clock_gettime(CLOCK_MONOTONIC, &b);
  double dt = (b.tv_sec - a.tv_sec) + (b.tv_nsec - a.tv_nsec) * 1e-9;
  if (verify) { FILE *f = fopen(argv[4], "wb"); fwrite(OUT, 8, N, f); fclose(f);
    unsigned long long moved = 0; for (unsigned long long i = 0; i < N; i++) moved += OUT[i] != START;
    printf("verify: %llu schedules, %.4f pulses applied each, %.4f of final boards differ from start\n",
           N, (double)applied / N, (double)moved / N); }
  printf("twin %s: %llu schedules, %d threads, %.3fs, %.4g schedules/s, checksum %016llx, %d lines\n",
         argv[1], N, T, dt, N / dt, sum, P);
}
