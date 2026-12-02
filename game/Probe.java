import java.io.IOException;
import java.io.PrintStream;
import java.math.BigInteger;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.*;
import net.minecraft.core.BlockPos;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.level.block.Block;

/** The search-size probe (redsim/src/bin/probe.rs) on the game: the same case file, the same
 *  draws (same RNG, slot choice and affine walk), the same doorway comparison by block, so a
 *  shard here evaluates exactly the candidates redsim's does and their results can be compared.
 *
 *    ARGS: CASE --k K --draws D [--first D0] [--seed S] [--budget B] [--shard I/N] [--margin M]
 *          CASE --reference | CASE --eval 'x,y,z=STATE;...'
 *
 *  Each candidate starts from Game.reset over the build's box grown by --margin (default 13: a
 *  piston pushes 12) with the floor laid again, so nothing of the one before is left. One JSON
 *  line per draw, with redsim's fields plus "hashes": a hash of each candidate's doorway trace
 *  as far as it ran, in walk order (for order-independence checks). */
final class Probe {
    static final class Cmd {
        final int[] p;
        final String state;
        final boolean strict;
        Cmd(int[] p, String state, boolean strict) { this.p = p; this.state = state; this.strict = strict; }
    }
    final long[] ns = new long[4];  // reset, place, settle, schedule

    int[] origin = new int[3];
    String floor = "sandstone";
    int[] floorBox = new int[6];  // x0 x1 z0 z1 y0 y1, absolute
    final List<Cmd> cmds = new ArrayList<>();
    int[] input = new int[3];
    int settle, cycles, half;
    final List<int[]> watch = new ArrayList<>();
    final List<int[]> slots = new ArrayList<>();  // {x, y, z, cmd index}
    final List<String> alpha = new ArrayList<>();
    int[] area;

    static int[] rel(String[] w, int i) {
        int[] v = new int[3];
        for (int j = 0; j < 3; j++) {
            String s = w[i + j].replace("~", "");
            v[j] = s.isEmpty() ? 0 : Integer.parseInt(s);
        }
        return v;
    }

    static Probe load(Path path) throws IOException {
        Probe c = new Probe();
        for (String line : Files.readAllLines(path)) {
            if (line.isBlank()) continue;
            String[] w = line.trim().split("\\s+");
            switch (w[0]) {
                case "origin" -> c.origin = rel(w, 1);
                case "floor" -> {
                    c.floor = w[1];
                    for (int j = 0; j < 6; j++) c.floorBox[j] = Integer.parseInt(w[2 + j]);
                }
                case "flush" -> {}
                case "cmd" -> {
                    if (!w[1].equals("setblock")) throw new IOException("only setblock commands: " + line);
                    c.cmds.add(new Cmd(rel(w, 2), w[5], w.length > 6 && w[6].equals("strict")));
                }
                case "input" -> c.input = rel(w, 1);
                case "schedule" -> { c.settle = Integer.parseInt(w[1]); c.cycles = Integer.parseInt(w[2]); c.half = Integer.parseInt(w[3]); }
                case "watch" -> c.watch.add(rel(w, 1));
                case "slot" -> {
                    int[] p = rel(w, 1);
                    int i = -1;
                    for (int j = 0; j < c.cmds.size(); j++) if (Arrays.equals(c.cmds.get(j).p, p)) { i = j; break; }
                    if (i < 0) throw new IOException("slot not in the build: " + line);
                    c.slots.add(new int[]{p[0], p[1], p[2], i});
                    if (!c.alpha.contains(w[4])) c.alpha.add(w[4]);
                }
                case "alpha" -> { if (!c.alpha.contains(w[1])) c.alpha.add(w[1]); }
                default -> throw new IOException("case line: " + line);
            }
        }
        return c;
    }

