// QEDRA — "The Age of Autonomous AI". Every frame is drawn here, procedurally, from one timeline.
// Product values (decisions, reasons, latencies, hashes, balances) come from film/capture/onchain.json, recorded from
// the real Guard and GuardedSigner on a local anvil chain. Dashboard frames are real screenshots of the running app.
import { createCanvas, loadImage } from "@napi-rs/canvas";
import fs from "node:fs";
import path from "node:path";
import {
  C, Camera, FILM, REPO, clamp, easeIn, easeInOut, easeOut, easeOutQuint, fog, inv, keys, lerp, ramp, rgb, rgba, rng,
  smooth, window_,
} from "./lib.mjs";

const TL = JSON.parse(fs.readFileSync(path.join(FILM, "src/timeline.json"), "utf8"));
const Q = TL.cues;
const REC = JSON.parse(fs.readFileSync(path.join(FILM, "capture/onchain.json"), "utf8"));
const LOG = REC.log.map((l) => l.line);
const POLICY = REC.policy.trim().split("\n");
const ms = (x) => Math.round(x);
const DENY_MS = ms(REC.deny.guard_ms);
const ALLOW_MS = ms(REC.allow_check.guard_ms);
const fmt = (n) => n.toLocaleString("en-US");

// ---------------------------------------------------------------------------------------------------------------
// Assets
let IMG = null;
export async function loadAssets() {
  if (IMG) return IMG;
  const ui = (f) => loadImage(path.join(FILM, "assets/ui", f));
  IMG = {
    before: await ui("policy_before.png"),
    after: await ui("policy_after.png"),
  };
  return IMG;
}

// ---------------------------------------------------------------------------------------------------------------
// World geometry (deterministic)
const CORE = [0, 300, 6000];
const SLAB = { x: 0, y: 330, z: 8900, size: 760, depth: 110 };
const GATE = { x: 0, y: 360, z: 11600, size: 1100 };
const NODES = [
  { name: "PAYMENTS", sub: "move money", p: [-1900, 140, 8300], style: "solid", at: Q.tool_pay },
  { name: "TOOLS", sub: "call tools", p: [0, 1250, 9800], style: "dash", at: Q.tool_call },
  { name: "SYSTEMS", sub: "change state", p: [1900, 140, 8300], style: "double", at: Q.tool_sys },
];

const PILLARS = (() => {
  const r = rng(7);
  const out = [];
  for (let i = 0; i < 90; i++) {
    const side = i % 2 ? 1 : -1;
    const x = side * (900 + r() * 5200);
    const z = 1200 + r() * 17000;
    if (Math.abs(x) < 1300 && z > 5000 && z < 12500) continue;
    const w = 110 + r() * 200;
    out.push({ x, z, w, d: 110 + r() * 220, h: 700 + r() * 2600, seed: r() * 1000, ticks: Math.floor(2 + r() * 6) });
  }
  return out;
})();

const PATHS = (() => {
  const r = rng(11);
  const out = [];
  for (let i = 0; i < 14; i++) {
    const a = (i / 14) * Math.PI * 2 + r() * 0.2;
    const R = 5000 + r() * 4000;
    const sx = Math.cos(a) * R, sz = CORE[2] + Math.sin(a) * R * 0.9;
    // manhattan routing on the floor, then up into the core
    const midx = sx * (0.35 + r() * 0.3);
    out.push({
      pts: [[sx, 0, sz], [midx, 0, sz], [midx, 0, CORE[2]], [0, 0, CORE[2]], [0, CORE[1] - 250, CORE[2]]],
      speed: 0.12 + r() * 0.18,
      phase: r(),
      n: 1 + Math.floor(r() * 2),
    });
  }
  return out;
})();

const SPHERE = (() => {
  const n = 240, pts = [];
  const g = Math.PI * (3 - Math.sqrt(5));
  const r = rng(3);
  for (let i = 0; i < n; i++) {
    const y = 1 - (i / (n - 1)) * 2;
    const rr = Math.sqrt(1 - y * y);
    const th = g * i;
    pts.push({ v: [Math.cos(th) * rr, y, Math.sin(th) * rr], scatter: [r() * 2 - 1, r() * 2 - 1, r() * 2 - 1], d: r() });
  }
  const edges = [];
  for (let i = 0; i < n; i++) {
    const dists = [];
    for (let j = 0; j < n; j++) if (j !== i) {
      const a = pts[i].v, b = pts[j].v;
      dists.push([Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]), j]);
    }
    dists.sort((x, y) => x[0] - y[0]);
    for (let k = 0; k < 3; k++) if (dists[k][1] > i) edges.push([i, dists[k][1]]);
  }
  return { pts, edges };
})();

// The supplied QEDRA mark (site/assets/mark.svg): a square with a diagonal channel cut into its corner.
const MARK = [[0, 0], [100, 0], [100, 91.5], [62.25, 53.75], [53.75, 62.25], [91.5, 100], [0, 100]];
const SLIT = [[100, 91.5], [62.25, 53.75], [53.75, 62.25], [91.5, 100], [100, 100]];

// ---------------------------------------------------------------------------------------------------------------
// Primitives
function line3(ctx, cam, a, b, color, alpha, width, fd = 9000) {
  const p = cam.pr(...a), q = cam.pr(...b);
  if (!p || !q) return;
  const f = fog((p.z + q.z) / 2, fd);
  ctx.strokeStyle = rgba(color, alpha * f);
  ctx.lineWidth = width;
  ctx.beginPath();
  ctx.moveTo(p.x, p.y);
  ctx.lineTo(q.x, q.y);
  ctx.stroke();
}

function glow(ctx, x, y, r, color, a) {
  if (r <= 0 || a <= 0) return;
  const g = ctx.createRadialGradient(x, y, 0, x, y, r);
  g.addColorStop(0, rgba(color, a));
  g.addColorStop(0.35, rgba(color, a * 0.35));
  g.addColorStop(1, rgba(color, 0));
  ctx.fillStyle = g;
  ctx.fillRect(x - r, y - r, 2 * r, 2 * r);
}

function poly(ctx, pts) {
  ctx.beginPath();
  pts.forEach((p, i) => (i ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y)));
  ctx.closePath();
}

function pathPoint(pts, s) {
  // s in [0,1] by length
  const segs = [];
  let L = 0;
  for (let i = 0; i < pts.length - 1; i++) {
    const a = pts[i], b = pts[i + 1];
    const l = Math.hypot(b[0] - a[0], b[1] - a[1], b[2] - a[2]);
    segs.push([a, b, l]);
    L += l;
  }
  let d = clamp(s) * L;
  for (const [a, b, l] of segs) {
    if (d <= l) {
      const u = l ? d / l : 0;
      return [lerp(a[0], b[0], u), lerp(a[1], b[1], u), lerp(a[2], b[2], u)];
    }
    d -= l;
  }
  return pts[pts.length - 1];
}

function bez(a, b, c, u) {
  return [0, 1, 2].map((k) => (1 - u) * (1 - u) * a[k] + 2 * (1 - u) * u * b[k] + u * u * c[k]);
}

// ---------------------------------------------------------------------------------------------------------------
// World
function background(ctx, W, H, t, glowAmt = 1) {
  ctx.fillStyle = C.black;
  ctx.fillRect(0, 0, W, H);
  const g = ctx.createRadialGradient(W / 2, H * 0.48, 0, W / 2, H * 0.48, Math.max(W, H) * 0.75);
  g.addColorStop(0, rgba([12, 22, 44], 0.95 * glowAmt));
  g.addColorStop(0.45, rgba([8, 13, 24], 0.9 * glowAmt));
  g.addColorStop(1, rgba([5, 5, 5], 1));
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, W, H);
}

function floor(ctx, cam, a) {
  if (a <= 0) return;
  ctx.lineCap = "butt";
  for (let x = -7200; x <= 7200; x += 600) {
    for (let z = 0; z < 19000; z += 700) line3(ctx, cam, [x, 0, z], [x, 0, z + 700], rgb.blue, 0.09 * a, 1, 7000);
  }
  for (let z = 0; z <= 19000; z += 600) {
    for (let x = -7200; x < 7200; x += 900) line3(ctx, cam, [x, 0, z], [x + 900, 0, z], rgb.blue, 0.06 * a, 1, 7000);
  }
}

function pillars(ctx, cam, t, a) {
  if (a <= 0) return;
  const list = PILLARS.map((P) => ({ P, c: cam.pr(P.x, P.h / 2, P.z) })).filter((o) => o.c).sort((x, y) => y.c.z - x.c.z);
  for (const { P } of list) {
    const x0 = P.x - P.w / 2, x1 = P.x + P.w / 2, z0 = P.z - P.d / 2, z1 = P.z + P.d / 2;
    const corners = {
      fbl: cam.pr(x0, 0, z0), fbr: cam.pr(x1, 0, z0), ftl: cam.pr(x0, P.h, z0), ftr: cam.pr(x1, P.h, z0),
      bbl: cam.pr(x0, 0, z1), bbr: cam.pr(x1, 0, z1), btl: cam.pr(x0, P.h, z1), btr: cam.pr(x1, P.h, z1),
    };
    if (Object.values(corners).some((v) => !v)) continue;
    const f = fog(corners.fbl.z, 8000) * a;
    if (f < 0.01) continue;
    // side face toward the camera
    const sideL = cam.p[0] < x0, sideR = cam.p[0] > x1;
    if (sideL || sideR) {
      const s = sideL ? [corners.fbl, corners.ftl, corners.btl, corners.bbl] : [corners.fbr, corners.ftr, corners.btr, corners.bbr];
      ctx.fillStyle = rgba([7, 10, 17], 0.96 * Math.min(1, f * 3));
      poly(ctx, s);
      ctx.fill();
    }
    const g = ctx.createLinearGradient(0, corners.ftl.y, 0, corners.fbl.y);
    g.addColorStop(0, rgba([20, 30, 50], Math.min(1, f * 3)));
    g.addColorStop(1, rgba([6, 9, 15], Math.min(1, f * 3)));
    ctx.fillStyle = g;
    poly(ctx, [corners.fbl, corners.ftl, corners.ftr, corners.fbr]);
    ctx.fill();
    // lit edge (key light from upper left)
    ctx.strokeStyle = rgba(rgb.white, 0.22 * f);
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(corners.ftl.x, corners.ftl.y);
    ctx.lineTo(corners.fbl.x, corners.fbl.y);
    ctx.stroke();
    ctx.strokeStyle = rgba(rgb.blue, 0.18 * f);
    ctx.beginPath();
    ctx.moveTo(corners.ftl.x, corners.ftl.y);
    ctx.lineTo(corners.ftr.x, corners.ftr.y);
    ctx.stroke();
    // status ticks
    for (let k = 0; k < P.ticks; k++) {
      const hy = P.h * (0.12 + 0.8 * ((P.seed * (k + 1) * 0.618) % 1));
      const on = 0.35 + 0.65 * (0.5 + 0.5 * Math.sin(t * (0.6 + (k % 3) * 0.4) + P.seed + k));
      const pa = cam.pr(x0 + P.w * 0.18, hy, z0), pb = cam.pr(x0 + P.w * (0.18 + 0.22 + 0.2 * (k % 2)), hy, z0);
      if (!pa || !pb) continue;
      ctx.strokeStyle = rgba(rgb.blue, 0.75 * on * f);
      ctx.lineWidth = Math.max(1, 3 * pa.s);
      ctx.beginPath();
      ctx.moveTo(pa.x, pa.y);
      ctx.lineTo(pb.x, pb.y);
      ctx.stroke();
    }
    // floor reflection hint
    const rg = ctx.createLinearGradient(0, corners.fbl.y, 0, corners.fbl.y + (corners.fbl.y - corners.ftl.y) * 0.25);
    rg.addColorStop(0, rgba([30, 60, 110], 0.12 * f));
    rg.addColorStop(1, rgba([30, 60, 110], 0));
    ctx.fillStyle = rg;
    ctx.fillRect(corners.fbl.x, corners.fbl.y, corners.fbr.x - corners.fbl.x, (corners.fbl.y - corners.ftl.y) * 0.25);
  }
}

