import java.lang.classfile.ClassFile;
import java.lang.classfile.ClassTransform;
import java.lang.classfile.MethodModel;
import java.lang.constant.ClassDesc;
import java.lang.constant.MethodTypeDesc;
import java.lang.instrument.ClassFileTransformer;
import java.lang.instrument.Instrumentation;
import java.security.ProtectionDomain;

/** A Java agent that makes the game's "unique" seeds a sequence Game.reset can restart.
 *
 *  Every entity draws its own RandomSource from RandomSupport.generateUniqueSeed(), which mixes in
 *  System.nanoTime(): an item's toss, an entity's UUID and the like then differ from run to run
 *  on any server. Here that method's body is replaced by Seeds.next(), so a candidate's entities
 *  draw the same numbers whenever it runs after a reset. Nothing else in the game changes. */
public final class Seeds {
    private static long state = Long.getLong("game.seed", 0x9E3779B97F4A7C15L);

    public static synchronized long next() {
        state += 0x9E3779B97F4A7C15L;
        long z = state;
        z = (z ^ (z >>> 30)) * 0xBF58476D1CE4E5B9L;
        z = (z ^ (z >>> 27)) * 0x94D049BB133111EBL;
        return z ^ (z >>> 31);
    }

    public static synchronized void reset(long seed) {
        state = seed;
    }

    static final String TARGET = "net/minecraft/world/level/levelgen/RandomSupport";

    public static void premain(String args, Instrumentation inst) {
        inst.addTransformer(new ClassFileTransformer() {
            @Override
            public byte[] transform(Module module, ClassLoader loader, String name, Class<?> redefined, ProtectionDomain domain, byte[] bytes) {
                if (!TARGET.equals(name)) return null;
                ClassFile cf = ClassFile.of();
                return cf.transformClass(cf.parse(bytes), ClassTransform.transformingMethods(
                    (MethodModel m) -> m.methodName().equalsString("generateUniqueSeed") && m.methodType().equalsString("()J"),
                    (mb, element) -> {
                        if (element instanceof java.lang.classfile.CodeModel) {
                            mb.withCode(cb -> cb.invokestatic(ClassDesc.of("Seeds"), "next", MethodTypeDesc.ofDescriptor("()J")).lreturn());
                        } else {
                            mb.with(element);
                        }
                    }));
            }
        });
    }
}
