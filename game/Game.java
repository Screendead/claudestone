import com.google.gson.Gson;
import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.mojang.authlib.GameProfile;
import com.mojang.authlib.services.ServicesKeySet;
import com.mojang.serialization.Lifecycle;
import java.io.*;
import java.lang.reflect.Field;
import java.net.Proxy;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.CompletableFuture;
import java.util.function.BooleanSupplier;
import net.minecraft.SharedConstants;
import net.minecraft.SystemReport;
import net.minecraft.commands.CommandSource;
import net.minecraft.commands.CommandSourceStack;
import net.minecraft.commands.Commands;
import net.minecraft.commands.arguments.blocks.BlockInput;
import net.minecraft.commands.arguments.blocks.BlockStateParser;
import com.mojang.brigadier.exceptions.CommandSyntaxException;
import net.minecraft.core.BlockPos;
import net.minecraft.core.MappedRegistry;
import net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.core.registries.Registries;
import net.minecraft.nbt.CompoundTag;
import net.minecraft.nbt.NbtUtils;
import net.minecraft.network.chat.Component;
import net.minecraft.server.Bootstrap;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.Services;
import net.minecraft.server.ServerTickRateManager;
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
import net.minecraft.world.entity.Entity;
import net.minecraft.world.entity.item.PrimedTnt;
import net.minecraft.world.level.LevelSettings;
import net.minecraft.world.level.WorldDataConfiguration;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.entity.BlockEntity;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.level.dimension.LevelStem;
import net.minecraft.world.level.levelgen.WorldDimensions;
import net.minecraft.world.level.levelgen.WorldGenSettings;
import net.minecraft.world.level.levelgen.structure.BoundingBox;
import net.minecraft.world.level.storage.LevelDataAndDimensions;
import net.minecraft.world.level.storage.LevelStorageSource;
import net.minecraft.world.level.storage.PrimaryLevelData;
import net.minecraft.world.phys.AABB;
import net.minecraft.world.phys.Vec2;
import net.minecraft.world.phys.Vec3;

/** The real 26.3 server in this JVM with no network, no RCON and no server loop of its own: the
 *  caller's thread is the server thread. Commands run as RCON runs them, and the loop that follows
 *  a `tick step` or `tick sprint` is run to its end before the next command, as on a server that
 *  computes ticks infinitely fast. Line protocol on stdin/stdout, one reply line per request:
 *
 *    c COMMAND    "1|0 <tab> reply" (newlines in the reply as \u0001)
 *    i N          N turns of the server loop (frozen: no game time passes); game time
 *    g            game time
 *    x JSON       run an oracle case (Case.java's fields), reply JSON frames
 *    p ARGS       a probe search over a scripts.probe case, as redsim/src/bin/probe.rs; JSON lines, then "done"
 *    q            quit
 */
public class Game extends MinecraftServer {
    static final Services NO_SERVICES = new Services(null, ServicesKeySet.EMPTY, null, new Names(), new Profiles());
    final LocalSampleLogger sampleLogger = new LocalSampleLogger(4);
    static final Gson GSON = new Gson();

    Game(Thread thread, LevelStorageSource.LevelStorageAccess access, PackRepository packs, WorldStem stem) {
        super(thread, access, packs, stem, Optional.empty(), Proxy.NO_PROXY, DataFixers.getDataFixer(), NO_SERVICES,
              LoggingLevelLoadListener.forDedicatedServer(), false, new NotificationManager());
    }