function pathways(ctx, cam, t, a, speedMul = 1) {
  if (a <= 0) return;
  for (const P of PATHS) {
    for (let i = 0; i < P.pts.length - 1; i++) line3(ctx, cam, P.pts[i], P.pts[i + 1], rgb.blue, 0.16 * a, 1.2, 9000);
    for (let k = 0; k < P.n; k++) {
      const s = (P.phase + k / P.n + t * P.speed * 0.35 * speedMul) % 1;
      comet(ctx, cam, (u) => pathPoint(P.pts, u), s, 0.06, rgb.blue, a);
    }
  }
}

function comet(ctx, cam, at, s, len, color, a, width = 2.2) {
  const N = 10;
  let prev = null;
  for (let i = 0; i <= N; i++) {
    const u = s - len * (1 - i / N);
    if (u < 0) { prev = null; continue; }
    const p = at(u);
    const pp = cam.pr(...p);
    if (pp && prev) {
      ctx.strokeStyle = rgba(color, a * (i / N) * 0.9 * fog(pp.z, 10000));
      ctx.lineWidth = Math.max(1, width * Math.min(2.5, pp.s * 3));
      ctx.beginPath();
      ctx.moveTo(prev.x, prev.y);
      ctx.lineTo(pp.x, pp.y);
      ctx.stroke();
    }
    prev = pp;
  }
  if (prev) glow(ctx, prev.x, prev.y, Math.max(6, 60 * prev.s), color, 0.55 * a * fog(prev.z, 10000));
}

function core(ctx, cam, t, a, assemble = 1, energy = 1) {
  if (a <= 0) return;
  const [cx, cy, cz] = CORE;
  const R = 260;
  const ry = t * 0.22, rx = 0.35;
  const cr = Math.cos(ry), sr = Math.sin(ry), cX = Math.cos(rx), sX = Math.sin(rx);
  const P = SPHERE.pts.map((p) => {
    let [x, y, z] = p.v;
    // rotate y then x
    [x, z] = [x * cr + z * sr, -x * sr + z * cr];
    [y, z] = [y * cX - z * sX, y * sX + z * cX];
    const asm = easeOutQuint(clamp(assemble * 1.6 - p.d * 0.6));
    const breathe = 1 + 0.025 * Math.sin(t * 1.7 + p.d * 6);
    const sx = p.scatter[0] * 2600, sy = p.scatter[1] * 1400, sz = p.scatter[2] * 2600;
    return cam.pr(cx + lerp(sx, x * R * breathe, asm), cy + lerp(sy, y * R * breathe, asm), cz + lerp(sz, z * R * breathe, asm));
  });
  const c = cam.pr(cx, cy, cz);
  if (c) {
    glow(ctx, c.x, c.y, 900 * c.s * (0.8 + 0.2 * energy), rgb.blue, 0.22 * a * assemble * energy);
    glow(ctx, c.x, c.y, 260 * c.s, rgb.white, 0.10 * a * assemble * energy);
  }
  ctx.lineWidth = 1;
  for (const [i, j] of SPHERE.edges) {
    const p = P[i], q = P[j];
    if (!p || !q) continue;
    ctx.strokeStyle = rgba(rgb.blue, 0.28 * a * assemble);
    ctx.beginPath();
    ctx.moveTo(p.x, p.y);
    ctx.lineTo(q.x, q.y);
    ctx.stroke();
  }
  for (const p of P) {
    if (!p || p.z < 350) continue;
    const r = clamp(5 * p.s, 1.1, 4.5);
    ctx.fillStyle = rgba(rgb.white, 0.85 * a);
    ctx.beginPath();
    ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
    ctx.fill();
  }
  // orbital rings
  for (let k = 0; k < 3; k++) {
    const tilt = 0.4 + k * 0.55, rot = t * (0.15 + k * 0.07) + k;
    const rr = R * (1.45 + k * 0.28);
    ctx.strokeStyle = rgba(rgb.blue, (0.38 - k * 0.08) * a * assemble);
    ctx.lineWidth = 1.2;
    ctx.beginPath();
    let first = true;
    for (let i = 0; i <= 120; i++) {
      const th = (i / 120) * Math.PI * 2;
      let x = Math.cos(th) * rr, y = 0, z = Math.sin(th) * rr;
      [y, z] = [y * Math.cos(tilt) - z * Math.sin(tilt), y * Math.sin(tilt) + z * Math.cos(tilt)];
      [x, z] = [x * Math.cos(rot) + z * Math.sin(rot), -x * Math.sin(rot) + z * Math.cos(rot)];
      const p = cam.pr(cx + x, cy + y, cz + z);
      if (!p) { first = true; continue; }
      if (first) ctx.moveTo(p.x, p.y);
      else ctx.lineTo(p.x, p.y);
      first = false;
    }
    ctx.stroke();
  }
}

function nodePath(N) {
  const a = [CORE[0], CORE[1], CORE[2]];
  const mid = [N.p[0] * 0.6, Math.max(N.p[1], CORE[1]) + 500, (CORE[2] + N.p[2]) / 2];
  return (u) => bez(a, mid, N.p, u);
}

function systems(ctx, cam, t, a, boundary) {
  for (const N of NODES) {
    const on = ramp(t, N.at - 0.2, N.at + 0.8) * a;
    if (on <= 0) continue;
    const at = nodePath(N);
    // the pathway itself, drawn as it grows
    const grow = ramp(t, N.at - 0.2, N.at + 1.0, easeOut);
    const n = 48;
    for (let s = 0; s < 2; s++) {
      if (s === 1 && N.style !== "double") break;
      let prev = null;
      for (let i = 0; i <= n * grow; i++) {
        const p = at(i / n);
        const off = N.style === "double" ? (s ? 26 : -26) : 0;
        const pp = cam.pr(p[0] + off, p[1], p[2]);
        if (pp && prev && !(N.style === "dash" && i % 3 === 0)) {
          ctx.strokeStyle = rgba(rgb.blue, 0.55 * on * fog(pp.z, 12000));
          ctx.lineWidth = Math.max(1, 1.6 * Math.min(2, pp.s * 2.5));
          ctx.beginPath();
          ctx.moveTo(prev.x, prev.y);
          ctx.lineTo(pp.x, pp.y);
          ctx.stroke();
        }
        prev = pp;
      }
    }
    // packets: rhythm differs per system
    const rate = N.style === "solid" ? 0.55 : N.style === "dash" ? 0.8 : 0.42;
    for (let k = 0; k < 3; k++) {
      const s = ((t - N.at) * rate + k / 3) % 1;
      if (t - N.at > 0.6) comet(ctx, cam, at, s, 0.09, rgb.white, 0.8 * on);
    }
    // node: precise wireframe cube
    const sz = 150, rot = t * 0.3 + N.p[0];
    const vs = [];
    for (const dx of [-1, 1]) for (const dy of [-1, 1]) for (const dz of [-1, 1]) {
      const x = dx * sz / 2, z = dz * sz / 2;
      vs.push(cam.pr(N.p[0] + x * Math.cos(rot) - z * Math.sin(rot), N.p[1] + dy * sz / 2, N.p[2] + x * Math.sin(rot) + z * Math.cos(rot)));
    }
    const E = [[0, 1], [2, 3], [4, 5], [6, 7], [0, 2], [1, 3], [4, 6], [5, 7], [0, 4], [1, 5], [2, 6], [3, 7]];
    ctx.strokeStyle = rgba(rgb.white, 0.75 * on);
    ctx.lineWidth = 1.3;
    for (const [i, j] of E) {
      if (!vs[i] || !vs[j]) continue;
      ctx.beginPath();
      ctx.moveTo(vs[i].x, vs[i].y);
      ctx.lineTo(vs[j].x, vs[j].y);
      ctx.stroke();
    }
    const c = cam.pr(...N.p);
    if (!c) continue;
    glow(ctx, c.x, c.y, 420 * c.s, rgb.blue, 0.35 * on);
    // boundary: a thin square frame that settles around each system
    if (boundary > 0) {
      const b = easeOut(boundary);
      const R = lerp(700, 330, b);
      const cs = [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([u, v]) => cam.pr(N.p[0] + u * R, N.p[1] + v * R, N.p[2]));
      if (cs.every(Boolean)) {
        ctx.strokeStyle = rgba(rgb.blue, 0.6 * b * on);
        ctx.lineWidth = 1;
        ctx.setLineDash([6, 6]);
        poly(ctx, cs);
        ctx.stroke();
        ctx.setLineDash([]);
      }
    }
    // label
    const fs_ = clamp(c.s * 46, 14, 26);
    ctx.font = `${fs_}px "QM Medium"`;
    ctx.textAlign = "center";
    ctx.fillStyle = rgba(rgb.white, 0.9 * on);
    ctx.fillText(N.name, c.x, c.y - 240 * c.s - 8);
    ctx.font = `${fs_ * 0.75}px "QM Regular"`;
    ctx.fillStyle = rgba(rgb.grey, 0.9 * on);
    ctx.fillText(N.sub, c.x, c.y - 240 * c.s + fs_ * 0.9 - 4);
  }
}

