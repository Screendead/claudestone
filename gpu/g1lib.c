// The CPU twin as a shared library for g1.py (ctypes): one case generated, or one replayed from its
// commands or from a firing schedule.
#include "g1.h"

static void params(g1_params *p, const int *v) {
  p->w = v[0]; p->h = v[1]; p->ticks = v[2]; p->quiet = v[3]; p->p_on = v[4]; p->max_len = v[5];
  for (int k = 0; k < 7; k++) p->weight[k] = (unsigned char)v[6 + k];
  p->vertical = v[13];
}
// stats: flags, flag tick, commands, moved, branched, events
static void stats(const g1_board *b, int n, int *st) {
  st[0] = b->flags; st[1] = b->flag_tick; st[2] = n; st[3] = b->moved; st[4] = b->branched; st[5] = b->events;
}
int g1_generate(const int *pv, unsigned long long seed, unsigned long long id, unsigned short *start, g1_cmd *cmds,
                unsigned short *frames, unsigned char *fdrv, int *st) {
  g1_params p; params(&p, pv);
  g1_board b;
  unsigned long long s = g1_mix(seed ^ (id * G1_GOLDEN));
  g1_layout(&b, &p, &s);
  for (int i = 0; i < G1_CELLS; i++) start[i] = b.c[i];
  int n = g1_run(&b, &p, &s, 0, 0, cmds, frames, fdrv);
  stats(&b, n, st);
  return n;
}
int g1_replay(const int *pv, const unsigned short *start, const g1_cmd *cmds, int ncmd, unsigned short *frames,
              unsigned char *fdrv, int *st) {
  g1_params p; params(&p, pv);
  g1_board b;
  for (int i = 0; i < G1_CELLS; i++) { b.c[i] = start[i]; b.drv[i] = 0; }
  b.t = 0; b.flags = 0; b.flag_tick = -1; b.moved = 0; b.branched = 0; b.events = 0;
  g1_run(&b, &p, 0, cmds, ncmd, 0, frames, fdrv);
  stats(&b, ncmd, st);
  return b.flags;
}
int g1_fire_replay(const unsigned short *start, int ticks, const g1_fire *ev, int nev, unsigned short *frames,
                   unsigned char *fdrv, int *st) {
  g1_board b;
  for (int i = 0; i < G1_CELLS; i++) { b.c[i] = start[i]; b.drv[i] = 0; }
  b.t = 0; b.flags = 0; b.flag_tick = -1; b.moved = 0; b.branched = 0; b.events = 0;
  g1_fire_run(&b, ticks, ev, nev, frames, fdrv);
  stats(&b, nev, st);
  return b.flags;
}
