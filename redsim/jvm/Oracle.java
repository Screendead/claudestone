import java.io.*;
import java.util.*;
import net.minecraft.SharedConstants;
import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.server.Bootstrap;
import net.minecraft.world.level.EmptyBlockGetter;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.SupportType;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.level.block.state.properties.Property;

/** Ground truth from the real 26.3 classes, run on a real JVM.
 *  hash <cases> <seed> <out>: random add/remove sequences on HashSet<BlockPos> / HashMap<BlockPos,_>,
 *    each followed by its iteration order.
 *  states <out>: every block state in id order with the static properties the simulator tables need. */
public class Oracle {
    public static void main(String[] a) throws Exception {
        switch (a[0]) {
            case "hash" -> hash(Integer.parseInt(a[1]), Long.parseLong(a[2]), a[3]);
            case "states" -> states(a[1]);
            default -> throw new IllegalArgumentException(a[0]);
        }
    }

    static void hash(int cases, long seed, String out) throws IOException {
        SplittableRandom r = new SplittableRandom(seed);
        try (PrintWriter w = new PrintWriter(new BufferedWriter(new FileWriter(out), 1 << 20))) {
            for (int c = 0; c < cases; c++) {
                // Clustered: a box of side 1..24 somewhere in the world, as builds are.
                int ox = r.nextInt(-30000, 30000), oy = r.nextInt(-64, 300), oz = r.nextInt(-30000, 30000);
                if (r.nextInt(4) == 0) { ox = r.nextInt(-300, 300); oz = r.nextInt(-300, 300); }
                int side = 1 + r.nextInt(24);
                int ops = r.nextInt(4) == 0 ? 1 + r.nextInt(400) : 1 + r.nextInt(40);
                boolean map = r.nextBoolean();
                Set<BlockPos> set = new HashSet<>();
                Map<BlockPos, Integer> m = new HashMap<>();
                List<BlockPos> live = new ArrayList<>();
                boolean everTree = false;
                w.println((map ? "M " : "S ") + ops);
                for (int i = 0; i < ops; i++) {
                    if (!live.isEmpty() && r.nextInt(5) == 0) {
                        BlockPos p = live.get(r.nextInt(live.size()));
                        w.println("- " + p.getX() + " " + p.getY() + " " + p.getZ());
                        if (map) m.remove(p); else set.remove(p);
                    } else {
                        BlockPos p = new BlockPos(ox + r.nextInt(side), oy + r.nextInt(Math.min(side, 8)), oz + r.nextInt(side));
                        w.println("+ " + p.getX() + " " + p.getY() + " " + p.getZ() + " " + i);
                        if (map) m.put(p, i); else set.add(p);
                        live.add(p);
                        everTree |= treeified(map ? m : set);
                    }
                }
                StringBuilder sb = new StringBuilder(everTree ? "=T" : "=");
                if (map) for (Map.Entry<BlockPos, Integer> e : m.entrySet())
                    sb.append(' ').append(e.getKey().getX()).append(',').append(e.getKey().getY()).append(',').append(e.getKey().getZ()).append(':').append(e.getValue());
                else for (BlockPos p : set) sb.append(' ').append(p.getX()).append(',').append(p.getY()).append(',').append(p.getZ());
                w.println(sb);
            }
        }
    }

    /** Whether any bin of the map (or the set's backing map) is a tree bin. */
    static boolean treeified(Object o) {
        try {
            if (o instanceof HashSet) {
                var f = HashSet.class.getDeclaredField("map");
                f.setAccessible(true);
                o = f.get(o);
            }
            var t = HashMap.class.getDeclaredField("table");
            t.setAccessible(true);
            Object[] tab = (Object[]) t.get(o);
            if (tab != null) for (Object n : tab) if (n != null && n.getClass().getSimpleName().equals("TreeNode")) return true;
            return false;
        } catch (ReflectiveOperationException e) {
            throw new RuntimeException(e);
        }
    }

    static void states(String out) throws IOException {
        SharedConstants.tryDetectVersion();
        Bootstrap.bootStrap();
        try (PrintWriter w = new PrintWriter(new BufferedWriter(new FileWriter(out), 1 << 20))) {
            w.println("# id\tname\tproperties\tair\tconductor\tsignal_source\tanalog\tpush_reaction\thardness\tblock_entity\trandom_tick\tsturdy(D,U,N,S,W,E)\tsolid_render\tfull_collision\tsturdy_center\tsturdy_rigid\tinstrument\tinstrument_works_above");
            for (int id = 0; id < Block.BLOCK_STATE_REGISTRY.size(); id++) {
                BlockState s = Block.BLOCK_STATE_REGISTRY.byId(id);
                StringBuilder props = new StringBuilder();
                for (Property<?> p : s.getProperties()) {
                    if (props.length() > 0) props.append(',');
                    props.append(p.getName()).append('=').append(name(s, p));
                }
                StringBuilder sturdy = new StringBuilder();
                StringBuilder center = new StringBuilder();
                StringBuilder rigid = new StringBuilder();
                for (Direction d : Direction.values()) {
                    sturdy.append(s.isFaceSturdy(EmptyBlockGetter.INSTANCE, BlockPos.ZERO, d) ? '1' : '0');
                    center.append(s.isFaceSturdy(EmptyBlockGetter.INSTANCE, BlockPos.ZERO, d, SupportType.CENTER) ? '1' : '0');
                    rigid.append(s.isFaceSturdy(EmptyBlockGetter.INSTANCE, BlockPos.ZERO, d, SupportType.RIGID) ? '1' : '0');
                }
                w.println(id + "\t" + BuiltInRegistries.BLOCK.getKey(s.getBlock()).getPath() + "\t" + props + "\t"
                    + (s.isAir() ? 1 : 0) + "\t" + (s.isRedstoneConductor(EmptyBlockGetter.INSTANCE, BlockPos.ZERO) ? 1 : 0) + "\t"
                    + (s.isSignalSource() ? 1 : 0) + "\t" + (s.hasAnalogOutputSignal() ? 1 : 0) + "\t"
                    + s.getPistonPushReaction() + "\t" + s.getDestroySpeed(EmptyBlockGetter.INSTANCE, BlockPos.ZERO) + "\t"
                    + (s.hasBlockEntity() ? 1 : 0) + "\t" + (s.isRandomlyTicking() ? 1 : 0) + "\t" + sturdy + "\t"
                    + (s.isSolidRender() ? 1 : 0) + "\t" + (s.isCollisionShapeFullBlock(EmptyBlockGetter.INSTANCE, BlockPos.ZERO) ? 1 : 0) + "\t"
                    + center + "\t" + rigid + "\t" + s.instrument().getSerializedName() + "\t" + (s.instrument().worksAboveNoteBlock() ? 1 : 0));
            }
        }
    }

    static <T extends Comparable<T>> String name(BlockState s, Property<T> p) {
        return p.getName(s.getValue(p));
    }
}
