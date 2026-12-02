package claudestone.bridge;

import com.google.gson.Gson;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import net.fabricmc.api.ClientModInitializer;
import net.fabricmc.loader.api.FabricLoader;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.OutputStreamWriter;
import java.io.Writer;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.HexFormat;

/** Listens on 127.0.0.1:PORT; each line is a JSON command carrying the token, each reply one JSON line. */
public class Bridge implements ClientModInitializer {
	public static final int PORT = 25599;
	public static final Logger LOG = LoggerFactory.getLogger("claudestone_bridge");
	static final Gson GSON = new Gson();

	private String token;

	@Override
	public void onInitializeClient() {
		try {
			token = loadToken(FabricLoader.getInstance().getGameDir().resolve("claudestone-bridge").resolve("token"));
		} catch (IOException e) {
			LOG.error("bridge disabled: no token", e);
			return;
		}
		Thread t = new Thread(this::serve, "claudestone-bridge");
		t.setDaemon(true);
		t.start();
	}

	private static String loadToken(Path file) throws IOException {
		if (Files.exists(file)) {
			String s = Files.readString(file).trim();
			if (!s.isEmpty()) return s;
		}
		byte[] b = new byte[24];
		new SecureRandom().nextBytes(b);
		String s = HexFormat.of().formatHex(b);
		Files.createDirectories(file.getParent());
		Files.writeString(file, s + "\n");
		return s;
	}

	private void serve() {
		ServerSocket bound = null;
		// A client still shutting down can hold the port for a while.
		for (int i = 0; i < 60 && bound == null; i++) {
			try {
				bound = new ServerSocket(PORT, 8, InetAddress.getLoopbackAddress());
			} catch (IOException e) {
				try {
					Thread.sleep(2000);
				} catch (InterruptedException ie) {
					return;
				}
			}
		}
		if (bound == null) {
			LOG.error("bridge stopped: port {} stayed busy", PORT);
			return;
		}
		try (ServerSocket server = bound) {
			LOG.info("bridge listening on 127.0.0.1:{}", PORT);
			while (true) {
				Socket s = server.accept();
				Thread t = new Thread(() -> handle(s), "claudestone-bridge-conn");
				t.setDaemon(true);
				t.start();
			}
		} catch (IOException e) {
			LOG.error("bridge stopped", e);
		}
	}

	private void handle(Socket s) {
		try (s;
			 BufferedReader in = new BufferedReader(new InputStreamReader(s.getInputStream(), StandardCharsets.UTF_8));
			 Writer out = new OutputStreamWriter(s.getOutputStream(), StandardCharsets.UTF_8)) {
			String line;
			while ((line = in.readLine()) != null) {
				if (line.isBlank()) continue;
				JsonObject reply;
				try {
					JsonObject req = JsonParser.parseString(line).getAsJsonObject();
					String given = req.has("token") ? req.get("token").getAsString() : "";
					if (!MessageDigest.isEqual(given.getBytes(StandardCharsets.UTF_8), token.getBytes(StandardCharsets.UTF_8))) {
						reply = Commands.error("bad token");
					} else {
						reply = Commands.run(req);
					}
				} catch (Throwable e) {
					reply = Commands.error(e.toString());
				}
				out.write(GSON.toJson(reply));
				out.write('\n');
				out.flush();
			}
		} catch (IOException ignored) {
		}
	}
}
