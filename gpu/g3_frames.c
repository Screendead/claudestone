// The twin's side of `g3ref frames`: one run of a case, and per frame the cells that change, in the
// same text (cell=code, a moving piston's block entity after a slash), so the two diff line by line.
// Built as the twin is: cc -O2 -DG3_DX=.. -DG3_DY=.. -DG3_DZ=.. -o g3_frames gpu/g3_frames.c
//
//   g3_frames CASE.g3 'i=a;...' [--from F --to T]     i: command index, a: alphabet index
#define main g3_twin_main
#include "g3_twin.c"
#undef main

int main(int argc, char **argv) {
  if (argc < 3) die("usage: g3_frames CASE.g3 'i=a;...' [--from F --to T]");
  load_case(argv[1]);
  int from = 0, to = 1 << 30;
  for (int i = 3; i + 1 < argc; i++) {
    if (!strcmp(argv[i], "--from")) from = atoi(argv[i + 1]);
    if (!strcmp(argv[i], "--to")) to = atoi(argv[i + 1]);
  }
  g3_cand k = {0};
  for (const char *p = argv[2]; *p;) {
    int ci, ai, n;
    if (sscanf(p, "%d=%d%n", &ci, &ai, &n) != 2) die("candidate: i=a;...");
    if (k.k == G3_MAXK) die("too many substitutions");
    k.cmd[k.k] = (unsigned char)ci; k.alpha[k.k] = (unsigned char)ai; k.k++;
    p += n;
    if (*p == ';') p++;
  }
  static long prev[G3_N];
  for (int i = 0; i < G3_N; i++) prev[i] = -1;
  g3_level *L = new_level();
  g3_begin(L, &CASE, GROUND, &k);
  int row, f = 0;
  for (;;) {
    char line[1 << 16];
    int len = 0;
    for (int y = CASE.lo[1]; y <= CASE.hi[1]; y++)
      for (int z = CASE.lo[2]; z <= CASE.hi[2]; z++)
        for (int x = CASE.lo[0]; x <= CASE.hi[0]; x++) {
          int i = (y * G3_DZ + z) * G3_DX + x;
          unsigned short c = AT(L, i);
          long be = 0;
          int s = KIND(c) == K_MOVING ? g3_be_at(L, i) : -1;
          if (s >= 0) {
            const g3_be *e = &L->be[s];
            be = 1 + (long)(CANON(e->moved) | e->ext << 16 | e->src << 17 | e->prog << 18 | e->prog_o << 20 | e->dir << 22);
          }
          long v = (long)VIEW(c) | be << 16;
          if (v == prev[i]) continue;
          prev[i] = v;
          if (f < from || f > to || len > (int)sizeof line - 64) continue;
          len += sprintf(line + len, " %d=%u", i, VIEW(c));
          if (s >= 0) len += sprintf(line + len, "/%lx", be - 1);
        }
    if (len && f >= from && f <= to) printf("%d%s\n", f, line);
    if (L->flags) { printf("flagged %#x at frame %d\n", L->flags, L->flag_frame); break; }
    if (!g3_advance(L, &CASE, &row)) break;
    f++;
  }
  return 0;
}
