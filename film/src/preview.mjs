// node src/preview.mjs <out_dir> <W> <H> <scale> t1 t2 ...   -> PNG stills
import fs from "node:fs";
import { loadAssets, makeRenderer } from "./film.mjs";
const [out, W, H, sc, ...ts] = process.argv.slice(2);
await loadAssets();
const r = makeRenderer(+W, +H, +sc, { captions: process.env.CAPTIONS === "1", notext: process.env.NOTEXT === "1" });
fs.mkdirSync(out, { recursive: true });
for (const t of ts) {
  const c = r.frame(+t);
  fs.writeFileSync(`${out}/t${(+t).toFixed(2).padStart(6, "0")}.png`, await c.encode("png"));
}
