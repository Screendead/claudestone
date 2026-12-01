// Throughput proxy for a compiled-netlist tick (not a faithful model): B contraptions of 32 nodes,
// each node a repeater (delay 1-4), torch, comparator (compare) or dust junction (no delay), with
// up to 3 weighted inputs. Struct-of-arrays, one contraption at a time, branch-free select.
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#define NODES 32
#define B 4096
#define T 1000
typedef struct { uint8_t type[NODES], delay[NODES], in[NODES][3], w[NODES][3]; } Net;
static inline int mx(int a, int b) { return a > b ? a : b; }
int main(void) {
  Net *net = malloc(sizeof(Net) * B); uint8_t (*pw)[NODES] = calloc(B, NODES), (*nw)[NODES] = calloc(B, NODES);
  uint16_t (*hist)[NODES] = calloc(B, NODES * 2);
  srand(1);
  for (int b = 0; b < B; b++) for (int n = 0; n < NODES; n++) {
    net[b].type[n] = rand() % 4; net[b].delay[n] = 1 + rand() % 4;
    for (int k = 0; k < 3; k++) { net[b].in[b ? n : n][k] = rand() % NODES; net[b].w[n][k] = rand() % 3; }
  }
  for (int b = 0; b < B; b++) pw[b][0] = 15;
  struct timespec a, e; clock_gettime(CLOCK_MONOTONIC, &a); long chk = 0;
  for (int t = 0; t < T; t++) {
    for (int b = 0; b < B; b++) {
      Net *q = &net[b];
      for (int n = 0; n < NODES; n++) {
        int i0 = pw[b][q->in[n][0]] - q->w[n][0], i1 = pw[b][q->in[n][1]] - q->w[n][1], i2 = pw[b][q->in[n][2]] - q->w[n][2];
        int in = mx(mx(i0, i1), mx(i2, 0)), side = mx(i1, 0);
        int on = in > 0;
        uint16_t h = (uint16_t)((hist[b][n] << 1) | on); hist[b][n] = h;
        int del = (h >> q->delay[n]) & 1;
        int rep = del ? 15 : 0, tor = ((h >> 1) & 1) ? 0 : 15, cmp = in >= side ? in : 0;
        int t4 = q->type[n];
        nw[b][n] = (uint8_t)(t4 == 0 ? rep : t4 == 1 ? tor : t4 == 2 ? cmp : in);
      }
      for (int n = 0; n < NODES; n++) { pw[b][n] = nw[b][n]; chk += nw[b][n]; }
      pw[b][0] = 15;
    }
  }
  clock_gettime(CLOCK_MONOTONIC, &e);
  double dt = (e.tv_sec - a.tv_sec) + (e.tv_nsec - a.tv_nsec) * 1e-9;
  printf("%d contraptions x %d nodes x %d ticks in %.3fs: %.3g node-ticks/s, %.3g contraption-ticks/s (1 core) chk %ld\n",
         B, NODES, T, dt, (double)B * NODES * T / dt, (double)B * T / dt, chk);
}
