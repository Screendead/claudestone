import com.mojang.authlib.GameProfile;
import com.mojang.authlib.services.ServicesKeySet;
import com.mojang.serialization.Lifecycle;
import java.io.*;
import java.lang.management.ManagementFactory;
import java.net.Proxy;
import java.nio.file.*;
import java.util.*;
import java.util.function.BooleanSupplier;
import net.minecraft.SharedConstants;
import net.minecraft.SystemReport;
import net.minecraft.commands.CommandSource;
import net.minecraft.commands.CommandSourceStack;
import net.minecraft.commands.Commands;
import net.minecraft.core.BlockPos;
import net.minecraft.core.MappedRegistry;
import net.minecraft.core.Registry;
import net.minecraft.core.registries.Registries;
import net.minecraft.network.chat.Component;
import net.minecraft.server.Bootstrap;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.Services;
import net.minecraft.server.WorldLoader;
import net.minecraft.server.WorldStem;
import net.minecraft.server.dedicated.DedicatedServerProperties;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.progress.LoggingLevelLoadListener;
import net.minecraft.server.notifications.EmptyNotificationService;
import net.minecraft.server.notifications.NotificationManager;
import net.minecraft.server.packs.repository.PackRepository;
import net.minecraft.server.packs.repository.ServerPacksSource;
import net.minecraft.server.permissions.LevelBasedPermissionSet;
import net.minecraft.server.permissions.PermissionSet;
import net.minecraft.server.players.NameAndId;
import net.minecraft.server.players.PlayerList;
import net.minecraft.server.players.ProfileResolver;
import net.minecraft.server.players.UserNameToIdResolver;
import net.minecraft.util.Util;
import net.minecraft.util.datafix.DataFixers;
import net.minecraft.util.debugchart.LocalSampleLogger;
import net.minecraft.util.debugchart.SampleLogger;
import net.minecraft.world.level.LevelSettings;
import net.minecraft.world.level.WorldDataConfiguration;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.dimension.LevelStem;
import net.minecraft.world.level.levelgen.WorldDimensions;
import net.minecraft.world.level.levelgen.WorldGenSettings;
import net.minecraft.world.level.levelgen.structure.BoundingBox;
import net.minecraft.world.level.storage.LevelDataAndDimensions;
import net.minecraft.world.level.storage.LevelStorageSource;
import net.minecraft.world.level.storage.PrimaryLevelData;
import net.minecraft.world.phys.Vec3;

/** The real 26.3 server, in this JVM, with no network, no RCON and no server loop: the caller's
 *  thread is the server thread and ticks it directly.
 *
 *  serve <universe> <server.properties>: a line protocol on stdin/stdout (tools/gamebench/gamerig.py).
 *  bench <universe> <server.properties> <case> <warm> <runs> [threads] [out]: time whole candidates. */
public class GameBench extends MinecraftServer {
    static final Services NO_SERVICES = new Services(null, ServicesKeySet.EMPTY, null, new Names(), new Profiles());
    final LocalSampleLogger sampleLogger = new LocalSampleLogger(4);
    static final BooleanSupplier HAVE_TIME = () -> true;

    GameBench(Thread thread, LevelStorageSource.LevelStorageAccess access, PackRepository packs, WorldStem stem) {
        super(thread, access, packs, stem, Optional.empty(), Proxy.NO_PROXY, DataFixers.getDataFixer(), NO_SERVICES,
              LoggingLevelLoadListener.forDedicatedServer(), false, new NotificationManager());
    }

    /** A world as `server.properties` describes it (the flat sandstone preset), never saved. */
    static GameBench boot(Path universe, Path propertiesFile) throws Exception {
        SharedConstants.tryDetectVersion();
        Bootstrap.bootStrap();
        Properties raw = new Properties();
        try (Reader r = Files.newBufferedReader(propertiesFile)) { raw.load(r); }
        DedicatedServerProperties props = new DedicatedServerProperties(raw);
        Files.createDirectories(universe);
        LevelStorageSource.LevelStorageAccess access = LevelStorageSource.createDefault(universe).createAccess("world");
        PackRepository packs = ServerPacksSource.createPackRepository(access);
        WorldDataConfiguration config = WorldDataConfiguration.DEFAULT;
        WorldLoader.PackConfig packConfig = new WorldLoader.PackConfig(packs, config, false, true);
        WorldLoader.InitConfig init = new WorldLoader.InitConfig(packConfig, Commands.CommandSelection.DEDICATED, LevelBasedPermissionSet.OWNER);
        WorldStem stem = Util.<WorldStem>blockUntilDone(executor -> WorldLoader.load(init, context -> {
            Registry<LevelStem> none = new MappedRegistry<>(Registries.LEVEL_STEM, Lifecycle.stable()).freeze();
            WorldDimensions dims = props.createDimensions(context.datapackWorldRegistries());
            WorldDimensions.Complete complete = dims.bake(none);
            LevelSettings settings = new LevelSettings("bench", props.gameMode.get(),
                new LevelSettings.DifficultySettings(props.difficulty.get(), false, false), false, context.dataConfiguration());
            PrimaryLevelData data = new PrimaryLevelData(settings, complete.specialWorldProperty(), complete.lifecycle());
            return new WorldLoader.DataLoadOutput<>(new LevelDataAndDimensions.WorldDataAndGenSettings(data,
                new WorldGenSettings(props.worldOptions, dims)), complete.dimensionsRegistryAccess());
        }, WorldStem::new, Util.backgroundExecutor(), executor)).get();
        GameBench s = new GameBench(Thread.currentThread(), access, packs, stem);
        s.initServer();
        for (ServerLevel l : s.getAllLevels()) l.noSave = true;
        return s;
    }

