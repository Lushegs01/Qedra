// Render the film: node render.cjs [out dir]. Frames are captured in parallel workers, each piping PNGs into
// its own ffmpeg; the chunks are joined and the sound design (audio.py) is muxed in.
const { chromium } = require("playwright");
const { pathToFileURL } = require("node:url");
const { spawn, execFileSync } = require("node:child_process");
const path = require("node:path");
const fs = require("node:fs");
const OUT = path.resolve(process.argv[2] || path.join(__dirname, "out"));
const FPS = 60, WORKERS = +(process.env.WORKERS || 4);
const ENC = ["-c:v", "libx264", "-preset", "slow", "-tune", "animation", "-crf", "14", "-pix_fmt", "yuv420p",
  "-profile:v", "high", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"];
fs.mkdirSync(OUT, { recursive: true });

async function open() {
  const b = await chromium.launch({ args: ["--font-render-hinting=none", "--force-color-profile=srgb"] });
  const p = await b.newPage({ viewport: { width: 1920, height: 1080 } });
  p.on("pageerror", (e) => { console.error("pageerror:", e.message); process.exit(1); });
  await p.goto(pathToFileURL(path.join(__dirname, "index.html")).href);
  await p.waitForFunction(() => window.READY);
  return { b, p };
}

async function worker(k, from, to) {
  const { b, p } = await open();
  const file = path.join(OUT, `chunk${k}.mp4`);
  const ff = spawn("ffmpeg", ["-v", "error", "-y", "-f", "image2pipe", "-framerate", String(FPS), "-c:v", "png", "-i", "-", ...ENC, file], { stdio: ["pipe", "inherit", "inherit"] });
  const done = new Promise((res, rej) => ff.on("close", (c) => (c ? rej(new Error(`ffmpeg ${k} exit ${c}`)) : res())));
  for (let f = from; f < to; f++) {
    await p.evaluate((t) => window.FILM.renderAt(t), f / FPS);
    const png = await p.screenshot({ type: "png" });
    if (!ff.stdin.write(png)) await new Promise((r) => ff.stdin.once("drain", r));
    if ((f - from) % 300 === 0) console.log(`worker ${k}: frame ${f} / ${to}`);
  }
  ff.stdin.end();
  await done;
  await b.close();
  return file;
}

(async () => {
  const { b, p } = await open();
  const { END, CUES } = await p.evaluate(() => ({ END: window.FILM.END, CUES: window.FILM.CUES }));
  await b.close();
  fs.writeFileSync(path.join(OUT, "cues.json"), JSON.stringify({ end: END, cues: CUES }, null, 1));
  const total = Math.round(END * FPS), per = Math.ceil(total / WORKERS), t0 = Date.now();
  const files = await Promise.all([...Array(WORKERS)].map((_, k) => worker(k, k * per, Math.min(total, (k + 1) * per))));
  console.log(`frames: ${total} in ${((Date.now() - t0) / 1000).toFixed(0)} s`);
  fs.writeFileSync(path.join(OUT, "chunks.txt"), files.map((f) => `file '${f}'`).join("\n"));
  execFileSync("python3", [path.join(__dirname, "audio.py"), path.join(OUT, "cues.json"), path.join(OUT, "sound.wav")], { stdio: "inherit" });
  execFileSync("ffmpeg", ["-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", path.join(OUT, "chunks.txt"), "-i", path.join(OUT, "sound.wav"),
    "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-shortest", "-movflags", "+faststart",
    path.join(OUT, "qedra-launch-16x9.mp4")], { stdio: "inherit" });
  console.log("wrote", path.join(OUT, "qedra-launch-16x9.mp4"));
})();
