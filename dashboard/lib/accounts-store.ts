// Server-side reading and writing of the self-service accounts file (QEDRA_DASHBOARD_ACCOUNTS_FILE). Reads are cached
// until the file changes; every change re-reads the file, applies one edit and replaces the file atomically (write a
// temporary file, then rename), one change at a time in this process. Sign-up is off when the variable is unset.
import "server-only";
import { closeSync, fsyncSync, openSync, readFileSync, renameSync, statSync, writeSync } from "node:fs";
import { emptyStore, parseStore, serializeStore, type Store } from "./accounts";

export function accountsPath(): string | null {
  return process.env.QEDRA_DASHBOARD_ACCOUNTS_FILE || null;
}

/** Self-service sign-up and reset links need the accounts file. */
export function selfServiceOn(): boolean {
  return accountsPath() !== null;
}

function readFresh(path: string): { store: Store; mtimeMs: number } {
  try {
    const mtimeMs = statSync(/*turbopackIgnore: true*/ path).mtimeMs;
    return { store: parseStore(readFileSync(/*turbopackIgnore: true*/ path, "utf8")), mtimeMs };
  } catch (e) {
    if ((e as NodeJS.ErrnoException).code === "ENOENT") return { store: emptyStore(), mtimeMs: -1 };
    throw e;
  }
}

let cache: { path: string; mtimeMs: number; store: Store } | null = null;

/** The store as it is on disk now (an empty one when sign-up is off or nobody has signed up yet). */
export function readStore(): Store {
  const path = accountsPath();
  if (!path) return emptyStore();
  let mtimeMs = -1;
  try {
    mtimeMs = statSync(/*turbopackIgnore: true*/ path).mtimeMs;
  } catch (e) {
    if ((e as NodeJS.ErrnoException).code !== "ENOENT") throw e;
  }
  if (cache?.path !== path || cache.mtimeMs !== mtimeMs) cache = { path, ...readFresh(path) };
  return cache.store;
}

function writeAtomic(path: string, text: string): void {
  const tmp = `${path}.${process.pid}.tmp`;
  const fd = openSync(/*turbopackIgnore: true*/ tmp, "w", 0o600);
  try {
    writeSync(fd, text);
    fsyncSync(fd);
  } finally {
    closeSync(fd);
  }
  renameSync(/*turbopackIgnore: true*/ tmp, path);
}

let queue: Promise<unknown> = Promise.resolve();

/** Apply one edit to the store and save it. The edit sees a fresh copy; if it throws, nothing is written. */
export function mutate<T>(edit: (store: Store) => T): Promise<T> {
  const run = async (): Promise<T> => {
    const path = accountsPath();
    if (!path) throw new Error("QEDRA_DASHBOARD_ACCOUNTS_FILE is not set");
    const { store } = readFresh(path);
    const out = edit(store);
    writeAtomic(path, serializeStore(store));
    cache = null;
    return out;
  };
  const p = queue.then(run, run);
  queue = p.catch(() => undefined);
  return p;
}