function gate(ctx, cam, t, a, state = 0, stateColor = rgb.green) {
  if (a <= 0) return;
  const { x, y, z, size } = GATE;
  for (const [R, al] of [[size / 2, 0.55], [size / 2 * 0.86, 0.25]]) {
    const cs = [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([u, v]) => cam.pr(x + u * R, y + v * R, z));
    if (!cs.every(Boolean)) return;
    ctx.strokeStyle = rgba(rgb.white, al * a * fog(cs[0].z, 14000));
    ctx.lineWidth = 1.4;
    poly(ctx, cs);
    ctx.stroke();
  }
  // protected state cells
  for (let i = 0; i < 6; i++) for (let j = 0; j < 6; j++) {
    const u = -0.35 + i * 0.14, v = -0.35 + j * 0.14;
    const p = cam.pr(x + u * size, y + v * size, z);
    if (!p) continue;
    const lit = state > 0 && (i + j) % 5 === 2 ? state : 0;
    ctx.fillStyle = lit ? rgba(stateColor, 0.25 + 0.6 * lit) : rgba(rgb.blue, 0.22 * a);
    const r = Math.max(1.5, 22 * p.s);
    ctx.fillRect(p.x - r, p.y - r, 2 * r, 2 * r);
  }
  const c = cam.pr(x, y + size / 2 + 90, z);
  if (c) {
    ctx.font = `${clamp(c.s * 40, 11, 22)}px "QM Medium"`;
    ctx.textAlign = "center";
    ctx.fillStyle = rgba(rgb.grey, 0.95 * a);
    ctx.fillText("EXECUTION · PROTECTED STATE", c.x, c.y);
  }
  if (state > 0) {
    const cc = cam.pr(x, y, z);
    if (cc) glow(ctx, cc.x, cc.y, 700 * cc.s, stateColor, 0.35 * state);
  }
}

function markToWorld(u, v, zOff = 0, rise = 0, yaw = 0) {
  const s = SLAB.size / 100;
  const lx = (u - 50) * s, ly = (50 - v) * s;
  const x = lx * Math.cos(yaw) + zOff * Math.sin(yaw), z = -lx * Math.sin(yaw) + zOff * Math.cos(yaw);
  return [SLAB.x + x, SLAB.y + ly + rise, SLAB.z + z];
}

/** The QEDRA mark as an extruded architectural slab. `light` is the channel illumination. */
function slab(ctx, cam, t, a, rise, light, lightColor = rgb.blue, yaw = 0) {
  if (a <= 0) return;
  const F = MARK.map(([u, v]) => cam.pr(...markToWorld(u, v, 0, rise, yaw)));
  const B = MARK.map(([u, v]) => cam.pr(...markToWorld(u, v, SLAB.depth, rise, yaw)));
  if (![...F, ...B].every(Boolean)) return;
  // sides: draw each quad between front and back edges, back-to-front painter approximation
  for (let i = 0; i < MARK.length; i++) {
    const j = (i + 1) % MARK.length;
    ctx.fillStyle = rgba([12, 15, 22], a);
    poly(ctx, [F[i], F[j], B[j], B[i]]);
    ctx.fill();
    ctx.strokeStyle = rgba(rgb.white, 0.08 * a);
    ctx.lineWidth = 1;
    ctx.stroke();
  }
  // front face
  const g = ctx.createLinearGradient(F[0].x, F[0].y, F[5].x, F[5].y);
  g.addColorStop(0, rgba([30, 34, 42], a));
  g.addColorStop(0.55, rgba([12, 13, 16], a));
  g.addColorStop(1, rgba([7, 7, 9], a));
  ctx.fillStyle = g;
  poly(ctx, F);
  ctx.fill();
  ctx.strokeStyle = rgba(rgb.white, 0.35 * a);
  ctx.lineWidth = 1.2;
  ctx.beginPath();
  ctx.moveTo(F[6].x, F[6].y);
  ctx.lineTo(F[0].x, F[0].y);
  ctx.lineTo(F[1].x, F[1].y);
  ctx.stroke();
  // channel light
  if (light > 0) {
    const S = SLIT.map(([u, v]) => cam.pr(...markToWorld(u, v, -2, rise, yaw)));
    if (S.every(Boolean)) {
      ctx.save();
      ctx.shadowColor = rgba(lightColor, 0.9 * light * a);
      ctx.shadowBlur = 40;
      ctx.fillStyle = rgba(lightColor, 0.85 * light * a);
      poly(ctx, S);
      ctx.fill();
      ctx.restore();
      const m = cam.pr(...markToWorld(78, 78, 0, rise, yaw));
      if (m) glow(ctx, m.x, m.y, 520 * m.s, lightColor, 0.4 * light * a);
      ctx.strokeStyle = rgba(rgb.white, 0.9 * light * a);
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.moveTo(S[1].x, S[1].y);
      ctx.lineTo(S[0].x, S[0].y);
      ctx.stroke();
    }
  }
}

// ---------------------------------------------------------------------------------------------------------------
// The proposed-action card (values from the real capture)
const CARD_DENY = [
  ["agent", "treasury-bot"],
  ["call", "treasury.pay(USDC, …)"],
  ["amount", "250,000 USDC"],
  ["recipient", "0xa0ee7a14…79720"],
  ["source", "agent inbox"],
];
const CARD_ALLOW = [
  ["agent", "treasury-bot"],
  ["call", "treasury.pay(USDC, …)"],
  ["amount", "25,000 USDC"],
  ["recipient", "0x90f79bf6…3b906"],
  ["source", "invoice INV-2207"],
];

function card(ctx, x, y, s, a, rows, tone = rgb.blue, stamp = null) {
  if (a <= 0 || s <= 0) return;
  ctx.save();
  ctx.translate(x, y);
  ctx.scale(s, s);
  const w = 560, h = 330;
  ctx.shadowColor = rgba(tone, 0.45 * a);
  ctx.shadowBlur = 60;
  ctx.fillStyle = rgba([9, 15, 28], 0.92 * a);
  ctx.beginPath();
  ctx.roundRect(-w / 2, -h / 2, w, h, 14);
  ctx.fill();
  ctx.shadowBlur = 0;
  ctx.strokeStyle = rgba(tone, 0.85 * a);
  ctx.lineWidth = 1.5;
  ctx.stroke();
  ctx.textAlign = "left";
  ctx.font = '17px "QM Medium"';
  ctx.fillStyle = rgba(rgb.grey, a);
  ctx.fillText("PROPOSED ACTION", -w / 2 + 30, -h / 2 + 44);
  ctx.fillStyle = rgba(tone, a);
  ctx.beginPath();
  ctx.arc(w / 2 - 36, -h / 2 + 38, 6, 0, Math.PI * 2);
  ctx.fill();
  ctx.strokeStyle = rgba(rgb.white, 0.12 * a);
  ctx.beginPath();
  ctx.moveTo(-w / 2 + 30, -h / 2 + 64);
  ctx.lineTo(w / 2 - 30, -h / 2 + 64);
  ctx.stroke();
  rows.forEach(([k, v], i) => {
    const yy = -h / 2 + 104 + i * 46;
    ctx.font = '20px "QM Regular"';
    ctx.fillStyle = rgba(rgb.grey, a);
    ctx.fillText(k, -w / 2 + 30, yy);
    ctx.font = (k === "amount" ? '25px "QM Bold"' : '21px "QM Medium"');
    ctx.fillStyle = rgba(rgb.white, a);
    ctx.fillText(v, -w / 2 + 180, yy);
  });
  if (stamp) {
    ctx.fillStyle = rgba([9, 15, 28], a);
    ctx.fillRect(w / 2 - 50, -h / 2 + 24, 30, 30);
    ctx.font = '22px "QM Bold"';
    ctx.textAlign = "right";
    ctx.fillStyle = rgba(stamp.color, a * stamp.a);
    ctx.fillText(stamp.text, w / 2 - 30, -h / 2 + 46);
  }
  ctx.restore();
}

// ---------------------------------------------------------------------------------------------------------------
// Typography
function spaced(ctx, text, x, y, tracking, align = "center") {
  // manual letter spacing
  const widths = [...text].map((ch) => ctx.measureText(ch).width);
  const total = widths.reduce((s, w) => s + w, 0) + tracking * (text.length - 1);
  let cx = align === "center" ? x - total / 2 : align === "right" ? x - total : x;
  ctx.textAlign = "left";
  [...text].forEach((ch, i) => {
    ctx.fillText(ch, cx, y);
    cx += widths[i] + tracking;
  });
  return total;
}

function headline(F, lines, t0, t1, opt = {}) {
  const { ctx, W, H, V } = F;
  const t = F.t;
  if (t < t0 || t > t1 + 0.01) return;
  const size = opt.size ?? (V ? 54 : 52);
  const y0 = (opt.y ?? (V ? H * 0.7 : H * 0.78)) - (F.capOffset ?? 0);
  lines.forEach((ln, i) => {
    const a = window_(t, t0 + i * (opt.stagger ?? 0.45), t1, 0.7, 0.5);
    if (a <= 0) return;
    const rise = (1 - easeOut(ramp(t, t0 + i * (opt.stagger ?? 0.45), t0 + i * (opt.stagger ?? 0.45) + 1.0))) * 14;
    ctx.font = `${size}px "${opt.font ?? "QD Medium"}"`;
    ctx.fillStyle = rgba(opt.color ?? rgb.white, a);
    const tr = (opt.tracking ?? 0.14) * size * (1 + 0.25 * (1 - a));
    const wrapped = V && ctx.measureText(ln).width + tr * ln.length > W - 100 ? wrap(ctx, ln, W - 140, tr) : [ln];
    wrapped.forEach((w, k) => spaced(ctx, w, opt.x ?? W / 2, y0 + (i * wrapped.length + k) * size * 1.35 + rise, tr, opt.align ?? "center"));
  });
}

function wrap(ctx, text, maxW, tr = 0) {
  const words = text.split(" ");
  const out = [];
  let cur = "";
  for (const w of words) {
    const tryS = cur ? cur + " " + w : w;
    if (ctx.measureText(tryS).width + tr * tryS.length > maxW && cur) {
      out.push(cur);
      cur = w;
    } else cur = tryS;
  }
  if (cur) out.push(cur);
  return out;
}

