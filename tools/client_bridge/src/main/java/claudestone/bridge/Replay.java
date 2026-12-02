package claudestone.bridge;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.replaymod.core.ReplayMod;
import com.replaymod.editor.gui.MarkerProcessor;
import com.replaymod.recording.ReplayModRecording;
import com.replaymod.recording.gui.GuiRecordingControls;
import com.replaymod.recording.handler.ConnectionEventHandler;
import com.replaymod.recording.packet.PacketListener;
import com.replaymod.render.RenderSettings;
import com.replaymod.render.rendering.VideoRenderer;
import com.replaymod.replay.ReplayHandler;
import com.replaymod.replay.ReplayModReplay;
import com.replaymod.replay.camera.CameraEntity;
import com.replaymod.replaystudio.pathing.path.Path;
import com.replaymod.replaystudio.pathing.path.Timeline;
import com.replaymod.simplepathing.ReplayModSimplePathing;
import com.replaymod.simplepathing.SPTimeline;

import java.io.File;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.nio.file.Files;
import java.util.Comparator;

/** Replay Mod through its classes. Only loaded when Replay Mod is. */
final class Replay {
	private Replay() {
	}

	private static volatile VideoRenderer renderer;
	private static volatile String renderState = "idle"; // idle, starting, rendering, done, failed
	private static volatile String renderError;
	private static volatile String renderOutput;
	private static volatile JsonObject firstCamera; // the path's first keyframe

	static boolean rendering() {
		String s = renderState;
		return s.equals("starting") || s.equals("rendering");
	}

	/** The rename dialog after a recording waits for a click; the bridge keeps Replay Mod's names. */
	static void noRenameDialog() {
		var reg = ReplayMod.instance.getSettingsRegistry();
		if (reg.get(com.replaymod.recording.Setting.RENAME_DIALOG)) {
			reg.set(com.replaymod.recording.Setting.RENAME_DIALOG, false);
			reg.save();
		}
	}

	static boolean inReplay() {
		return ReplayModReplay.instance.getReplayHandler() != null;
	}

	static JsonObject run(String cmd, JsonObject req) throws Exception {
		switch (cmd) {
			case "record_start":
				return Commands.onClient(() -> recordToggle(true));
			case "record_stop":
				return Commands.onClient(() -> recordToggle(false));
			case "replay_list":
				return list();
			case "replay_open":
				return Commands.onClient(() -> open(req.has("path") ? req.get("path").getAsString() : null));
			case "replay_close":
				return Commands.onClient(() -> {
					ReplayHandler h = ReplayModReplay.instance.getReplayHandler();
					if (h == null) return Commands.error("no replay open");
					try {
						h.endReplay();
					} catch (Exception e) {
						return Commands.error(e.toString());
					}
					return Commands.ok();
				});
			case "keyframes":
				return Commands.onClient(() -> keyframes(req));
			case "render":
				return render(req);
			case "render_cancel": {
				VideoRenderer r = renderer;
				if (r != null) r.cancel();
				return Commands.ok();
			}
			default:
				return null;
		}
	}

	static void addStatus(JsonObject o) {
		PacketListener pl = ReplayModRecording.instance.getConnectionEventHandler().getPacketListener();
		o.addProperty("recording_attached", pl != null);
		GuiRecordingControls c = controls();
		if (c != null) {
			o.addProperty("recording", !c.isStopped() && !c.isPaused());
			o.addProperty("recorded_ms", pl.getCurrentDuration());
		}
		ReplayHandler h = ReplayModReplay.instance.getReplayHandler();
		o.addProperty("replay_open", h != null);
		if (h != null) {
			o.addProperty("replay_duration_ms", h.getReplayDuration());
			o.addProperty("replay_time_ms", h.getReplaySender().currentTimeStamp());
		}
	}

	private static GuiRecordingControls controls() {
		try {
			ConnectionEventHandler ceh = ReplayModRecording.instance.getConnectionEventHandler();
			Field f = ConnectionEventHandler.class.getDeclaredField("guiControls");
			f.setAccessible(true);
			return (GuiRecordingControls) f.get(ceh);
		} catch (ReflectiveOperationException e) {
			return null;
		}
	}

