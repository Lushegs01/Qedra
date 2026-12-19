// Server-side choice of the sign-in state store (lib/shared-state.ts): Postgres when QEDRA_DASHBOARD_DATABASE_URL is
// set (required for more than one dashboard instance), otherwise this process's memory.
import "server-only";
import { Pool } from "pg";
import { MemoryState, PgState, type SignInState } from "./shared-state.ts";

let state: SignInState | null = null;

export function signInState(): SignInState {
  if (state) return state;
  const url = process.env.QEDRA_DASHBOARD_DATABASE_URL;
  if (url) {
    const pool = new Pool({ connectionString: url, max: 5, idleTimeoutMillis: 30_000 });
    // a dropped idle connection must not crash the process; the next query opens a new one
    pool.on("error", (e) => console.error(`qedra-dashboard: database connection error: ${e.message}`));
    state = new PgState(pool);
  } else {
    state = new MemoryState();
  }
  return state;
}