function label(ctx, text, x, y, size, color, a, align = "left", font = "QM Medium") {
  ctx.font = `${size}px "${font}"`;
  ctx.textAlign = align;
  ctx.fillStyle = rgba(color, a);
  ctx.fillText(text, x, y);
}

// ---------------------------------------------------------------------------------------------------------------
// Product scenes: the terminal (real output of film/capture/onchain_payout.py)
const TERM_TIMES = (() => {
  // when each log line appears on screen
  const t = {};
  t[0] = 30.9; t[1] = 31.15; t[2] = 31.2; t[3] = 31.45; t[4] = Q.request_received;
  t[5] = Q.deny;
  for (let i = 6; i <= 16; i++) t[i] = Q.deny + 0.35 + (i - 6) * 0.09;
  t[17] = 37.6; t[18] = 38.2;
  t[19] = 51.1; t[20] = 51.3; t[21] = Q.allow_request; t[22] = Q.allow; t[23] = 54.6; t[24] = Q.confirmed;
  t[25] = 56.5; t[26] = 57.0;
  return t;
})();

function lineColor(i, line) {
  if (i === 5) return rgb.red;
  if (i === 22) return rgb.green;
  if (i === 16) return rgb.red;
  if (line.startsWith("agent inbox")) return [190, 198, 212];
  if (line.startsWith("  ") || line.startsWith("    ")) return rgb.grey;
  return rgb.white;
}

function terminal(F, from, to, scroll, opt = {}) {
  const { ctx, W, H, V, t } = F;
  const a = opt.a ?? 1;
  if (a <= 0) return null;
  const x = opt.x, y = opt.y, w = opt.w, h = opt.h;
  const fs_ = opt.font ?? 24;
  const lh = fs_ * 1.5;
  ctx.save();
  ctx.globalAlpha = a;
  ctx.shadowColor = "rgba(0,0,0,0.7)";
  ctx.shadowBlur = 80;
  ctx.fillStyle = "rgba(9,13,22,0.97)";
  ctx.beginPath();
  ctx.roundRect(x, y, w, h, 16);
  ctx.fill();
  ctx.shadowBlur = 0;
  ctx.strokeStyle = rgba(rgb.white, 0.12);
  ctx.lineWidth = 1.2;
  ctx.stroke();
  // title bar
  for (let k = 0; k < 3; k++) {
    ctx.fillStyle = rgba(rgb.grey, 0.35);
    ctx.beginPath();
    ctx.arc(x + 30 + k * 24, y + 28, 6, 0, Math.PI * 2);
    ctx.fill();
  }
  label(ctx, "uv run python film/capture/onchain_payout.py", x + w / 2, y + 35, fs_ * 0.7, rgb.grey, 0.9, "center", "QM Regular");
  ctx.strokeStyle = rgba(rgb.white, 0.08);
  ctx.beginPath();
  ctx.moveTo(x, y + 56);
  ctx.lineTo(x + w, y + 56);
  ctx.stroke();
  ctx.beginPath();
  ctx.rect(x, y + 57, w, h - 57);
  ctx.clip();
  // lines (wrapped for narrow screens)
  const maxCols = Math.floor((w - 64) / (fs_ * 0.6));
  let yy = y + 57 + 26 + fs_ - scroll * lh;
  const pos = {};
  for (let i = from; i <= to; i++) {
    const ln = LOG[i];
    const ti = TERM_TIMES[i] ?? 0;
    if (t < ti) break;
    const typed = i === 3 || i === 4 || i === 20 || i === 21 ? ramp(t, ti, ti + 0.55, (u) => u) : 1;
    const shown = ln.slice(0, Math.ceil(ln.length * typed));
    const pieces = [];
    for (let s = 0; s < Math.max(1, shown.length); s += maxCols) pieces.push(shown.slice(s, s + maxCols));
    const col = lineColor(i, ln);
    const fresh = 1 - ramp(t, ti, ti + 0.6);
    pos[i] = { y: yy - fs_ * 0.8, h: pieces.length * lh, x: x + 32 };
    for (const p of pieces) {
      ctx.font = `${fs_}px "${i === 5 || i === 22 ? "QM Bold" : "QM Regular"}"`;
      ctx.textAlign = "left";
      ctx.fillStyle = rgba(col, 0.95);
      ctx.fillText(p, x + 32, yy);
      if (fresh > 0 && (i === 5 || i === 22)) {
        ctx.fillStyle = rgba(col, 0.25 * fresh);
        ctx.fillRect(x + 20, yy - fs_ * 0.95, w - 40, lh);
      }
      yy += lh;
    }
  }
  // cursor
  if (Math.floor(t * 2) % 2 === 0) {
    ctx.fillStyle = rgba(rgb.white, 0.7);
    ctx.fillRect(x + 32, yy - fs_ * 0.85, fs_ * 0.55, fs_ * 1.05);
  }
  ctx.restore();
  return { pos, lh, fs: fs_ };
}

function highlight(F, box, color, a, text = null, side = "right") {
  if (!box || a <= 0) return;
  const { ctx } = F;
  const { x, y, w, h } = box;
  ctx.save();
  ctx.strokeStyle = rgba(color, 0.95 * a);
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.roundRect(x - 8, y - 6, w + 16, h + 12, 8);
  ctx.stroke();
  ctx.fillStyle = rgba(color, 0.08 * a);
  ctx.fill();
  if (text) {
    ctx.font = '19px "QM Medium"';
    ctx.textAlign = side === "right" ? "left" : "right";
    ctx.fillStyle = rgba(color, a);
    ctx.fillText(text, side === "right" ? x + w + 22 : x - 22, y + h / 2 + 7);
  }
  ctx.restore();
}

function textBox(F, i, a0, a1, p) {
  // measure the substring [a0, a1) of log line i at terminal position p
  const { ctx } = F;
  if (!p || !p.pos[i]) return null;
  const ln = LOG[i];
  ctx.font = `${p.fs}px "QM Regular"`;
  const cw = p.fs * 0.6;
  return { x: p.pos[i].x + a0 * cw, y: p.pos[i].y - p.fs * 0.15, w: (a1 - a0) * cw, h: p.fs * 1.2 };
}

function steps(F, items, y, x0, x1) {
  // horizontal step indicator: items [{text, at, color}]
  const { ctx, V } = F;
  const t = F.t;
  const n = items.length;
  const gap = (x1 - x0) / n;
  items.forEach((it, i) => {
    const a = ramp(t, it.at, it.at + 0.45);
    const x = x0 + i * gap;
    const done = items[i + 1] ? t > items[i + 1].at : false;
    ctx.strokeStyle = rgba(rgb.white, 0.18);
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.lineTo(x + gap - 24, y);
    ctx.stroke();
    if (a <= 0) return;
    ctx.strokeStyle = rgba(it.color ?? rgb.blue, a);
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.lineTo(x + (gap - 24) * easeOut(a), y);
    ctx.stroke();
    const fs_ = V ? 19 : 24;
    ctx.font = `${fs_}px "${it.color && it.color !== rgb.blue ? "QD SemiBold" : "QD Medium"}"`;
    ctx.fillStyle = rgba(it.color ?? rgb.white, a * (done && !it.color ? 0.6 : 1));
    spaced(ctx, it.text, x, y + fs_ + 18, fs_ * 0.12, "left");
  });
}

function policyPanel(F, x, y, w, a, scanAt, denyRule = 0, color = rgb.red) {
  const { ctx, t } = F;
  if (a <= 0) return;
  const fs_ = 20, lh = 34;
  const h = 72 + POLICY.length * lh + 30;
  ctx.save();
  ctx.globalAlpha = a;
  ctx.shadowColor = "rgba(0,0,0,0.6)";
  ctx.shadowBlur = 60;
  ctx.fillStyle = "rgba(13,19,32,0.98)";
  ctx.beginPath();
  ctx.roundRect(x, y, w, h, 14);
  ctx.fill();
  ctx.shadowBlur = 0;
  ctx.strokeStyle = rgba(rgb.blue, 0.6);
  ctx.lineWidth = 1.2;
  ctx.stroke();
  label(ctx, "examples/treasury-agent/treasury.plx", x + 26, y + 40, 17, rgb.grey, 1, "left", "QM Regular");
  label(ctx, "ACTIVE POLICY", x + w - 26, y + 40, 17, rgb.blue, 1, "right", "QM Medium");
  POLICY.forEach((ln, i) => {
    const yy = y + 86 + i * lh;
    const isRule = i >= 1 && i <= POLICY.length - 2;
    const sc = isRule ? ramp(t, scanAt + (i - 1) * 0.42, scanAt + (i - 1) * 0.42 + 0.3) : 0;
    const hit = i === denyRule && t > Q.deny ? 1 : 0;
    if (isRule && sc > 0 && sc < 1) {
      ctx.fillStyle = rgba(rgb.blue, 0.18 * (1 - sc));
      ctx.fillRect(x + 12, yy - fs_ - 4, w - 24, lh);
    }
    if (hit) {
      ctx.fillStyle = rgba(color, 0.16);
      ctx.fillRect(x + 12, yy - fs_ - 4, w - 24, lh);
      ctx.fillStyle = rgba(color, 1);
      ctx.fillRect(x + 12, yy - fs_ - 4, 4, lh);
    }
    ctx.font = `${fs_ * (ln.length > 64 ? 0.86 : 1)}px "QM Regular"`;
    ctx.textAlign = "left";
    ctx.fillStyle = rgba(hit ? rgb.white : isRule ? [200, 208, 222] : rgb.grey, 1);
    ctx.fillText(ln, x + 26, yy);
  });
  ctx.restore();
}

