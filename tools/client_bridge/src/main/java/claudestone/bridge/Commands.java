package claudestone.bridge;

import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.mojang.blaze3d.platform.InputConstants;
import com.mojang.blaze3d.platform.NativeImage;
import net.fabricmc.loader.api.FabricLoader;
import net.minecraft.client.Minecraft;
import net.minecraft.client.OptionInstance;
import net.minecraft.client.Options;
import net.minecraft.client.Screenshot;
import net.minecraft.client.gui.screens.ConnectScreen;
import net.minecraft.client.gui.screens.TitleScreen;
import net.minecraft.client.input.CharacterEvent;
import net.minecraft.client.input.KeyEvent;
import net.minecraft.client.multiplayer.ServerData;
import net.minecraft.client.multiplayer.resolver.ServerAddress;

import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;
import java.util.function.Supplier;

final class Commands {
	private Commands() {
	}

	static final boolean REPLAY_MOD = FabricLoader.getInstance().isModLoaded("replaymod");

	static JsonObject ok() {
		JsonObject o = new JsonObject();
		o.addProperty("ok", true);
		return o;
	}

	static JsonObject error(String msg) {
		JsonObject o = new JsonObject();
		o.addProperty("ok", false);
		o.addProperty("error", msg);
		return o;
	}

	static String str(JsonObject req, String key) {
		if (!req.has(key)) throw new IllegalArgumentException("missing '" + key + "'");
		return req.get(key).getAsString();
	}

	static double num(JsonObject req, String key) {
		if (!req.has(key)) throw new IllegalArgumentException("missing '" + key + "'");
		return req.get(key).getAsDouble();
	}

	/** Runs on the client thread. While a Replay Mod render owns that thread this times out, so
	 * commands that must answer during a render (render_status) never come here. */
	static <T> T onClient(Supplier<T> work) throws Exception {
		Minecraft mc = Minecraft.getInstance();
		if (mc.isSameThread()) return work.get();
		CompletableFuture<T> f = mc.submit(work);
		return f.get(10, TimeUnit.SECONDS);
	}

	static JsonObject run(JsonObject req) throws Exception {
		String cmd = str(req, "cmd");
		switch (cmd) {
			case "render_status":
				return REPLAY_MOD ? Replay.renderStatus() : error("Replay Mod not loaded");
			case "status":
				return status();
			case "screenshot":
				return screenshot(Path.of(str(req, "path")));
			case "key":
				return key(req);
			case "type":
				return type(str(req, "text"));
			case "button":
				return onClient(() -> button(str(req, "label")));
			case "click":
				return onClient(() -> click(num(req, "x"), num(req, "y"), req.has("button") ? req.get("button").getAsInt() : 0));
			case "option":
				return onClient(() -> option(str(req, "name"), req.get("value")));
			case "hud":
				return onClient(() -> hud(req.has("hidden") ? req.get("hidden").getAsBoolean() : null));
			case "close_screen":
				return onClient(Commands::closeScreen);
			case "connect":
				return onClient(() -> connect(req.has("address") ? str(req, "address") : "localhost"));
			case "disconnect":
				return onClient(() -> {
					if (REPLAY_MOD) Replay.noRenameDialog();
					Minecraft mc = Minecraft.getInstance();
					mc.disconnectWithSavingScreen();
					// The saving screen stays up until something replaces it, as the pause menu does.
					mc.gui.setScreen(new TitleScreen());
					return ok();
				});
			case "quit":
				Minecraft.getInstance().execute(() -> {
					// Stopping with a replay open hangs shutdown until the watchdog kills the game.
					if (REPLAY_MOD) Replay.close();
					Minecraft.getInstance().stop();
				});
				return ok();
			case "command":
				return onClient(() -> command(str(req, "command")));
			case "pose":
				return onClient(() -> pose(req));
			default:
				if (REPLAY_MOD) {
					JsonObject r = Replay.run(cmd, req);
					if (r != null) return r;
				}
				return error("unknown command '" + cmd + "'");
		}
	}

