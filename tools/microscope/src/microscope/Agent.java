package microscope;

import java.io.File;
import java.lang.classfile.ClassFile;
import java.lang.classfile.ClassHierarchyResolver;
import java.lang.classfile.CodeBuilder;
import java.lang.classfile.CodeElement;
import java.lang.classfile.CodeTransform;
import java.lang.classfile.MethodModel;
import java.lang.classfile.MethodTransform;
import java.lang.classfile.TypeKind;
import java.lang.classfile.instruction.ReturnInstruction;
import java.lang.constant.ClassDesc;
import java.lang.constant.ConstantDescs;
import java.lang.constant.MethodTypeDesc;
import java.lang.instrument.ClassFileTransformer;
import java.lang.instrument.Instrumentation;
import java.lang.reflect.AccessFlag;
import java.security.ProtectionDomain;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * A read-only look into a running, otherwise unmodified server: -javaagent:microscope.jar=DIR.
 * It adds calls to Probe in the methods of HOOKS and changes nothing the game reads.
 *
 * While DIR/on exists, every overworld tick in which time passed appends one line to
 * DIR/ticks.jsonl: the game time and the block ticks still pending when the tick ended, in the
 * order they would run. While DIR/log exists, DIR/events.log gets a line for every scheduled
 * tick run (S) or scheduled (P), block event queued (Q) or run (E), neighbour update (N) and
 * shape update (U) in the overworld, in the order they happen, `L` as a level tick that will
 * run begins, and `T <game time>` at the end of every server tick in which there were any or
 * time passed.
 */
public final class Agent {
    /** Probe.`probe` is called as `method` is entered, with the receiver (if any) and the
     *  arguments, or, `atReturn`, at each of its returns with the receiver alone. */
    private static final class Hook {
        final String method;
        final String descriptor;
        final String probe;
        final boolean atReturn;

        Hook(String method, String descriptor, String probe, boolean atReturn) {
            this.method = method;
            this.descriptor = descriptor;
            this.probe = probe;
            this.atReturn = atReturn;
        }
    }

    private static final String POS = "Lnet/minecraft/core/BlockPos;";
    private static final String BLOCK = "Lnet/minecraft/world/level/block/Block;";
    private static final String STATE = "Lnet/minecraft/world/level/block/state/BlockState;";
    private static final Map<String, List<Hook>> HOOKS = Map.of(
        "net/minecraft/server/level/ServerLevel", List.of(
            new Hook("tick", "(Ljava/util/function/BooleanSupplier;)V", "beforeTick", false),
            new Hook("tick", "(Ljava/util/function/BooleanSupplier;)V", "afterTick", true),
            new Hook("tickBlock", "(" + POS + BLOCK + ")V", "tickRun", false),
            new Hook("blockEvent", "(" + POS + BLOCK + "II)V", "eventQueued", false),
            new Hook("doBlockEvent", "(Lnet/minecraft/world/level/BlockEventData;)Z", "eventRun", false)),
        "net/minecraft/world/level/redstone/NeighborUpdater", List.of(
            new Hook("executeUpdate", "(Lnet/minecraft/world/level/Level;" + STATE + POS + BLOCK
                + "Lnet/minecraft/world/level/redstone/Orientation;Z)V", "neighborUpdate", false),
            new Hook("executeShapeUpdate", "(Lnet/minecraft/world/level/LevelAccessor;Lnet/minecraft/core/Direction;" + POS + POS + STATE
                + "II)V", "shapeUpdate", false)),
        "net/minecraft/world/ticks/LevelTicks", List.of(
            new Hook("schedule", "(Lnet/minecraft/world/ticks/ScheduledTick;)V", "tickScheduled", false)));
    // Probe is named, never referred to: a class that mentions ServerLevel makes the verifier load
    // ServerLevel with it, and loaded before the transformer is added it would stay as it is.
    private static final ClassDesc PROBE = ClassDesc.of("microscope.Probe");
    static File on;
    static File ticks;
    static File log;
    static File events;

    public static void premain(String dir, Instrumentation instrumentation) {
        File root = new File(dir == null || dir.isEmpty() ? "microscope" : dir);
        root.mkdirs();
        on = new File(root, "on");
        ticks = new File(root, "ticks.jsonl");
        log = new File(root, "log");
        events = new File(root, "events.log");
        instrumentation.addTransformer(new ClassFileTransformer() {
            @Override
            public byte[] transform(ClassLoader loader, String name, Class<?> redefined, ProtectionDomain domain, byte[] bytes) {
                return HOOKS.containsKey(name) ? hooked(loader, name, bytes) : null;
            }
        });
    }

    private static byte[] hooked(ClassLoader loader, String name, byte[] bytes) {
        try {
            ClassFile file = ClassFile.of(ClassFile.ClassHierarchyResolverOption.of(ClassHierarchyResolver.ofResourceParsing(loader)));
            List<String> done = new ArrayList<>();
            byte[] changed = file.transformClass(file.parse(bytes), (builder, element) -> {
                if (!(element instanceof MethodModel method)) {
                    builder.with(element);
                    return;
                }
                CodeTransform calls = CodeTransform.ACCEPT_ALL;
                for (Hook hook : HOOKS.get(name)) {
                    if (method.methodName().equalsString(hook.method) && method.methodType().equalsString(hook.descriptor)) {
                        calls = calls.andThen(call(hook, method.flags().has(AccessFlag.STATIC)));
                        done.add(hook.probe);
                    }
                }
                builder.transformMethod(method, MethodTransform.transformingCode(calls));
            });
            if (done.size() != HOOKS.get(name).size()) {
                throw new IllegalStateException("found only " + done);
            }
            System.err.println("[microscope] hooked " + name + " " + done);
            return changed;
        } catch (Throwable t) {
            System.err.println("[microscope] " + name + " left as it is: " + t);
            return null;
        }
    }

    private static CodeTransform call(Hook hook, boolean isStatic) {
        List<ClassDesc> parameters = hook.atReturn ? List.of() : MethodTypeDesc.ofDescriptor(hook.descriptor).parameterList();
        List<ClassDesc> passed = new ArrayList<>();
        if (!isStatic) {
            passed.add(ConstantDescs.CD_Object);
        }
        for (ClassDesc parameter : parameters) {
            passed.add(parameter.isPrimitive() ? parameter : ConstantDescs.CD_Object);
        }
        MethodTypeDesc probe = MethodTypeDesc.of(ConstantDescs.CD_void, passed);
        return new CodeTransform() {
            private void emit(CodeBuilder code) {
                int slot = 0;
                if (!isStatic) {
                    code.aload(slot++);
                }
                for (ClassDesc parameter : parameters) {
                    TypeKind kind = TypeKind.from(parameter);
                    code.loadLocal(kind, slot);
                    slot += kind.slotSize();
                }
                code.invokestatic(PROBE, hook.probe, probe);
            }

            @Override
            public void atStart(CodeBuilder code) {
                if (!hook.atReturn) {
                    emit(code);
                }
            }

            @Override
            public void accept(CodeBuilder code, CodeElement element) {
                if (hook.atReturn && element instanceof ReturnInstruction) {
                    emit(code);
                }
                code.with(element);
            }
        };
    }
}