    @Override protected boolean initServer() {
        setPlayerList(new PlayerList(this, registries(), playerDataStorage, new EmptyNotificationService()) {});
        loadLevel();
        return true;
    }

    /** One server tick as MinecraftServer.tickServer runs it (without autosave and status),
     *  then the tasks the real loop runs while it waits for the next tick. */
    void tick1(boolean allLevels) {
        tickRateManager().tick();
        if (allLevels) tickChildren(HAVE_TIME);
        else overworld().tick(HAVE_TIME);
        // The real loop polls the chunk tasks while it has time before the next tick (and always
        // in a sprint); with no schedule here, haveTime() is false, so poll them as a sprint does.
        runAllTasks();
        for (ServerLevel l : getAllLevels()) while (l.getChunkSource().pollTask()) {}
    }

    // ---- commands, as RCON runs them ----------------------------------------------------------
    final StringBuilder said = new StringBuilder();
    boolean ok;
    final CommandSource capture = new CommandSource() {
        public void sendSystemMessage(Component m) { if (said.length() > 0) said.append(' '); said.append(m.getString()); }
        public boolean acceptsSuccess() { return true; }
        public boolean acceptsFailure() { return true; }
        public boolean shouldInformAdmins() { return false; }
    };
    CommandSourceStack source;

    boolean command(String c) {
        if (source == null)
            source = createCommandSourceStack().withSource(capture).withPosition(Vec3.ZERO)
                .withCallback((success, result) -> ok = success);
        said.setLength(0);
        ok = false;
        getCommands().performPrefixedCommand(source, c);
        return ok;
    }

    void forceload(int x0, int z0, int x1, int z1) {
        command("forceload add " + x0 + " " + z0 + " " + x1 + " " + z1);
        ServerLevel l = overworld();
        long deadline = System.nanoTime() + 120_000_000_000L;
        for (int cx = x0 >> 4; cx <= x1 >> 4; cx++)
            for (int cz = z0 >> 4; cz <= z1 >> 4; cz++)
                while (!command("execute if loaded " + cx * 16 + " 60 " + cz * 16)) {
                    if (System.nanoTime() > deadline) throw new IllegalStateException("chunks did not load: " + cx + " " + cz);
                    tick1(true);
                }
    }

    int[] region(int[] b, int[] out) {
        ServerLevel l = overworld();
        BlockPos.MutableBlockPos p = new BlockPos.MutableBlockPos();
        int i = 0;
        for (int y = b[1]; y <= b[4]; y++)
            for (int z = b[2]; z <= b[5]; z++)
                for (int x = b[0]; x <= b[3]; x++)
                    out[i++] = Block.getId(l.getBlockState(p.set(x, y, z)));
        return out;
    }