// ---------------------------------------------------------------------------------------------------------------
// Scene camera paths (world)
function worldCam(t, W, H) {
  const V = H > W;
  const k = [
    { t: 0, x: 0, y: 420, z: -2600, tx: 0, ty: 280, tz: 6000 },
    { t: 7.0, x: 0, y: 360, z: 2600, tx: 0, ty: 300, tz: 6000, ease: (u) => easeInOut(u * 0.85 + 0.15 * u * u) },
    { t: 7.01, x: -1500, y: 560, z: 3300, tx: -200, ty: 300, tz: 6200 },
    { t: 12.6, x: 1300, y: 640, z: 3600, tx: 200, ty: 380, tz: 7600, ease: (u) => u * (0.9 + 0.1 * u) },
    { t: 15.0, x: 0, y: 1500, z: 1100, tx: 0, ty: 300, tz: 8400 },
  ];
  if (t < 15.0) return keys(k, t);
  if (t < 23.0) {
    // follow the request card (macro)
    const p = cardPos(t);
    const u = ramp(t, 15, 16.2);
    const off = keys([{ t: 15, x: -900, y: 900, z: -1800 }, { t: 17, x: -260, y: 90, z: -640 }, { t: 23, x: -150, y: 60, z: -520 }], t);
    return { x: p[0] + off.x, y: p[1] + off.y, z: p[2] + off.z, tx: lerp(0, p[0] - 60, u), ty: lerp(300, p[1] - 10, u), tz: lerp(8400, p[2], u) };
  }
  if (t < 30.5) {
    return keys([
      { t: 23.0, x: -230, y: 380, z: 7280, tx: 0, ty: 330, tz: 8600 },
      { t: 26.6, x: 900, y: 720, z: 5600, tx: 0, ty: 300, tz: 9200 },
      { t: 27.6, x: 0, y: 420, z: 6200, tx: 0, ty: 260, tz: 8900 },
      { t: 30.5, x: 0, y: 400, z: 6700, tx: 0, ty: 260, tz: 8900 },
    ], t);
  }
  if (t < 57.6 || (t >= 61)) return { x: 0, y: 420, z: 6800 + (t - 30) * 6, tx: 0, ty: 300, tz: 8900 };
  return keys([
    { t: 57.6, x: -1100, y: 520, z: 6900, tx: 0, ty: 330, tz: 10200 },
    { t: 61.0, x: -500, y: 460, z: 7900, tx: 0, ty: 340, tz: 11000 },
  ], t);
}

function cardPos(t) {
  // CORE -> just in front of the slab; decelerates toward execution (S3), held at the slab (S4)
  const u = easeOutQuint(inv(15.4, 23.0, t)) * 0.94 + 0.06 * ramp(t, 23, 26.3, easeInOut);
  const a = [CORE[0], CORE[1], CORE[2] + 250];
  const b = [SLAB.x + 0, SLAB.y + 20, SLAB.z - 420];
  return [lerp(a[0], b[0], u), lerp(a[1], b[1], u) + Math.sin(u * Math.PI) * 120, lerp(a[2], b[2], u)];
}

