import java.io.PrintStream;

/** Keeps stdout for GameBench's protocol and results: the game's logger, set up when the server
 *  classes load, then writes to stderr. */
public class GameBenchMain {
    public static void main(String[] a) {
        PrintStream out = System.out;
        System.setOut(System.err);
        GameBench.start(a, out);
    }
}
