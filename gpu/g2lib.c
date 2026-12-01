// The CPU twin as a shared library for g2.py (ctypes): one case generated and run, with its frames.
#include "g2.h"

static void params(g2_params *p, const int *v) { p->ticks = v[0]; p->quiet = v[1]; p->p_on = v[2]; p->max_len = v[3]; }

// stats: flags, flag tick, commands, repeater, comparator, torch and lamp changes, dust changes, locks,
// mid-range levels, scheduled ticks run, nodes
int g2_generate(const int *pv, unsigned long long seed, unsigned long long id, g2_cmd *cmds, unsigned int *frames, int *st) {
  g2_params p; params(&p, pv);
  static g2_case k;
  unsigned long long s = g2_mix(seed ^ (id * G2_GOLDEN));
  int n = g2_run(&k, &p, &s, cmds, frames);
  st[0] = k.flags; st[1] = k.flag_tick; st[2] = n; st[3] = (int)k.ch_rep; st[4] = (int)k.ch_cmp; st[5] = (int)k.ch_torch;
  st[6] = (int)k.ch_lamp; st[7] = (int)k.ch_dust; st[8] = (int)k.locks; st[9] = (int)k.mid; st[10] = (int)k.ticks_run; st[11] = k.nreal; st[12] = (int)k.multi; st[13] = (int)k.ch_obs;
  return n;
}

void g2_result(const int *pv, unsigned long long seed, unsigned long long id, g2_out *o) {
  g2_params p; params(&p, pv);
  g2_one(&p, seed, id, o);
}