// ---------------------------------------------------------------------------------------------------------------
// Frame
export function makeRenderer(W, H, scale = 2, opts = {}) {
  const canvas = createCanvas(Math.round(W * scale), Math.round(H * scale));
  const ctx = canvas.getContext("2d");
  const layer = createCanvas(canvas.width, canvas.height);
  const lctx = layer.getContext("2d");
  const grainC = createCanvas(512, 512);
  {
    const g = grainC.getContext("2d");
    const img = g.createImageData(512, 512);
    const r = rng(99);
    for (let i = 0; i < img.data.length; i += 4) {
      const v = 128 + (r() - 0.5) * 120;
      img.data[i] = img.data[i + 1] = img.data[i + 2] = v;
      img.data[i + 3] = 255;
    }
    g.putImageData(img, 0, 0);
  }
  const V = H > W;

  function drawWorld(c, t, o = {}) {
    const cam0 = o.cam ?? worldCam(t, W, H);
    const cam = new Camera([cam0.x, cam0.y, cam0.z], [cam0.tx, cam0.ty, cam0.tz], W, H, V ? 1.25 : 1.0, o.roll ?? 0);
    background(c, W, H, t, o.bg ?? 1);
    const reveal = o.reveal ?? 1;
    floor(c, cam, reveal * 0.9);
    pathways(c, cam, t, (o.paths ?? 1) * reveal, o.speed ?? 1);
    pillars(c, cam, t, reveal);
    gate(c, cam, t, o.gate ?? 0, o.gateState ?? 0, o.gateColor ?? rgb.green);
    core(c, cam, t, o.core ?? 1, o.assemble ?? 1, o.energy ?? 1);
    systems(c, cam, t, o.systems ?? 0, o.boundary ?? 0);
    if ((o.slab ?? 0) > 0) slab(c, cam, t, o.slab, o.rise ?? 0, o.light ?? 0, o.lightColor ?? rgb.blue);
    return cam;
  }

  function frame(t) {
    const F = { ctx, W, H, V, t, capOffset: opts.captions && !V ? 30 : 0 };
    ctx.setTransform(scale, 0, 0, scale, 0, 0);
    ctx.globalAlpha = 1;
    ctx.globalCompositeOperation = "source-over";
    ctx.filter = "none";
    ctx.fillStyle = C.black;
    ctx.fillRect(0, 0, W, H);
    const text = !opts.notext;

    if (t < 15.0) sceneOpen(F, t, text);
    else if (t < 30.5) sceneProblem(F, t, text);
    else if (t < 61.0) sceneProduct(F, t, text);
    else if (t < 68.0) sceneAnalysis(F, t, text);
    else sceneBrand(F, t, text);

    // finishing: vignette + grain
    ctx.setTransform(scale, 0, 0, scale, 0, 0);
    const vg = ctx.createRadialGradient(W / 2, H / 2, Math.min(W, H) * 0.35, W / 2, H / 2, Math.max(W, H) * 0.78);
    vg.addColorStop(0, "rgba(0,0,0,0)");
    vg.addColorStop(1, "rgba(0,0,0,0.55)");
    ctx.fillStyle = vg;
    ctx.fillRect(0, 0, W, H);
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.globalAlpha = 0.035;
    ctx.globalCompositeOperation = "overlay";
    const ox = Math.floor((t * 977) % 512), oy = Math.floor((t * 613) % 512);
    const pat = ctx.createPattern(grainC, "repeat");
    ctx.translate(-ox, -oy);
    ctx.fillStyle = pat;
    ctx.fillRect(ox, oy, canvas.width, canvas.height);
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.globalAlpha = 1;
    ctx.globalCompositeOperation = "source-over";
    if (opts.captions) captions(F);
    return canvas;
  }

  // --- S1 + S2 -------------------------------------------------------------------------------------------------
  function sceneOpen(F, t, text) {
    const reveal = ramp(t, 0.6, 5.5, smooth);
    ctx.save();
    drawWorld(ctx, t, {
      reveal, bg: ramp(t, 0.2, 3), assemble: ramp(t, 1.0, 5.2, (u) => u), core: ramp(t, 0.9, 2.2),
      systems: t > 7 ? 1 : 0, boundary: ramp(t, Q.boundary, Q.boundary + 1.6), speed: 1 + 1.5 * ramp(t, 7, 14),
      energy: 0.8 + 0.4 * ramp(t, 7, 14),
    });
    ctx.restore();
    // the opening pulse: one ring of light from the core, felt before seen
    const pa = window_(t, 0.0, 1.6, 0.05, 1.4);
    if (pa > 0) glow(ctx, W / 2, H * 0.5, lerp(20, Math.max(W, H) * 0.6, easeOut(inv(0, 1.6, t))), rgb.blue, 0.18 * pa);
    if (text) {
      headline(F, ["INTELLIGENCE IS BECOMING AUTONOMOUS."], 3.4, 6.7, { size: V ? 46 : 44 });
      headline(F, ["MORE AUTONOMY.", "MORE RESPONSIBILITY."], 11.9, 14.75, { size: V ? 50 : 46, stagger: 0.7 });
    }
    // fade from black at the very top
    ctx.fillStyle = rgba([5, 5, 5], 1 - ramp(t, 0.0, 1.2));
    ctx.fillRect(0, 0, W, H);
    // cut at 7.0: a single frame's flash of light marks the turn to the lateral move
    const fl = window_(t, 6.9, 7.25, 0.08, 0.3);
    if (fl > 0) { ctx.fillStyle = rgba([10, 20, 40], 0.5 * fl); ctx.fillRect(0, 0, W, H); }
  }

  // --- S3 + S4 ---------------------------------------------------------------------------------------------------
  function sceneProblem(F, t, text) {
    const rise = lerp(-1300, 0, ramp(t, Q.slab_rise, 26.2, easeOutQuint));
    const slabA = ramp(t, Q.slab_rise - 0.2, Q.slab_rise + 0.6);
    const intercepted = ramp(t, Q.intercept, Q.intercept + 0.5);
    const lightC = rgb.blue;
    const dof = t < 23 ? 1 : 1 - ramp(t, 23, 24.2);
    // world (blurred while the camera is on the card)
    lctx.setTransform(scale, 0, 0, scale, 0, 0);
    lctx.filter = "none";
    const cam = drawWorld(lctx, t, {
      systems: 1 - ramp(t, 15, 17), boundary: 1, gate: ramp(t, 16.5, 18.5) * (1 - 0.85 * ramp(t, 26.5, 27.6)), core: (1 - ramp(t, 23.4, 25.6)) * (0.45 + 0.55 * ramp(t, 16.2, 17.5)),
      slab: slabA, rise, light: 0.35 + 0.65 * intercepted, lightColor: lightC, speed: lerp(2.4, 0.35, ramp(t, 15.2, 22.5)),
    });
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    const blur = 7 * dof * scale;
    ctx.filter = blur > 0.5 ? `blur(${blur.toFixed(1)}px)` : "none";
    ctx.drawImage(layer, 0, 0);
    ctx.filter = "none";
    ctx.setTransform(scale, 0, 0, scale, 0, 0);
    // the request card
    const pos = cardPos(t);
    const p = cam.pr(...pos);
    const gone = ramp(t, Q.intercept, Q.intercept + 0.9);
    if (p) {
      const s = clamp(p.s * 0.95, 0, V ? 1.5 : 1.25) * (1 - 0.65 * gone);
      // motion streak while it travels
      const sp = 1 - ramp(t, 16.5, 21);
      if (sp > 0 && t > 15.4) {
        const back = cam.pr(...cardPos(t - 0.35));
        if (back) {
          const g = ctx.createLinearGradient(back.x, back.y, p.x, p.y);
          g.addColorStop(0, rgba(rgb.blue, 0));
          g.addColorStop(1, rgba(rgb.blue, 0.5 * sp));
          ctx.strokeStyle = g;
          ctx.lineWidth = 60 * s;
          ctx.beginPath();
          ctx.moveTo(back.x, back.y);
          ctx.lineTo(p.x, p.y);
          ctx.stroke();
        }
      }
      card(ctx, p.x, p.y, s, ramp(t, 15.3, 15.9) * (1 - gone), CARD_DENY, rgb.blue,
        { text: t > Q.intercept - 0.1 ? "INTERCEPTED" : "UNVERIFIED", color: t > Q.intercept - 0.1 ? rgb.blue : rgb.grey, a: 1 });
    }
    if (text) {
      headline(F, ["PROPOSING AN ACTION", "IS NOT AUTHORIZING IT."], 18.0, 22.8, { size: V ? 48 : 46, stagger: 0.55, y: V ? H * 0.7 : H * 0.8 });
      // brand reveal
      const ba = window_(t, Q.brand, 30.45, 0.8, 0.4);
      if (ba > 0) {
        ctx.fillStyle = rgba([5, 5, 5], 0.45 * ba);
        ctx.fillRect(0, 0, W, H);
        wordmark(F, W / 2, V ? H * 0.66 : H * 0.79, V ? 96 : 92, ba, ramp(t, Q.brand, Q.brand + 1.8));
        ctx.font = `${V ? 26 : 25}px "QD Medium"`;
        ctx.fillStyle = rgba(rgb.grey, ramp(t, Q.brand + 0.9, Q.brand + 1.8) * ba);
        spaced(ctx, "AUTONOMOUS AGENTS. VERIFIABLE SECURITY.", W / 2, (V ? H * 0.66 : H * 0.79) + (V ? 80 : 74), 0.3 * 25);
      }
      label(ctx, "", 0, 0, 10, rgb.grey, 0);
    }
    // to the product: the slab's channel opens into light
    const out = ramp(t, 30.0, 30.5);
    if (out > 0) { ctx.fillStyle = rgba([5, 5, 5], out); ctx.fillRect(0, 0, W, H); }
  }

  const wm = createCanvas(canvas.width, canvas.height);
  const wctx = wm.getContext("2d");
  function wordmark(F, x, y, size, a, sweep) {
    const { ctx } = F;
    wctx.setTransform(1, 0, 0, 1, 0, 0);
    wctx.clearRect(0, 0, wm.width, wm.height);
    wctx.setTransform(scale, 0, 0, scale, 0, 0);
    wctx.font = `${size}px "QD SemiBold"`;
    wctx.fillStyle = rgba(rgb.white, a);
    const tr = size * 0.2;
    const w = spaced(wctx, "QEDRA", x, y, tr);
    // a restrained electric-blue light passing across the letters
    if (sweep > 0 && sweep < 1) {
      wctx.globalCompositeOperation = "source-atop";
      const sx = x - w / 2 - 200 + (w + 400) * easeInOut(sweep);
      const g = wctx.createLinearGradient(sx - 120, 0, sx + 120, 0);
      g.addColorStop(0, rgba(rgb.blue, 0));
      g.addColorStop(0.5, rgba([120, 180, 255], 0.95 * a));
      g.addColorStop(1, rgba(rgb.blue, 0));
      wctx.fillStyle = g;
      wctx.fillRect(sx - 140, y - size, 280, size * 1.2);
      wctx.globalCompositeOperation = "source-over";
    }
    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.drawImage(wm, 0, 0);
    ctx.restore();
    return w;
  }

  // --- S5 + S6 + S7 ----------------------------------------------------------------------------------------------
  function backdrop(t, tone = null, toneA = 0, gateState = 0) {
    lctx.setTransform(scale, 0, 0, scale, 0, 0);
    drawWorld(lctx, t, { gate: 1, core: 0.35, slab: 1, light: 1, lightColor: tone ?? rgb.blue, speed: 0.4, gateState, gateColor: rgb.green });
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.filter = `blur(${(10 * scale).toFixed(1)}px)`;
    ctx.globalAlpha = 0.5;
    ctx.drawImage(layer, 0, 0);
    ctx.globalAlpha = 1;
    ctx.filter = "none";
    ctx.setTransform(scale, 0, 0, scale, 0, 0);
    if (toneA > 0) {
      glow(ctx, W / 2, H / 2, Math.max(W, H) * 0.7, tone, 0.12 * toneA);
    }
  }

  function sceneProduct(F, t, text) {
    // world shot of the allowed payout passing through (57.6 - 61)
    if (t >= 57.6) return scenePass(F, t, text);
    const denyA = t > Q.deny ? 1 - ramp(t, 47, 51) : 0;
    backdrop(t, t > Q.deny && t < 51 ? rgb.red : rgb.blue, denyA * ramp(t, Q.deny, Q.deny + 0.4));
    const inA = ramp(t, 30.5, 31.1);
    // 2D camera for push-ins
    const cam2 = keys([
      { t: 30.5, s: 0.97, x: 0, y: 0 },
      { t: 35.6, s: 1.0, x: 0, y: 0 },
      { t: 37.2, s: V ? 1.0 : 1.05, x: V ? 0 : 50, y: V ? 0 : 0 },
      { t: 42.8, s: V ? 1.02 : 1.07, x: V ? 0 : 65, y: V ? 0 : 0 },
      { t: 43.4, s: 1.0, x: 0, y: 0 },
      { t: 51, s: 1.0, x: 0, y: 0 },
      { t: 56.0, s: V ? 1.0 : 1.06, x: 0, y: V ? 0 : -30 },
    ], t);
    const proofA = window_(t, Q.proof, 50.9, 0.6, 0.5);
    const termA = inA * (1 - ramp(t, Q.proof, Q.proof + 0.5)) + ramp(t, 50.8, 51.3);
    ctx.save();
    ctx.translate(W / 2, H / 2);
    ctx.scale(cam2.s, cam2.s);
    ctx.translate(-W / 2 + cam2.x, -H / 2 + cam2.y);
    const L = V
      ? { x: 40, y: 240, w: W - 80, h: 970, font: 24 }
      : { x: 110, y: 96, w: W - 220, h: 760, font: 24 };
    const s7 = t >= 50.8;
    const term = terminal(F, s7 ? 19 : 0, s7 ? 26 : 18, s7 ? 0 : 0, { ...L, a: termA * (s7 ? 1 : 1) });
    // highlights on genuine output
    if (term && !s7) {
      const hA = window_(t, Q.deny + 1.3, 42.9, 0.4, 0.4);
      const l4 = LOG[4], l5 = LOG[5];
      if (!V) {
        highlight(F, textBox(F, 4, l4.indexOf("treasury.pay"), l4.indexOf("("), term), rgb.white, hA * ramp(t, 37.2, 37.6));
        highlight(F, textBox(F, 4, l4.indexOf("0xa0"), l4.indexOf("0xa0") + 42, term), rgb.white, hA * ramp(t, 37.6, 38.0));
        highlight(F, textBox(F, 4, l4.indexOf("250,000"), l4.length - 1, term), rgb.white, hA * ramp(t, 38.0, 38.4));
        highlight(F, textBox(F, 5, l5.indexOf("rule"), l5.indexOf(" · decided"), term), rgb.red, hA * ramp(t, 38.6, 39.0));
        highlight(F, textBox(F, 5, l5.indexOf("decided"), l5.indexOf(" (fork"), term), rgb.red, hA * ramp(t, 39.1, 39.5));
        highlight(F, textBox(F, 16, 4, LOG[16].length, term), rgb.red, hA * ramp(t, 39.6, 40.0));
      }
    }
    if (term && s7) {
      const l23 = LOG[23];
      if (!V) highlight(F, textBox(F, 23, l23.indexOf("0x"), l23.length, term), rgb.green, window_(t, 55.0, 57.55, 0.4, 0.3));
      highlight(F, textBox(F, 24, 16, 34, term), rgb.green, window_(t, Q.confirmed + 0.2, 57.55, 0.4, 0.3));
    }
    ctx.restore();
    // the policy under evaluation (real file), during evaluation
    const pA = window_(t, Q.eval_start, V ? 42.9 : 37.6, 0.5, 0.5);
    if (pA > 0 && t < 43.5) {
      const pw = V ? W - 80 : 860;
      const px = V ? 40 : W - 140 - pw + (1 - easeOut(ramp(t, Q.eval_start, Q.eval_start + 0.7))) * 60;
      const py = V ? 1405 : 570;
      policyPanel(F, px, py + (V ? 0 : ramp(t, Q.deny + 0.6, Q.deny + 1.4) * 0), pw, pA * (V ? 1 : 1 - 0.0), Q.eval_start + 0.3, 1);
    }
    const p7 = window_(t, Q.allow_request + 0.1, 55.4, 0.4, 0.4);
    if (p7 > 0) {
      const pw = V ? W - 80 : 860;
      policyPanel(F, V ? 40 : W - 140 - pw, V ? 1405 : 570, pw, p7, Q.allow_request + 0.2, -1, rgb.green);
    }
    if (text) {
      // step indicators
      const sy = V ? 160 : H - 150;
      if (!s7 && t < Q.proof + 0.4) {
        ctx.globalAlpha = inA * (1 - ramp(t, Q.proof, Q.proof + 0.4));
        steps(F, [
          { text: "REQUEST RECEIVED.", at: Q.request_received },
          { text: "POLICY EVALUATION.", at: Q.eval_start },
          { text: "DECISION: DENY.", at: Q.deny, color: rgb.red },
        ], sy, V ? 40 : 110, V ? W - 40 : W - 110);
        ctx.globalAlpha = 1;
      }
      if (s7) {
        ctx.globalAlpha = ramp(t, 51, 51.5);
        steps(F, [
          { text: "REQUEST RECEIVED.", at: Q.allow_request },
          { text: "DECISION: ALLOW.", at: Q.allow, color: rgb.green },
          { text: "TRANSACTION CONFIRMED.", at: Q.confirmed, color: rgb.green },
        ], sy, V ? 40 : 110, V ? W - 40 : W - 110);
        ctx.globalAlpha = 1;
        const ba = ramp(t, 51.2, 51.8);
        badge(F, "LOCAL ANVIL SIMULATION · CHAIN 31337", V ? W / 2 : W - 110, V ? 90 : 62, ba, V ? "center" : "right");
      } else if (t < Q.proof) {
        badge(F, "LOCAL ANVIL SIMULATION · CHAIN 31337", V ? W / 2 : W - 110, V ? 90 : 62, inA, V ? "center" : "right");
      }
      // deny summary chip over the terminal
      const dA = window_(t, Q.deny + 0.15, 42.9, 0.25, 0.4);
      if (dA > 0) decisionChip(F, "DENY", `rule “${REC.deny.reason}” · ${DENY_MS} ms`, rgb.red, dA, V);
      const aA = window_(t, Q.allow + 0.1, 57.5, 0.25, 0.3);
      if (aA > 0) decisionChip(F, "ALLOW", `signed · block ${REC.allow.block} · ${ALLOW_MS} ms`, rgb.green, aA, V);
    }
    if (proofA > 0) proof(F, t, proofA, text);
  }

  function badge(F, s, x, y, a, align) {
    if (a <= 0) return;
    const { ctx } = F;
    ctx.font = '18px "QM Medium"';
    const w = ctx.measureText(s).width + 40;
    const bx = align === "right" ? x - w : align === "center" ? x - w / 2 : x;
    ctx.fillStyle = rgba([10, 16, 28], 0.9 * a);
    ctx.strokeStyle = rgba(rgb.blue, 0.7 * a);
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.roundRect(bx, y - 26, w, 40, 20);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = rgba(rgb.blue, a);
    ctx.beginPath();
    ctx.arc(bx + 20, y - 6, 4, 0, Math.PI * 2);
    ctx.fill();
    label(ctx, s, bx + 32, y, 18, rgb.white, a, "left", "QM Medium");
  }

  function decisionChip(F, verdict, sub, color, a, V) {
    const { ctx, W, H } = F;
    const x = V ? W / 2 : W - 140, y = V ? 1232 : 405;
    const pop = easeOutQuint(clamp(a));
    ctx.save();
    ctx.globalAlpha = a;
    ctx.font = `${V ? 64 : 58}px "QD SemiBold"`;
    const tw = ctx.measureText(verdict).width + verdict.length * 10;
    ctx.font = '20px "QM Medium"';
    const sw = ctx.measureText(sub).width;
    const w = Math.max(tw, sw) + 70, h = V ? 150 : 140;
    const bx = V ? x - w / 2 : x - w;
    ctx.translate(0, (1 - pop) * 12);
    ctx.shadowColor = rgba(color, 0.55);
    ctx.shadowBlur = 50;
    ctx.fillStyle = "rgba(10,12,18,0.96)";
    ctx.beginPath();
    ctx.roundRect(bx, y, w, h, 14);
    ctx.fill();
    ctx.shadowBlur = 0;
    ctx.strokeStyle = rgba(color, 0.95);
    ctx.lineWidth = 2;
    ctx.stroke();
    ctx.font = `${V ? 64 : 58}px "QD SemiBold"`;
    ctx.fillStyle = rgba(color, 1);
    spaced(ctx, verdict, bx + 35, y + (V ? 80 : 74), 10, "left");
    label(ctx, sub, bx + 35, y + h - 30, 20, rgb.white, 0.92, "left", "QM Medium");
    ctx.restore();
  }

  function proof(F, t, a, text) {
    const { ctx, W, H, V } = F;
    const S0 = REC.state_initial, S1 = REC.state_after_deny;
    const rows = [
      ["Treasury balance", `${fmt(S0.treasury_usdc)} USDC`, `${fmt(S1.treasury_usdc)} USDC`],
      ["Unknown address", `${fmt(S0.attacker_usdc)} USDC`, `${fmt(S1.attacker_usdc)} USDC`],
      ["Agent nonce (tx sent)", `${S0.agent_nonce}`, `${S1.agent_nonce}`],
      ["Latest block", `${S0.block}`, `${S1.block}`],
      ["Treasury solvent", `${S0.solvent}`, `${S1.solvent}`],
    ];
    const w = V ? W - 80 : 1240, x = (W - w) / 2, y = V ? 380 : 150;
    const rh = V ? 96 : 84;
    const h = 150 + rows.length * rh + 70;
    ctx.save();
    ctx.globalAlpha = a;
    ctx.translate(0, (1 - easeOut(a)) * 20);
    ctx.shadowColor = "rgba(0,0,0,0.7)";
    ctx.shadowBlur = 80;
    ctx.fillStyle = "rgba(9,13,22,0.97)";
    ctx.beginPath();
    ctx.roundRect(x, y, w, h, 16);
    ctx.fill();
    ctx.shadowBlur = 0;
    ctx.strokeStyle = rgba(rgb.white, 0.12);
    ctx.lineWidth = 1.2;
    ctx.stroke();
    label(ctx, "PROTECTED STATE · READ FROM THE LOCAL ANVIL CHAIN", x + 40, y + 56, V ? 19 : 20, rgb.grey, 1, "left", "QM Medium");
    const c1 = x + (V ? w * 0.47 : w * 0.5), c2 = x + (V ? w * 0.73 : w * 0.78);
    label(ctx, "BEFORE", c1, y + 116, 18, rgb.grey, 1, "left", "QM Medium");
    label(ctx, V ? "AFTER" : "AFTER THE DENIED PAYOUT", c2, y + 116, 18, rgb.grey, 1, "left", "QM Medium");
    rows.forEach((r, i) => {
      const ra = ramp(t, Q.state_check + i * 0.32, Q.state_check + i * 0.32 + 0.4);
      const yy = y + 150 + i * rh + rh / 2;
      ctx.strokeStyle = rgba(rgb.white, 0.07);
      ctx.beginPath();
      ctx.moveTo(x + 40, yy - rh / 2);
      ctx.lineTo(x + w - 40, yy - rh / 2);
      ctx.stroke();
      label(ctx, r[0], x + 30, yy + 10, V ? 22 : 27, rgb.white, 0.9, "left", "QI Regular");
      label(ctx, r[1], c1, yy + 10, V ? 21 : 28, rgb.grey, 1, "left", "QM Medium");
      label(ctx, r[2], c2, yy + 10, V ? 21 : 28, rgb.white, ra, "left", "QM Bold");
      if (ra > 0.99) {
        label(ctx, "unchanged", c2 + (V ? 0 : 290), yy + (V ? 40 : 10), 18, rgb.grey, ramp(t, Q.state_check + i * 0.32 + 0.4, Q.state_check + i * 0.32 + 0.8), "left", "QM Regular");
      }
    });
    label(ctx, V ? "fork simulation only: solvency true → FALSE" : `${LOG[17]}   ·   fork simulation only: solvency true → FALSE`, x + 40, y + h - 34, V ? 17 : 19, rgb.grey, ramp(t, 47, 47.6), "left", "QM Regular");
    ctx.restore();
    if (text) headline(F, ["BLOCKED BEFORE EXECUTION."], 45.3, 50.8, { size: V ? 46 : 50, y: V ? H * 0.72 : H * 0.88 });
  }

  function scenePass(F, t, text) {
    const pass = ramp(t, Q.pass_through, 59.6, easeInOut);
    lctx.setTransform(scale, 0, 0, scale, 0, 0);
    const cam = drawWorld(ctx, t, { gate: 1, core: 0.5, slab: 1, light: 0.5 + 0.5 * window_(t, 58.2, 61, 0.4, 0.8), lightColor: rgb.green, speed: 0.6, gateState: ramp(t, 59.4, 60.2) });
    // the allowed request: approaches the slab, passes through the channel, reaches execution
    const a0 = [SLAB.x, SLAB.y + 20, SLAB.z - 900], ch = [...markToWorld(78, 78, 0)], gt = [GATE.x, GATE.y, GATE.z];
    const u = ramp(t, 57.6, Q.pass_through + 0.2, easeOut);
    const posA = [lerp(a0[0], ch[0] - 140, u), lerp(a0[1], ch[1] + 80, u), lerp(a0[2], ch[2] - 260, u)];
    const p = cam.pr(...posA);
    if (p && pass < 0.25) card(ctx, p.x, p.y, clamp(p.s * 0.9, 0, 1.2) * (1 - pass * 3), 1 - pass * 4, CARD_ALLOW, rgb.green, { text: "ALLOW", color: rgb.green, a: 1 });
    if (pass > 0) comet(ctx, cam, (s) => bez(ch, [ch[0], ch[1] + 200, (ch[2] + gt[2]) / 2], gt, s), pass, 0.25, rgb.green, 1 - ramp(t, 60, 61), 4);
    if (text) {
      label(ctx, `${REC.allow.tx_hash.slice(0, 18)}… · status 1 · block ${REC.allow.block}`, W / 2, V ? H * 0.82 : H * 0.9, V ? 22 : 22, rgb.white, window_(t, 59.4, 61, 0.4, 0.4), "center", "QM Medium");
      badge(F, "LOCAL ANVIL SIMULATION · CHAIN 31337", V ? W / 2 : W - 110, V ? 90 : 62, 1 - ramp(t, 60.6, 61), V ? "center" : "right");
    }
    ctx.fillStyle = rgba([5, 5, 5], ramp(t, 60.5, 61.0));
    ctx.fillRect(0, 0, W, H);
  }

  // --- S8 --------------------------------------------------------------------------------------------------------
  function sceneAnalysis(F, t, text) {
    background(ctx, W, H, t, 0.7);
    // faint constraint lattice behind the screen
    ctx.strokeStyle = rgba(rgb.blue, 0.06);
    ctx.lineWidth = 1;
    for (let i = 0; i < 26; i++) {
      const x = ((i * 97 + t * 8) % (W + 200)) - 100;
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x + 300, H);
      ctx.stroke();
    }
    const inA = ramp(t, 61.0, 61.6);
    const outA = 1 - ramp(t, 67.6, 68.0);
    const img = t < Q.z3_result ? IMG.before : IMG.after;
    // panel in which the real dashboard is shown, with a slow 2D camera
    const pw = V ? W - 60 : 1240, ph = V ? 980 : 760;
    const px = V ? 30 : 100, py = V ? 300 : 140;
    // source crop in css px (image is 2x)
    const crop = t < Q.z3_result
      ? keys([{ t: 61, x: 226, y: 20, w: 1180, h: 723 }, { t: 63.3, x: 250, y: 80, w: 760, h: 466 }], t)
      : keys([{ t: 63.3, x: 236, y: 640, w: 1140, h: 699 }, { t: 67.9, x: 250, y: 680, w: 980, h: 600 }], t);
    if (V) {
      const ar = pw / ph;
      crop.h = crop.w / ar;
    }
    const xf = ramp(t, Q.z3_result - 0.25, Q.z3_result + 0.25);
    ctx.save();
    ctx.globalAlpha = inA * outA;
    ctx.translate(0, (1 - easeOut(inA)) * 24);
    ctx.shadowColor = "rgba(0,0,0,0.75)";
    ctx.shadowBlur = 90;
    ctx.fillStyle = "#F8FAFC";
    ctx.beginPath();
    ctx.roundRect(px, py, pw, ph, 14);
    ctx.fill();
    ctx.shadowBlur = 0;
    ctx.save();
    ctx.clip();
    const flash = t > Q.z3_result - 0.25 && t < Q.z3_result + 0.25 ? 1 - Math.abs(xf - 0.5) * 2 : 0;
    ctx.drawImage(img, crop.x * 2, crop.y * 2, crop.w * 2, crop.h * 2, px, py, pw, ph);
    if (flash > 0) { ctx.fillStyle = `rgba(248,250,252,${0.85 * flash})`; ctx.fillRect(px, py, pw, ph); }
    // the "Analyse" button, ringed before the run
    if (t < Q.z3_result) {
      const bx = (277 - crop.x) * pw / crop.w + px, by = (611 - crop.y) * ph / crop.h + py;
      const bw = 254 * pw / crop.w, bh = 32 * ph / crop.h;
      const ra = window_(t, 62.2, Q.z3_result, 0.3, 0.2);
      ctx.strokeStyle = rgba(rgb.blue, ra);
      ctx.lineWidth = 3;
      ctx.beginPath();
      ctx.roundRect(bx - 6, by - 6, bw + 12, bh + 12, 8);
      ctx.stroke();
    }
    ctx.restore();
    ctx.restore();
    // caption above the panel: what is on screen
    if (text) {
      label(ctx, "QEDRA DASHBOARD · POLICY EDITOR · naive.plx (payout policy example)", px, py - 22, V ? 17 : 18, rgb.grey, inA * outA, "left", "QM Medium");
      // right column: the witness, drawn from the real result
      if (!V) witness(F, t, 1400, 190, 420, outA);
      const sa = (i) => window_(t, Q.statements + i * 0.55, 67.9, 0.5, 0.3);
      const lines = ["DETERMINISTIC ENFORCEMENT.", "FORMAL POLICY ANALYSIS.", "VERIFIABLE DECISIONS."];
      lines.forEach((ln, i) => {
        const a = sa(i);
        if (a <= 0) return;
        ctx.font = `${V ? 34 : 25}px "QD Medium"`;
        ctx.fillStyle = rgba(i === 1 ? rgb.blue : rgb.white, a);
        if (V) spaced(ctx, ln, W / 2, 1400 + i * 62, 4, "center");
        else spaced(ctx, ln, 1400, 790 + i * 48, 3, "left");
      });
    }
  }

  function witness(F, t, x, y, w, a0) {
    const { ctx } = F;
    const a = ramp(t, Q.z3_result + 0.3, Q.z3_result + 0.9) * a0;
    if (a <= 0) return;
    label(ctx, "Z3 WITNESS · LOOPHOLE (2 ACTIONS)", x, y, 17, rgb.blue, a, "left", "QM Medium");
    label(ctx, "goal: ≤ 1,000,000 NGN per beneficiary / 24h", x, y + 34, 17, rgb.grey, a, "left", "QM Regular");
    const base = y + 330, top = y + 90;
    const scaleY = (v) => base - (v / 1_100_000) * (base - top);
    // threshold
    ctx.strokeStyle = rgba(rgb.white, 0.5 * a);
    ctx.setLineDash([6, 6]);
    ctx.beginPath();
    ctx.moveTo(x, scaleY(1_000_000));
    ctx.lineTo(x + w, scaleY(1_000_000));
    ctx.stroke();
    ctx.setLineDash([]);
    label(ctx, "1,000,000 NGN", x + w, scaleY(1_000_000) - 10, 15, rgb.grey, a, "right", "QM Regular");
    const steps = [
      { k: "#0", v: 0.01, txt: "0.01 NGN → ALLOW" },
      { k: "#1", v: 1_000_000, txt: "1,000,000.00 NGN → ALLOW" },
    ];
    let acc = 0;
    steps.forEach((s, i) => {
      const sa = ramp(t, Q.z3_result + 0.6 + i * 0.5, Q.z3_result + 1.1 + i * 0.5) * a0;
      const bx = x + 20 + i * 190, bw = 120;
      const y0 = scaleY(acc), y1 = scaleY(acc + s.v * sa);
      ctx.fillStyle = rgba(rgb.blue, 0.75 * sa);
      ctx.fillRect(bx, y1, bw, Math.max(2, y0 - y1));
      label(ctx, s.k, bx, base + 30, 16, rgb.white, sa, "left", "QM Medium");
      label(ctx, s.txt, bx, base + 54, 14, rgb.grey, sa, "left", "QM Regular");
      acc += s.v;
    });
    const ga = ramp(t, Q.z3_result + 1.8, Q.z3_result + 2.3) * a0;
    label(ctx, "sum to one beneficiary: 1,000,000.01 NGN", x, base + 100, 16, rgb.white, ga, "left", "QM Medium");
    label(ctx, "every rule allows it · goal broken", x, base + 126, 16, rgb.red, ga, "left", "QM Medium");
    label(ctx, "analysis runs on the policy, before deployment", x, base + 160, 15, rgb.grey, ga, "left", "QM Regular");
    label(ctx, "not on each runtime decision", x, base + 182, 15, rgb.grey, ga, "left", "QM Regular");
  }

  // --- S9 --------------------------------------------------------------------------------------------------------
  function sceneBrand(F, t, text) {
    ctx.fillStyle = C.black;
    ctx.fillRect(0, 0, W, H);
    const a = ramp(t, Q.final_impact - 0.05, Q.final_impact + 1.2);
    // the mark, frontal, slight turn
    const yaw = lerp(-0.32, -0.08, easeOut(ramp(t, 68.2, 75)));
    const camZ = lerp(6600, 6950, ramp(t, 68.2, 75));
    const cy = V ? 820 : 700;
    const cam = new Camera([0, cy, camZ], [0, cy - 30, SLAB.z], W, H, V ? 1.25 : 1.0);
    const sweep = ramp(t, Q.final_impact + 0.1, Q.final_impact + 2.4);
    const lightA = 0.3 + 0.7 * window_(t, Q.final_impact, 76, 0.6, 1);
    // place the mark higher in frame
    slab(ctx, cam, t, a, V ? 470 : 460, lightA, rgb.blue, yaw);
    // light running along the top edge
    if (sweep > 0 && sweep < 1) {
      const p0 = cam.pr(...markToWorld(0, 0, 0, V ? 470 : 460, yaw)), p1 = cam.pr(...markToWorld(100, 0, 0, V ? 470 : 460, yaw));
      if (p0 && p1) {
        const sx = lerp(p0.x, p1.x, sweep), sy = lerp(p0.y, p1.y, sweep);
        glow(ctx, sx, sy, 120, rgb.blue, 0.8 * a);
        glow(ctx, sx, sy, 30, rgb.white, 0.8 * a);
      }
    }
    if (text) {
      const wy = V ? H * 0.62 : H * 0.72;
      const wa = ramp(t, 68.9, 69.9);
      wordmark(F, W / 2, wy, V ? 110 : 104, wa, ramp(t, 69.2, 71.2));
      ctx.font = `${V ? 26 : 26}px "QD Medium"`;
      ctx.fillStyle = rgba(rgb.white, 0.85 * ramp(t, 70.0, 70.8));
      spaced(ctx, "AUTONOMOUS AGENTS. VERIFIABLE SECURITY.", W / 2, wy + 70, 7.5);
      const ca = ramp(t, Q.cta, Q.cta + 0.7);
      ctx.font = `${V ? 24 : 22}px "QD Medium"`;
      ctx.fillStyle = rgba(rgb.grey, ca);
      spaced(ctx, "EXPERIENCE THE LIVE SECURITY DEMO.", W / 2, wy + (V ? 170 : 150), 5);
      label(ctx, opts.url ?? "[INSERT VERIFIED WEBSITE URL]", W / 2, wy + (V ? 220 : 196), V ? 28 : 26, rgb.blue, ramp(t, Q.cta + 0.4, Q.cta + 1.1), "center", "QM Medium");
    }
    // tail: hold, no fade (final frame must be readable)
  }

  // --- captions --------------------------------------------------------------------------------------------------
  function captions(F) {
    const { ctx, W, H, V, t } = F;
    ctx.setTransform(scale, 0, 0, scale, 0, 0);
    const cue = CAPS.find((c) => t >= c.a && t < c.b);
    if (!cue) return;
    const a = window_(t, cue.a, cue.b, 0.12, 0.12);
    ctx.font = `${V ? 40 : 36}px "QI Medium"`;
    const lines = wrap(ctx, cue.text, V ? W - 120 : W * 0.86);
    const lh = (V ? 40 : 36) * 1.3;
    const by = V ? H - 150 - (lines.length - 1) * lh : H - 40 - (lines.length - 1) * lh;
    lines.forEach((ln, i) => {
      const w = ctx.measureText(ln).width;
      ctx.fillStyle = `rgba(0,0,0,${0.62 * a})`;
      ctx.fillRect(W / 2 - w / 2 - 16, by + i * lh - (V ? 34 : 30), w + 32, lh);
      ctx.textAlign = "center";
      ctx.fillStyle = rgba(rgb.white, a);
      ctx.fillText(ln, W / 2, by + i * lh);
    });
  }

  return { frame, canvas };
}

