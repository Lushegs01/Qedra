// Two-factor codes for password users: TOTP (RFC 6238; HMAC-SHA1, 6 digits, 30 s steps), which every common
// authenticator app supports. Pure functions plus a small in-memory replay guard; lib/session.ts parses the secret
// from the users file and app/auth/login/route.ts checks the code with the password.
import { createHmac, randomBytes, timingSafeEqual } from "node:crypto";

export const STEP_S = 30;
export const DIGITS = 6;
/** Codes from one step before or after are accepted too (clock drift between phone and server). */
export const DRIFT_STEPS = 1;

const B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

export function base32Encode(buf: Buffer): string {
  let bits = 0;
  let value = 0;
  let out = "";
  for (const byte of buf) {
    value = (value << 8) | byte;
    bits += 8;
    while (bits >= 5) {
      out += B32[(value >>> (bits - 5)) & 31];
      bits -= 5;
    }
  }
  if (bits > 0) out += B32[(value << (5 - bits)) & 31];
  return out;
}

/** Decode a base32 secret (case and spaces ignored, no padding needed); null if it is not base32. */
export function base32Decode(text: string): Buffer | null {
  const s = text.replace(/[\s=]/g, "").toUpperCase();
  if (!s || !/^[A-Z2-7]+$/.test(s)) return null;
  let bits = 0;
  let value = 0;
  const out: number[] = [];
  for (const c of s) {
    value = (value << 5) | B32.indexOf(c);
    bits += 5;
    if (bits >= 8) {
      out.push((value >>> (bits - 8)) & 255);
      bits -= 8;
    }
  }
  return Buffer.from(out);
}

/** A new 160-bit secret, base32 (the length RFC 4226 recommends for HMAC-SHA1). */
export function newSecret(): string {
  return base32Encode(randomBytes(20));
}

/** An otpauth:// URI an authenticator app can scan (as a QR code) or import. */
export function otpauthUri(secret: string, account: string, issuer = "QEDRA"): string {
  const label = `${encodeURIComponent(issuer)}:${encodeURIComponent(account)}`;
  const q = new URLSearchParams({ secret, issuer, algorithm: "SHA1", digits: String(DIGITS), period: String(STEP_S) });
  return `otpauth://totp/${label}?${q}`;
}

/** The code for one time step (RFC 4226 dynamic truncation). */
export function codeAt(key: Buffer, step: number): string {
  const msg = Buffer.alloc(8);
  msg.writeBigUInt64BE(BigInt(step));
  const h = createHmac("sha1", key).update(msg).digest();
  const off = h[h.length - 1] & 15;
  const bin = ((h[off] & 127) << 24) | (h[off + 1] << 16) | (h[off + 2] << 8) | h[off + 3];
  return String(bin % 10 ** DIGITS).padStart(DIGITS, "0");
}

/** The time step the code matched (so it can be refused if used again), or null. */
export function matchStep(key: Buffer, code: string, nowS: number): number | null {
  const c = code.replace(/\s/g, "");
  if (!/^\d{6}$/.test(c)) return null;
  const now = Math.floor(nowS / STEP_S);
  let hit: number | null = null;
  for (let d = -DRIFT_STEPS; d <= DRIFT_STEPS; d++) {
    // compare every candidate, so the time taken does not depend on which step matched
    if (timingSafeEqual(Buffer.from(codeAt(key, now + d)), Buffer.from(c)) && hit === null) hit = now + d;
  }
  return hit;
}

/** Remembers the last step each user signed in with: a code is good for one sign-in (in memory, per process). */
export class ReplayGuard {
  private last = new Map<string, number>();

  /** True and recorded if ``step`` is newer than the user's last one; false for a replayed or older code. */
  use(uid: string, step: number): boolean {
    const prev = this.last.get(uid);
    if (prev !== undefined && step <= prev) return false;
    this.last.set(uid, step);
    return true;
  }
}
