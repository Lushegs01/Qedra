#!/usr/bin/env bash
# Restore a QEDRA backup made by deploy/backup.sh, on the same server or a new one.
#
#   sudo deploy/restore.sh /var/lib/qedra/backups/qedra-20261219T030000Z.tar.gz
#   sudo deploy/restore.sh qedra-...tar.gz.gpg --passphrase-file /root/backup-passphrase
#
# On a new server: clone the repository and build (or pull) the images first, but do NOT run deploy/init.py: the
# backup brings back deploy/.env, so every token, password and the dashboard secret stay the same.
#
# What it does: stops QEDRA, replaces the databases with the backup's (everything since the backup is lost),
# puts back deploy/.env, deploy/config/ and the audit and account files, then starts QEDRA and checks the audit
# chain. It asks before changing anything unless --yes is given.
set -euo pipefail
umask 077

ARCHIVE="${1:?usage: restore.sh <archive> [--passphrase-file FILE] [--yes]}"
shift
PASS="" YES=0
while [ $# -gt 0 ]; do
  case "$1" in
    --passphrase-file) PASS="$2"; shift 2 ;;
    --yes) YES=1; shift ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
done

ARCHIVE="$(realpath "$ARCHIVE")"
cd "$(dirname "$0")/.."
COMPOSE=(docker compose -f deploy/compose.yml)
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
log() { echo "qedra-restore: $*" >&2; }
# psql error lines other than the two a --clean dump always causes when restored as its own role
unexpected_errors() {
  grep -E 'ERROR:|FATAL:|PANIC:' "$1" \
    | grep -vE 'ERROR:  current user cannot be dropped|ERROR:  role "[^"]+" already exists' || true
}

TAR="$ARCHIVE"
case "$ARCHIVE" in
  *.gpg)
    [ -n "$PASS" ] || { log "this archive is encrypted: give --passphrase-file"; exit 2; }
    gpg --batch --quiet --passphrase-file "$PASS" -o "$WORK/backup.tar.gz" -d "$ARCHIVE"
    TAR="$WORK/backup.tar.gz" ;;
esac
tar -C "$WORK" -xzf "$TAR"
SRC="$(find "$WORK" -mindepth 1 -maxdepth 1 -type d -name 'qedra-*' | head -n 1)"
[ -n "$SRC" ] && [ -f "$SRC/database.sql" ] && [ -f "$SRC/files/env" ] || { log "not a QEDRA backup"; exit 1; }
tail -n 5 "$SRC/database.sql" | grep -q "PostgreSQL database cluster dump complete" \
  || { log "the backup's database dump is incomplete; refusing to restore it"; exit 1; }
log "backup taken $(cut -d' ' -f1 "$SRC/VERSION") from code $(cut -d' ' -f2 "$SRC/VERSION")"

if [ "$YES" -ne 1 ]; then
  read -r -p "This replaces QEDRA's data on this server with the backup. Type RESTORE to go on: " ok
  [ "$ok" = "RESTORE" ] || { log "nothing changed"; exit 1; }
fi

log "putting back deploy/.env and deploy/config/"
[ -f deploy/.env ] && cp -a deploy/.env "deploy/.env.before-restore"
cp -a "$SRC/files/env" deploy/.env
rm -rf deploy/config && cp -a "$SRC/files/config" deploy/config
DATA="$(sed -n 's/^QEDRA_DATA=//p' deploy/.env)"
DATA="${DATA:-/var/lib/qedra}"
for sub in audit-exports audit-anchors dashboard; do
  if [ -d "$SRC/files/$sub" ]; then
    mkdir -p "$DATA"
    rm -rf "${DATA:?}/$sub" && cp -a "$SRC/files/$sub" "$DATA/$sub"
  fi
done
mkdir -p "$DATA/projects" "$DATA/work"

log "stopping QEDRA and restoring the databases"
"${COMPOSE[@]}" stop guard api worker dashboard caddy 2>/dev/null || true
"${COMPOSE[@]}" up -d postgres
for _ in $(seq 60); do
  "${COMPOSE[@]}" exec -T postgres pg_isready -U qedra -d postgres >/dev/null 2>&1 && break
  sleep 1
done
# the dump drops and recreates every database (pg_dumpall --clean); connect to "postgres" to do it. psql keeps
# going after an error, because two are expected: the dump tries to drop and recreate the role we are connected as.
# Any other error means an incomplete restore: stop here, leave QEDRA stopped, and say so.
ERRS="$WORK/psql-errors.txt"
"${COMPOSE[@]}" exec -T postgres psql -U qedra -d postgres -v ON_ERROR_STOP=0 -q \
  < "$SRC/database.sql" > /dev/null 2> "$ERRS" || true
UNEXPECTED="$(unexpected_errors "$ERRS")"
if [ -n "$UNEXPECTED" ]; then
  log "ERROR: the database restore reported errors; QEDRA was left stopped:"
  printf '%s\n' "$UNEXPECTED" | head -20 >&2
  log "fix the cause and run the restore again (the archive is unchanged)"
  exit 1
fi

log "starting QEDRA"
"${COMPOSE[@]}" up -d
log "checking the restored audit chain"
if ! "${COMPOSE[@]}" run --rm --no-deps anchor audit check-anchors --file /anchors/audit-anchors.jsonl; then
  log "ERROR: QEDRA is running, but the restored audit chain failed its anchor check (see above)"
  exit 1
fi
log "done"