    /** A new world as `server.properties` describes it (the redstone superflat), never saved. */
    static Game boot(Path universe, Path propertiesFile) throws Exception {
        SharedConstants.tryDetectVersion();
        Bootstrap.bootStrap();
        Properties raw = new Properties();
        try (Reader r = Files.newBufferedReader(propertiesFile)) { raw.load(r); }
        // A fixed world seed: loot tables draw from random sequences seeded by it.
        if (raw.getProperty("level-seed", "").isBlank()) raw.setProperty("level-seed", "0");
        DedicatedServerProperties props = new DedicatedServerProperties(raw);
        Files.createDirectories(universe);
        LevelStorageSource.LevelStorageAccess access = LevelStorageSource.createDefault(universe).createAccess("world");
        PackRepository packs = ServerPacksSource.createPackRepository(access);
        WorldLoader.PackConfig packConfig = new WorldLoader.PackConfig(packs, WorldDataConfiguration.DEFAULT, false, true);
        WorldLoader.InitConfig init = new WorldLoader.InitConfig(packConfig, Commands.CommandSelection.DEDICATED, LevelBasedPermissionSet.OWNER);
        WorldStem stem = Util.<WorldStem>blockUntilDone(executor -> WorldLoader.load(init, context -> {
            Registry<LevelStem> none = new MappedRegistry<>(Registries.LEVEL_STEM, Lifecycle.stable()).freeze();
            WorldDimensions dims = props.createDimensions(context.datapackWorldRegistries());
            WorldDimensions.Complete complete = dims.bake(none);
            LevelSettings settings = new LevelSettings("game", props.gameMode.get(),
                new LevelSettings.DifficultySettings(props.difficulty.get(), false, false), false, context.dataConfiguration());
            PrimaryLevelData data = new PrimaryLevelData(settings, complete.specialWorldProperty(), complete.lifecycle());
            return new WorldLoader.DataLoadOutput<>(new LevelDataAndDimensions.WorldDataAndGenSettings(data,
                new WorldGenSettings(props.worldOptions, dims)), complete.dimensionsRegistryAccess());
        }, WorldStem::new, Util.backgroundExecutor(), executor)).get();
        Game s = new Game(Thread.currentThread(), access, packs, stem);
        s.initServer();
        for (ServerLevel l : s.getAllLevels()) l.noSave = true;
        return s;
    }

    @Override protected boolean initServer() {
        setPlayerList(new PlayerList(this, registries(), playerDataStorage, new EmptyNotificationService()) {});
        loadLevel();
        return true;
    }

    // ---- the loop -------------------------------------------------------------------------------

    /** One turn of MinecraftServer.runServer: a sprint tick if one is due, the server tick, then the
     *  tasks the real loop runs while it waits (all of them, as a sprint does). */
    void turn() {
        ServerTickRateManager trm = tickRateManager();
        boolean sprinting = trm.isSprinting() && trm.checkShouldSprintThisTick();
        tickServer(() -> !sprinting);
        runAllTasks();
        for (ServerLevel l : getAllLevels()) while (l.getChunkSource().pollTask()) {}
        if (sprinting) trm.endTickWork();
    }

    /** Turns until no step or sprint is under way, then until any reload has finished. */
    void settle() {
        ServerTickRateManager trm = tickRateManager();
        boolean ran = false;
        while (trm.isSprinting() || trm.isSteppingForward()) { turn(); ran = true; }
        // The real loop keeps turning while the next command is on its way: one frozen turn.
        if (ran && trm.isFrozen() && !Boolean.getBoolean("game.noIdleTurn")) turn();
        while (reloading != null && !reloading.isDone()) {
            runAllTasks();
            if (!reloading.isDone()) Thread.onSpinWait();
        }
        reloading = null;
        runAllTasks();
    }

    CompletableFuture<Void> reloading;

    @Override public CompletableFuture<Void> reloadResources(Collection<String> packsToEnable) {
        return reloading = super.reloadResources(packsToEnable);
    }

    // ---- commands, as RCON runs them ------------------------------------------------------------
    final StringBuffer said = new StringBuffer();
    boolean ok;
    static final Component RCON_NAME = Component.literal("Rcon");
    final CommandSource rcon = new CommandSource() {
        public void sendSystemMessage(Component m) { said.append(m.getString()); }
        public boolean acceptsSuccess() { return true; }
        public boolean acceptsFailure() { return true; }
        public boolean shouldInformAdmins() { return false; }
    };

    /** As DedicatedServer.runCommand with RconConsoleSource: at the respawn point, named Rcon. */
    boolean command(String c) {
        ServerLevel level = overworld();
        CommandSourceStack source = new CommandSourceStack(rcon, Vec3.atLowerCornerOf(level.getRespawnData().pos()), Vec2.ZERO,
            level, LevelBasedPermissionSet.OWNER, RCON_NAME, this)
            .withCallback((success, result) -> ok = success);
        said.setLength(0);
        ok = false;
        getCommands().performPrefixedCommand(source, c);
        settle();
        return ok;
    }