    void area(int margin) {
        int[] lo = {Integer.MAX_VALUE, Integer.MAX_VALUE, Integer.MAX_VALUE}, hi = {Integer.MIN_VALUE, Integer.MIN_VALUE, Integer.MIN_VALUE};
        for (Cmd c : cmds) for (int j = 0; j < 3; j++) { lo[j] = Math.min(lo[j], c.p[j]); hi[j] = Math.max(hi[j], c.p[j]); }
        for (int j = 0; j < 3; j++) { lo[j] = Math.min(lo[j], input[j]); hi[j] = Math.max(hi[j], input[j]); }
        area = new int[]{origin[0] + lo[0] - margin, Math.max(floorBox[5] + 1, origin[1] + lo[1] - margin), origin[2] + lo[2] - margin,
                         origin[0] + hi[0] + margin, origin[1] + hi[1] + margin, origin[2] + hi[2] + margin};
    }

    String at(int[] p) { return (origin[0] + p[0]) + " " + (origin[1] + p[1]) + " " + (origin[2] + p[2]); }

    /** The doorway's blocks after every tick of the schedule; stops at the first tick that
     *  differs from `ref` and returns null with fail[0] set to it. */
    Block[][] run(Game g, Map<Integer, String> sub, Block[][] ref, int[] fail, long[] hash) {
        long t0 = System.nanoTime();
        g.reset(area);
        g.fillStrict(new int[]{Math.max(area[0], floorBox[0]), floorBox[4], Math.max(area[2], floorBox[2]),
                               Math.min(area[3], floorBox[1]), floorBox[5], Math.min(area[5], floorBox[3])}, g.input(floor));
        long t1 = System.nanoTime();
        BlockPos.MutableBlockPos at = new BlockPos.MutableBlockPos();
        for (int i = 0; i < cmds.size(); i++) {
            Cmd c = cmds.get(i);
            String s = sub.getOrDefault(i, c.state);
            g.setblock(at.set(origin[0] + c.p[0], origin[1] + c.p[1], origin[2] + c.p[2]), g.input(s), c.strict);
        }
        long t2 = System.nanoTime();
        for (int t = 0; t < settle; t++) g.turn();
        long t3 = System.nanoTime();
        ns[0] += t1 - t0; ns[1] += t2 - t1; ns[2] += t3 - t2;
        ServerLevel l = g.overworld();
        int total = cycles * 2 * half;
        Block[][] rows = new Block[total][];
        BlockPos.MutableBlockPos q = new BlockPos.MutableBlockPos();
        int r = 0;
        long h = 1469598103934665603L;
        for (int cy = 0; cy < cycles; cy++)
            for (int on = 1; on >= 0; on--) {
                g.setblock(at.set(origin[0] + input[0], origin[1] + input[1], origin[2] + input[2]), g.input(on == 1 ? "redstone_block" : "air"), false);
                for (int t = 0; t < half; t++) {
                    g.turn();
                    Block[] row = new Block[watch.size()];
                    for (int j = 0; j < row.length; j++) {
                        int[] w = watch.get(j);
                        row[j] = l.getBlockState(q.set(origin[0] + w[0], origin[1] + w[1], origin[2] + w[2])).getBlock();
                        h = (h ^ net.minecraft.core.registries.BuiltInRegistries.BLOCK.getId(row[j])) * 1099511628211L;
                    }
                    if (hash != null) hash[0] = h;
                    if (ref != null && !Arrays.equals(ref[r], row)) { fail[0] = r; ns[3] += System.nanoTime() - t3; return null; }
                    rows[r++] = row;
                }
            }
        ns[3] += System.nanoTime() - t3;
        return rows;
    }

    // ---- probe.rs's draws ----------------------------------------------------------------------
    static final class Rng {
        long s;
        Rng(long seed) { s = seed; }
        long next() {
            s += 0x9E3779B97F4A7C15L;
            long z = s;
            z = (z ^ (z >>> 30)) * 0xBF58476D1CE4E5B9L;
            z = (z ^ (z >>> 27)) * 0x94D049BB133111EBL;
            return z ^ (z >>> 31);
        }
        long below(long n) { return Math.unsignedMultiplyHigh(next(), n); }
    }

