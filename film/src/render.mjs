// Render a time range of the film to a video file by piping raw frames into ffmpeg.
//   node src/render.mjs --w 1920 --h 1080 --scale 2 --from 0 --to 75 --out out/x.mp4 [--captions] [--notext] [--url URL]
import { spawn } from "node:child_process";
import { loadAssets, makeRenderer } from "./film.mjs";

const a = Object.fromEntries(process.argv.slice(2).join(" ").split("--").filter(Boolean).map((s) => {
  const [k, ...v] = s.trim().split(" ");
  return [k, v.length ? v.join(" ") : true];
}));
const W = +a.w, H = +a.h, sc = +(a.scale ?? 1), fps = 24;
const f0 = Math.round(+a.from * fps), f1 = Math.round(+a.to * fps);
await loadAssets();
const r = makeRenderer(W, H, sc, { captions: !!a.captions, notext: !!a.notext, url: a.url });
const pw = Math.round(W * sc), ph = Math.round(H * sc);
const ff = spawn("ffmpeg", ["-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", `${pw}x${ph}`, "-r", String(fps),
  "-i", "-", "-c:v", "libx264", "-preset", a.preset ?? "medium", "-crf", a.crf ?? "14", "-pix_fmt", "yuv420p",
  "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-threads", a.threads ?? "2", a.out], { stdio: ["pipe", "inherit", "inherit"] });
const t0 = Date.now();
for (let f = f0; f < f1; f++) {
  const c = r.frame(f / fps);
  const ok = ff.stdin.write(c.data());
  if (!ok) await new Promise((res) => ff.stdin.once("drain", res));
  if ((f - f0) % 48 === 0) process.stderr.write(`[${a.out}] frame ${f - f0}/${f1 - f0} ${((Date.now() - t0) / (f - f0 + 1)).toFixed(0)} ms/f\n`);
}
ff.stdin.end();
await new Promise((res) => ff.on("close", res));
process.stderr.write(`[${a.out}] done in ${((Date.now() - t0) / 1000).toFixed(0)} s\n`);