	/** What the start/stop button in the pause menu does (GuiRecordingControls), with its private
	 * state set by reflection. The file itself is written when the connection closes. */
	private static JsonObject recordToggle(boolean start) {
		GuiRecordingControls c = controls();
		PacketListener pl = ReplayModRecording.instance.getConnectionEventHandler().getPacketListener();
		if (c == null || pl == null) return Commands.error("no recording attached (join a server first; Replay Mod attaches one on join)");
		try {
			Field paused = GuiRecordingControls.class.getDeclaredField("paused");
			Field stopped = GuiRecordingControls.class.getDeclaredField("stopped");
			paused.setAccessible(true);
			stopped.setAccessible(true);
			boolean isStopped = stopped.getBoolean(c);
			if (start == !isStopped) {
				JsonObject o = Commands.ok();
				o.addProperty("unchanged", true);
				return o;
			}
			if (isStopped) {
				paused.setBoolean(c, false);
				pl.addMarker(MarkerProcessor.MARKER_NAME_END_CUT);
			} else {
				int ts = (int) pl.getCurrentDuration();
				if (!paused.getBoolean(c)) pl.addMarker(MarkerProcessor.MARKER_NAME_START_CUT, ts);
				pl.addMarker(MarkerProcessor.MARKER_NAME_SPLIT, ts + 1);
			}
			stopped.setBoolean(c, !isStopped);
			Method update = GuiRecordingControls.class.getDeclaredMethod("updateState");
			update.setAccessible(true);
			update.invoke(c);
		} catch (ReflectiveOperationException e) {
			return Commands.error(e.toString());
		}
		JsonObject o = Commands.ok();
		o.addProperty("recording", start);
		return o;
	}

	private static File[] replays() throws Exception {
		File dir = ReplayMod.instance.folders.getReplayFolder().toFile();
		File[] files = dir.listFiles((d, n) -> n.endsWith(".mcpr"));
		if (files == null) files = new File[0];
		java.util.Arrays.sort(files, Comparator.comparingLong(File::lastModified));
		return files;
	}

	private static JsonObject list() throws Exception {
		JsonObject o = Commands.ok();
		o.addProperty("folder", ReplayMod.instance.folders.getReplayFolder().toString());
		JsonArray a = new JsonArray();
		for (File f : replays()) a.add(f.getAbsolutePath());
		o.add("replays", a);
		return o;
	}

	/** Opens the given .mcpr, or the newest in the replay folder. */
	private static JsonObject open(String path) {
		try {
			File f;
			if (path == null) {
				File[] all = replays();
				if (all.length == 0) return Commands.error("no replays");
				f = all[all.length - 1];
			} else {
				f = new File(path);
			}
			if (!f.isFile()) return Commands.error("no file " + f);
			ReplayModReplay.instance.startReplay(f);
			JsonObject o = Commands.ok();
			o.addProperty("path", f.getAbsolutePath());
			return o;
		} catch (Exception e) {
			return Commands.error(e.toString());
		}
	}

	static void pose(double x, double y, double z, float yaw, float pitch) {
		CameraEntity cam = ReplayModReplay.instance.getReplayHandler().getCameraEntity();
		cam.setCameraPosition(x, y, z);
		cam.setCameraRotation(yaw, pitch, 0f);
	}

	/**
	 * Replaces the current timeline. {"camera": [{"t": ms, "x","y","z","yaw","pitch","roll"?}...],
	 * "time": [{"t": ms, "replay": ms}...]}: t is video time, replay is the replay's own time.
	 * Without "time", the replay runs at real speed from "start" (ms, default the current time)
	 * over the camera path's length.
	 */
	private static JsonObject keyframes(JsonObject req) {
		ReplayHandler h = ReplayModReplay.instance.getReplayHandler();
		if (h == null) return Commands.error("no replay open");
		ReplayModSimplePathing sp = ReplayModSimplePathing.instance;
		sp.clearCurrentTimeline();
		SPTimeline tl = sp.getCurrentTimeline();
		JsonArray cam = req.getAsJsonArray("camera");
		if (cam == null || cam.size() < 2) return Commands.error("need at least two camera keyframes");
		long last = 0;
		firstCamera = cam.get(0).getAsJsonObject();
		for (JsonElement e : cam) {
			JsonObject k = e.getAsJsonObject();
			long t = k.get("t").getAsLong();
			last = Math.max(last, t);
			tl.addPositionKeyframe(t, k.get("x").getAsDouble(), k.get("y").getAsDouble(), k.get("z").getAsDouble(),
					k.get("yaw").getAsFloat(), k.get("pitch").getAsFloat(), k.has("roll") ? k.get("roll").getAsFloat() : 0f, -1);
		}
		JsonArray time = req.getAsJsonArray("time");
		if (time == null) {
			int start = req.has("start") ? req.get("start").getAsInt() : h.getReplaySender().currentTimeStamp();
			tl.addTimeKeyframe(0, start);
			tl.addTimeKeyframe(last, start + (int) last);
		} else {
			for (JsonElement e : time) {
				JsonObject k = e.getAsJsonObject();
				tl.addTimeKeyframe(k.get("t").getAsLong(), k.get("replay").getAsInt());
			}
		}
		tl.getTimeline().getPaths().forEach(Path::updateAll);
		JsonObject o = Commands.ok();
		o.addProperty("camera_keyframes", tl.getPositionPath().getKeyframes().size());
		o.addProperty("time_keyframes", tl.getTimePath().getKeyframes().size());
		o.addProperty("length_ms", last);
		return o;
	}