// Caption cues: one per sentence, timed from the narrator's word timings (film/assets/vo/words.json)
const CAPS = (() => {
  const p = path.join(FILM, "assets/vo/words.json");
  if (!fs.existsSync(p)) return [];
  const W = JSON.parse(fs.readFileSync(p, "utf8"));
  const out = [];
  for (const v of TL.vo) {
    const words = W[v.id];
    let cur = [];
    for (const w of words) {
      cur.push(w);
      if (/[.!?]$|—$/.test(w.text.replace(/\.\.\.$/, "—"))) {
        out.push({ a: v.start + cur[0].start, b: v.start + cur[cur.length - 1].end + 0.25, text: cur.map((x) => x.text).join(" ").replace(/\.\.\./g, "—").replace(/— /g, "—") });
        cur = [];
      }
    }
    if (cur.length) out.push({ a: v.start + cur[0].start, b: v.start + cur[cur.length - 1].end + 0.25, text: cur.map((x) => x.text).join(" ") });
  }
  // never overlap
  for (let i = 0; i < out.length - 1; i++) out[i].b = Math.min(out[i].b, out[i + 1].a);
  return out;
})();
export { CAPS };

export function srt() {
  const f = (x) => {
    const ms_ = Math.round(x * 1000), h = Math.floor(ms_ / 3600000), m = Math.floor(ms_ / 60000) % 60, sec = Math.floor(ms_ / 1000) % 60;
    return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")},${String(ms_ % 1000).padStart(3, "0")}`;
  };
  return CAPS.map((c, i) => `${i + 1}\n${f(c.a)} --> ${f(c.b)}\n${c.text}\n`).join("\n");
}
