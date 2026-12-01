// The door screen's CPU twin as a shared library for door.py (ctypes).
#include "door.h"

static door_geo geo(const int *v) { door_geo g = {v[0], v[1], v[2]}; return g; }
static void res(const door_res *r, int *o) {
  int v[16] = {r->flags, r->flag_tick, r->hit, r->door_left, r->moving, r->mismatch, r->open_t, r->close_t, r->box,
               r->r0, r->c0, r->r1, r->c1, r->pistons, r->blocks, r->energy};
  for (int k = 0; k < 16; k++) o[k] = v[k];
}
void door_sizes(int *o) { o[0] = sizeof(door_cand); o[1] = sizeof(door_chain); o[2] = sizeof(door_out); }
// One candidate scored as the chains score it; with frames, its frames too.
void door_score_c(const int *gv, const door_cand *d, int *o, unsigned short *frames, unsigned char *fdrv) {
  door_geo g = geo(gv); door_res r;
  door_score(&g, d, &r);
  if (frames) { door_res f; door_eval(&g, d, &f, 0, frames, fdrv); }
  res(&r, o);
}
void door_fix_c(const int *gv, door_cand *d) { door_geo g = geo(gv); door_fix(&g, d); }
// Chains id0..id0+n-1 of seed, iters iterations each: their verify results.
void door_chains_c(const int *gv, const int *lv, unsigned long long seed, unsigned long long id0, int n, int iters,
                   door_out *out) {
  door_geo g = geo(gv); door_lim L = {lv[0], lv[1]};
  for (int k = 0; k < n; k++) {
    door_chain ch; door_res r;
    door_chain_init(&ch, seed, id0 + k);
    for (int i = 0; i < iters; i++) door_chain_step(&g, &L, &ch, &r);
    door_out_of(&ch, &out[k]);
  }
}
// Fresh candidates id0..: their scores (16 ints each), for profiling the sampler.
void door_fresh_c(const int *gv, unsigned long long seed, unsigned long long id0, int n, int *o) {
  door_geo g = geo(gv);
  for (int k = 0; k < n; k++) {
    unsigned long long s = g1_mix(seed ^ ((id0 + k) * G1_GOLDEN));
    door_cand d; door_res r;
    door_init(&g, &d, &s);
    door_score(&g, &d, &r);
    res(&r, o + 16 * k);
  }
}
// Fresh candidate id of seed, as a restarting chain draws it.
void door_fresh_cand_c(const int *gv, unsigned long long seed, unsigned long long id, door_cand *d) {
  door_geo g = geo(gv);
  unsigned long long s = g1_mix(seed ^ (id * G1_GOLDEN));
  door_init(&g, d, &s);
}