    static String arg(String[] a, String name) {
        for (int i = a.length - 2; i >= 0; i--) if (a[i].equals(name)) return a[i + 1];
        return null;
    }

    static BigInteger u(long v) { return new BigInteger(Long.toUnsignedString(v)); }

    static void run(Game g, String[] a, PrintStream out) throws IOException {
        Probe c = load(Path.of(a[0]));
        String m = arg(a, "--margin");
        c.area(m == null ? 13 : Integer.parseInt(m));
        // Only the area's chunks: every loaded chunk costs each tick (random ticks, weather checks).
        int x0 = c.area[0], z0 = c.area[2], x1 = c.area[3], z1 = c.area[5];
        g.forceload(x0, z0, x1, z1);
        int[] fail = new int[1];
        Block[][] ref = c.run(g, Map.of(), null, fail, null);
        if (Arrays.asList(a).contains("--reference")) {
            String prev = "";
            for (int t = 0; t < ref.length; t++) {
                StringBuilder sb = new StringBuilder();
                for (Block b : ref[t]) sb.append(sb.length() > 0 ? " " : "").append(net.minecraft.core.registries.BuiltInRegistries.BLOCK.getKey(b).getPath());
                if (!sb.toString().equals(prev)) out.printf(Locale.ROOT, "%4d %s%n", t, sb);
                prev = sb.toString();
            }
            return;
        }
        String eval = arg(a, "--eval");
        if (eval != null) {
            Map<Integer, String> sub = new HashMap<>();
            for (String part : eval.split(";")) {
                if (part.isEmpty()) continue;
                String[] kv = part.split("=", 2);
                int[] p = Arrays.stream(kv[0].split(",")).mapToInt(Integer::parseInt).toArray();
                for (int j = 0; j < c.cmds.size(); j++) if (Arrays.equals(c.cmds.get(j).p, p)) sub.put(j, kv[1]);
            }
            out.println(c.run(g, sub, ref, fail, null) != null ? "works" : "differs at tick " + fail[0]);
            return;
        }
        int k = Integer.parseInt(arg(a, "--k"));
        long draws = Long.parseLong(Optional.ofNullable(arg(a, "--draws")).orElse("1"));
        long firstDraw = Long.parseLong(Optional.ofNullable(arg(a, "--first")).orElse("0"));
        long seed = Long.parseLong(Optional.ofNullable(arg(a, "--seed")).orElse("1"));
        String b = arg(a, "--budget");
        BigInteger budget = b == null ? null : BigInteger.valueOf((long) Double.parseDouble(b));
        String sh = arg(a, "--shard");
        long shard = sh == null ? 0 : Long.parseLong(sh.split("/")[0]), shards = sh == null ? 1 : Long.parseLong(sh.split("/")[1]);
        BigInteger A = BigInteger.valueOf(c.alpha.size()), space = A.pow(k);
        long CHUNK = 64;
        for (long draw = firstDraw; draw < firstDraw + draws; draw++) {
            long started = System.nanoTime();
            Rng rng = new Rng(seed ^ ((long) k << 48) ^ (draw * 0x2545F4914F6CDD1DL));
            List<Integer> pool = new ArrayList<>();
            for (int i = 0; i < c.slots.size(); i++) pool.add(i);
            List<Integer> chosen = new ArrayList<>();
            for (int i = 0; i < k; i++) {
                int j = (int) rng.below(pool.size());
                chosen.add(pool.get(j));
                pool.set(j, pool.get(pool.size() - 1));
                pool.remove(pool.size() - 1);
            }
            chosen.sort(Comparator.comparingInt(s -> c.slots.get(s)[3]));
            int[] cmdOf = chosen.stream().mapToInt(s -> c.slots.get(s)[3]).toArray();
            BigInteger s1 = space.max(BigInteger.ONE), s2 = space.max(BigInteger.TWO);
            BigInteger mul = u(rng.next()).mod(s1).or(BigInteger.ONE);
            while (!mul.gcd(space).equals(BigInteger.ONE)) mul = mul.add(BigInteger.TWO).mod(s2);
            BigInteger add = u(rng.next()).mod(s1);
            BigInteger total = budget == null ? space : budget.min(space);
            long evaluated = 0, hits = 0;
            BigInteger firstHit = null;
            int[] failTick = new int[c.cycles * 2 * c.half + 1];
            List<String> hitList = new ArrayList<>(), hashes = new ArrayList<>();
            long[] hash = new long[1];
            Arrays.fill(c.ns, 0);
            for (BigInteger start = BigInteger.ZERO; start.compareTo(total) < 0; start = start.add(BigInteger.valueOf(CHUNK))) {
                if (start.divide(BigInteger.valueOf(CHUNK)).mod(BigInteger.valueOf(shards)).longValue() != shard) continue;
                BigInteger end = start.add(BigInteger.valueOf(CHUNK)).min(total);
                for (BigInteger pos = start; pos.compareTo(end) < 0; pos = pos.add(BigInteger.ONE)) {
                    evaluated++;
                    BigInteger idx = mul.multiply(pos).add(add).mod(space);
                    Map<Integer, String> sub = new HashMap<>();
                    int[] picks = new int[k];
                    for (int i = 0; i < k; i++) {
                        BigInteger[] qr = idx.divideAndRemainder(A);
                        picks[i] = qr[1].intValue();
                        sub.put(cmdOf[i], c.alpha.get(picks[i]));
                        idx = qr[0];
                    }
                    if (c.run(g, sub, ref, fail, hash) != null) {
                        hits++;
                        if (firstHit == null || pos.compareTo(firstHit) < 0) firstHit = pos;
                        if (hitList.size() < 200) hitList.add(Arrays.toString(picks).replace(" ", ""));
                    } else failTick[fail[0]]++;
                    hashes.add(pos + ":" + Long.toHexString(hash[0]));
                }
            }
            StringBuilder slots = new StringBuilder(), orig = new StringBuilder();
            for (int ci : cmdOf) {
                int[] p = c.cmds.get(ci).p;
                slots.append(slots.length() > 0 ? "," : "").append("[").append(p[0]).append(",").append(p[1]).append(",").append(p[2]).append("]");
                orig.append(orig.length() > 0 ? "," : "").append(c.alpha.indexOf(c.cmds.get(ci).state));
            }
            StringBuilder ft = new StringBuilder();
            for (int v : failTick) ft.append(ft.length() > 0 ? "," : "").append(v);
            out.printf(Locale.ROOT, "{\"k\":%d,\"draw\":%d,\"shard\":%d,\"shards\":%d,\"seed\":%d,\"alphabet\":%d,\"slots\":[%s],\"original\":[%s],"
                       + "\"space\":%s,\"evaluated\":%d,\"complete\":%b,\"first_hit\":%s,\"hits\":%d,\"refused\":0,\"hit_list\":[%s],\"fail_tick\":[%s],"
                       + "\"seconds\":%.3f,\"ms\":{\"reset\":%.3f,\"place\":%.3f,\"settle\":%.3f,\"schedule\":%.3f},\"hashes\":%s}%n",
                       k, draw, shard, shards, seed, c.alpha.size(), slots, orig, space, evaluated, total.equals(space), firstHit == null ? "null" : firstHit.toString(), hits,
                       String.join(",", hitList), ft, (System.nanoTime() - started) / 1e9,
                       c.ns[0] / 1e6 / Math.max(1, evaluated), c.ns[1] / 1e6 / Math.max(1, evaluated), c.ns[2] / 1e6 / Math.max(1, evaluated),
                       c.ns[3] / 1e6 / Math.max(1, evaluated), Game.GSON.toJson(hashes));
            out.flush();
        }
    }
}