	/** {"output": path.mp4, "width": 1920, "height": 1080, "fps": 60, "bitrate": bits/s, "ffmpeg": path}. */
	private static JsonObject render(JsonObject req) throws Exception {
		if (rendering()) return Commands.error("already rendering");
		if (!inReplay()) return Commands.error("no replay open");
		File out = new File(Commands.str(req, "output")).getAbsoluteFile();
		int w = req.has("width") ? req.get("width").getAsInt() : 1920;
		int hgt = req.has("height") ? req.get("height").getAsInt() : 1080;
		int fps = req.has("fps") ? req.get("fps").getAsInt() : 60;
		int bitrate = req.has("bitrate") ? req.get("bitrate").getAsInt() : 20_000_000;
		String ffmpeg = req.has("ffmpeg") ? req.get("ffmpeg").getAsString() : "";
		RenderSettings.EncodingPreset preset = RenderSettings.EncodingPreset.MP4_CUSTOM;
		RenderSettings settings = new RenderSettings(RenderSettings.RenderMethod.DEFAULT, preset, w, hgt, fps, bitrate, out,
				false, false, false, false, false, null, 360, 180, false, false, false,
				RenderSettings.AntiAliasing.NONE, ffmpeg, preset.getValue(), false);
		ReplayMod.instance.getSettingsRegistry().set(com.replaymod.render.Setting.SKIP_POST_RENDER_GUI, true);
		Files.createDirectories(out.toPath().getParent());
		renderState = "starting";
		renderError = null;
		renderOutput = out.getPath();
		ReplayMod.instance.runLaterWithoutLock(() -> {
			try {
				SPTimeline sp = ReplayModSimplePathing.instance.getCurrentTimeline();
				Timeline tl = sp.getTimeline();
				tl.getPaths().forEach(Path::updateAll);
				// Otherwise the first frames show the camera where it stood, path preview and all.
				JsonObject k = firstCamera;
				if (k != null) pose(k.get("x").getAsDouble(), k.get("y").getAsDouble(), k.get("z").getAsDouble(),
						k.get("yaw").getAsFloat(), k.get("pitch").getAsFloat());
				VideoRenderer r = new VideoRenderer(settings, ReplayModReplay.instance.getReplayHandler(), tl);
				renderer = r;
				renderState = "rendering";
				boolean finished = r.renderVideo();
				renderState = finished && !r.hasFailed() ? "done" : "failed";
				if (!finished) renderError = "cancelled";
			} catch (Throwable t) {
				Bridge.LOG.error("render failed", t);
				renderState = "failed";
				renderError = t.toString();
			}
		});
		JsonObject o = Commands.ok();
		o.addProperty("output", out.getPath());
		return o;
	}

	static JsonObject renderStatus() {
		JsonObject o = Commands.ok();
		o.addProperty("state", renderState);
		VideoRenderer r = renderer;
		if (r != null) {
			o.addProperty("frames_done", r.getFramesDone());
			o.addProperty("frames_total", r.getTotalFrames());
		}
		if (renderOutput != null) o.addProperty("output", renderOutput);
		if (renderError != null) o.addProperty("error", renderError);
		return o;
	}
}
