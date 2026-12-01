// G2, the wiring evaluator: dust, repeaters (delay, locking), comparators (compare, subtract), redstone
// torches (standing and wall, burnout flagged), observers, solid blocks with strong and weak power,
// and lamps, in an 8 x 4 x 8 box, tick by tick, as the 26.3 server runs them (redsim's wire.rs, repeater.rs,
// torch.rs and the lamp in leaves.rs). Shared verbatim by the CUDA kernel (g2_gpu.py, NVRTC) and the
// CPU twins (g2_twin.c, g2lib.c).
//
// A case is compiled into a netlist: one node per component and per driver, and for each reader a
// list of terms (a node and how its value reaches the reader: as a source level, as dust power, or as
// dust power less one). Strong and weak power through solid blocks are expanded into terms at
// compile time; the layout never changes, so neither do dust shapes, conductors or the netlist.
//
// Order. The server runs a game tick's scheduled ticks by priority, then by the order they were
// scheduled, which follows the neighbour-update order of earlier ticks (a hash order for dust). The
// model does not follow that order. It runs each (tick, priority) class as a set, and proves that the
// order inside the class cannot matter:
//   - every input is a max over sources of a non-decreasing function of each source's level (dust is
//     the max over sources of the level less the distance), so with pre the state before the class, lo
//     pre with the class's falling sources applied and post all of it applied, the falling sources
//     never matter for a reader when lo == pre, and the rising ones never when post == lo;
//   - a member of the class must read the same inputs whatever subset of the others ran first;
//   - a reader touched by both rising and falling sources, or on both of its inputs (rear and side),
//     sees transients that depend on the order: flagged;
//   - one source's change is one update cascade, in which every dust level moves one way only, and
//     every reader whose input moved is notified after its last move (checked: F_UNNOTIFIED);
//   - so a notified reader schedules a tick if and only if its final inputs disagree with its state.
// Inputs (driver setblocks) run one at a time in command order, as the tick function sets them.
// Anything the model cannot decide sets a flag and ends the run; a flagged run is compared only up to
// the tick its flag was raised in.
//
// Observers (horizontal) pulse on any change of state of the cell they face (a shape update), as
// scheduled ticks: on 2 ticks later, off 2 after that.
//
// Out of the generator, so never seen: pistons and anything that moves, quasi-connectivity
// (only pistons and dispensers read it), containers, and drivers beside dust (a redstone block next to
// a wire changes the wire's shape). A case is placed strictly in a rest state the header computes.
#ifndef G2_FN
#define G2_FN static inline
#endif
// Rarely run code is kept out of line, so the hot path's frame stays small on the GPU.
#ifdef __CUDA_ARCH__
#define G2_COLD __device__ __noinline__ static
#else
#define G2_COLD static __attribute__((noinline))
#endif
#define G2_W 8
#define G2_H 4
#define G2_D 8
#define G2_CELLS (G2_W * G2_H * G2_D)
#ifndef G2_MAXN
#define G2_MAXN 48
#endif
#define G2_MAXT 256
#define G2_MAXCMD 96
#define G2_MAXDRV 3
#define G2_MAXCOMP 32

// Directions in Direction.values() order; facings of diodes and wall torches are 2..5.
enum { D_DOWN = 0, D_UP, D_NORTH, D_SOUTH, D_WEST, D_EAST };
enum { K_AIR = 0, K_STONE, K_GLASS, K_LAMP, K_DUST, K_REP, K_CMP, K_TORCH, K_WTORCH, K_DRV, K_OBS };
// An observer's facing is as a diode's: it watches the cell on side F and powers the one opposite.
// A layout cell: bits 0-3 kind, 4-6 facing, 7-8 parameter (repeater delay - 1, comparator 1 = subtract).
#define C_KIND(v) ((v) & 15)
#define C_DIR(v) (((v) >> 4) & 7)
#define C_PAR(v) (((v) >> 7) & 3)

enum { F_MEMBER = 1, F_MIXED = 2, F_TWOCH = 4, F_UNNOTIFIED = 8, F_STALE = 16, F_LAMPRACE = 32, F_BURNOUT = 64,
       F_OVERFLOW = 128, F_NOREST = 256, F_OBSERVER = 512 };

typedef struct {
  unsigned short c[G2_CELLS];
  unsigned char nid[G2_CELLS];                 // node of a cell, 255 none
  int n, nt;
  unsigned char kind[G2_MAXN], cell[G2_MAXN], dir[G2_MAXN], par[G2_MAXN], pri[G2_MAXN];
  unsigned char side4[G2_MAXN];                // dust: north, east, south, west sides, 2 bits each (0 none, 1 side, 2 up)
  unsigned short ao[G2_MAXN], bo[G2_MAXN];     // term lists: dust A block signal, B wires; readers A rear or input, B side
  unsigned char al[G2_MAXN], bl[G2_MAXN];
  unsigned char term[G2_MAXT];                 // bit 7: the value is dust power (else a source level); bits 0-6 the node
  unsigned long long nm[G2_MAXN];              // nodes told when this node changes
  unsigned char dl[G2_MAXN], rl[G2_MAXN];      // the dust nodes, and the readers (repeaters, comparators, torches, lamps)
  int nd, nr;
  unsigned char dd[G2_MAXCOMP][G2_MAXCOMP];    // dust i, j (indices into dl): steps from j's wire to i's, 255 none
  unsigned char on[G2_MAXN], lock[G2_MAXN], out[G2_MAXN], lvl[G2_MAXN], dust[G2_MAXN], A[G2_MAXN], B[G2_MAXN];
  short pend[G2_MAXN];                         // pending scheduled tick (game time), -1 none
  signed char pp[G2_MAXN], dp[G2_MAXN];        // its priority; the priority of the tick due now
  unsigned char due[G2_MAXN];
  unsigned short dps[G2_MAXN];                 // the phase that scheduled a tick that is due now
  unsigned long long pm, cls[4];               // the nodes with a pending tick; those due now, by priority
  // Shadow lamps: a lamp whose extra tick exists or not by the order (see g2_split) is followed in both
  // worlds, the shadow (a node from nreal up) holding the world with the extra tick.
  int nreal;
  unsigned long long obsm, wm[G2_MAXN];       // the observers; the observers facing a node
  unsigned char orig[G2_MAXN], sh[G2_MAXN];    // a shadow's lamp; a lamp's shadow (255 none)
  unsigned long long shm;                      // the shadows in use
  unsigned short ps[G2_MAXN];                  // the phase that scheduled the pending tick
  int phase;                                   // phases run so far: each input, each group of ticks
  unsigned char tog[G2_MAXN][8], ntog[G2_MAXN];  // a torch's last turn-off times (RECENT_TOGGLES)
  unsigned char drv_off[G2_MAXDRV];
  int ndrv, drv[G2_MAXDRV];
  int t, flags, flag_tick;
  unsigned int ch_rep, ch_cmp, ch_torch, ch_lamp, ch_dust, ch_obs, locks, mid, ticks_run, multi;
  unsigned long long hash;
} g2_case;

typedef struct { unsigned char tick, cell, on; } g2_cmd;

// ---- geometry --------------------------------------------------------------------------------
G2_FN int g2_dx(int d) { return d == D_WEST ? -1 : d == D_EAST ? 1 : 0; }
G2_FN int g2_dy(int d) { return d == D_DOWN ? -1 : d == D_UP ? 1 : 0; }
G2_FN int g2_dz(int d) { return d == D_NORTH ? -1 : d == D_SOUTH ? 1 : 0; }
G2_FN int g2_opp(int d) { return d ^ 1; }
// getClockWise: north east south west.
G2_FN int g2_cw(int d) { return d == D_NORTH ? D_EAST : d == D_EAST ? D_SOUTH : d == D_SOUTH ? D_WEST : D_NORTH; }
// A dust side's slot: north 0, east 1, south 2, west 3.
G2_FN int g2_slot(int d) { return d == D_NORTH ? 0 : d == D_EAST ? 1 : d == D_SOUTH ? 2 : 3; }
G2_FN int g2_nb(int i, int d) {
  if (i < 0) return -1;
  int x = i % G2_W + g2_dx(d), z = (i / G2_W) % G2_D + g2_dz(d), y = i / (G2_W * G2_D) + g2_dy(d);
  if (x < 0 || x >= G2_W || y < 0 || y >= G2_H || z < 0 || z >= G2_D) return -1;
  return (y * G2_D + z) * G2_W + x;
}
G2_FN int g2_k(const g2_case *k, int i) { return i < 0 ? K_AIR : C_KIND(k->c[i]); }
G2_FN int g2_kdir(const g2_case *k, int i) { return C_DIR(k->c[i]); }
G2_FN int g2_cond(int kind) { return kind == K_STONE || kind == K_LAMP; }       // isRedstoneConductor
G2_FN int g2_sturdy(int kind) { return kind == K_STONE || kind == K_GLASS || kind == K_LAMP || kind == K_OBS; }  // full faces
// The lowest set bit's index.
#ifdef __CUDA_ARCH__
G2_FN int g2_ctz(unsigned long long m) { return __ffsll((long long)m) - 1; }
#else
G2_FN int g2_ctz(unsigned long long m) { return __builtin_ctzll(m); }
#endif
G2_FN int g2_diode(int kind) { return kind == K_REP || kind == K_CMP; }
// A block that powers only the cell opposite its facing: diodes and observers.
G2_FN int g2_facer(int kind) { return kind == K_REP || kind == K_CMP || kind == K_OBS; }
G2_FN int g2_torch(int kind) { return kind == K_TORCH || kind == K_WTORCH; }
G2_FN int g2_reader(int kind) { return kind == K_REP || kind == K_CMP || kind == K_TORCH || kind == K_WTORCH || kind == K_LAMP; }

