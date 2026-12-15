// Usage: npm run totp-secret -- <user id>
// Prints a new two-factor secret for the "totp_secret" field of the dashboard users file, and an otpauth:// URI
// to add it to an authenticator app (paste it into the app, or turn it into a QR code on a trusted machine).
// The secret is a credential: put it only in the users file, never in chat, tickets or the repository.
import { newSecret, otpauthUri } from "../lib/totp.ts";

const id = process.argv[2];
if (!id) {
  process.stderr.write("usage: npm run totp-secret -- <user id>\n");
  process.exit(2);
}
const secret = newSecret();
process.stdout.write(`totp_secret: ${secret}\notpauth URI: ${otpauthUri(secret, id)}\n`);
