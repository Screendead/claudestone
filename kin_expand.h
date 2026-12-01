// One piston's pulse moves from a rest state (toy_kin_bfs_3d.py's model). Shared verbatim by
// kin_bfs.c (CPU, the acceptance reference) and kin_bfs_gpu.py (CUDA via CuPy NVRTC).
#ifndef KIN_FN
#define KIN_FN static inline
#endif
KIN_FN int kin_expand(unsigned long long bm, const unsigned char *ln, int n, unsigned long long *out) {
  int no = 0;
  if (bm >> ln[0] & 1ULL) {
    int k = 0;
    while (k < n && (bm >> ln[k] & 1ULL)) k++;
    if (k <= 12 && k < n) {
      unsigned long long sh = (bm & ~(1ULL << ln[0])) | (1ULL << ln[k]);
      out[no++] = sh;
      if (k > 1) out[no++] = (sh & ~(1ULL << ln[1])) | (1ULL << ln[0]);
    }
  } else if (n > 1 && (bm >> ln[1] & 1ULL)) {
    out[no++] = (bm & ~(1ULL << ln[1])) | (1ULL << ln[0]);
  }
  return no;
}