// ---- dust shape (get_connection_state from a placed, non-dot wire) -------------------------------
// shouldRedstoneWireConnectTo with a direction; drivers count as air (none stands beside a wire).
G2_FN int g2_connects(const g2_case *k, int i, int d) {
  int kind = g2_k(k, i);
  if (kind == K_DUST) return 1;
  if (kind == K_REP) { int f = g2_kdir(k, i); return f == d || f == g2_opp(d); }
  if (kind == K_OBS) return g2_kdir(k, i) == d;  // a wire at its back
  return kind == K_CMP || kind == K_TORCH || kind == K_WTORCH;
}
G2_FN int g2_side_of(const g2_case *k, int p, int d) {
  int up = g2_nb(p, D_UP), rp = g2_nb(p, d), rs = g2_k(k, rp);
  if (!g2_cond(g2_k(k, up)) && g2_sturdy(rs) && g2_k(k, g2_nb(rp, D_UP)) == K_DUST) return 2;
  if (!g2_connects(k, rp, d) && (g2_cond(rs) || g2_k(k, g2_nb(rp, D_DOWN)) != K_DUST)) return 0;
  return 1;
}
G2_FN int g2_shape(const g2_case *k, int p) {
  int s[4];
  for (int h = 0; h < 4; h++) s[h] = g2_side_of(k, p, h == 0 ? D_NORTH : h == 1 ? D_EAST : h == 2 ? D_SOUTH : D_WEST);
  int ns = !s[0] && !s[2], ew = !s[1] && !s[3];
  if (!s[3] && ns) s[3] = 1;
  if (!s[1] && ns) s[1] = 1;
  if (!s[0] && ew) s[0] = 1;
  if (!s[2] && ew) s[2] = 1;
  return s[0] | s[1] << 2 | s[2] << 4 | s[3] << 6;
}
G2_FN int g2_dside(const g2_case *k, int i, int d) { return (k->side4[k->nid[i]] >> (2 * g2_slot(d))) & 3; }

// ---- compiling terms ---------------------------------------------------------------------------
G2_FN void g2_push(g2_case *k, int node, int dustv) {
  if (k->nt >= G2_MAXT) { k->flags |= F_OVERFLOW; return; }
  k->term[k->nt++] = (unsigned char)(node | dustv << 7);
}
// The block at q's own getSignal toward a reader on the side -d (d steps from the reader to q).
G2_FN void g2_src_terms(g2_case *k, int q, int d, int dust_ok) {
  int kind = g2_k(k, q);
  if (q < 0) return;
  if (kind == K_DRV) g2_push(k, k->nid[q], 0);
  else if (g2_facer(kind)) { if (g2_kdir(k, q) == d) g2_push(k, k->nid[q], 0); }
  else if (kind == K_TORCH) { if (d != D_UP) g2_push(k, k->nid[q], 0); }
  else if (kind == K_WTORCH) { if (g2_kdir(k, q) != d) g2_push(k, k->nid[q], 0); }
  else if (kind == K_DUST && dust_ok && d != D_DOWN && (d == D_UP || g2_dside(k, q, g2_opp(d))))
    g2_push(k, k->nid[q], 1);
}
// getDirectSignalTo(c) from everything but dust: diodes facing into it, torches under it.
G2_FN void g2_hard_terms(g2_case *k, int c) {
  for (int d = 0; d < 6; d++) {
    int q = g2_nb(c, d), kind = g2_k(k, q);
    if (q < 0) continue;
    if (g2_facer(kind) && g2_kdir(k, q) == d) g2_push(k, k->nid[q], 0);
    else if (g2_torch(kind) && d == D_DOWN) g2_push(k, k->nid[q], 0);
  }
}
// getDirectSignalTo(c) with dust signalling.
G2_FN void g2_all_terms(g2_case *k, int c) {
  g2_hard_terms(k, c);
  for (int d = 0; d < 6; d++) {
    int q = g2_nb(c, d);
    if (g2_k(k, q) == K_DUST && d != D_DOWN && (d == D_UP || g2_dside(k, q, g2_opp(d)))) g2_push(k, k->nid[q], 1);
  }
}
// Level.getSignal(q, d) for a reader that is not dust.
G2_FN void g2_signal_terms(g2_case *k, int q, int d) {
  if (q < 0) return;
  g2_src_terms(k, q, d, 1);
  if (g2_cond(g2_k(k, q))) g2_all_terms(k, q);
}

