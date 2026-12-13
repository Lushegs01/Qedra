// Usage: npm run hash-password   (then type the password and press Enter; it is read from stdin, never an argument)
// Prints a scrypt hash for the "password" field of the dashboard users file.
import { hashPassword } from "../lib/session.ts";

let input = "";
process.stdin.setEncoding("utf8");
if (process.stdin.isTTY) process.stderr.write("Password (min 12 characters): ");
process.stdin.on("data", (c) => (input += c));
process.stdin.on("end", () => {
  const pw = input.replace(/\r?\n$/, "");
  try {
    process.stdout.write(hashPassword(pw) + "\n");
  } catch (e) {
    process.stderr.write(`${(e as Error).message}\n`);
    process.exit(1);
  }
});
