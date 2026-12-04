#!/bin/sh
# Automatic database backup (the "backup" service, postgres:16 image: its pg_dump matches the server).
# A sleeping Mac cannot run a backup "at 3 am", so we regularly check whether one younger than
# BACKUP_EVERY_HOURS hours exists, and create one if not. FORCE=1: one immediate backup, then exit.
set -u
DIR=/backups
KEEP_DAYS=${BACKUP_KEEP_DAYS:-14}
EVERY_H=${BACKUP_EVERY_HOURS:-24}
umask 077
mkdir -p "$DIR"

backup_now() {
  f="$DIR/jobfinder-$(date +%Y%m%d-%H%M%S).sql.gz"
  if pg_dump -h db -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner --no-privileges 2>/tmp/dump.err | gzip > "$f.part" \
     && gzip -t "$f.part" && gunzip -c "$f.part" | tail -n 5 | grep -q "PostgreSQL database dump complete"; then
    mv "$f.part" "$f"
    echo "[backup] ok: $f ($(wc -c < "$f") bytes)"
    return 0
  fi
  rm -f "$f.part"
  echo "[backup] FAILED: $(head -c 300 /tmp/dump.err 2>/dev/null)"
  return 1
}

prune() { find "$DIR" -name 'jobfinder-*.sql.gz' -mtime +"$KEEP_DAYS" -delete; }

if [ "${FORCE:-0}" = "1" ]; then backup_now; rc=$?; prune; exit $rc; fi

echo "[backup] started: at least one backup every ${EVERY_H} h, kept ${KEEP_DAYS} days, in $DIR"
while true; do
  if [ -z "$(find "$DIR" -name 'jobfinder-*.sql.gz' -mmin -"$((EVERY_H * 60))" 2>/dev/null | head -n 1)" ]; then
    backup_now
    prune
  fi
  sleep 1800
done
