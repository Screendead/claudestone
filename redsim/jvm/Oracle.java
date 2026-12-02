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
import net.minecraft.world.level.block.LiquidBlockContainer;
import net.minecraft.world.level.block.BucketPickup;
import net.minecraft.world.level.material.FlowingFluid;
import net.minecraft.world.level.material.FluidState;
import net.minecraft.world.level.material.Fluids;
import net.minecraft.world.phys.AABB;
import net.minecraft.world.phys.shapes.Shapes;
import net.minecraft.world.phys.shapes.VoxelShape;

/** Ground truth from the real 26.3 classes, run on a real JVM.
 *  hash <cases> <seed> <out>: random add/remove sequences on HashSet<BlockPos> / HashMap<BlockPos,_>,
 *    each followed by its iteration order.
 *  states <out>: every block state in id order with the static properties the simulator tables need.
 *  classes <out>: every block's class chain and the behaviour methods its classes override, then per state
 *    the extra static properties shape updates read.
 *  fluids <out>: every block state's fluid state, fluid-related predicates and collision-face masks. */
public class Oracle {
    public static void main(String[] a) throws Exception {
        switch (a[0]) {
            case "hash" -> hash(Integer.parseInt(a[1]), Long.parseLong(a[2]), a[3]);
            case "states" -> states(a[1]);
            case "classes" -> classes(a[1]);
            case "fluids" -> fluids(a[1]);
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

    /** BlockBehaviour and Block methods through which a block acts on the world without an entity or player. */
    static final Set<String> BEHAVIOUR = Set.of(
        "updateIndirectNeighbourShapes", "updateShape", "neighborChanged", "onPlace", "affectNeighborsAfterRemoval",
        "triggerEvent", "hasAnalogOutputSignal", "getAnalogOutputSignal", "shouldChangedStateKeepBlockEntity", "canSurvive",
        "tick", "randomTick", "isRandomlyTicking", "isSignalSource", "shouldRedstoneWireConnectTo", "getSignal", "ownSignal",
        "getDirectSignal", "getFluidState", "spawnAfterBreak", "newBlockEntity", "getTicker", "destroy", "handlePrecipitation",
        "onExplosionHit", "wasExploded",
        // Helpers the ported shape, support and gravity code calls, so a subclass that changes one is seen.
        "mayPlaceOn", "getDelayAfterPlace", "canAttachTo", "connectsTo", "attachsTo", "turnToBaseBlock", "isBottom",
        "getDistance");

    static void classes(String out) throws Exception {
        SharedConstants.tryDetectVersion();
        Bootstrap.bootStrap();
        Class<?> wall = net.minecraft.world.level.block.WallBlock.class;
        var post = wall.getDeclaredField("TEST_SHAPE_POST");
        post.setAccessible(true);
        var sides = wall.getDeclaredField("TEST_SHAPES_WALL");
        sides.setAccessible(true);
        var postShape = (net.minecraft.world.phys.shapes.VoxelShape) post.get(null);
        @SuppressWarnings("unchecked")
        var sideShapes = (Map<Direction, net.minecraft.world.phys.shapes.VoxelShape>) sides.get(null);
        try (PrintWriter w = new PrintWriter(new BufferedWriter(new FileWriter(out), 1 << 20))) {
            w.println("# block\tclass chain (most derived first)\toverridden behaviour methods (method@class)");
            for (Block b : BuiltInRegistries.BLOCK) {
                List<String> chain = new ArrayList<>();
                TreeSet<String> over = new TreeSet<>();
                for (Class<?> c = b.getClass(); c != Block.class; c = c.getSuperclass()) {
                    chain.add(c.getSimpleName());
                    for (var m : c.getDeclaredMethods())
                        if (BEHAVIOUR.contains(m.getName()) && !m.isSynthetic() && !java.lang.reflect.Modifier.isStatic(m.getModifiers()))
                            over.add(m.getName() + "@" + c.getSimpleName());
                }
                w.println("B\t" + BuiltInRegistries.BLOCK.getKey(b).getPath() + "\t" + String.join("<", chain) + "\t" + String.join(",", over));
            }
            // Tags are not bound in a bare Bootstrap: tag reads (isFree's FIRE, isExceptionForConnection's
            // SHULKER_BOXES) are left to the generator, which reads the jar's tag files.
            w.println("# id\tisSolid\tcanBeReplaced\tliquid\thasDynamicShape\twall covers (post, N, E, S, W) from the collision shape's down face");
            for (int id = 0; id < Block.BLOCK_STATE_REGISTRY.size(); id++) {
                BlockState s = Block.BLOCK_STATE_REGISTRY.byId(id);
                var down = s.getCollisionShape(EmptyBlockGetter.INSTANCE, BlockPos.ZERO).getFaceShape(Direction.DOWN);
                StringBuilder cov = new StringBuilder(covered(down, postShape) ? "1" : "0");
                for (Direction d : new Direction[]{Direction.NORTH, Direction.EAST, Direction.SOUTH, Direction.WEST})
                    cov.append(covered(down, sideShapes.get(d)) ? '1' : '0');
                w.println("S\t" + id + "\t" + (s.isSolid() ? 1 : 0) + "\t" + (s.canBeReplaced() ? 1 : 0) + "\t"
                    + (s.liquid() ? 1 : 0) + "\t" + (s.getBlock().hasDynamicShape() ? 1 : 0) + "\t" + cov);
            }
        }
    }

    static boolean covered(net.minecraft.world.phys.shapes.VoxelShape above, net.minecraft.world.phys.shapes.VoxelShape test) {
        return !net.minecraft.world.phys.shapes.Shapes.joinIsNotEmpty(test, above, net.minecraft.world.phys.shapes.BooleanOp.ONLY_FIRST);
    }

    static <T extends Comparable<T>> String name(BlockState s, Property<T> p) {
        return p.getName(s.getValue(p));
    }

    /** One row per state: fluid type, amount, falling, legacy block id; isSolid, canBeReplaced(),
     *  canBeReplaced(WATER), canBeReplaced(LAVA), liquid(), ignitedByLava, LiquidBlockContainer,
     *  canPlaceLiquid for water/flowing_water/lava/flowing_lava, BucketPickup, dynamic shape,
     *  offset function; collision shape is Shapes.block(), is Shapes.empty(); then per Direction
     *  (D,U,N,S,W,E) the face slice that Shapes.mergedFaceOccludes takes of the collision shape,
     *  as 1024 bits (32x32 cells, hex), or "-" for none; then the collision shape's boxes in
     *  1/32 units (x0,y0,z0,x1,y1,z1;...), or "-"; then the class that declares the block's
     *  updateShape. Anything off the 1/32 grid fails. */
    static void fluids(String out) throws IOException {
        SharedConstants.tryDetectVersion();
        Bootstrap.bootStrap();
        var empty = EmptyBlockGetter.INSTANCE;
        try (PrintWriter w = new PrintWriter(new BufferedWriter(new FileWriter(out), 1 << 20))) {
            w.println("# id\tfluid\tamount\tfalling\tlegacy\tsolid\treplaceable\trepl_water\trepl_lava\tliquid\tignited_by_lava\tcontainer\tplace_water\tplace_flowing_water\tplace_lava\tplace_flowing_lava\tpickup\tdynamic\toffset\tcol_block\tcol_empty\tfaces(D,U,N,S,W,E)\tboxes\tupdate_shape_class");
            for (int id = 0; id < Block.BLOCK_STATE_REGISTRY.size(); id++) {
                BlockState s = Block.BLOCK_STATE_REGISTRY.byId(id);
                FluidState f = s.getFluidState();
                String fluid = BuiltInRegistries.FLUID.getKey(f.getType()).getPath();
                boolean falling = !f.isEmpty() && f.getValue(FlowingFluid.FALLING);
                int legacy = Block.BLOCK_STATE_REGISTRY.getId(f.createLegacyBlock());
                boolean container = s.getBlock() instanceof LiquidBlockContainer;
                String place = "";
                for (var t : new net.minecraft.world.level.material.Fluid[]{Fluids.WATER, Fluids.FLOWING_WATER, Fluids.LAVA, Fluids.FLOWING_LAVA})
                    place += "\t" + b(container && ((LiquidBlockContainer) s.getBlock()).canPlaceLiquid(null, empty, BlockPos.ZERO, s, t));
                VoxelShape c = s.getCollisionShape(empty, BlockPos.ZERO);
                StringBuilder faces = new StringBuilder();
                for (Direction d : Direction.values()) faces.append('\t').append(face(c, d, id));
                StringBuilder boxes = new StringBuilder();
                for (AABB box : c.toAabbs()) {
                    if (boxes.length() > 0) boxes.append(';');
                    double[] v = {box.minX, box.minY, box.minZ, box.maxX, box.maxY, box.maxZ};
                    for (int i = 0; i < 6; i++) {
                        double g = v[i] * 32;
                        if (Math.abs(g - Math.rint(g)) > 1e-6) throw new IllegalStateException("state " + id + " box off the 1/32 grid: " + box);
                        boxes.append(i > 0 ? "," : "").append((int) Math.rint(g));
                    }
                }
                w.println(id + "\t" + fluid + "\t" + f.getAmount() + "\t" + b(falling) + "\t" + legacy + "\t" + b(s.isSolid()) + "\t"
                    + b(s.canBeReplaced()) + "\t" + b(s.canBeReplaced(Fluids.WATER)) + "\t" + b(s.canBeReplaced(Fluids.LAVA)) + "\t"
                    + b(s.liquid()) + "\t" + b(s.ignitedByLava()) + "\t" + b(container) + place + "\t" + b(s.getBlock() instanceof BucketPickup) + "\t"
                    + b(s.getBlock().hasDynamicShape()) + "\t" + b(s.hasOffsetFunction()) + "\t" + b(c == Shapes.block()) + "\t" + b(c == Shapes.empty()) + faces + "\t" + (boxes.length() > 0 ? boxes : "-") + "\t" + declaring(s.getBlock().getClass(), "updateShape"));
            }
        }
    }

    static String b(boolean v) {
        return v ? "1" : "0";
    }

    /** The slice of `shape` that mergedFaceOccludes uses on side `d`: the boxes reaching that
     *  face, projected onto it, if the shape reaches it at all. */
    static String face(VoxelShape shape, Direction d, int id) {
        if (shape.isEmpty()) return "-";
        Direction.Axis axis = d.getAxis();
        boolean pos = d.getAxisDirection() == Direction.AxisDirection.POSITIVE;
        if (pos ? Math.abs(shape.max(axis) - 1.0) > 1e-7 : Math.abs(shape.min(axis)) > 1e-7) return "-";
        long[] bits = new long[16];
        boolean any = false;
        for (AABB box : shape.toAabbs()) {
            double lo = box.min(axis), hi = box.max(axis);
            if (pos ? Math.abs(hi - 1.0) > 1e-7 : Math.abs(lo) > 1e-7) continue;
            Direction.Axis[] uv = switch (axis) { case X -> new Direction.Axis[]{Direction.Axis.Y, Direction.Axis.Z};
                case Y -> new Direction.Axis[]{Direction.Axis.X, Direction.Axis.Z}; case Z -> new Direction.Axis[]{Direction.Axis.X, Direction.Axis.Y}; };
            int[] r = new int[4];
            double[] v = {box.min(uv[0]), box.max(uv[0]), box.min(uv[1]), box.max(uv[1])};
            for (int i = 0; i < 4; i++) {
                double g = v[i] * 32;
                if (Math.abs(g - Math.rint(g)) > 1e-6) throw new IllegalStateException("state " + id + " face off the 1/32 grid: " + box);
                r[i] = Math.max(0, Math.min(32, (int) Math.rint(g))); // only the unit square counts
            }
            for (int u = r[0]; u < r[1]; u++) for (int t = r[2]; t < r[3]; t++) {
                int k = u * 32 + t;
                bits[k >> 6] |= 1L << (k & 63);
                any = true;
            }
        }
        if (!any) return "-";
        StringBuilder h = new StringBuilder();
        for (long x : bits) h.append(String.format("%016x", x));
        return h.toString();
    }

    /** The simple name of the nearest class from `c` up that declares a method `name`. */
    static String declaring(Class<?> c, String name) {
        for (; c != null; c = c.getSuperclass())
            for (var m : c.getDeclaredMethods())
                if (m.getName().equals(name)) return c.getSimpleName();
        return "-";
    }
}
