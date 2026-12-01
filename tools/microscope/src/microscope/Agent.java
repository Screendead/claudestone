package microscope;

import java.io.BufferedWriter;
import java.io.File;
import java.io.IOException;
import java.lang.classfile.ClassFile;
import java.lang.classfile.ClassHierarchyResolver;
import java.lang.classfile.ClassTransform;
import java.lang.classfile.instruction.ReturnInstruction;
import java.lang.constant.ClassDesc;
import java.lang.constant.MethodTypeDesc;
import java.lang.instrument.ClassFileTransformer;
import java.lang.instrument.Instrumentation;
import java.lang.reflect.Field;
import java.nio.file.Files;
import java.security.ProtectionDomain;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import net.minecraft.core.BlockPos;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.level.Level;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.ticks.LevelChunkTicks;
import net.minecraft.world.ticks.LevelTicks;
import net.minecraft.world.ticks.ScheduledTick;

/**
 * A read-only look into a running, otherwise unmodified server: -javaagent:microscope.jar=DIR.
 * While DIR/on exists, every overworld tick in which time passed appends one line to
 * DIR/ticks.jsonl: the game time and the block ticks still pending when the tick ended, in the
 * order they would run. It adds one call at each return of ServerLevel.tick and changes nothing
 * the game reads.
 */
public final class Agent {
    private static final String LEVEL = "net/minecraft/server/level/ServerLevel";
    private static final String TICK = "(Ljava/util/function/BooleanSupplier;)V";
    private static File on;
    private static File out;
    private static BufferedWriter writer;
    private static Field containers;
    private static long last = Long.MIN_VALUE;
    private static boolean failed;

    public static void premain(String dir, Instrumentation instrumentation) {
        File root = new File(dir == null || dir.isEmpty() ? "microscope" : dir);
        root.mkdirs();
        on = new File(root, "on");
        out = new File(root, "ticks.jsonl");
        instrumentation.addTransformer(new ClassFileTransformer() {
            @Override
            public byte[] transform(ClassLoader loader, String name, Class<?> redefined, ProtectionDomain domain, byte[] bytes) {
                return LEVEL.equals(name) ? hooked(loader, bytes) : null;
            }
        });
    }

    private static byte[] hooked(ClassLoader loader, byte[] bytes) {
        try {
            ClassFile file = ClassFile.of(ClassFile.ClassHierarchyResolverOption.of(ClassHierarchyResolver.ofResourceParsing(loader)));
            ClassDesc agent = ClassDesc.of(Agent.class.getName());
            MethodTypeDesc hook = MethodTypeDesc.ofDescriptor("(Ljava/lang/Object;)V");
            byte[] changed = file.transformClass(file.parse(bytes), ClassTransform.transformingMethodBodies(
                method -> method.methodName().equalsString("tick") && method.methodType().equalsString(TICK),
                (code, element) -> {
                    if (element instanceof ReturnInstruction) {
                        code.aload(0).invokestatic(agent, "afterTick", hook);
                    }
                    code.with(element);
                }));
            System.err.println("[microscope] hooked ServerLevel.tick");
            return changed;
        } catch (Throwable t) {
            System.err.println("[microscope] ServerLevel left as it is: " + t);
            return null;
        }
    }

    /** Called on the server thread as ServerLevel.tick returns. Nothing thrown here reaches the game. */
    public static void afterTick(Object level) {
        if (failed) {
            return;
        }
        try {
            ServerLevel world = (ServerLevel) level;
            if (world.dimension() != Level.OVERWORLD) {
                return;
            }
            if (!on.exists()) {
                if (writer != null) {
                    writer.close();
                    writer = null;
                }
                return;
            }
            // A frozen world still ticks its levels, with no time passing.
            long now = world.getGameTime();
            if (writer != null && now == last) {
                return;
            }
            if (writer == null) {
                writer = Files.newBufferedWriter(out.toPath());
            }
            last = now;
            writer.write(line(world, now));
            writer.flush();
        } catch (Throwable t) {
            failed = true;
            System.err.println("[microscope] stopped: " + t);
        }
    }

    @SuppressWarnings("unchecked")
    private static String line(ServerLevel world, long now) throws ReflectiveOperationException, IOException {
        if (containers == null) {
            containers = LevelTicks.class.getDeclaredField("allContainers");
            containers.setAccessible(true);
        }
        List<ScheduledTick<Block>> pending = new ArrayList<>();
        for (LevelChunkTicks<Block> chunk : ((Map<Long, LevelChunkTicks<Block>>) containers.get(world.getBlockTicks())).values()) {
            chunk.getAll().forEach(pending::add);
        }
        pending.sort(ScheduledTick.DRAIN_ORDER);
        StringBuilder text = new StringBuilder(64 + 96 * pending.size()).append("{\"g\":").append(now).append(",\"block_ticks\":[");
        for (int n = 0; n < pending.size(); n++) {
            ScheduledTick<Block> tick = pending.get(n);
            BlockPos pos = tick.pos();
            text.append(n == 0 ? "" : ",").append("{\"i\":\"").append(BuiltInRegistries.BLOCK.getKey(tick.type())).append("\",\"x\":")
                .append(pos.getX()).append(",\"y\":").append(pos.getY()).append(",\"z\":").append(pos.getZ()).append(",\"t\":")
                .append(tick.triggerTick() - now).append(",\"p\":").append(tick.priority().getValue()).append(",\"o\":")
                .append(tick.subTickOrder()).append('}');
        }
        return text.append("]}\n").toString();
    }
}
