import java.io.PrintStream;

/** Keeps stdout for Game's protocol and results: the game's logger, set up when the server
 *  classes load, then writes to stderr. */
public class GameMain {
    public static void main(String[] a) {
        PrintStream out = System.out;
        System.setOut(System.err);
        Game.start(a, out);
    }
}