G2_FN void g2_compile(g2_case *k) {
  k->n = 0; k->nt = 0;
  for (int i = 0; i < G2_CELLS; i++) {
    int kind = C_KIND(k->c[i]);
    k->nid[i] = 255;
    if (kind == K_DUST || kind == K_DRV || kind == K_OBS || g2_reader(kind)) {
      if (k->n >= G2_MAXN) { k->flags |= F_OVERFLOW; return; }
      int n = k->n++;
      k->nid[i] = (unsigned char)n; k->kind[n] = (unsigned char)kind; k->cell[n] = (unsigned char)i;
      k->dir[n] = (unsigned char)C_DIR(k->c[i]); k->par[n] = (unsigned char)C_PAR(k->c[i]);
      k->side4[n] = 0; k->pri[n] = 0;
    }
  }
  k->nd = k->nr = 0;
  k->nreal = k->n; k->shm = 0;
  for (int n = 0; n < G2_MAXN; n++) k->orig[n] = k->sh[n] = 255;
  for (int n = 0; n < k->n; n++) {
    if (k->kind[n] == K_DUST) { k->side4[n] = (unsigned char)g2_shape(k, k->cell[n]); k->dl[k->nd++] = (unsigned char)n; }
    else if (g2_reader(k->kind[n])) k->rl[k->nr++] = (unsigned char)n;
  }
  for (int n = 0; n < k->n; n++) {
    int p = k->cell[n], kind = k->kind[n], f = k->dir[n];
    k->ao[n] = (unsigned short)k->nt;
    if (kind == K_DUST) {
      // getBlockSignal: the best neighbour signal with dust silent.
      for (int d = 0; d < 6; d++) {
        int q = g2_nb(p, d);
        if (q < 0) continue;
        g2_src_terms(k, q, d, 0);
        if (g2_cond(g2_k(k, q))) g2_hard_terms(k, q);
      }
    } else if (g2_diode(kind)) {
      int q = g2_nb(p, f);
      g2_signal_terms(k, q, f);
      if (g2_k(k, q) == K_DUST) g2_push(k, k->nid[q], 1);
    } else if (kind == K_TORCH) {
      g2_signal_terms(k, g2_nb(p, D_DOWN), D_DOWN);
    } else if (kind == K_WTORCH) {
      g2_signal_terms(k, g2_nb(p, g2_opp(f)), g2_opp(f));
    } else if (kind == K_LAMP) {
      for (int d = 0; d < 6; d++) g2_signal_terms(k, g2_nb(p, d), d);
    }
    k->al[n] = (unsigned char)(k->nt - k->ao[n]);
    k->bo[n] = (unsigned short)k->nt;
    if (kind == K_DUST) {
      // getIncomingWireSignal
      int up_cond = g2_cond(g2_k(k, g2_nb(p, D_UP)));
      for (int d = 2; d < 6; d++) {
        int q = g2_nb(p, d), qk = g2_k(k, q);
        if (q < 0) continue;
        if (qk == K_DUST) g2_push(k, k->nid[q], 1);
        if (g2_cond(qk) && !up_cond) { int a = g2_nb(q, D_UP); if (g2_k(k, a) == K_DUST) g2_push(k, k->nid[a], 1); }
        else if (!g2_cond(qk)) { int b = g2_nb(q, D_DOWN); if (g2_k(k, b) == K_DUST) g2_push(k, k->nid[b], 1); }
      }
    } else if (g2_diode(kind)) {
      // getAlternateSignal: a repeater reads side diodes only; a comparator also redstone blocks and wire.
      int s0 = g2_cw(f);
      for (int j = 0; j < 2; j++) {
        int s = j ? g2_opp(s0) : s0, q = g2_nb(p, s), qk = g2_k(k, q);
        if (q < 0) continue;
        if (g2_diode(qk)) { if (g2_kdir(k, q) == s) g2_push(k, k->nid[q], 0); }
        else if (kind == K_CMP && qk == K_DRV) g2_push(k, k->nid[q], 0);
        else if (kind == K_CMP && qk == K_OBS) { if (g2_kdir(k, q) == s) g2_push(k, k->nid[q], 0); }
        else if (kind == K_CMP && qk == K_DUST) g2_push(k, k->nid[q], 1);
      }
      int fr = g2_nb(p, g2_opp(f));  // shouldPrioritize: a diode in front that does not face back
      k->pri[n] = (unsigned char)(g2_diode(g2_k(k, fr)) && g2_kdir(k, fr) != g2_opp(f));
    }
    k->bl[n] = (unsigned char)(k->nt - k->bo[n]);
  }
  // Who hears a change: a driver its six neighbours; dust and torches everything within two steps
  // (updateNeighborsAt of each neighbour); a diode its front cell and the front cell's neighbours
  // but itself (updateNeighborsInFront).
  // Wire distances, by a search back from each wire along the wires it reads (its B terms).
  unsigned char dix[G2_MAXN];
  for (int di = 0; di < k->nd; di++) dix[k->dl[di]] = (unsigned char)di;
  for (int di = 0; di < k->nd; di++) {
    unsigned char q[G2_MAXCOMP];
    int qh = 0, qt = 0;
    for (int dj = 0; dj < k->nd; dj++) k->dd[di][dj] = 255;
    k->dd[di][di] = 0; q[qt++] = (unsigned char)di;
    while (qh < qt) {
      int u = q[qh++], i = k->dl[u];
      for (int j = k->bo[i]; j < k->bo[i] + k->bl[i]; j++) {
        int w = dix[k->term[j] & 127];
        if (k->dd[di][w] == 255) { k->dd[di][w] = (unsigned char)(k->dd[di][u] + 1); q[qt++] = (unsigned char)w; }
      }
    }
  }
  for (int n = 0; n < k->n; n++) {
    int p = k->cell[n], kind = k->kind[n];
    unsigned long long m = 0;
    if (kind == K_DRV) {
      for (int d = 0; d < 6; d++) { int q = g2_nb(p, d); if (q >= 0 && k->nid[q] != 255) m |= 1ULL << k->nid[q]; }
    } else if (kind == K_DUST || g2_torch(kind)) {
      m |= 1ULL << n;
      for (int d = 0; d < 6; d++) {
        int q = g2_nb(p, d);
        if (q < 0) continue;
        if (k->nid[q] != 255) m |= 1ULL << k->nid[q];
        for (int e = 0; e < 6; e++) { int r = g2_nb(q, e); if (r >= 0 && k->nid[r] != 255) m |= 1ULL << k->nid[r]; }
      }
    } else if (g2_facer(kind)) {
      int f = k->dir[n], fr = g2_nb(p, g2_opp(f));
      if (fr >= 0) {
        if (k->nid[fr] != 255) m |= 1ULL << k->nid[fr];
        for (int e = 0; e < 6; e++) {
          if (e == f) continue;
          int r = g2_nb(fr, e);
          if (r >= 0 && k->nid[r] != 255) m |= 1ULL << k->nid[r];
        }
      }
    }
    k->nm[n] = m;
  }
  // Shape updates: an observer hears any change of state (not a comparator's output alone) of the
  // cell it faces.
  k->obsm = 0;
  for (int n = 0; n < k->n; n++) {
    k->wm[n] = 0;
    if (k->kind[n] == K_OBS) k->obsm |= 1ULL << n;
  }
  for (int n = 0; n < k->n; n++)
    if (k->kind[n] == K_OBS) { int w = g2_nb(k->cell[n], k->dir[n]); if (w >= 0 && k->nid[w] != 255) k->wm[k->nid[w]] |= 1ULL << n; }
}

// ---- evaluating the netlist -----------------------------------------------------------------------
G2_FN int g2_level(int kind, int on, int out) {
  if (!on) return 0;
  return kind == K_CMP ? out : (kind == K_DUST || kind == K_LAMP) ? 0 : 15;
}
G2_FN int g2_tval(const unsigned char *lvl, const unsigned char *dust, unsigned char t) {
  return (t & 128) ? dust[t & 127] : lvl[t & 127];
}
// Dust at its fixed point, the least: each wire's power is the best, over wires, of that wire's block
// signal less the distance between them. Then every reader's inputs. Returns 1 (the dust always settles).
G2_FN int g2_eval(const g2_case *k, const unsigned char *lvl, unsigned char *dust, unsigned char *A, unsigned char *B) {
  int n = k->n, ok = 1;
  unsigned char V[G2_MAXCOMP];
  for (int i = 0; i < n; i++) { dust[i] = 0; A[i] = 0; B[i] = 0; }
  for (int di = 0; di < k->nd; di++) {
    int i = k->dl[di], v = 0;
    for (int j = k->ao[i]; j < k->ao[i] + k->al[i]; j++) { int x = lvl[k->term[j] & 127]; v = x > v ? x : v; }
    V[di] = (unsigned char)v;
  }
  for (int dj = 0; dj < k->nd; dj++) {
    if (!V[dj]) continue;
    for (int di = 0; di < k->nd; di++) {
      int i = k->dl[di], x = V[dj] - k->dd[di][dj];
      if (x > dust[i]) dust[i] = (unsigned char)x;
    }
  }
  for (int ri = 0; ri < k->nr; ri++) {
    int i = k->rl[ri], a = 0, b = 0;
    for (int j = k->ao[i]; j < k->ao[i] + k->al[i]; j++) { int x = g2_tval(lvl, dust, k->term[j]); a = x > a ? x : a; }
    for (int j = k->bo[i]; j < k->bo[i] + k->bl[i]; j++) { int x = g2_tval(lvl, dust, k->term[j]); b = x > b ? x : b; }
    A[i] = (unsigned char)a; B[i] = (unsigned char)b;
  }
  return ok;
}
G2_FN int g2_calc(int a, int b, int sub) { return (!a || b > a) ? 0 : sub ? a - b : a; }
G2_FN int g2_should(int a, int b, int sub) { return a && (a > b || (a == b && !sub)); }
// A reader whose state disagrees with its inputs (a locked repeater never does).
G2_FN int g2_mismatch(const g2_case *k, int z, const unsigned char *A, const unsigned char *B) {
  switch (k->kind[z]) {
    case K_REP: return !B[z] && k->on[z] != (A[z] > 0);
    case K_CMP: return g2_calc(A[z], B[z], k->par[z]) != k->out[z] || k->on[z] != g2_should(A[z], B[z], k->par[z]);
    case K_TORCH: case K_WTORCH: return k->on[z] == (A[z] > 0);
    case K_LAMP: return k->on[z] != (A[z] > 0);
  }
  return 0;
}
G2_FN void g2_flag(g2_case *k, int f) {
  if (!k->flags) k->flag_tick = k->t;
  k->flags |= f;
}
// What a member's tick does with inputs (a, b): bit 0 its new on, bits 1-4 its new output, bit 5 a
// repeater turning on with no input, which schedules its own turn-off, bit 6 a comparator updating
// its front, bit 7 an observer turning on, which schedules its turn-off.
G2_FN int g2_decide(const g2_case *k, int i, int a, int b) {
  int on = k->on[i], out = k->out[i], r = 0;
  switch (k->kind[i]) {
    case K_REP:
      if (b) break;  // isLocked: nothing happens
      if (on && !a) on = 0;
      else if (!on) { on = 1; if (!a) r |= 32; }
      break;
    case K_CMP: {
      int o = g2_calc(a, b, k->par[i]);
      if (o != out || !k->par[i]) { on = g2_should(a, b, k->par[i]); r |= 64; }
      out = o;
      break;
    }
    case K_TORCH: case K_WTORCH:
      if (on && a) on = 0; else if (!on && !a) on = 1;
      break;
    case K_LAMP:
      if (on && !a) on = 0;
      break;
    case K_OBS:  // a pulse: on, and off 2 later
      on = !on;
      if (on) r |= 128;
      break;
  }
  return r | on | out << 1;
}
// The trace hash takes every change of a node's state, with the tick it happened in.
G2_FN unsigned long long g2_mix(unsigned long long z);
G2_FN void g2_note(g2_case *k, int i) {
  if (i >= k->nreal) return;  // a shadow is not in the trace
  k->hash = g2_mix(k->hash ^ ((unsigned long long)i | (unsigned long long)k->on[i] << 6 | (unsigned long long)k->lock[i] << 7 |
                              (unsigned long long)k->out[i] << 8 | (unsigned long long)k->dust[i] << 12 | (unsigned long long)k->t << 16));
}
// A tick's place in the scheduling order is its phase, times 4, plus a slot: 1 for the phase's ticks
// as a set, 0 for an observer's turn-off, known to come before them (g2_class).
G2_FN void g2_sched_slot(g2_case *k, int z, int when, int prio, int slot) {
  if (k->pend[z] >= 0) return;  // LevelChunkTicks.schedule drops a second tick for the same block
  k->pend[z] = (short)when; k->pm |= 1ULL << z; k->pp[z] = (signed char)prio; k->ps[z] = (unsigned short)(k->phase * 4 + slot);
}
G2_FN void g2_sched(g2_case *k, int z, int when, int prio) { g2_sched_slot(k, z, when, prio, 1); }