    void must(String c) {
        if (!command(c)) throw new IllegalStateException(c + ": " + said);
    }

    // ---- setblock without a command ------------------------------------------------------------
    final Map<String, BlockInput> parsed = new HashMap<>();

    BlockInput input(String state) {
        return parsed.computeIfAbsent(state, k -> {
            try {
                BlockStateParser.BlockResult r = BlockStateParser.parseForBlock(registryAccess().lookupOrThrow(Registries.BLOCK), k, true);
                return new BlockInput(r.blockState(), r.properties().keySet(), r.nbt());
            } catch (CommandSyntaxException e) {
                throw new IllegalArgumentException(k + ": " + e.getMessage());
            }
        });
    }

    /** `setblock x y z STATE [strict]` as SetBlockCommand runs it (replace mode): whether the
     *  block was set. */
    boolean setblock(BlockPos pos, BlockInput block, boolean strict) {
        ServerLevel l = overworld();
        BlockState old = l.getBlockState(pos);
        if (!block.place(l, pos, 2 | (strict ? 816 : 256))) return false;
        if (!strict) l.updateNeighboursOnBlockSet(pos, old);
        return true;
    }

    /** `fill AREA STATE strict` over the area, as FillCommand runs it, skipping sections that hold
     *  only air when the state is air (setting air on air changes nothing). */
    void fillStrict(int[] a, BlockInput block) {
        ServerLevel l = overworld();
        boolean air = block.getState().isAir();
        BlockPos.MutableBlockPos p = new BlockPos.MutableBlockPos();
        for (int sx = a[0] >> 4; sx <= a[3] >> 4; sx++)
            for (int sz = a[2] >> 4; sz <= a[5] >> 4; sz++) {
                net.minecraft.world.level.chunk.LevelChunk chunk = l.getChunk(sx, sz);
                for (int sy = a[1] >> 4; sy <= a[4] >> 4; sy++) {
                    int si = l.getSectionIndexFromSectionY(sy);
                    if (si < 0 || si >= chunk.getSections().length) continue;
                    net.minecraft.world.level.chunk.LevelChunkSection sec = chunk.getSection(si);
                    if (air && sec.hasOnlyAir()) continue;
                    for (int y = Math.max(a[1], sy << 4); y <= Math.min(a[4], (sy << 4) + 15); y++)
                        for (int z = Math.max(a[2], sz << 4); z <= Math.min(a[5], (sz << 4) + 15); z++)
                            for (int x = Math.max(a[0], sx << 4); x <= Math.min(a[3], (sx << 4) + 15); x++)
                                // place() of the state a cell already holds changes nothing (no NBT here)
                                if (block.getState() != sec.getBlockState(x & 15, y & 15, z & 15))
                                    block.place(l, p.set(x, y, z), 2 | 816);
                }
            }
    }

    // ---- a clean slate --------------------------------------------------------------------------
    static final long PHASE = 24000;  // game time is set to a multiple of this before each candidate
    static final long RANDOM_SEED = 0x5eed;