    // ---- serve ---------------------------------------------------------------------------------
    void serve(BufferedReader in, PrintStream out) throws IOException {
        String line;
        boolean all = true;
        while ((line = in.readLine()) != null) {
            char op = line.charAt(0);
            String arg = line.length() > 2 ? line.substring(2) : "";
            switch (op) {
                case 'c' -> { boolean r = command(arg); out.println((r ? "1\t" : "0\t") + said.toString().replace('\n', ' ')); }
                case 't' -> { int n = Integer.parseInt(arg); for (int i = 0; i < n; i++) tick1(all); out.println(overworld().getGameTime()); }
                case 'g' -> out.println(overworld().getGameTime());
                case 'a' -> { all = arg.equals("1"); out.println("ok"); }
                case 'm' -> {  // many `execute if block` checks, tab-separated: one 0/1 each
                    StringBuilder sb = new StringBuilder();
                    for (String q : arg.split("\t")) sb.append(command("execute if block " + q) ? '1' : '0');
                    out.println(sb);
                }
                case 'f' -> { int[] v = ints(arg); forceload(v[0], v[1], v[2], v[3]); out.println("ok"); }
                case 'r' -> {
                    int[] b = ints(arg);
                    int[] ids = region(b, new int[(b[3] - b[0] + 1) * (b[4] - b[1] + 1) * (b[5] - b[2] + 1)]);
                    StringBuilder sb = new StringBuilder();
                    for (int id : ids) { if (sb.length() > 0) sb.append(','); sb.append(id); }
                    out.println(sb);
                }
                case 'd' -> {  // a chunk's state, for debugging loading
                    int[] v = ints(arg);
                    var ch = overworld().getChunkSource().getChunkNow(v[0], v[1]);
                    out.println(ch == null ? "null" : ch.getFullStatus() + " entities=" + overworld().areEntitiesLoaded(net.minecraft.world.level.ChunkPos.pack(v[0], v[1])));
                }
                case 'q' -> { out.println("bye"); out.flush(); return; }
                default -> out.println("?\t" + line);
            }
            out.flush();
        }
    }

    static int[] ints(String s) {
        return Arrays.stream(s.trim().split("\\s+")).mapToInt(Integer::parseInt).toArray();
    }

    // ---- bench ---------------------------------------------------------------------------------
    /** A candidate: clear its area, place it, then tick, running each tick's commands and reading the box. */
    static final class Case {
        int[] box, clear;
        int ticks, flush;
        List<String> place = new ArrayList<>();
        Map<Integer, List<String>> at = new TreeMap<>();

        static Case read(Path p) throws IOException {
            Case c = new Case();
            List<String> cur = null;
            for (String line : Files.readAllLines(p)) {
                if (line.isBlank() || line.startsWith("#")) continue;
                String[] w = line.split(" ", 2);
                switch (w[0]) {
                    case "box" -> c.box = ints(w[1]);
                    case "clear" -> c.clear = ints(w[1]);
                    case "ticks" -> c.ticks = Integer.parseInt(w[1]);
                    case "flush" -> c.flush = Integer.parseInt(w[1]);
                    case "place" -> cur = c.place;
                    case "at" -> {
                        String[] t = w[1].split(" ", 2);
                        c.at.computeIfAbsent(Integer.parseInt(t[0]), k -> new ArrayList<>()).add(t[1]);
                        cur = null;
                    }
                    case ">" -> cur.add(w[1]);
                    default -> throw new IOException("case line: " + line);
                }
            }
            return c;
        }

        int cells() { return (box[3] - box[0] + 1) * (box[4] - box[1] + 1) * (box[5] - box[2] + 1); }
    }

    /** Wipe the case's area as Rig.clear does (fill air strict, kill), then drop the pending
     *  ticks there and run one tick so queued block events find air. */
    long reset(Case c, String mode) {
        long t0 = System.nanoTime();
        int[] b = c.clear;
        for (int x = b[0]; x <= b[3]; x += 32)
            for (int z = b[2]; z <= b[5]; z += 32)
                for (int y = b[1]; y <= b[4]; y += 32)
                    command("fill " + x + " " + y + " " + z + " " + Math.min(x + 31, b[3]) + " " + Math.min(y + 31, b[4]) + " "
                            + Math.min(z + 31, b[5]) + " air strict");
        command("kill @e[type=!player,x=" + b[0] + ",y=" + b[1] + ",z=" + b[2] + ",dx=" + (b[3] - b[0]) + ",dy=" + (b[4] - b[1]) + ",dz=" + (b[5] - b[2]) + "]");
        if (mode.equals("flush")) {
            for (int i = 0; i < c.flush; i++) tick1(false);
        } else {
            BoundingBox box = new BoundingBox(b[0], b[1], b[2], b[3], b[4], b[5]);
            overworld().getBlockTicks().clearArea(box);
            overworld().getFluidTicks().clearArea(box);
            tick1(false);
        }
        return System.nanoTime() - t0;
    }

    /** Frames: the box's state ids after placement (frame 0) and after every tick. */
    int[][] run(Case c, long[] times, boolean all) {
        int[][] frames = new int[c.ticks + 1][];
        long t0 = System.nanoTime();
        for (String cmd : c.place) command(cmd);
        long t1 = System.nanoTime();
        frames[0] = region(c.box, new int[c.cells()]);
        for (int t = 1; t <= c.ticks; t++) {
            List<String> due = c.at.get(t - 1);  // commands between tick t-1 and tick t, as RCON's land
            if (due != null) for (String cmd : due) command(cmd);
            tick1(all);
            frames[t] = region(c.box, new int[c.cells()]);
        }
        long t2 = System.nanoTime();
        times[0] += t1 - t0;
        times[1] += t2 - t1;
        return frames;
    }

