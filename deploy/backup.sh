#!/usr/bin/env bash
# Back up a Compose deployment of QEDRA into one archive, and optionally copy it off the machine.
#
#   sudo deploy/backup.sh                  # from the repository root on the server
#
# The archive (mode 0600) holds:
#   database.sql      every database (Guard decisions and audit log, API jobs, dashboard sign-in state)
#   files/            deploy/.env, deploy/config/, audit exports, audit anchors, self-service accounts
# Settings (environment variables, or in deploy/backup.env):
#   QEDRA_BACKUP_DIR         where archives are kept on the server      (default /var/lib/qedra/backups)
#   QEDRA_BACKUP_KEEP_DAYS   local archives older than this are removed (default 7)
#   QEDRA_BACKUP_BUCKET      gs://bucket/prefix or s3://bucket/prefix: copy each archive there (gcloud or aws CLI)
#   QEDRA_BACKUP_PASSPHRASE_FILE  a file holding a passphrase: encrypt the archive with it (gpg, AES-256)
# Exit status is non-zero if any step fails, so cron mail or a monitor notices.
set -euo pipefail
umask 077

cd "$(dirname "$0")/.."
[ -f deploy/backup.env ] && . deploy/backup.env
COMPOSE=(docker compose -f deploy/compose.yml)
DATA="$(sed -n 's/^QEDRA_DATA=//p' deploy/.env 2>/dev/null || true)"
DATA="${DATA:-/var/lib/qedra}"
DIR="${QEDRA_BACKUP_DIR:-$DATA/backups}"
KEEP="${QEDRA_BACKUP_KEEP_DAYS:-7}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
NAME="qedra-$STAMP"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

log() { echo "qedra-backup: $*" >&2; }

mkdir -p "$DIR" "$WORK/$NAME/files"

log "dumping the databases"
"${COMPOSE[@]}" exec -T postgres pg_dumpall -U qedra --clean --if-exists > "$WORK/$NAME/database.sql"
# a dump that does not end with the completion marker was cut short: never keep it as a good backup
tail -n 5 "$WORK/$NAME/database.sql" | grep -q "PostgreSQL database cluster dump complete" \
  || { log "the database dump is incomplete"; exit 1; }

log "copying configuration and audit files"
cp -a deploy/.env "$WORK/$NAME/files/env"
cp -a deploy/config "$WORK/$NAME/files/config"
for sub in audit-exports audit-anchors dashboard; do
  [ -d "$DATA/$sub" ] && cp -a "$DATA/$sub" "$WORK/$NAME/files/$sub"
done
echo "$STAMP $(git rev-parse --short HEAD 2>/dev/null || echo unknown)" > "$WORK/$NAME/VERSION"

OUT="$DIR/$NAME.tar.gz"
tar -C "$WORK" -czf "$OUT" "$NAME"
if [ -n "${QEDRA_BACKUP_PASSPHRASE_FILE:-}" ]; then
  gpg --batch --yes --quiet --symmetric --cipher-algo AES256 --passphrase-file "$QEDRA_BACKUP_PASSPHRASE_FILE" \
    -o "$OUT.gpg" "$OUT"
  rm -f "$OUT"
  OUT="$OUT.gpg"
fi
chmod 600 "$OUT"
log "wrote $OUT ($(du -h "$OUT" | cut -f1))"

if [ -n "${QEDRA_BACKUP_BUCKET:-}" ]; then
  case "$QEDRA_BACKUP_BUCKET" in
    gs://*) gcloud storage cp --quiet "$OUT" "${QEDRA_BACKUP_BUCKET%/}/" ;;
    s3://*) aws s3 cp --only-show-errors "$OUT" "${QEDRA_BACKUP_BUCKET%/}/" ;;
    *) log "QEDRA_BACKUP_BUCKET must start with gs:// or s3://"; exit 1 ;;
  esac
  log "copied to $QEDRA_BACKUP_BUCKET"
fi

find "$DIR" -maxdepth 1 -name 'qedra-*.tar.gz*' -type f -mtime +"$KEEP" -print -delete | sed 's/^/qedra-backup: removed /' >&2