    /** Leaves nothing of an earlier candidate: the area emptied without drops, every entity but
     *  players killed, every pending block and fluid tick and block event dropped, game time moved
     *  forward to the next multiple of PHASE at least 100 ticks on (torch burnout forgets toggles
     *  older than 60 ticks, and daylight and other modulo checks see the same phase every time),
     *  and the level's random, its random-tick position generator and the loot random sequences reseeded, new entities' own seeds
     *  and ids restarted. The world runs unfrozen afterwards. */
    void reset(int[] area) {
        ServerLevel l = overworld();
        fillStrict(area, input("air"));
        for (Entity e : com.google.common.collect.Lists.newArrayList(l.getAllEntities())) if (!(e instanceof net.minecraft.world.entity.player.Player)) e.kill(l);
        // Every chunk this game ever loaded: nothing anywhere else can hold a pending tick.
        BoundingBox all = new BoundingBox(Math.min(loaded[0], area[0]), -64, Math.min(loaded[1], area[2]),
                                          Math.max(loaded[2], area[3]), 320, Math.max(loaded[3], area[5]));
        l.getBlockTicks().clearArea(all);
        l.getFluidTicks().clearArea(all);
        blockEvents(l).clear();
        tickRateManager().setFrozen(false);
        turn();  // the kill's removals are finalised by the entity manager's tick
        long t = l.getGameTime();
        long next = ((t + 100) / PHASE + 1) * PHASE;
        getWorldData().overworldData().setGameTime(next - 1);  // the next tick's tickTime makes it `next`
        l.getRandom().setSeed(RANDOM_SEED);
        getRandomSequences().clear();
        Seeds.reset(RANDOM_SEED);  // each new entity's own random (the agent in Seeds.java)
        // Entity ids: items move on (tickCount + id) % 4, mobs on similar phases.
        ((java.util.concurrent.atomic.AtomicInteger) getStatic(ServerLevel.class, "ENTITY_COUNTER")).set(1_000_000);  // loot draws (leaf drops, ...) start again from the world seed
        setField(net.minecraft.world.level.Level.class, l, "randValue", (int) RANDOM_SEED);  // random-tick positions
    }

    static String rngState(ServerLevel l) {
        try {
            Object r = l.getRandom();
            Field f = r.getClass().getDeclaredField("seed");
            f.setAccessible(true);
            Field v = net.minecraft.world.level.Level.class.getDeclaredField("randValue");
            v.setAccessible(true);
            return r.getClass().getSimpleName() + ":" + f.get(r) + ":" + v.get(l);
        } catch (ReflectiveOperationException e) {
            return e.toString();
        }
    }

    static Object getStatic(Class<?> owner, String name) {
        try {
            Field f = owner.getDeclaredField(name);
            f.setAccessible(true);
            return f.get(null);
        } catch (ReflectiveOperationException e) {
            throw new IllegalStateException(e);
        }
    }

    static void setField(Class<?> owner, Object target, String name, Object value) {
        try {
            Field f = owner.getDeclaredField(name);
            f.setAccessible(true);
            f.set(target, value);
        } catch (ReflectiveOperationException e) {
            throw new IllegalStateException(e);
        }
    }

    @SuppressWarnings("unchecked")
    static Collection<?> blockEvents(ServerLevel l) {
        try {
            Field f = ServerLevel.class.getDeclaredField("blockEvents");
            f.setAccessible(true);
            return (Collection<?>) f.get(l);
        } catch (ReflectiveOperationException e) {
            throw new IllegalStateException(e);
        }
    }

    final int[] loaded = {Integer.MAX_VALUE, Integer.MAX_VALUE, Integer.MIN_VALUE, Integer.MIN_VALUE};

    void forceload(int x0, int z0, int x1, int z1) {
        loaded[0] = Math.min(loaded[0], x0); loaded[1] = Math.min(loaded[1], z0);
        loaded[2] = Math.max(loaded[2], x1); loaded[3] = Math.max(loaded[3], z1);
        command("forceload add " + x0 + " " + z0 + " " + x1 + " " + z1);
        long deadline = System.nanoTime() + 120_000_000_000L;
        for (int cx = x0 >> 4; cx <= x1 >> 4; cx++)
            for (int cz = z0 >> 4; cz <= z1 >> 4; cz++)
                while (!command("execute if loaded " + cx * 16 + " 60 " + cz * 16)) {
                    if (System.nanoTime() > deadline) throw new IllegalStateException("chunks did not load: " + cx + " " + cz);
                    turn();
                }
        // A chunk's entity section loads a few turns after its blocks.
        for (int i = 0; i < 4; i++) turn();
    }

    // ---- reading the world ----------------------------------------------------------------------
    final Map<BlockState, String> names = new HashMap<>();

    String name(BlockState s) {
        return names.computeIfAbsent(s, k -> BlockStateParser.serialize(k).replace("minecraft:", ""));
    }