    static void bench(GameBench s, Case c, int warm, int runs, String resetMode, boolean all, String outPath) throws IOException {
        int[] b = c.clear;
        long f0 = System.nanoTime();
        int m = Integer.getInteger("gb.margin", 16);  // blocks of forceloaded ground around the case
        s.forceload(b[0] - m, b[2] - m, b[3] + m, b[5] + m);
        System.err.printf(Locale.ROOT, "FORCELOAD ms=%.0f%n", (System.nanoTime() - f0) / 1e6);
        int[][] first = null;
        var threadBean = ManagementFactory.getThreadMXBean();
        var os = (com.sun.management.OperatingSystemMXBean) ManagementFactory.getOperatingSystemMXBean();
        long[] times = new long[2];
        long resetNs = 0, wall0 = 0, cpu0 = 0, proc0 = 0;
        int mismatches = 0;
        Map<Long, Long> before = new HashMap<>();
        String prePath = System.getProperty("gb.pre");
        Case pre = prePath == null ? null : Case.read(Path.of(prePath));
        for (int i = 0; i < warm + runs; i++) {
            if (i == warm) {
                times[0] = times[1] = 0;
                resetNs = 0;
                wall0 = System.nanoTime();
                cpu0 = threadBean.getCurrentThreadCpuTime();
                proc0 = os.getProcessCpuTime();
                for (long id : threadBean.getAllThreadIds()) before.put(id, threadBean.getThreadCpuTime(id));
            }
            if (pre != null) {  // a different, aborted candidate first: the reset must leave nothing of it
                s.reset(pre, resetMode);
                s.run(pre, new long[2], all);
            }
            resetNs += s.reset(c, resetMode);
            int[][] f = s.run(c, times, all);
            if (first == null) first = f;
            else if (!Arrays.deepEquals(first, f)) mismatches++;
        }
        long wall = System.nanoTime() - wall0;
        long cpu = threadBean.getCurrentThreadCpuTime() - cpu0;
        long proc = os.getProcessCpuTime() - proc0;
        Runtime rt = Runtime.getRuntime();
        System.out.printf(Locale.ROOT,
            "RESULT cells=%d ticks=%d runs=%d reset=%s all_levels=%b per_candidate_ms=%.3f reset_ms=%.3f place_ms=%.3f run_ms=%.3f "
            + "us_per_tick=%.2f thread_cpu_ms=%.3f process_cpu_ms=%.3f heap_used_mb=%d repeat_mismatches=%d%n",
            c.cells(), c.ticks, runs, resetMode, all, wall / 1e6 / runs, resetNs / 1e6 / runs, times[0] / 1e6 / runs,
            times[1] / 1e6 / runs, times[1] / 1e3 / runs / c.ticks, cpu / 1e6 / runs, proc / 1e6 / runs,
            (rt.totalMemory() - rt.freeMemory()) >> 20, mismatches);
        // Where the process's CPU went in the timed runs: the busiest Java threads (GC and JIT are not Java threads).
        List<long[]> busy = new ArrayList<>();
        Map<Long, String> names = new HashMap<>();
        for (var info : threadBean.getThreadInfo(threadBean.getAllThreadIds())) {
            if (info == null) continue;
            names.put(info.getThreadId(), info.getThreadName());
            busy.add(new long[]{info.getThreadId(), threadBean.getThreadCpuTime(info.getThreadId()) - before.getOrDefault(info.getThreadId(), 0L)});
        }
        busy.sort((x, y) -> Long.compare(y[1], x[1]));
        StringBuilder top = new StringBuilder("THREADS");
        for (int i = 0; i < Math.min(8, busy.size()); i++)
            top.append(String.format(Locale.ROOT, " %s=%.0fms", names.get(busy.get(i)[0]).replace(' ', '_'), busy.get(i)[1] / 1e6));
        System.out.println(top);
        if (outPath != null) {
            try (PrintWriter w = new PrintWriter(new BufferedWriter(new FileWriter(outPath)))) {
                for (int[] f : first) {
                    StringBuilder sb = new StringBuilder();
                    for (int id : f) { if (sb.length() > 0) sb.append(','); sb.append(id); }
                    w.println(sb);
                }
            }
        }
    }

