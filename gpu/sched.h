// Benchmark 3: replay one random firing schedule (SCHED_PULSES pulses of kin_expand's one-piston
// move) from a start board. The schedule is drawn from (seed, id) by splitmix64 inside this
// function, so the GPU kernel and the CPU twin run the same text and need no schedule upload.
// A pulse is (line, variant): variant picks the second successor when kin_expand gives two
// (push-then-pull back), else the first; a line with no move leaves the board as it is.
#include "kin_expand.h"
#define SCHED_PULSES 20
#define SCHED_GOLDEN 0x9E3779B97F4A7C15ULL
KIN_FN unsigned long long sched_mix(unsigned long long z) {
  z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
  z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
  return z ^ (z >> 31);
}
KIN_FN unsigned long long sched_replay(unsigned long long bm, const unsigned char *L, const unsigned char *LL,
                                       int P, unsigned long long seed, unsigned long long id, int *applied) {
  unsigned long long s = sched_mix(seed ^ (id * SCHED_GOLDEN));
  int ap = 0;
  for (int t = 0; t < SCHED_PULSES; t++) {
    s += SCHED_GOLDEN;
    unsigned long long r = sched_mix(s);
    int p = (int)(((r >> 32) * (unsigned long long)P) >> 32);
    unsigned long long o[2];
    int no = kin_expand(bm, L + p * 8, LL[p], o);
    if (no) { bm = o[(no == 2) & (int)(r & 1ULL)]; ap++; }
  }
  *applied += ap;
  return bm;
}
