// Render the film.
//   node render.cjs [--fmt h|v] [--dpr 2] [--cut] [--out dir] [--name file] [--vo dir] [--subs]
// --fmt v lays it out at 1080x1920; --dpr 2 renders at twice the size (3840x2160 for h); --cut renders the ~30 s
// cutdown (window.FILM.CUT); --vo names the folder prep_vo.py wrote the narration wavs to; --subs also writes a copy
// with the narration burned in as subtitles. Frames are captured in parallel workers, each piping PNGs into its
// own ffmpeg; the chunks are joined and the sound (audio.py) is muxed in.
const { chromium } = require("playwright");
const { pathToFileURL } = require("node:url");
const { spawn, execFileSync } = require("node:child_process");
const path = require("node:path");
const fs = require("node:fs");

const arg = (k, d) => { const i = process.argv.indexOf("--" + k); return i < 0 ? d : process.argv[i + 1]; };
const has = (k) => process.argv.includes("--" + k);
const FMT = arg("fmt", "h"), DPR = +arg("dpr", 1), CUTDOWN = has("cut");
const OUT = path.resolve(arg("out", path.join(__dirname, "out")));
const VODIR = path.resolve(arg("vo", path.join(OUT, "vo")));
const NAME = arg("name", `qedra-film-${FMT === "v" ? "9x16" : "16x9"}${CUTDOWN ? "-30s" : ""}${DPR > 1 ? "-4k" : ""}`);
const FPS = 60, WORKERS = +(process.env.WORKERS || 4);
const VW = FMT === "v" ? 1080 : 1920, VH = FMT === "v" ? 1920 : 1080;
// at 4K each encoder keeps a short lookahead and few threads, so that 3 workers fit in 16 GB
const ENC = ["-c:v", "libx264", "-preset", DPR > 1 ? "medium" : "slow", ...(DPR > 1 ? ["-threads", "3", "-x264-params", "rc-lookahead=20"] : []), "-tune", "animation", "-crf", DPR > 1 ? "16" : "14", "-pix_fmt", "yuv420p",
  "-profile:v", "high", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"];
const tmp = path.join(OUT, `tmp-${NAME}`);
fs.mkdirSync(tmp, { recursive: true });

async function open() {
  const b = await chromium.launch({ args: ["--font-render-hinting=none", "--force-color-profile=srgb"] });
  const p = await b.newPage({ viewport: { width: VW, height: VH }, deviceScaleFactor: DPR });
  p.on("pageerror", (e) => { console.error("pageerror:", e.message); process.exit(1); });
  await p.goto(pathToFileURL(path.join(__dirname, "index.html")).href + (FMT === "v" ? "?fmt=v" : ""));
  await p.waitForFunction(() => window.READY);
  return { b, p };
}

// output time -> film time
function mapper(cut) {
  if (!cut) return (t) => t;
  return (t) => {
    let o = 0;
    for (const [a, b] of cut) { if (t < o + (b - a)) return a + (t - o); o += b - a; }
    const b = cut[cut.length - 1][1];
    return b - 1e-3;
  };
}
// film-time events -> output time, for the cutdown
function remap(cut, F) {
  const segs = []; let o = 0;
  for (const [a, b] of cut) { segs.push({ a, b, o }); o += b - a; }
  const at = (t, pad = 0) => { const s = segs.find((s) => t >= s.a - pad && t < s.b); return s ? s.o + t - s.a : null; };
  const cues = F.CUES.map((c) => ({ ...c, t: at(c.t, 0.35) })).filter((c) => c.t !== null);
  const bed = [];
  for (const r of F.BED) for (const s of segs) {
    const a = Math.max(r.a, s.a), b = Math.min(r.b, s.b);
    if (b - a > 0.05) bed.push({ ...r, a: s.o + a - s.a, b: s.o + b - s.a });
  }
  const vo = F.VO_CUT.filter((v) => segs.some((s) => v.t >= s.a && v.t + v.dur <= s.b + 0.05)).map((v) => ({ ...v, t: at(v.t) }));
  return { end: o, cues, bed, vo };
}

async function worker(k, from, to, map) {
  const { b, p } = await open();
  const file = path.join(tmp, `chunk${k}.mp4`);
  const ff = spawn("ffmpeg", ["-v", "error", "-y", "-f", "image2pipe", "-framerate", String(FPS), "-c:v", "png", "-i", "-", ...ENC, file], { stdio: ["pipe", "inherit", "inherit"] });
  const done = new Promise((res, rej) => ff.on("close", (c) => (c ? rej(new Error(`ffmpeg ${k} exit ${c}`)) : res())));
  for (let f = from; f < to; f++) {
    await p.evaluate((t) => window.FILM.renderAt(t), map(f / FPS));
    const png = await p.screenshot({ type: "png" });
    if (!ff.stdin.write(png)) await new Promise((r) => ff.stdin.once("drain", r));
    if ((f - from) % 600 === 0) console.log(`worker ${k}: frame ${f} / ${to}`);
  }
  ff.stdin.end();
  await done;
  await b.close();
  return file;
}

(async () => {
  const { b, p } = await open();
  const F = await p.evaluate(() => { const { renderAt, ...rest } = window.FILM; return JSON.parse(JSON.stringify(rest)); });
  await b.close();
  const tl = CUTDOWN ? remap(F.CUT, F) : { end: F.END, cues: F.CUES, bed: F.BED, vo: F.VO };
  tl.vodir = VODIR;
  const missing = tl.vo.filter((v) => v.missing).map((v) => v.id);
  if (missing.length) console.warn("narration not generated yet:", missing.join(", "));
  fs.writeFileSync(path.join(OUT, `${NAME}.timeline.json`), JSON.stringify(tl, null, 1));
  if (has("dry")) { // timeline, sound and subtitles only
    execFileSync("python3", [path.join(__dirname, "audio.py"), path.join(OUT, `${NAME}.timeline.json`), path.join(OUT, `${NAME}.wav`)], { stdio: "inherit" });
    execFileSync("python3", [path.join(__dirname, "subs.py"), path.join(OUT, `${NAME}.timeline.json`), path.join(OUT, NAME), FMT], { stdio: "inherit" });
    return;
  }
  const map = mapper(CUTDOWN ? F.CUT : null);
  const total = Math.round(tl.end * FPS), per = Math.ceil(total / WORKERS), t0 = Date.now();
  const files = await Promise.all([...Array(WORKERS)].map((_, k) => worker(k, k * per, Math.min(total, (k + 1) * per), map)));
  console.log(`frames: ${total} in ${((Date.now() - t0) / 1000).toFixed(0)} s`);
  fs.writeFileSync(path.join(tmp, "chunks.txt"), files.map((f) => `file '${f}'`).join("\n"));
  const wav = path.join(tmp, "sound.wav");
  execFileSync("python3", [path.join(__dirname, "audio.py"), path.join(OUT, `${NAME}.timeline.json`), wav], { stdio: "inherit" });
  const mp4 = path.join(OUT, `${NAME}.mp4`);
  execFileSync("ffmpeg", ["-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", path.join(tmp, "chunks.txt"), "-i", wav,
    "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "320k", "-ar", "48000", "-shortest", "-movflags", "+faststart", mp4], { stdio: "inherit" });
  console.log("wrote", mp4);
  execFileSync("python3", [path.join(__dirname, "subs.py"), path.join(OUT, `${NAME}.timeline.json`), path.join(OUT, NAME), FMT], { stdio: "inherit" });
  if (has("subs")) {
    const sub = path.join(OUT, `${NAME}-subtitled.mp4`);
    execFileSync("ffmpeg", ["-v", "error", "-y", "-i", mp4, "-vf", `ass=${path.join(OUT, NAME)}.ass:fontsdir=${path.join(__dirname, "fonts")}`,
      ...ENC, "-c:a", "copy", "-movflags", "+faststart", sub], { stdio: "inherit" });
    console.log("wrote", sub);
  }
  fs.rmSync(tmp, { recursive: true, force: true });
})();
