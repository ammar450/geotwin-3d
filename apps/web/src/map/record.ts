/** Records a canvas as a video, with the credits its data require written into every frame. */

export const videoType = (): string | null =>
  typeof MediaRecorder === "undefined" ? null : (["video/mp4;codecs=avc1.640028", "video/mp4", "video/webm;codecs=vp9", "video/webm"].find((t) => MediaRecorder.isTypeSupported(t)) ?? null);

export const LONGEST = 120;

export interface Recording {
  /** Draws the current frame. Call it right after the 3D view was drawn. */
  frame: () => void;
  stop: () => Promise<Blob>;
}

export function record(source: HTMLCanvasElement, credits: string[], type: string): Recording {
  // Encoders want even sizes. Full HD is the most that integrated graphics encode without falling behind.
  const k = Math.min(1, 1920 / source.width, 1080 / source.height);
  const out = document.createElement("canvas");
  out.width = Math.floor((source.width * k) / 2) * 2;
  out.height = Math.floor((source.height * k) / 2) * 2;
  const g = out.getContext("2d", { alpha: false })!;
  const text = credits.join(" | ");
  const size = Math.max(11, Math.round(out.width / 130));
  const frame = () => {
    g.drawImage(source, 0, 0, out.width, out.height);
    if (!text) return;
    g.font = `${size}px sans-serif`;
    const width = Math.min(g.measureText(text).width + size, out.width);
    g.fillStyle = "rgba(255,255,255,0.8)";
    g.fillRect(out.width - width, out.height - size * 1.7, width, size * 1.7);
    g.fillStyle = "#1c2628";
    g.fillText(text, out.width - width + size / 2, out.height - size * 0.55, out.width - size);
  };
  frame();
  const stream = out.captureStream(30);
  const recorder = new MediaRecorder(stream, { mimeType: type, videoBitsPerSecond: 12_000_000 });
  const parts: Blob[] = [];
  let begun = () => {};
  const first = new Promise<void>((ok) => (begun = ok));
  recorder.ondataavailable = (e) => {
    if (!e.data.size) return;
    parts.push(e.data);
    begun();
  };
  const done = new Promise<Blob>((ok, no) => {
    recorder.onstop = () => (parts.length ? ok(new Blob(parts, { type: type.split(";")[0] })) : no(new Error("The browser recorded nothing")));
    recorder.onerror = () => no(new Error("The browser stopped the recording"));
  });
  // Reported by `stop`. Without this line a failure in between would count as unhandled.
  done.catch(() => undefined);
  recorder.start(1000);
  return {
    frame,
    stop: async () => {
      // A slow computer may still be setting up its encoder. Stopping then would give an empty file.
      if (!parts.length) await Promise.race([first, done.catch(() => undefined), new Promise((r) => setTimeout(r, 15_000))]);
      if (recorder.state !== "inactive") recorder.stop();
      return done.finally(() => stream.getTracks().forEach((t) => t.stop()));
    },
  };
}