// Readers told of a change schedule a tick if their inputs now disagree with them; a lamp lights at once.
// Returns the lamps it lit.
G2_FN unsigned long long g2_tell(g2_case *k, unsigned long long N, int G) {
  unsigned long long lit = 0;
  for (; N; N &= N - 1) {
    int z = g2_ctz(N), a = k->A[z], b = k->B[z];
    switch (k->kind[z]) {
      case K_REP:
        if (b) break;
        if (k->on[z] != (a > 0) && !k->due[z]) g2_sched(k, z, G + 2 * (k->par[z] + 1), k->pri[z] ? -3 : k->on[z] ? -2 : -1);
        break;
      case K_CMP:
        if (!k->due[z] && (g2_calc(a, b, k->par[z]) != k->out[z] || k->on[z] != g2_should(a, b, k->par[z])))
          g2_sched(k, z, G + 2, k->pri[z] ? -1 : 0);
        break;
      case K_TORCH: case K_WTORCH:
        if (!k->due[z] && k->on[z] == (a > 0)) g2_sched(k, z, G + 2, 0);
        break;
      case K_LAMP:
        if (k->on[z] && !a) g2_sched(k, z, G + 4, 0);
        else if (!k->on[z] && a) { k->on[z] = 1; k->ch_lamp += z < k->nreal; g2_note(k, z); lit |= 1ULL << z; }
        break;
    }
  }
  return lit;
}

// Readers told: a lamp's shadow is told whenever the lamp is.
G2_FN unsigned long long g2_told(const g2_case *k, unsigned long long N) {
  for (unsigned long long m = k->shm; m; m &= m - 1) {
    int s = g2_ctz(m);
    if (N >> k->orig[s] & 1) N |= 1ULL << s;
  }
  return N;
}
// A lamp has no willTickThisTick guard. Lit with no power and no later tick queued (its own may be
// due now), it schedules a second tick, 4 later, if it is told while still unpowered: by another
// member before its own tick runs, or by a rising cascade before the power reaches it. Whether it is
// told then is the order's. A lamp holds no signal and updates no neighbour, so its two worlds share
// everything else: after the group, the lamp z goes on as the world without the extra tick and a
// shadow node, a copy of z with the tick G + 4 queued (this phase, priority 0), as the world with it.
// Both follow the lamp rules from then on; a frame where they differ is the order's (flagged), and
// the shadow is dropped once they agree in state and queue. A lamp with a shadow, or a shadow, that
// would split again is flagged.
G2_COLD void g2_split(g2_case *k, int z, int G) {
  if (z >= k->nreal || k->sh[z] != 255 || k->wm[z]) { g2_flag(k, F_LAMPRACE); return; }  // an observer would see the worlds differ
  if (k->pend[z] >= 0) return;  // told after its tick too: the same tick queued in both worlds
  int s = k->nreal;
  while (k->shm >> s & 1) s++;
  if (s >= G2_MAXN) { g2_flag(k, F_LAMPRACE); return; }
  if (s == k->n) k->n++;
  k->kind[s] = K_LAMP; k->cell[s] = k->cell[z]; k->dir[s] = k->dir[z]; k->par[s] = k->par[z]; k->pri[s] = 0; k->side4[s] = 0;
  k->ao[s] = k->ao[z]; k->al[s] = k->al[z]; k->bo[s] = k->bo[z]; k->bl[s] = k->bl[z]; k->nm[s] = 0;
  k->on[s] = k->on[z]; k->lock[s] = 0; k->out[s] = 0; k->lvl[s] = 0; k->dust[s] = 0; k->A[s] = k->A[z]; k->B[s] = k->B[z];
  k->due[s] = k->due[z]; k->dp[s] = k->dp[z]; k->dps[s] = k->dps[z]; k->ntog[s] = 0;
  k->pend[s] = (short)(G + 4); k->pp[s] = 0; k->ps[s] = (unsigned short)(k->phase * 4 + 1); k->pm |= 1ULL << s;
  if (k->due[z]) k->cls[k->dp[z] + 3] |= 1ULL << s;
  k->orig[s] = (unsigned char)z; k->sh[z] = (unsigned char)s; k->shm |= 1ULL << s;
  k->rl[k->nr++] = (unsigned char)s;
}
// At a frame: a shadow that shows a different lamp is flagged; one that agrees with its lamp in state
// and queue is dropped.
G2_COLD void g2_shadows(g2_case *k) {
  for (unsigned long long m = k->shm; m; m &= m - 1) {
    int s = g2_ctz(m), z = k->orig[s];
    if (k->on[s] != k->on[z]) { g2_flag(k, F_LAMPRACE); return; }
    if (k->pend[s] != k->pend[z] || (k->pend[s] >= 0 && (k->pp[s] != k->pp[z] || k->ps[s] != k->ps[z]))) continue;
    k->shm &= ~(1ULL << s); k->pm &= ~(1ULL << s); k->sh[z] = 255; k->orig[s] = 255; k->kind[s] = K_AIR;
    for (int r = 0; r < k->nr; r++) if (k->rl[r] == s) { k->rl[r] = k->rl[--k->nr]; break; }
  }
  while (k->n > k->nreal && !(k->shm >> (k->n - 1) & 1)) k->n--;
}

// Can lamp z be told while still unpowered? Each change tells z after it is made, so a change that
// powers z itself (one of z's inputs, giving it power once made) never does; any other may.
G2_COLD int g2_early(const g2_case *k, int z, unsigned long long tel, const unsigned char *lvl1, const unsigned char *dust1) {
  int zr = z < k->nreal ? z : k->orig[z];
  for (; tel; tel &= tel - 1) {
    int x = g2_ctz(tel), v = 0;
    if (!(k->nm[x] >> zr & 1)) continue;
    for (int j = k->ao[z]; j < k->ao[z] + k->al[z]; j++)
      if ((k->term[j] & 127) == x) { int y = g2_tval(lvl1, dust1, k->term[j]); v = y > v ? y : v; }
    if (!v) return 1;
  }
  return 0;
}

// A member must do the same whichever of the others ran before it. Over the subsets of the others,
// its inputs lie between those with their falling sources applied and those with their rising
// ones applied (its own change reaches it only after it ran); every pair there must decide alike.
// A group that both raises and lowers sources may move a wire and bring it back, as the order has it:
// an observer facing a wire that ends where it began, but not under the group's falling sources
// alone (lo) or its rising ones alone, may or may not have seen it change.
G2_COLD int g2_dip(const g2_case *k, unsigned long long inc, const unsigned char *lvl1, const unsigned char *dustL,
                   const unsigned char *dust1) {
  unsigned char lh[G2_MAXN], dh[G2_MAXN], AH[G2_MAXN], BH[G2_MAXN];
  int hi = 0;
  for (int i = 0; i < k->n; i++) {
    if (k->kind[i] != K_DUST || !k->wm[i] || dust1[i] != k->dust[i]) continue;
    if (dustL[i] != k->dust[i]) return 1;
    if (!hi) {
      for (int j = 0; j < k->n; j++) lh[j] = (inc >> j & 1) ? lvl1[j] : k->lvl[j];
      g2_eval(k, lh, dh, AH, BH);
      hi = 1;
    }
    if (dh[i] != k->dust[i]) return 1;
  }
  return 0;
}

