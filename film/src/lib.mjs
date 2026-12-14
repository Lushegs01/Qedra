// Shared helpers: easing, seeded random, 3D camera projection, colour palette, fonts.
import { GlobalFonts } from "@napi-rs/canvas";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const HERE = path.dirname(fileURLToPath(import.meta.url));
export const FILM = path.resolve(HERE, "..");
export const REPO = path.resolve(FILM, "..");

const INTER = "/usr/share/fonts/opentype/inter/";
const JBM = path.join(FILM, "node_modules/@fontsource/jetbrains-mono/files/");
GlobalFonts.registerFromPath(INTER + "InterDisplay-Light.otf", "QD Light");
GlobalFonts.registerFromPath(INTER + "InterDisplay-Regular.otf", "QD Regular");
GlobalFonts.registerFromPath(INTER + "InterDisplay-Medium.otf", "QD Medium");
GlobalFonts.registerFromPath(INTER + "InterDisplay-SemiBold.otf", "QD SemiBold");
GlobalFonts.registerFromPath(INTER + "Inter-Regular.otf", "QI Regular");
GlobalFonts.registerFromPath(INTER + "Inter-Medium.otf", "QI Medium");
GlobalFonts.registerFromPath(JBM + "jetbrains-mono-latin-400-normal.woff2", "QM Regular");
GlobalFonts.registerFromPath(JBM + "jetbrains-mono-latin-500-normal.woff2", "QM Medium");
GlobalFonts.registerFromPath(JBM + "jetbrains-mono-latin-700-normal.woff2", "QM Bold");

export const C = {
  black: "#050505",
  navy: "#080D18",
  blue: "#3689F5",
  white: "#F4F6FA",
  grey: "#8B95A7",
  red: "#EF5350",
  green: "#36B77B",
};
export const rgb = {
  blue: [54, 137, 245],
  white: [244, 246, 250],
  grey: [139, 149, 167],
  red: [239, 83, 80],
  green: [54, 183, 123],
};
export const rgba = (c, a) => `rgba(${c[0]},${c[1]},${c[2]},${Math.max(0, Math.min(1, a))})`;

export const clamp = (x, a = 0, b = 1) => Math.max(a, Math.min(b, x));
export const lerp = (a, b, t) => a + (b - a) * t;
export const inv = (a, b, x) => clamp((x - a) / (b - a));
export const smooth = (t) => t * t * (3 - 2 * t);
export const easeInOut = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);
export const easeOut = (t) => 1 - Math.pow(1 - t, 3);
export const easeOutQuint = (t) => 1 - Math.pow(1 - t, 5);
export const easeIn = (t) => t * t * t;
/** 0 -> 1 between a and b, eased */
export const ramp = (t, a, b, f = easeInOut) => f(inv(a, b, t));
/** fade in over [a, a+fi], hold, fade out over [b-fo, b] */
export const window_ = (t, a, b, fi = 0.4, fo = 0.4) => Math.min(ramp(t, a, a + fi, smooth), 1 - ramp(t, b - fo, b, smooth));

export function rng(seed) {
  let s = seed >>> 0;
  return () => {
    s = (s + 0x6d2b79f5) >>> 0;
    let t = s;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Interpolate keyframes [{t, ...numbers}] with eased segments. */
export function keys(frames, t) {
  if (t <= frames[0].t) return { ...frames[0] };
  for (let i = 0; i < frames.length - 1; i++) {
    const a = frames[i], b = frames[i + 1];
    if (t <= b.t) {
      const u = (b.ease ?? easeInOut)(inv(a.t, b.t, t));
      const o = {};
      for (const k of Object.keys(a)) if (typeof a[k] === "number") o[k] = lerp(a[k], b[k] ?? a[k], u);
      return o;
    }
  }
  return { ...frames[frames.length - 1] };
}

/** Pinhole camera: position p, target q, focal length in logical px. */
export class Camera {
  constructor(p, q, W, H, fov = 1.05, roll = 0) {
    this.p = p;
    this.W = W;
    this.H = H;
    this.f = (Math.min(W, H) / 2) / Math.tan(0.5 * fov * (H > W ? 1.25 : 1)) * (H > W ? 1 : 1);
    let fx = q[0] - p[0], fy = q[1] - p[1], fz = q[2] - p[2];
    const fl = Math.hypot(fx, fy, fz);
    fx /= fl; fy /= fl; fz /= fl;
    // right = forward x up(0,1,0)
    let rx = fz, ry = 0, rz = -fx;
    const rl = Math.hypot(rx, rz) || 1;
    rx /= rl; rz /= rl;
    // up = right x forward
    let ux = fy * rz - fz * ry, uy = fz * rx - fx * rz, uz = fx * ry - fy * rx;
    if (roll) {
      const c = Math.cos(roll), s = Math.sin(roll);
      const nrx = rx * c + ux * s, nry = ry * c + uy * s, nrz = rz * c + uz * s;
      ux = ux * c - rx * s; uy = uy * c - ry * s; uz = uz * c - rz * s;
      rx = nrx; ry = nry; rz = nrz;
    }
    this.r = [rx, ry, rz];
    this.u = [ux, uy, uz];
    this.fw = [fx, fy, fz];
  }
  /** -> {x, y, z(depth), s(scale)} or null when behind the camera */
  pr(x, y, z) {
    const dx = x - this.p[0], dy = y - this.p[1], dz = z - this.p[2];
    const cz = dx * this.fw[0] + dy * this.fw[1] + dz * this.fw[2];
    if (cz < 20) return null;
    const cx = dx * this.r[0] + dy * this.r[1] + dz * this.r[2];
    const cy = dx * this.u[0] + dy * this.u[1] + dz * this.u[2];
    const s = this.f / cz;
    return { x: this.W / 2 + cx * s, y: this.H / 2 - cy * s, z: cz, s };
  }
}

export const fog = (z, d = 9000) => Math.exp(-z / d);
