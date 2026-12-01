// toy_kin_bfs_3d.py's model (3x3 doorway, margin 1, two layers, R=50 cells) as a C BFS:
// the CPU baseline for the GPU kinematics kernel. Must print 2097152 states, open at depth 9.
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "kin_expand.h"
#define N 3
#define M 1
#define W (N + 2 * M)
static int idx(int x, int y, int z) { return (z * W + y) * W + x; }
static unsigned char L[200][W]; static int LL[200]; static int P;
static uint64_t *tab; static uint64_t cap;
static uint64_t h(uint64_t k) { k ^= k >> 33; k *= 0xff51afd7ed558ccdULL; k ^= k >> 33; k *= 0xc4ceb9fe1a85ec53ULL; k ^= k >> 33; return k; }
static int insert(uint64_t k) { // key 0 never occurs (9 blocks), so 0 marks empty
  uint64_t i = h(k) & (cap - 1);
  for (;;) { if (tab[i] == k) return 0; if (!tab[i]) { tab[i] = k; return 1; } i = (i + 1) & (cap - 1); }
}
int main(void) {
  for (int z = 0; z < 2; z++) {
    for (int x = 0; x < W; x++) { LL[P] = W; for (int y = 0; y < W; y++) L[P][y] = idx(x, y, z); P++;
                                  LL[P] = W; for (int y = 0; y < W; y++) L[P][y] = idx(x, W - 1 - y, z); P++; }
    for (int y = 0; y < W; y++) { LL[P] = W; for (int x = 0; x < W; x++) L[P][x] = idx(x, y, z); P++;
                                  LL[P] = W; for (int x = 0; x < W; x++) L[P][x] = idx(W - 1 - x, y, z); P++; }
  }
  for (int x = 0; x < W; x++) for (int y = 0; y < W; y++) { LL[P] = 2; L[P][0] = idx(x, y, 1); L[P][1] = idx(x, y, 0); P++; }
  uint64_t door = 0;
  for (int x = M; x < M + N; x++) for (int y = M; y < M + N; y++) door |= 1ULL << idx(x, y, 0);
  cap = 1ULL << 23; tab = calloc(cap, 8);
  uint64_t *cur = malloc(8 << 22), *nxt = malloc(8 << 22); size_t nc = 1, nn, total = 1; long succ = 0;
  cur[0] = door; insert(door); int depth = 0, goal = -1;
  struct timespec a, b; clock_gettime(CLOCK_MONOTONIC, &a);
  while (nc) {
    nn = 0;
    for (size_t s = 0; s < nc; s++) {
      uint64_t bm = cur[s];
      if (goal < 0 && !(bm & door)) goal = depth;
      for (int p = 0; p < P; p++) {
        uint64_t out[2]; int no = kin_expand(bm, L[p], LL[p], (unsigned long long *)out);
        for (int o = 0; o < no; o++) { succ++; if (insert(out[o])) nxt[nn++] = out[o]; }
      }
    }
    total += nn; uint64_t *t = cur; cur = nxt; nxt = t; nc = nn; if (nn) depth++;
  }
  clock_gettime(CLOCK_MONOTONIC, &b);
  double dt = (b.tv_sec - a.tv_sec) + (b.tv_nsec - a.tv_nsec) * 1e-9;
  printf("%zu states, open at depth %d, max depth %d, %d pistons, %.3fs: %.3g states/s, %.3g successors/s (1 core)\n",
         total, goal, depth, P, dt, total / dt, succ / dt);
}