G2_COLD void g2_member(g2_case *k, int i, unsigned long long inc, unsigned long long dec, const unsigned char *lvl1) {
  int n = k->n;
  unsigned char lp[G2_MAXN], lq[G2_MAXN], d2[G2_MAXN], AP[G2_MAXN], BP[G2_MAXN], AQ[G2_MAXN], BQ[G2_MAXN];
  unsigned long long others = ~(1ULL << i);
  for (int j = 0; j < n; j++) {
    lq[j] = ((dec & others) >> j & 1) ? lvl1[j] : k->lvl[j];
    lp[j] = ((inc & others) >> j & 1) ? lvl1[j] : k->lvl[j];
  }
  g2_eval(k, lq, d2, AQ, BQ);
  g2_eval(k, lp, d2, AP, BP);
  int base = g2_decide(k, i, k->A[i], k->B[i]);
  for (int a = AQ[i]; a <= AP[i]; a++)
    for (int b = BQ[i]; b <= BP[i]; b++)
      if (g2_decide(k, i, a, b) != base) { g2_flag(k, F_MEMBER); return; }
}

// ---- one group: an input, or the scheduled ticks of one tick and priority scheduled in one phase -----
// The server runs a tick's due ticks by priority, then in the order they were scheduled: groups from
// earlier phases first. Inside a group the order is the update order of the phase that scheduled
// them, which the model does not know. mem: the members; for a driver, drv_on is its new state. G is
// the game time it runs at.
G2_FN void g2_class(g2_case *k, unsigned long long mem, int G, int drv_on) {
  int n = k->n;
  unsigned char on1[G2_MAXN], out1[G2_MAXN], lvl1[G2_MAXN], lvlL[G2_MAXN];
  unsigned char dust1[G2_MAXN], A1[G2_MAXN], B1[G2_MAXN], dustL[G2_MAXN], AL[G2_MAXN], BL[G2_MAXN];
  unsigned long long N = 0, inc = 0, dec = 0, spl = 0, tel = 0;  // tel: the nodes whose change sends updates
  unsigned long long sc = 0, obsoff = 0;  // nodes whose state changed (shape updates); observers turning off
  k->phase++;
  for (int i = 0; i < n; i++) { on1[i] = k->on[i]; out1[i] = k->out[i]; }
  for (unsigned long long m = mem; m; m &= m - 1) {
    int i = g2_ctz(m);
    if (k->kind[i] == K_DRV) { on1[i] = (unsigned char)drv_on; continue; }
    int d = g2_decide(k, i, k->A[i], k->B[i]);
    on1[i] = (unsigned char)(d & 1); out1[i] = (unsigned char)(d >> 1 & 15);
    if (d & 32) g2_sched(k, i, G + 2 * (k->par[i] + 1), -2);
    if (d & 64) { N |= k->nm[i]; tel |= 1ULL << i; }
    // An observer queues its turn-off before it updates its front: alone in its group, the tick
    // comes before those its front's readers queue in this phase.
    if (d & 128) g2_sched_slot(k, i, G + 2, 0, mem & (mem - 1) ? 1 : 0);
    if (k->kind[i] == K_OBS && k->on[i] && !on1[i]) obsoff |= 1ULL << i;
    if (g2_torch(k->kind[i]) && k->on[i] && !on1[i]) {
      // RECENT_TOGGLES: eight turn-offs within 60 ticks burn it out
      int cnt = 1;
      for (int j = 0; j < k->ntog[i] && j < 8; j++) if (G - k->tog[i][j] <= 60) cnt++;
      if (cnt >= 8) g2_flag(k, F_BURNOUT);
      k->tog[i][k->ntog[i] & 7] = (unsigned char)G; k->ntog[i]++;
    }
  }
  for (int i = 0; i < n; i++) {
    lvl1[i] = (unsigned char)g2_level(k->kind[i], on1[i], out1[i]);
    if (lvl1[i] > k->lvl[i]) inc |= 1ULL << i; else if (lvl1[i] < k->lvl[i]) dec |= 1ULL << i;
  }
  if (!(inc | dec)) {
    // No level moved: only the members' own states change, and only readers told by a comparator's
    // update of its front can schedule. The same steps as below, without the inputs that stay put.
    N = g2_told(k, N);
    for (unsigned long long m = mem; m; m &= m - 1) {
      int i = g2_ctz(m);
      if (k->kind[i] == K_LAMP && (N >> i & 1) && k->on[i] && !k->A[i] && k->pend[i] < 0) spl |= 1ULL << i;
    }
    for (unsigned long long m = mem; m; m &= m - 1) {
      int i = g2_ctz(m), kind = k->kind[i];
      if (on1[i] != k->on[i] && i < k->nreal) {
        if (kind == K_REP) k->ch_rep++; else if (kind == K_CMP) k->ch_cmp++; else if (g2_torch(kind)) k->ch_torch++;
        else if (kind == K_LAMP) k->ch_lamp++; else if (kind == K_OBS) k->ch_obs++;
      }
      if (kind == K_CMP && out1[i] != k->out[i]) { k->ch_cmp++; if (out1[i] > 0 && out1[i] < 15) k->mid++; }
      int moved = k->on[i] != on1[i] || k->out[i] != out1[i];
      if (k->on[i] != on1[i]) sc |= 1ULL << i;
      k->on[i] = on1[i]; k->out[i] = out1[i];
      if (moved) g2_note(k, i);
      k->due[i] = 0;
    }
  } else {
    {
      for (int i = 0; i < n; i++) lvlL[i] = (dec >> i & 1) ? lvl1[i] : k->lvl[i];
      for (int v = 0; v < 1 + (inc && dec); v++)
        if (!g2_eval(k, v ? lvlL : lvl1, v ? dustL : dust1, v ? AL : A1, v ? BL : B1) && !v) g2_flag(k, F_OVERFLOW);
      if (!(inc && dec)) {
        const unsigned char *sd = inc ? k->dust : dust1, *sa = inc ? k->A : A1, *sb = inc ? k->B : B1;
        for (int i = 0; i < n; i++) { dustL[i] = sd[i]; AL[i] = sa[i]; BL[i] = sb[i]; }
      }
    }
    for (unsigned long long m = mem; m; m &= m - 1) {
      int i = g2_ctz(m);
      if (k->kind[i] == K_DRV) continue;
      if (k->A[i] == AL[i] && AL[i] == A1[i] && k->B[i] == BL[i] && BL[i] == B1[i]) continue;
      g2_member(k, i, inc, dec, lvl1);
    }
    if (inc && dec && k->obsm && g2_dip(k, inc, lvl1, dustL, dust1)) g2_flag(k, F_OBSERVER);
    for (int i = 0; i < n; i++) {
      if ((inc | dec) >> i & 1) tel |= 1ULL << i;
      if (k->kind[i] == K_DUST && (dust1[i] != k->dust[i] || dustL[i] != k->dust[i])) tel |= 1ULL << i;
      // A repeater's LOCKED property follows its side (updateShape), and setting it updates its front.
      if (k->kind[i] == K_REP && ((B1[i] > 0) != (k->B[i] > 0) || (BL[i] > 0) != (k->B[i] > 0))) tel |= 1ULL << i;
      if (tel >> i & 1) N |= k->nm[i];
    }
    N = g2_told(k, N);
    for (int z = 0; z < n; z++) {
      if (!g2_reader(k->kind[z])) continue;
      int decA = k->A[z] != AL[z], incA = AL[z] != A1[z], decB = k->B[z] != BL[z], incB = BL[z] != B1[z];
      int affA = decA || incA, affB = decB || incB;
      if ((decA && incA) || (decB && incB)) g2_flag(k, F_MIXED);
      if (affA && affB) g2_flag(k, F_TWOCH);
      if ((affA || affB) && !(N >> z & 1)) g2_flag(k, F_UNNOTIFIED);
      // A lamp told while lit and unpowered, by another member before its own tick or by a rising
      // cascade before the power reaches it, may queue a second tick: g2_split.
      if (k->kind[z] == K_LAMP) {
        if ((N >> z & 1) && k->on[z] && !k->A[z] && k->pend[z] < 0 && ((mem >> z & 1) || incA) && g2_early(k, z, tel, lvl1, dust1))
          spl |= 1ULL << z;
      } else if ((affA || affB) && !(mem >> z & 1) && !k->due[z] && k->pend[z] < 0 && g2_mismatch(k, z, k->A, k->B))
        g2_flag(k, F_STALE);
    }
    for (int i = 0; i < n; i++) {
      int kind = k->kind[i];
      if (on1[i] != k->on[i] && i < k->nreal) {
        if (kind == K_REP) k->ch_rep++; else if (kind == K_CMP) k->ch_cmp++; else if (g2_torch(kind)) k->ch_torch++;
        else if (kind == K_LAMP) k->ch_lamp++; else if (kind == K_OBS) k->ch_obs++;
      }
      if (kind == K_CMP && out1[i] != k->out[i]) { k->ch_cmp++; if (out1[i] > 0 && out1[i] < 15) k->mid++; }
      if (kind == K_DUST && dust1[i] != k->dust[i]) { k->ch_dust++; if (dust1[i] > 0 && dust1[i] < 15) k->mid++; }
      int moved = k->on[i] != on1[i] || k->out[i] != out1[i] || k->dust[i] != dust1[i];
      if (k->on[i] != on1[i] || k->dust[i] != dust1[i]) sc |= 1ULL << i;
      k->on[i] = on1[i]; k->out[i] = out1[i]; k->lvl[i] = lvl1[i];
      k->dust[i] = dust1[i]; k->A[i] = A1[i]; k->B[i] = B1[i];
      if (moved) g2_note(k, i);
      if (mem >> i & 1) k->due[i] = 0;
    }
  }
  sc |= g2_tell(k, N, G);
  if (inc | dec)
    for (int z = 0; z < n; z++)
      if (k->kind[z] == K_REP) {
        int l = k->B[z] > 0;
        if (l && !k->lock[z]) k->locks++;
        if (l != k->lock[z]) { k->lock[z] = (unsigned char)l; g2_note(k, z); sc |= 1ULL << z; }
      }
  // Observers facing a cell that changed. One turning off in this group heard it before or after,
  // as the order has it: flagged. Otherwise one that is off with nothing queued starts a pulse.
  for (unsigned long long m = sc & ~k->shm; m; m &= m - 1)
    for (unsigned long long o = k->wm[g2_ctz(m)]; o; o &= o - 1) {
      int i = g2_ctz(o);
      if (obsoff >> i & 1) g2_flag(k, F_OBSERVER);
      else if (!k->on[i] && k->pend[i] < 0) g2_sched(k, i, G + 2, 0);
    }
  for (; spl; spl &= spl - 1) g2_split(k, g2_ctz(spl), G);
}