    /** The cell as the oracle's trace holds it: the state, and for blocks in `be` the block
     *  entity's NBT as `data get` prints it, after a NUL. */
    String cell(ServerLevel l, BlockPos.MutableBlockPos p, Set<String> be) {
        BlockState s = l.getBlockState(p);
        String n = name(s);
        if (!be.isEmpty() && be.contains(BuiltInRegistries.BLOCK.getKey(s.getBlock()).getPath())) {
            BlockEntity e = l.getBlockEntity(p);
            if (e != null) {
                CompoundTag tag = e.saveWithFullMetadata(l.registryAccess());
                return n + "\0" + NbtUtils.toPrettyComponent(tag).getString();
            }
        }
        return n;
    }

    /** Every entity but players in the box (grown by one), as text: type, position, motion, and
     *  a primed TNT's fuse; sorted. */
    List<String> entities(ServerLevel l, int[] b) {
        List<String> out = new ArrayList<>();
        AABB box = new AABB(b[0] - 1, b[1] - 1, b[2] - 1, b[3] + 2, b[4] + 2, b[5] + 2);
        for (Entity e : l.getEntities((Entity) null, box, e -> !(e instanceof net.minecraft.world.entity.player.Player))) {
            Vec3 p = e.position(), v = e.getDeltaMovement();
            String s = BuiltInRegistries.ENTITY_TYPE.getKey(e.getType()).getPath() + " " + p.x + " " + p.y + " " + p.z + " "
                       + v.x + " " + v.y + " " + v.z;
            if (e instanceof PrimedTnt t) s += " fuse=" + t.getFuse();
            out.add(s);
        }
        Collections.sort(out);
        return out;
    }

    // ---- an oracle case -------------------------------------------------------------------------
    /** {reset: [x0,y0,z0,x1,y1,z1], place: [command], inputs: {tick: [command]}, box: [...],
     *  be: [block id], ticks: T, entities: bool}. Frame k is read, then tick k's inputs run, then
     *  one server tick, as the oracle's tick function does. Reply {palette, first, changes,
     *  entities?: [[k, [text]]] where they change, ok: [placement commands that failed]}. */
    JsonObject runCase(JsonObject c) {
        ServerLevel l = overworld();
        int[] box = ints(c.getAsJsonArray("box"));
        if (c.has("reset")) reset(ints(c.getAsJsonArray("reset")));
        List<String> failed = new ArrayList<>();
        for (JsonElement e : c.getAsJsonArray("place")) if (!command(e.getAsString())) failed.add(e.getAsString());
        Set<String> be = new HashSet<>();
        if (c.has("be")) for (JsonElement e : c.getAsJsonArray("be")) be.add(e.getAsString());
        JsonObject inputs = c.has("inputs") ? c.getAsJsonObject("inputs") : new JsonObject();
        boolean wantEntities = c.has("entities") && c.get("entities").getAsBoolean();
        boolean debugRng = c.has("debug_rng") && c.get("debug_rng").getAsBoolean();
        JsonArray rngs = new JsonArray();
        int ticks = c.get("ticks").getAsInt();
        Map<String, Integer> palette = new LinkedHashMap<>();
        int n = (box[3] - box[0] + 1) * (box[4] - box[1] + 1) * (box[5] - box[2] + 1);
        int[] now = new int[n], first = null;
        JsonArray changes = new JsonArray(), ents = new JsonArray();
        List<String> lastEnts = null;
        BlockPos.MutableBlockPos p = new BlockPos.MutableBlockPos();
        for (int k = 0; k <= ticks; k++) {
            int i = 0;
            for (int y = box[1]; y <= box[4]; y++)
                for (int z = box[2]; z <= box[5]; z++)
                    for (int x = box[0]; x <= box[3]; x++, i++) {
                        String v = cell(l, p.set(x, y, z), be);
                        int code = palette.computeIfAbsent(v, key -> palette.size());
                        if (first == null) now[i] = code;
                        else if (now[i] != code) {
                            now[i] = code;
                            JsonArray ch = new JsonArray();
                            ch.add(k); ch.add(i); ch.add(code);
                            changes.add(ch);
                        }
                    }
            if (first == null) first = now.clone();
            if (wantEntities) {
                List<String> es = entities(l, box);
                if (!es.equals(lastEnts)) {
                    JsonArray row = new JsonArray();
                    row.add(k);
                    row.add(GSON.toJsonTree(es));
                    ents.add(row);
                    lastEnts = es;
                }
            }
            if (debugRng) rngs.add(rngState(l));
            if (k == ticks) break;
            JsonArray due = inputs.getAsJsonArray(String.valueOf(k));
            if (due != null) for (JsonElement e : due) if (!command(e.getAsString())) failed.add(k + ": " + e.getAsString());
            turn();
        }
        JsonObject out = new JsonObject();
        out.add("palette", GSON.toJsonTree(new ArrayList<>(palette.keySet())));
        out.add("first", GSON.toJsonTree(first));
        out.add("changes", changes);
        if (wantEntities) out.add("entities", ents);
        if (debugRng) out.add("rng", rngs);
        out.add("failed", GSON.toJsonTree(failed));
        out.addProperty("game_time", l.getGameTime());
        return out;
    }

