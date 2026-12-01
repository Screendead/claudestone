package microscope;

import java.io.BufferedWriter;
import java.io.IOException;
import java.lang.reflect.Field;
import java.nio.file.Files;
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

/** What the hook in ServerLevel.tick calls. It reads the level and writes only its own file. */
public final class Probe {
    private static BufferedWriter writer;
    private static Field containers;
    private static long last;
    private static boolean failed;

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
            if (!Agent.on.exists()) {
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
                writer = Files.newBufferedWriter(Agent.out.toPath());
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