// Scheduled ticks due at game time G run by priority, then by the phase that scheduled them: g2_due
// takes them off the pending list into cls (by priority) and g2_group hands out the next group.
// g2_due returns 0 on a tick in the past (flagged), and the tick is abandoned.
G2_FN int g2_due(g2_case *k, int G) {
  k->cls[0] = k->cls[1] = k->cls[2] = k->cls[3] = 0;
  for (unsigned long long m = k->pm; m; m &= m - 1) {
    int i = g2_ctz(m);
    if (k->pend[i] < G) { g2_flag(k, F_OVERFLOW); return 0; }
    if (k->pend[i] == G) {
      k->due[i] = 1; k->dp[i] = k->pp[i]; k->dps[i] = k->ps[i]; k->cls[k->pp[i] + 3] |= 1ULL << i;
      k->pend[i] = -1; k->pm &= ~(1ULL << i);
    }
  }
  return 1;
}
G2_FN unsigned long long g2_group(g2_case *k) {
  for (int p = 0; p < 4 && !k->flags; p++) {
    unsigned long long c = k->cls[p];
    if (!c) continue;
    int first = 0x7FFFFFFF;
    for (unsigned long long m = c; m; m &= m - 1) { int i = g2_ctz(m); if (k->dps[i] < first) first = k->dps[i]; }
    unsigned long long grp = 0;
    for (unsigned long long m = c; m; m &= m - 1) { int i = g2_ctz(m); if (k->dps[i] == first) grp |= 1ULL << i; }
    k->cls[p] &= ~grp;
    return grp;
  }
  return 0;
}

// ---- rest state ----------------------------------------------------------------------------------
// One component at a time, in node order, set to what its inputs ask, until none changes; a case
// with no rest state found in 32 sweeps is drawn again.
G2_FN int g2_settle(g2_case *k) {
  int n = k->n;
  k->pm = 0;
  for (int i = 0; i < n; i++) {
    k->on[i] = (unsigned char)g2_torch(k->kind[i]); k->out[i] = 0; k->lock[i] = 0; k->pend[i] = -1; k->due[i] = 0;
    k->ntog[i] = 0; k->lvl[i] = (unsigned char)g2_level(k->kind[i], k->on[i], 0);
  }
  g2_eval(k, k->lvl, k->dust, k->A, k->B);
  for (int sweep = 0; sweep < 32; sweep++) {
    int changed = 0;
    for (int i = 0; i < n; i++) {
      int kind = k->kind[i], a = k->A[i], b = k->B[i], on = k->on[i], out = k->out[i];
      if (kind == K_REP) { if (!b) on = a > 0; }
      else if (kind == K_CMP) { out = g2_calc(a, b, k->par[i]); on = g2_should(a, b, k->par[i]); }
      else if (g2_torch(kind)) on = !a;
      else if (kind == K_LAMP) on = a > 0;
      if (on != k->on[i] || out != k->out[i]) {
        k->on[i] = (unsigned char)on; k->out[i] = (unsigned char)out;
        k->lvl[i] = (unsigned char)g2_level(kind, on, out);
        g2_eval(k, k->lvl, k->dust, k->A, k->B);
        changed = 1;
      }
    }
    if (!changed) {
      for (int i = 0; i < n; i++) if (k->kind[i] == K_REP) k->lock[i] = k->B[i] > 0;
      return 1;
    }
  }
  return 0;
}

// ---- random layouts and schedules ------------------------------------------------------------------
#define G2_GOLDEN 0x9E3779B97F4A7C15ULL
G2_FN unsigned long long g2_mix(unsigned long long z) {
  z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
  z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
  return z ^ (z >> 31);
}
G2_FN unsigned long long g2_next(unsigned long long *s) { *s += G2_GOLDEN; return g2_mix(*s); }
G2_FN int g2_below(unsigned long long *s, int n) { return (int)(((g2_next(s) >> 32) * (unsigned long long)n) >> 32); }

typedef struct { int ticks, quiet, p_on, max_len; } g2_params;
// g2.py's PROFILES holds the same numbers.
#define G2_BASE {60, 12, 80, 10}

G2_FN int g2_at(int x, int y, int z) { return (y * G2_D + z) * G2_W + x; }
G2_FN unsigned short g2_solid(unsigned long long *s) {
  int r = g2_below(s, 100);
  return (unsigned short)(r < 78 ? K_STONE : r < 90 ? K_GLASS : K_LAMP);
}
G2_FN int g2_comp(int kind) { return kind == K_DUST || kind == K_OBS || g2_reader(kind); }
G2_FN int g2_needs_support(int kind) { return kind == K_DUST || g2_diode(kind) || kind == K_TORCH; }
// One cell of the middle layer on a sturdy floor (w: weights of dust, repeater, comparator, torch,
// stone, lamp, glass; the rest air).
G2_FN unsigned short g2_pick(unsigned long long *s, const int *w) {
  int r = g2_below(s, 100), f = 2 + g2_below(s, 4), k = 0;
  while (k < 7 && r >= w[k]) r -= w[k++];
  switch (k) {
    case 0: return K_DUST;
    case 1: return (unsigned short)(K_REP | f << 4 | g2_below(s, 4) << 7);
    case 2: return (unsigned short)(K_CMP | f << 4 | g2_below(s, 2) << 7);
    case 3: return K_TORCH;
    case 4: return K_STONE;
    case 5: return K_LAMP;
    case 6: return K_GLASS;
  }
  return K_AIR;
}
// A diode's facing, chosen to read from something and feed something, most of the time.
G2_FN int g2_aim(const g2_case *k, int i, unsigned long long *s) {
  int best = 2 + g2_below(s, 4), bs = -1;
  if (g2_below(s, 100) < 25) return best;
  for (int j = 0; j < 4; j++) {
    int f = 2 + (best - 2 + j) % 4, rk = g2_k(k, g2_nb(i, f)), fk = g2_k(k, g2_nb(i, g2_opp(f)));
    int sc = (rk == K_DUST || g2_diode(rk) || g2_cond(rk) || g2_torch(rk) ? 2 : rk == K_AIR ? 1 : 0)
           + (fk == K_DUST || g2_diode(fk) || g2_cond(fk) ? 2 : 0);
    if (sc > bs) { bs = sc; best = f; }
  }
  return best;
}