	static JsonObject status() throws Exception {
		JsonObject o = ok();
		if (REPLAY_MOD) o.add("render", Replay.renderStatus());
		if (REPLAY_MOD && Replay.rendering()) {
			o.addProperty("busy", "rendering");
			return o;
		}
		return onClient(() -> {
			Minecraft mc = Minecraft.getInstance();
			o.addProperty("screen", mc.gui.screen() == null ? (String) null : mc.gui.screen().getClass().getName());
			o.addProperty("in_world", mc.level != null);
			o.addProperty("server", mc.getCurrentServer() == null ? (String) null : mc.getCurrentServer().ip);
			o.addProperty("fps", mc.getFps());
			o.addProperty("hud_hidden", mc.gui.hud.isHidden());
			o.addProperty("window", mc.getWindow().getWidth() + "x" + mc.getWindow().getHeight());
			o.addProperty("gui", mc.getWindow().getGuiScaledWidth() + "x" + mc.getWindow().getGuiScaledHeight());
			if (mc.gui.screen() != null) o.addProperty("screen_size", mc.gui.screen().width + "x" + mc.gui.screen().height);
			var cam = mc.getCameraEntity();
			if (cam != null) {
				o.addProperty("x", cam.getX());
				o.addProperty("y", cam.getY());
				o.addProperty("z", cam.getZ());
				o.addProperty("yaw", cam.getYRot());
				o.addProperty("pitch", cam.getXRot());
			}
			o.addProperty("replay_mod", REPLAY_MOD);
			if (REPLAY_MOD) Replay.addStatus(o);
			return o;
		});
	}

	static JsonObject screenshot(Path path) throws Exception {
		Path abs = path.toAbsolutePath();
		CompletableFuture<String> done = new CompletableFuture<>();
		onClient(() -> {
			Minecraft mc = Minecraft.getInstance();
			Screenshot.takeScreenshot(mc.gameRenderer.mainRenderTarget(), (NativeImage image) -> {
				try (image) {
					Files.createDirectories(abs.getParent());
					image.writeToFile(abs);
					done.complete(null);
				} catch (Throwable e) {
					done.complete(e.toString());
				}
			});
			return null;
		});
		String err = done.get(10, TimeUnit.SECONDS);
		if (err != null) return error(err);
		JsonObject o = ok();
		o.addProperty("path", abs.toString());
		return o;
	}

	/** A name like "f1", "escape" or "key.keyboard.f1" (26.3 keys are SDL scancodes). */
	static InputConstants.Key resolveKey(String name) {
		String n = name.startsWith("key.") ? name : "key.keyboard." + name.toLowerCase();
		InputConstants.Key k;
		try {
			k = InputConstants.getKey(n);
		} catch (RuntimeException e) {
			throw new IllegalArgumentException("unknown key " + name + " (names as in options.txt, e.g. f1, enter, escape, tab, a)");
		}
		if (k == null || k == InputConstants.UNKNOWN) throw new IllegalArgumentException("unknown key " + name);
		return k;
	}

	static void sendKey(InputConstants.Key k, int action) {
		Minecraft mc = Minecraft.getInstance();
		int sc = k.getValue();
		// Screens read the SDL keycode (shortcutKey), key mappings the scancode.
		int keycode = org.lwjgl.sdl.SDLKeyboard.SDL_GetKeyFromScancode(sc, (short) 0, true);
		mc.keyboardHandler.keyPress(mc.getWindow().handle(), action, new KeyEvent(sc, keycode, 0));
	}