    static int[] ints(JsonArray a) {
        int[] v = new int[a.size()];
        for (int i = 0; i < v.length; i++) v[i] = a.get(i).getAsInt();
        return v;
    }

    static int[] ints(String s) {
        return Arrays.stream(s.trim().split("\\s+")).mapToInt(Integer::parseInt).toArray();
    }

    // ---- serve ----------------------------------------------------------------------------------
    void serve(BufferedReader in, PrintStream out) throws IOException {
        String line;
        while ((line = in.readLine()) != null) {
            char op = line.charAt(0);
            String arg = line.length() > 2 ? line.substring(2) : "";
            try {
                switch (op) {
                    case 'c' -> { boolean r = command(arg); out.println((r ? "1\t" : "0\t") + said.toString().replace('\n', '\u0001')); }
                    case 'i' -> { int n = Integer.parseInt(arg.trim()); for (int i = 0; i < n; i++) turn(); out.println(overworld().getGameTime()); }
                    case 'g' -> out.println(overworld().getGameTime());
                    case 'f' -> { int[] v = ints(arg); forceload(v[0], v[1], v[2], v[3]); out.println("ok"); }
                    case 'r' -> { reset(ints(arg)); out.println("ok"); }
                    case 'x' -> out.println(GSON.toJson(runCase(GSON.fromJson(arg, JsonObject.class))));
                    case 'p' -> { Probe.run(this, arg.trim().split("\\s+"), out); out.println("done"); }
                    case 'q' -> { out.println("bye"); out.flush(); return; }
                    default -> out.println("?\t" + line);
                }
            } catch (RuntimeException e) {
                StringWriter w = new StringWriter();
                e.printStackTrace(new PrintWriter(w));
                out.println("!\t" + w.toString().replace('\n', '\u0001'));
            }
            out.flush();
        }
    }

    /** Called by GameMain once stdout is kept for the protocol. */
    static void start(String[] a, PrintStream out) {
        try {
            Game s = boot(Path.of(a[1]), Path.of(a[2]));
            switch (a[0]) {
                case "serve" -> { out.println("ready"); out.flush(); s.serve(new BufferedReader(new InputStreamReader(System.in)), out); }
                case "probe" -> { System.setOut(out); Probe.run(s, Arrays.copyOfRange(a, 3, a.length), out); }
                default -> throw new IllegalArgumentException(a[0]);
            }
        } catch (Throwable e) {
            PrintStream err = new PrintStream(new FileOutputStream(FileDescriptor.err), true);
            e.printStackTrace(err);
            err.flush();
            Runtime.getRuntime().halt(1);
        }
        out.flush();
        Runtime.getRuntime().halt(0);  // no save, no shutdown hooks
    }

    // ---- what a server with no players, no network and no console needs ------------------------
    @Override protected boolean shouldRun(net.minecraft.server.TickTask task) { return true; }
    @Override public boolean saveEverything(boolean silent, boolean flush, boolean force) { return true; }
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