// Drops whatever lost its support, bottom up.
G2_FN void g2_fix(g2_case *k) {
  for (int i = 0; i < G2_CELLS; i++) {
    int kind = C_KIND(k->c[i]);
    if (g2_needs_support(kind) && !g2_sturdy(g2_k(k, g2_nb(i, D_DOWN)))) k->c[i] = K_AIR;
    else if (kind == K_WTORCH && !g2_sturdy(g2_k(k, g2_nb(i, g2_opp(C_DIR(k->c[i])))))) k->c[i] = K_AIR;
  }
}
// A part in the middle layer, with a stone floor under it.
G2_FN void g2_put(g2_case *k, int x, int z, unsigned short v) {
  int i = g2_at(x, 1, z), below = g2_at(x, 0, z);
  if (!g2_sturdy(C_KIND(k->c[below]))) k->c[below] = K_STONE;
  k->c[i] = v;
}
// Small motifs the plain draw rarely makes: a repeater locked by another from its side; a torch on a
// block that a repeater powers; a comparator with dust at its side; a comparator feeding a repeater
// (into its rear or its side), so the comparator's tick takes the higher priority and lands among
// the repeater's ticks; an observer facing a repeater, with a repeater, lamp or wire at its back.
G2_FN int g2_motifs(g2_case *k, unsigned long long *s, unsigned char *fed) {
  int m = 1 + g2_below(s, 4), nf = 0;
  for (int j = 0; j < m; j++) {
    int kind = g2_below(s, 5), f = 2 + g2_below(s, 4), x = 1 + g2_below(s, G2_W - 2), z = 1 + g2_below(s, G2_D - 2);
    int sd = g2_below(s, 2) ? g2_cw(f) : g2_opp(g2_cw(f)), sx = x + g2_dx(sd), sz = z + g2_dz(sd);
    if (kind == 0) {
      g2_put(k, x, z, (unsigned short)(K_REP | f << 4 | g2_below(s, 4) << 7));
      g2_put(k, sx, sz, (unsigned short)(K_REP | sd << 4 | g2_below(s, 4) << 7));
      fed[nf++] = (unsigned char)g2_at(x, 1, z); fed[nf++] = (unsigned char)g2_at(sx, 1, sz);
    } else if (kind == 1) {
      int i = g2_at(x, 1, z);
      k->c[g2_at(x, 0, z)] = g2_solid(s);
      k->c[i] = g2_below(s, 4) ? K_STONE : K_LAMP;
      k->c[g2_nb(i, D_UP)] = K_TORCH;
      g2_put(k, sx, sz, (unsigned short)(K_REP | sd << 4 | g2_below(s, 4) << 7));
      fed[nf++] = (unsigned char)g2_at(sx, 1, sz);
    } else if (kind == 2) {
      g2_put(k, x, z, (unsigned short)(K_CMP | f << 4 | g2_below(s, 2) << 7));
      g2_put(k, sx, sz, K_DUST);
      fed[nf++] = (unsigned char)g2_at(x, 1, z);
    } else if (kind == 4) {
      int wx = x + g2_dx(f), wz = z + g2_dz(f), bx = x - g2_dx(f), bz = z - g2_dz(f), r = g2_below(s, 3);
      if (wx < 0 || wx >= G2_W || wz < 0 || wz >= G2_D || bx < 0 || bx >= G2_W || bz < 0 || bz >= G2_D) continue;
      k->c[g2_at(x, 0, z)] = g2_solid(s);
      k->c[g2_at(x, 1, z)] = (unsigned short)(K_OBS | f << 4);
      g2_put(k, wx, wz, (unsigned short)(K_REP | (2 + g2_below(s, 4)) << 4 | g2_below(s, 4) << 7));
      g2_put(k, bx, bz, r == 0 ? (unsigned short)(K_REP | f << 4 | g2_below(s, 4) << 7) : r == 1 ? (unsigned short)K_LAMP : (unsigned short)K_DUST);
      fed[nf++] = (unsigned char)g2_at(wx, 1, wz);
    } else {
      // The repeater in front reads the comparator from its rear, or from its side (and is locked).
      int fx = x - g2_dx(f), fz = z - g2_dz(f), rf = g2_below(s, 2) ? f : sd;
      if (fx < 0 || fx >= G2_W || fz < 0 || fz >= G2_D) continue;
      g2_put(k, x, z, (unsigned short)(K_CMP | f << 4 | g2_below(s, 2) << 7));
      g2_put(k, fx, fz, (unsigned short)(K_REP | rf << 4 | g2_below(s, 4) << 7));
      fed[nf++] = (unsigned char)g2_at(x, 1, z); fed[nf++] = (unsigned char)g2_at(fx, 1, fz);
    }
  }
  g2_fix(k);
  return nf;
}

// A floor, a middle layer of parts and blocks on it, parts on the middle layer's blocks (and on the
// odd block above them), wall torches on the blocks' sides, lamps standing free; then up to three
// drivers, each an air cell behind a diode (or beside a comparator) with no wire within one step
// sideways at its own height or one above or below.
G2_FN int g2_layout(g2_case *k, unsigned long long *s) {
  const int mid[7] = {26, 10, 5, 2, 16, 4, 2}, top[7] = {40, 10, 3, 28, 8, 0, 0}, high[7] = {60, 0, 0, 30, 0, 0, 0};
  for (int i = 0; i < G2_CELLS; i++) k->c[i] = K_AIR;
  for (int z = 0; z < G2_D; z++)
    for (int x = 0; x < G2_W; x++) {
      if (g2_below(s, 100) < 8) { if (g2_below(s, 100) < 25) k->c[g2_at(x, 1, z)] = K_LAMP; continue; }
      k->c[g2_at(x, 0, z)] = g2_solid(s);
      for (int y = 1; y < G2_H; y++) {
        unsigned short v = g2_pick(s, y == 1 ? mid : y == 2 ? top : high);
        k->c[g2_at(x, y, z)] = v;
        if (!g2_sturdy(C_KIND(v))) break;
      }
    }
  for (int i = 0; i < G2_CELLS; i++)
    if (g2_diode(C_KIND(k->c[i]))) k->c[i] = (unsigned short)((k->c[i] & ~0x70) | g2_aim(k, i, s) << 4);
  unsigned char fed[8];
  int nfed = g2_motifs(k, s, fed);
  for (int i = G2_W * G2_D; i < G2_CELLS; i++) {
    if (k->c[i] != K_AIR) continue;
    int d0 = g2_below(s, 4);
    for (int j = 0; j < 4; j++) {
      int h = 2 + (d0 + j) % 4, q = g2_nb(i, h);
      if (g2_sturdy(g2_k(k, q)) && g2_below(s, 100) < 9) { k->c[i] = (unsigned short)(K_WTORCH | g2_opp(h) << 4); break; }
    }
  }
  int comps = 0;
  for (int i = 0; i < G2_CELLS; i++) comps += g2_comp(C_KIND(k->c[i]));
  for (int guard = 0; comps > G2_MAXCOMP && guard < 4096; guard++) {
    int i = g2_below(s, G2_CELLS);
    if (!g2_comp(C_KIND(k->c[i])) || g2_sturdy(C_KIND(k->c[i]))) continue;  // a lamp may hold something up
    k->c[i] = K_AIR; comps--;
  }
  unsigned char diodes[G2_CELLS]; int nd = 0;
  for (int i = 0; i < G2_CELLS; i++) if (g2_diode(C_KIND(k->c[i]))) diodes[nd++] = (unsigned char)i;
  int want = 1 + g2_below(s, G2_MAXDRV);
  k->ndrv = 0;
  for (int tries = 0; tries < 2 * nd && k->ndrv < want; tries++) {
    // Motif diodes first, most of the time: drivers there make the motifs act.
    int i = (nfed && g2_below(s, 100) < 60) ? fed[g2_below(s, nfed)] : diodes[g2_below(s, nd)], kind = C_KIND(k->c[i]);
    if (!g2_diode(kind)) continue;
    int f = C_DIR(k->c[i]);
    int d = (kind == K_CMP && g2_below(s, 3) == 0) ? (g2_below(s, 2) ? g2_cw(f) : g2_opp(g2_cw(f))) : f;
    int q = g2_nb(i, d), qk = g2_k(k, q);
    if (q < 0 || !(qk == K_AIR || qk == K_DUST || g2_torch(qk))) continue;
    if (g2_needs_support(g2_k(k, g2_nb(q, D_UP)))) continue;
    int attached = 0;  // a wall torch hanging on q would fall
    for (int h = 2; h < 6; h++) { int w = g2_nb(q, h); if (g2_k(k, w) == K_WTORCH && g2_kdir(k, w) == h) attached = 1; }
    if (attached) continue;
    for (int h = 2; h < 6; h++) {
      int w = g2_nb(q, h);
      for (int v = -1; v <= 1; v++) {
        int c = v < 0 ? g2_nb(w, D_DOWN) : v > 0 ? g2_nb(w, D_UP) : w;
        if (g2_k(k, c) == K_DUST) k->c[c] = K_AIR;
      }
    }
    k->c[q] = K_DRV;
    k->drv[k->ndrv] = q; k->drv_off[k->ndrv++] = 0;
  }
  comps = 0;
  for (int i = 0; i < G2_CELLS; i++) comps += g2_comp(C_KIND(k->c[i]));
  return k->ndrv > 0 && comps >= 8 && comps <= G2_MAXCOMP;
}

