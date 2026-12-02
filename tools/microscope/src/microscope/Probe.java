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
import net.minecraft.world.level.BlockEventData;
import net.minecraft.world.level.Level;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.ticks.LevelChunkTicks;
import net.minecraft.world.ticks.LevelTicks;
import net.minecraft.world.ticks.ScheduledTick;

/** What the hooks call. It reads the level and writes only its own files; nothing thrown here reaches the game. */
public final class Probe {
    private static ServerLevel world;  // the overworld, once it has ticked
    private static Object blockTicks;
    private static BufferedWriter pending;
    private static BufferedWriter events;
    private static Field containers;
    private static long listed;
    private static long marked;
    private static boolean unmarked;  // events written since the last T line
    private static boolean failed;

    /** As ServerLevel.tick returns, on the server thread. A frozen world still ticks its levels, with no time passing. */
    public static void afterTick(Object level) {
        if (failed) {
            return;
        }
        try {
            ServerLevel ticked = (ServerLevel) level;
            if (ticked.dimension() != Level.OVERWORLD) {
                return;
            }
            world = ticked;
            blockTicks = ticked.getBlockTicks();
            long now = ticked.getGameTime();
            if (!Agent.on.exists()) {
                pending = closed(pending);
            } else if (pending == null || now != listed) {
                if (pending == null) {
                    pending = Files.newBufferedWriter(Agent.ticks.toPath());
                }
                listed = now;
                pending.write(line(ticked, now));
                pending.flush();
            }
            if (!Agent.log.exists()) {
                events = closed(events);
            } else if (events == null || unmarked || now != marked) {
                if (events == null) {
                    events = Files.newBufferedWriter(Agent.events.toPath());
                }
                marked = now;
                unmarked = false;
                events.write("T " + now + "\n");
                events.flush();
            }
        } catch (Throwable t) {
            stop(t);
        }
    }

    /** As ServerLevel.tick is entered: what the log holds before this in a server tick, a function or a command did. */
    public static void beforeTick(Object level, Object haveTime) {
        try {
            if (events != null && level == world && world.tickRateManager().runsNormally()) {
                events.write("L\n");
                unmarked = true;
            }
        } catch (Throwable t) {
            stop(t);
        }
    }

    public static void tickRun(Object level, Object pos, Object block) {
        try {
            if (events != null && level == world) {
                write("S", pos, id((Block) block));
            }
        } catch (Throwable t) {
            stop(t);
        }
    }

    public static void tickScheduled(Object ticks, Object tick) {
        try {
            if (events != null && ticks == blockTicks) {
                ScheduledTick<?> scheduled = (ScheduledTick<?>) tick;
                // The queue drops a tick for a block that already has one.
                if (!world.getBlockTicks().hasScheduledTick(scheduled.pos(), (Block) scheduled.type())) {
                    write("P", scheduled.pos(), id((Block) scheduled.type()) + " " + (scheduled.triggerTick() - world.getGameTime()) + " "
                        + scheduled.priority().getValue() + " " + scheduled.subTickOrder());
                }
            }
        } catch (Throwable t) {
            stop(t);
        }
    }

    public static void eventQueued(Object level, Object pos, Object block, int a, int b) {
        try {
            if (events != null && level == world) {
                write("Q", pos, id((Block) block) + " " + a + " " + b);
            }
        } catch (Throwable t) {
            stop(t);
        }
    }

    public static void eventRun(Object level, Object data) {
        try {
            if (events != null && level == world) {
                BlockEventData event = (BlockEventData) data;
                write("E", event.pos(), id(event.block()) + " " + event.paramA() + " " + event.paramB());
            }
        } catch (Throwable t) {
            stop(t);
        }
    }

    /** The block `state` at `pos` is told that a neighbour, of block `changed`, changed. */
    public static void neighborUpdate(Object level, Object state, Object pos, Object changed, Object orientation, boolean movedByPiston) {
        try {
            if (events != null && level == world) {
                write("N", pos, id(((BlockState) state).getBlock()) + " " + id((Block) changed));
            }
        } catch (Throwable t) {
            stop(t);
        }
    }

    /** The block at `pos` is told that its neighbour in `direction`, at `neighborPos`, is now `neighborState`. */
    public static void shapeUpdate(Object level, Object direction, Object pos, Object neighborPos, Object neighborState, int flags, int limit) {
        try {
            if (events != null && level == world) {
                BlockPos from = (BlockPos) neighborPos;
                write("U", pos, direction + " " + from.getX() + " " + from.getY() + " " + from.getZ() + " " + id(((BlockState) neighborState).getBlock()));
            }
        } catch (Throwable t) {
            stop(t);
        }
    }

    private static String id(Block block) {
        return BuiltInRegistries.BLOCK.getKey(block).toString();
    }

    private static void write(String kind, Object at, String rest) throws IOException {
        BlockPos pos = (BlockPos) at;
        events.write(kind + " " + pos.getX() + " " + pos.getY() + " " + pos.getZ() + " " + rest + "\n");
        unmarked = true;
    }

    private static BufferedWriter closed(BufferedWriter writer) throws IOException {
        if (writer != null) {
            writer.close();
        }
        return null;
    }

    private static void stop(Throwable t) {
        failed = true;
        events = null;
        System.err.println("[microscope] stopped: " + t);
    }

    @SuppressWarnings("unchecked")
    private static String line(ServerLevel level, long now) throws ReflectiveOperationException {
        if (containers == null) {
            containers = LevelTicks.class.getDeclaredField("allContainers");
            containers.setAccessible(true);
        }
        List<ScheduledTick<Block>> due = new ArrayList<>();
        for (LevelChunkTicks<Block> chunk : ((Map<Long, LevelChunkTicks<Block>>) containers.get(level.getBlockTicks())).values()) {
            chunk.getAll().forEach(due::add);
        }
        due.sort(ScheduledTick.DRAIN_ORDER);
        StringBuilder text = new StringBuilder(64 + 96 * due.size()).append("{\"g\":").append(now).append(",\"block_ticks\":[");
        for (int n = 0; n < due.size(); n++) {
            ScheduledTick<Block> tick = due.get(n);
            BlockPos pos = tick.pos();
            text.append(n == 0 ? "" : ",").append("{\"i\":\"").append(id(tick.type())).append("\",\"x\":")
                .append(pos.getX()).append(",\"y\":").append(pos.getY()).append(",\"z\":").append(pos.getZ()).append(",\"t\":")
                .append(tick.triggerTick() - now).append(",\"p\":").append(tick.priority().getValue()).append(",\"o\":")
                .append(tick.subTickOrder()).append('}');
        }
        return text.append("]}\n").toString();
    }
}