	/** action: press (down and up), down, up, or hold for ms. */
	static JsonObject key(JsonObject req) throws Exception {
		InputConstants.Key k = resolveKey(str(req, "key"));
		String action = req.has("action") ? str(req, "action") : "press";
		switch (action) {
			case "press" -> onClient(() -> {
				sendKey(k, InputConstants.PRESS);
				sendKey(k, InputConstants.RELEASE);
				return null;
			});
			case "down" -> onClient(() -> {
				sendKey(k, InputConstants.PRESS);
				return null;
			});
			case "up" -> onClient(() -> {
				sendKey(k, InputConstants.RELEASE);
				return null;
			});
			case "hold" -> {
				long ms = req.has("ms") ? req.get("ms").getAsLong() : 500;
				onClient(() -> {
					sendKey(k, InputConstants.PRESS);
					return null;
				});
				Thread.sleep(ms);
				onClient(() -> {
					sendKey(k, InputConstants.RELEASE);
					return null;
				});
			}
			default -> throw new IllegalArgumentException("action is press, down, up or hold");
		}
		JsonObject o = ok();
		o.addProperty("key", k.getName());
		return o;
	}

	/** Presses the open screen's widget whose label starts with the given text (case ignored). */
	static JsonObject button(String label) {
		var screen = Minecraft.getInstance().gui.screen();
		if (screen == null) return error("no screen open");
		java.util.List<String> seen = new java.util.ArrayList<>();
		var w = findWidget(screen.children(), label.toLowerCase(), seen);
		if (w == null) {
			JsonObject e = error("no widget labelled '" + label + "'");
			e.addProperty("widgets", String.join(" | ", seen));
			return e;
		}
		var ev = new net.minecraft.client.input.MouseButtonEvent(w.getX() + w.getWidth() / 2.0, w.getY() + w.getHeight() / 2.0,
				new net.minecraft.client.input.MouseButtonInfo(0, 0));
		w.onClick(ev, false);
		JsonObject o = ok();
		o.addProperty("pressed", w.getMessage().getString());
		return o;
	}

	static net.minecraft.client.gui.components.AbstractWidget findWidget(
			java.util.List<? extends net.minecraft.client.gui.components.events.GuiEventListener> children, String label, java.util.List<String> seen) {
		for (var c : children) {
			if (c instanceof net.minecraft.client.gui.components.AbstractWidget w) {
				String m = w.getMessage().getString();
				seen.add(m);
				if (w.isActive() && m.toLowerCase().startsWith(label)) return w;
			}
			if (c instanceof net.minecraft.client.gui.components.events.ContainerEventHandler ch) {
				var r = findWidget(ch.children(), label, seen);
				if (r != null) return r;
			}
		}
		return null;
	}

	/** A real mouse click through the input handler, at GUI-scaled coordinates (status gives the
	 * GUI size; a screenshot scaled to it shows where). Reaches Replay Mod's own GUI layers too. */
	static JsonObject click(double gx, double gy, int button) {
		Minecraft mc = Minecraft.getInstance();
		var w = mc.getWindow();
		double x = gx * w.getScreenWidth() / w.getGuiScaledWidth();
		double y = gy * w.getScreenHeight() / w.getGuiScaledHeight();
		var info = new net.minecraft.client.input.MouseButtonInfo(button, 0);
		mc.mouseHandler.onMove(w.handle(), x, y, 0, 0);
		mc.mouseHandler.onButton(w.handle(), info, InputConstants.PRESS);
		mc.mouseHandler.onButton(w.handle(), info, InputConstants.RELEASE);
		JsonObject o = ok();
		o.addProperty("x", mc.mouseHandler.xpos());
		o.addProperty("y", mc.mouseHandler.ypos());
		return o;
	}

	static JsonObject type(String text) throws Exception {
		return onClient(() -> {
			Minecraft mc = Minecraft.getInstance();
			long w = mc.getWindow().handle();
			text.codePoints().forEach(cp -> mc.keyboardHandler.charTyped(w, new CharacterEvent(cp)));
			return ok();
		});
	}