    /** Called by GameBenchMain once stdout is kept for the protocol and results. */
    static void start(String[] a, PrintStream out) {
        long t0 = System.nanoTime();
        try {
            main2(a, out, t0);
        } catch (Throwable e) {
            PrintStream err = new PrintStream(new FileOutputStream(FileDescriptor.err), true);
            e.printStackTrace(err);
            err.flush();
            Runtime.getRuntime().halt(1);
        }
        if (Boolean.getBoolean("gb.exit")) System.exit(0);  // runs shutdown hooks (a JFR recording's dump)
        Runtime.getRuntime().halt(0);  // no save, no shutdown hooks
    }

    static void main2(String[] a, PrintStream out, long t0) throws Exception {
        int servers = Integer.getInteger("gb.servers", 1);  // independent servers in this JVM, one thread each
        if (servers == 1) {
            one(a, out, t0, Path.of(a[1]));
            return;
        }
        System.setOut(out);
        List<Thread> threads = new ArrayList<>();
        List<Throwable> failed = Collections.synchronizedList(new ArrayList<>());
        long w0 = System.nanoTime();
        for (int k = 0; k < servers; k++) {
            Path universe = Path.of(a[1], "s" + k);
            Thread t = new Thread(() -> {
                try { one(a, out, t0, universe); } catch (Throwable e) { failed.add(e); }
            }, "bench-" + k);
            threads.add(t);
            t.start();
        }
        for (Thread t : threads) t.join();
        System.out.printf(Locale.ROOT, "ALL servers=%d wall_s=%.2f%n", servers, (System.nanoTime() - w0) / 1e9);
        if (!failed.isEmpty()) throw new RuntimeException(failed.get(0));
    }

    static void one(String[] a, PrintStream out, long t0, Path universe) throws Exception {
        GameBench s;
        synchronized (GameBench.class) {  // the game's static set-up is not safe to run twice at once
            s = boot(universe, Path.of(a[2]));
        }
        System.err.printf(Locale.ROOT, "BOOT ms=%.0f%n", (System.nanoTime() - t0) / 1e6);
        s.command("gamerule random_tick_speed " + Integer.getInteger("gb.rts", 3));
        s.command("gamerule tnt_explodes true");
        switch (a[0]) {
            case "serve" -> { out.println("ready"); out.flush(); s.serve(new BufferedReader(new InputStreamReader(System.in)), out); }
            case "bench" -> {
                Case c = Case.read(Path.of(a[3]));
                System.setOut(out);
                bench(s, c, Integer.parseInt(a[4]), Integer.parseInt(a[5]), a.length > 6 ? a[6] : "clear",
                      a.length > 7 && a[7].equals("all"), a.length > 8 ? a[8] : null);
            }
            default -> throw new IllegalArgumentException(a[0]);
        }
    }

    // ---- what a server with no players, no network and no console needs ------------------------
    // The real loop runs queued tasks while it has time before the next tick; this one always has.
    @Override protected boolean shouldRun(net.minecraft.server.TickTask task) { return true; }
    @Override protected SampleLogger getTickTimeLogger() { return sampleLogger; }
    @Override public boolean isTickTimeLoggingEnabled() { return false; }
    @Override public SystemReport fillServerSystemReport(SystemReport r) { return r; }
    @Override public LevelBasedPermissionSet operatorUserPermissions() { return LevelBasedPermissionSet.ALL; }
    @Override public PermissionSet getFunctionCompilationPermissions() { return LevelBasedPermissionSet.OWNER; }
    @Override public boolean shouldRconBroadcast() { return false; }
    @Override public boolean isDedicatedServer() { return true; }
    @Override public int getRateLimitPacketsPerSecond() { return 0; }
    @Override public int getCommandSpamThresholdSeconds() { return 0; }
    @Override public int getChatSpamThresholdSeconds() { return 0; }
    @Override public boolean useNativeTransport() { return false; }
    @Override public boolean isPublished() { return false; }
    @Override public boolean shouldInformAdmins() { return false; }
    @Override public boolean isSingleplayerOwner(NameAndId n) { return false; }
    @Override public int getMaxPlayers() { return 1; }

    static final class Profiles implements ProfileResolver {
        public Optional<GameProfile> fetchByName(String name) { return Optional.empty(); }
        public Optional<GameProfile> fetchById(UUID id) { return Optional.empty(); }
    }

    static final class Names implements UserNameToIdResolver {
        public void add(NameAndId n) {}
        public Optional<NameAndId> get(String name) { return Optional.of(NameAndId.createOffline(name)); }
        public Optional<NameAndId> get(UUID id) { return Optional.empty(); }
        public void resolveOfflineUsers(boolean v) {}
        public void save() {}
    }
}