// The whole state of a cell, for frames: kind, facing, parameter as in the layout, then bit 9 on
// (powered, lit, a driver's redstone block), bit 10 locked, bits 11-14 dust power or comparator
// output, bits 15-22 the dust's sides.
G2_FN unsigned int g2_code(const g2_case *k, int i) {
  unsigned int v = k->c[i] & 0x1FF;
  int n = k->nid[i];
  if (n == 255) return v;
  v |= (unsigned)k->on[n] << 9 | (unsigned)k->lock[n] << 10;
  if (k->kind[n] == K_DUST) v |= (unsigned)k->dust[n] << 11 | (unsigned)k->side4[n] << 15;
  if (k->kind[n] == K_CMP) v |= (unsigned)k->out[n] << 11;
  return v;
}
G2_FN void g2_frame(const g2_case *k, unsigned int *f) { for (int i = 0; i < G2_CELLS; i++) f[i] = g2_code(k, i); }
G2_FN void g2_mixstate(g2_case *k) {
  unsigned long long h = k->hash;
  for (int i = 0; i < k->nreal; i++)
    h = g2_mix(h ^ ((unsigned long long)k->on[i] | (unsigned long long)k->lock[i] << 1 | (unsigned long long)k->out[i] << 2 |
                    (unsigned long long)k->dust[i] << 6 | (unsigned long long)i << 10 | (unsigned long long)k->t << 16));
  k->hash = h;
}

// A case from s: a layout with a rest state (up to four draws), then the run: each tick, drivers due
// go off, then with chance p_on/256 one idle driver goes on for 1..max_len ticks, until `quiet` ticks
// before the end; each command is its own class, in order; then the level tick. With frames, the
// cells before each tick's inputs (frames 0..ticks) are written there; commands to cmds_out.
G2_FN int g2_run(g2_case *k, const g2_params *p, unsigned long long *s, g2_cmd *cmds_out, unsigned int *frames) {
  int ok = 0;
  k->flags = 0; k->flag_tick = -1; k->t = 0; k->phase = 0;
  for (int tries = 0; tries < 4 && !ok; tries++) {
    k->flags = 0;
    if (!g2_layout(k, s)) continue;
    g2_compile(k);
    if (k->flags) continue;
    ok = g2_settle(k);
  }
  k->ch_rep = k->ch_cmp = k->ch_torch = k->ch_lamp = k->ch_dust = k->ch_obs = k->locks = k->mid = k->ticks_run = k->multi = 0;
  k->hash = 0x6A09E667F3BCC909ULL;
  if (!ok) { k->flags = 0; g2_flag(k, F_NOREST); return 0; }
  int nout = 0;
  // One loop over the whole run, one group a pass, so a GPU warp's cases wait for each other only at
  // the end of the run, not at each tick. A tick's groups, each run by the one call of g2_class:
  // drivers due go off (each its own group, in order), an idle driver may go on, then the scheduled
  // ticks due at t + 1.
  int t = 0, j = 0, st = 0;  // st: 0 drivers off, 1 a driver on, 2 ticks due, 3 groups, 4 done
  if (frames && p->ticks > 0) g2_frame(k, frames);
  while (t < p->ticks && !k->flags) {
    unsigned long long mem = 0;
    int on = 0;
    if (st == 0) {
      for (; j < k->ndrv && !k->flags; j++) {
        int nd = k->nid[k->drv[j]];
        if (!(k->on[nd] && k->drv_off[j] == t)) continue;
        if (nout >= G2_MAXCMD) { g2_flag(k, F_OVERFLOW); break; }
        if (cmds_out) { cmds_out[nout].tick = (unsigned char)t; cmds_out[nout].cell = (unsigned char)k->drv[j]; cmds_out[nout].on = 0; }
        nout++;
        mem = 1ULL << nd; j++;
        break;
      }
      if (!mem) st = 1;
    }
    if (!mem && st == 1) {
      st = 2;
      if (!k->flags && t < p->ticks - p->quiet && g2_below(s, 256) < p->p_on) {
        int jj = g2_below(s, k->ndrv), nd = k->nid[k->drv[jj]];
        if (!k->on[nd]) {
          if (nout >= G2_MAXCMD) g2_flag(k, F_OVERFLOW);
          else {
            if (cmds_out) { cmds_out[nout].tick = (unsigned char)t; cmds_out[nout].cell = (unsigned char)k->drv[jj]; cmds_out[nout].on = 1; }
            nout++;
            k->drv_off[jj] = (unsigned char)(t + 1 + g2_below(s, p->max_len));
            mem = 1ULL << nd; on = 1;
          }
        }
      }
    }
    if (!mem && st == 2) st = (!k->flags && g2_due(k, t + 1)) ? 3 : 4;
    if (!mem && st == 3) { mem = g2_group(k); if (!mem) st = 4; }
    if (mem) {
      g2_class(k, mem, st == 3 ? t + 1 : t, on);
      if (st == 3) {
        int cnt = 0;
        for (unsigned long long m = mem & ~k->shm; m; m &= m - 1) cnt++;
        k->ticks_run += (unsigned)cnt; k->multi += cnt > 1;
      }
      continue;
    }
    if (k->shm && !k->flags) g2_shadows(k);
    k->t = ++t; j = 0; st = 0;
    if (frames && t < p->ticks && !k->flags) g2_frame(k, frames + t * G2_CELLS);
  }
  if (!k->flags) { if (frames) g2_frame(k, frames + p->ticks * G2_CELLS); g2_mixstate(k); }
  return nout;
}

// One case from (seed, id) and its 48-byte result: trace hash, flags | flag tick << 16, commands, and
// how much happened (state changes of repeaters, comparators, torches, lamps; dust level changes;
// locks taken; mid-range levels; scheduled ticks run).
typedef struct {
  unsigned long long hash;
  unsigned int flags, cmds, rep, cmp, torch, lamp, dust, locks, mid, ticks;
} g2_out;
G2_FN void g2_one(const g2_params *p, unsigned long long seed, unsigned long long id, g2_out *o) {
  g2_case k;
  unsigned long long s = g2_mix(seed ^ (id * G2_GOLDEN));
  int n = g2_run(&k, p, &s, 0, 0);
  o->hash = k.hash;
  o->flags = (unsigned)(k.flags & 0xFFFF) | (unsigned)(k.flag_tick & 0xFFFF) << 16;
  o->cmds = (unsigned)n; o->rep = k.ch_rep; o->cmp = k.ch_cmp; o->torch = k.ch_torch; o->lamp = k.ch_lamp;
  o->dust = k.ch_dust; o->locks = k.locks; o->mid = k.mid; o->ticks = k.ticks_run;
}
G2_FN unsigned long long g2_check(const g2_out *o, unsigned long long id) {
  return g2_mix(o->hash ^ id * G2_GOLDEN ^ (unsigned long long)o->flags << 32 ^ (unsigned long long)o->lamp << 48 ^ o->rep);
}
