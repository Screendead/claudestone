// CPU twin of `kin_bfs_gpu.py scale`: 8x8 single layer, a 'piston line' on every ray of length >= 2
// from every cell in 4 directions (a throughput load, not a physical door), 14 blocks at numpy
// default_rng(7) cells, BFS until CAP states. Same kin_expand.h. Baseline for the GPU rate.
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include "kin_expand.h"
#define W 8
static unsigned char L[256][W]; static int LL[256]; static int P;
static uint64_t *tab; static uint64_t cap;
static uint64_t h(uint64_t k) { k ^= k >> 33; k *= 0xff51afd7ed558ccdULL; k ^= k >> 33; k *= 0xc4ceb9fe1a85ec53ULL; k ^= k >> 33; return k; }
static int insert(uint64_t k) { uint64_t i = h(k) & (cap - 1);
  for (;;) { if (tab[i] == k) return 0; if (!tab[i]) { tab[i] = k; return 1; } i = (i + 1) & (cap - 1); } }
int main(int argc, char **argv) {
  size_t CAP = argc > 1 ? (size_t)atof(argv[1]) : 20000000;
  int dx[4] = {1, -1, 0, 0}, dy[4] = {0, 0, 1, -1};
  for (int c = 0; c < W * W; c++) for (int d = 0; d < 4; d++) {
    int x = c % W, y = c / W, n = 0;
    while (x >= 0 && x < W && y >= 0 && y < W) { L[P][n++] = y * W + x; x += dx[d]; y += dy[d]; }
    if (n >= 2) LL[P++] = n;
  }
  int cells[] = {0, 3, 13, 17, 18, 31, 32, 36, 43, 47, 48, 53, 54, 57}; uint64_t start = 0;
  for (int i = 0; i < 14; i++) start |= 1ULL << cells[i];
  cap = 1; while (cap < 2 * CAP + 4096) cap <<= 1; tab = calloc(cap, 8);
  uint64_t *cur = malloc(8 * (CAP + 64 * 2 * 4096)), *nxt = malloc(8 * (CAP + 64 * 2 * 4096));
  size_t nc = 1, nn, total = 1; long succ = 0; int depth = 0; cur[0] = start; insert(start);
  struct timespec a, b; clock_gettime(CLOCK_MONOTONIC, &a);
  while (nc && total < CAP) {
    nn = 0;
    for (size_t s = 0; s < nc && total + nn < CAP; s++)
      for (int p = 0; p < P; p++) { unsigned long long o[2]; int no = kin_expand(cur[s], L[p], LL[p], o);
        for (int j = 0; j < no; j++) { succ++; if (insert(o[j])) nxt[nn++] = o[j]; } }
    total += nn; if (nn && total < CAP) fprintf(stderr, "depth %d: %zu known\n", depth + 1, total); uint64_t *t = cur; cur = nxt; nxt = t; nc = nn; if (nn) depth++;
  }
  clock_gettime(CLOCK_MONOTONIC, &b);
  double dt = (b.tv_sec - a.tv_sec) + (b.tv_nsec - a.tv_nsec) * 1e-9;
  printf("scale: %zu states (cap %zu), depth %d, %d pistons, %.3fs: %.3g states/s, %.3g successors/s (1 core)\n",
         total, CAP, depth, P, dt, total / dt, succ / dt);
}
