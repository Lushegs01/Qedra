// Render single frames for checking: node stills.cjs <out dir> 3.5 11.8 ...
const { chromium } = require("playwright");
const { pathToFileURL } = require("node:url");
const path = require("node:path");
const fs = require("node:fs");
(async () => {
  const [dir, ...times] = process.argv.slice(2);
  fs.mkdirSync(dir, { recursive: true });
  const b = await chromium.launch({ args: ["--font-render-hinting=none"] });
  const p = await b.newPage({ viewport: { width: 1920, height: 1080 } });
  p.on("console", (m) => console.log("console:", m.text()));
  p.on("pageerror", (e) => console.log("pageerror:", e.message));
  await p.goto(pathToFileURL(path.join(__dirname, "index.html")).href);
  await p.waitForFunction(() => window.READY);
  for (const t of times) {
    await p.evaluate((t) => window.FILM.renderAt(t), +t);
    await p.screenshot({ path: `${dir}/t${(+t).toFixed(2).padStart(6, "0")}.png` });
  }
  await b.close();
})();