	/** An OptionInstance getter of Options (fov, gamma, renderDistance, ...) or a public field
	 * (pauseOnLostFocus, smoothCamera, ...); the value is parsed as the option's current type. */
	@SuppressWarnings({"unchecked", "rawtypes"})
	static JsonObject option(String name, JsonElement value) {
		Options opts = Minecraft.getInstance().options;
		JsonObject o = ok();
		try {
			Method m = Options.class.getMethod(name);
			if (OptionInstance.class.isAssignableFrom(m.getReturnType())) {
				OptionInstance inst = (OptionInstance) m.invoke(opts);
				if (value != null && !value.isJsonNull()) inst.set(parse(inst.get(), value));
				opts.save();
				o.addProperty("value", String.valueOf(inst.get()));
				return o;
			}
		} catch (NoSuchMethodException ignored) {
		} catch (ReflectiveOperationException e) {
			return error(e.toString());
		}
		try {
			Field f = Options.class.getField(name);
			if (value != null && !value.isJsonNull()) f.set(opts, parse(f.get(opts), value));
			opts.save();
			o.addProperty("value", String.valueOf(f.get(opts)));
			return o;
		} catch (NoSuchFieldException e) {
			return error("no option " + name);
		} catch (ReflectiveOperationException e) {
			return error(e.toString());
		}
	}

	@SuppressWarnings({"unchecked", "rawtypes"})
	static Object parse(Object current, JsonElement v) {
		if (current instanceof Boolean) return v.getAsBoolean();
		if (current instanceof Integer) return v.getAsInt();
		if (current instanceof Double) return v.getAsDouble();
		if (current instanceof Float) return v.getAsFloat();
		if (current instanceof Enum e) return Enum.valueOf((Class) e.getDeclaringClass(), v.getAsString().toUpperCase());
		if (current instanceof String) return v.getAsString();
		throw new IllegalArgumentException("can't set an option of type " + current.getClass().getName());
	}

	static JsonObject hud(Boolean hidden) {
		var hud = Minecraft.getInstance().gui.hud;
		if (hidden == null || hidden != hud.isHidden()) hud.toggle();
		JsonObject o = ok();
		o.addProperty("hidden", hud.isHidden());
		return o;
	}

	static JsonObject closeScreen() {
		Minecraft mc = Minecraft.getInstance();
		JsonObject o = ok();
		o.addProperty("closed", mc.gui.screen() == null ? (String) null : mc.gui.screen().getClass().getName());
		if (mc.gui.screen() != null) mc.gui.screen().onClose();
		return o;
	}

	static JsonObject connect(String address) {
		Minecraft mc = Minecraft.getInstance();
		if (mc.level != null) return error("already in a world; disconnect first");
		// Replay Mod names and starts a recording only when the connection has a server entry.
		ServerData data = new ServerData(address, address, ServerData.Type.OTHER);
		ConnectScreen.startConnecting(new TitleScreen(), mc, ServerAddress.parseString(address), data, false, null);
		JsonObject o = ok();
		o.addProperty("address", address);
		return o;
	}

	static JsonObject command(String command) {
		Minecraft mc = Minecraft.getInstance();
		if (mc.player == null) return error("not in a world");
		String c = command.startsWith("/") ? command.substring(1) : command;
		mc.player.connection.sendCommand(c);
		return ok();
	}

	static JsonObject pose(JsonObject req) {
		double x = num(req, "x"), y = num(req, "y"), z = num(req, "z");
		float yaw = (float) num(req, "yaw"), pitch = (float) num(req, "pitch");
		if (REPLAY_MOD && Replay.inReplay()) {
			Replay.pose(x, y, z, yaw, pitch);
			JsonObject o = ok();
			o.addProperty("camera", "replay");
			return o;
		}
		Minecraft mc = Minecraft.getInstance();
		if (mc.player == null) return error("not in a world");
		mc.player.snapTo(x, y, z, yaw, pitch);
		mc.player.setYHeadRot(yaw);
		JsonObject o = ok();
		o.addProperty("camera", "player");
		return o;
	}
}
