package microscope;

import java.io.File;
import java.lang.classfile.ClassFile;
import java.lang.classfile.ClassHierarchyResolver;
import java.lang.classfile.ClassTransform;
import java.lang.classfile.instruction.ReturnInstruction;
import java.lang.constant.ClassDesc;
import java.lang.constant.MethodTypeDesc;
import java.lang.instrument.ClassFileTransformer;
import java.lang.instrument.Instrumentation;
import java.security.ProtectionDomain;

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
    // Probe is named, never referred to: a class that mentions ServerLevel makes the verifier load
    // ServerLevel with it, and loaded before the transformer is added it would stay as it is.
    private static final String PROBE = "microscope.Probe";
    static File on;
    static File out;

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
            ClassDesc probe = ClassDesc.of(PROBE);
            MethodTypeDesc hook = MethodTypeDesc.ofDescriptor("(Ljava/lang/Object;)V");
            byte[] changed = file.transformClass(file.parse(bytes), ClassTransform.transformingMethodBodies(
                method -> method.methodName().equalsString("tick") && method.methodType().equalsString(TICK),
                (code, element) -> {
                    if (element instanceof ReturnInstruction) {
                        code.aload(0).invokestatic(probe, "afterTick", hook);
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
}
