// Manage self-service accounts from a shell, e.g. when no one in the users file has the admin role yet.
//   npm run accounts -- list
//   npm run accounts -- approve <id> viewer,scanner      (also changes roles, or re-enables)
//   npm run accounts -- disable <id>
//   npm run accounts -- delete <id>
//   npm run accounts -- reset-link <id> https://qedra.example.com
// Reads QEDRA_DASHBOARD_ACCOUNTS_FILE. Prefer the dashboard's Accounts page while the dashboard runs: this tool and
// the dashboard each replace the file whole, so two changes at the same instant can lose one.
import { closeSync, fsyncSync, openSync, readFileSync, renameSync, writeSync } from "node:fs";
import { activate, disable, emptyStore, issueReset, parseStore, remove, RESET_TTL_S, serializeStore, type Store } from "../lib/accounts.ts";

const path = process.env.QEDRA_DASHBOARD_ACCOUNTS_FILE;
const [cmd, id, arg] = process.argv.slice(2);
const now = Math.floor(Date.now() / 1000);
const by = `cli:${process.env.USER ?? "admin"}`;

function die(msg: string): never {
  process.stderr.write(msg + "\n");
  process.exit(1);
}

function load(): Store {
  try {
    return parseStore(readFileSync(path!, "utf8"));
  } catch (e) {
    if ((e as NodeJS.ErrnoException).code === "ENOENT") return emptyStore();
    throw e;
  }
}

function save(s: Store): void {
  const tmp = `${path}.${process.pid}.tmp`;
  const fd = openSync(tmp, "w", 0o600);
  try {
    writeSync(fd, serializeStore(s));
    fsyncSync(fd);
  } finally {
    closeSync(fd);
  }
  renameSync(tmp, path!);
}

if (!path) die("QEDRA_DASHBOARD_ACCOUNTS_FILE is not set");
try {
  const s = load();
  switch (cmd) {
    case "list":
      for (const a of s.accounts)
        process.stdout.write(`${a.status.padEnd(9)} ${a.id.padEnd(24)} ${a.roles.join(",") || "-"}\t${a.name}\n`);
      if (!s.accounts.length) process.stdout.write("no self-service accounts\n");
      break;
    case "approve":
      if (!id || !arg) die("usage: approve <id> <role,role>");
      activate(s, id, arg.split(","), by, now);
      save(s);
      process.stdout.write(`${id} is active with ${arg}\n`);
      break;
    case "disable":
      if (!id) die("usage: disable <id>");
      disable(s, id, by, now);
      save(s);
      process.stdout.write(`${id} is disabled\n`);
      break;
    case "delete":
      if (!id) die("usage: delete <id>");
      remove(s, id);
      save(s);
      process.stdout.write(`${id} was removed\n`);
      break;
    case "reset-link": {
      if (!id || !arg || !/^https?:\/\//.test(arg)) die("usage: reset-link <id> <dashboard base URL, e.g. https://qedra.example.com>");
      const token = issueReset(s, id, by, now);
      save(s);
      process.stdout.write(`${arg.replace(/\/+$/, "")}/reset?token=${token}\n`);
      process.stderr.write(`Works once, expires in ${RESET_TTL_S / 60} minutes. Send it privately.\n`);
      break;
    }
    default:
      die("usage: npm run accounts -- list | approve <id> <roles> | disable <id> | delete <id> | reset-link <id> <base URL>");
  }
} catch (e) {
  die((e as Error).message);
}
