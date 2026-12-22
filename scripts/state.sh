#!/usr/bin/env bash
# Persist data/xdigest.db between GitHub Actions jobs on the `state` branch (section 4.1).
#
# The repository is public, so the database is encrypted with XDIGEST_STATE_KEY before it is
# pushed. The branch holds one file, xdigest.db.enc, in a single force-pushed commit.
#
#   scripts/state.sh pull   # restore data/xdigest.db (or create it on the first run)
#   scripts/state.sh push   # encrypt and force-push, only if the database changed
#   scripts/state.sh seed   # once, at go-live: upload the local database as the first state
set -euo pipefail

DB=data/xdigest.db
ENC=xdigest.db.enc
BRANCH=state
MARK="${RUNNER_TEMP:-/tmp}/xdigest-state.sha256"

die() { echo "State $1 failed. Cause: $2. Fix: $3." >&2; exit 1; }

[ -n "${XDIGEST_STATE_KEY:-}" ] || die "$1" "XDIGEST_STATE_KEY is not set" \
  "add XDIGEST_STATE_KEY as a repository secret (any long random string)"

crypt() { openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -pass env:XDIGEST_STATE_KEY "$@"; }
digest() { sha256sum "$DB" | cut -d' ' -f1; }

pull() {
  mkdir -p data
  if git ls-remote --exit-code --heads origin "$BRANCH" >/dev/null 2>&1; then
    git fetch --quiet --depth=1 origin "$BRANCH"
    git show "FETCH_HEAD:$ENC" | crypt -d -out "$DB" \
      || die pull "could not decrypt $ENC" "check XDIGEST_STATE_KEY matches the key used before"
    echo "State restored from the $BRANCH branch."
  else
    xdigest init-db
    echo "No $BRANCH branch yet; started a fresh database."
  fi
  digest > "$MARK"  # push refuses to run unless pull succeeded
}

seed() {  # go-live: upload a local database as the first state; never overwrites one
  if git ls-remote --exit-code --heads origin "$BRANCH" >/dev/null 2>&1; then
    die seed "the $BRANCH branch already exists" "use pull and push; seed is only for the first copy"
  fi
  [ -f "$DB" ] || die seed "$DB is missing" "run xdigest init-db and resolve-handles first"
  python3 -c "import sqlite3; c = sqlite3.connect('$DB'); c.execute('PRAGMA wal_checkpoint(TRUNCATE)'); c.close()"
  upload
}

push() {
  [ -f "$MARK" ] || { echo "State not saved: pull did not succeed in this job." >&2; exit 0; }
  [ -f "$DB" ] || { echo "State not saved: $DB is missing." >&2; exit 0; }
  python3 -c "import sqlite3; c = sqlite3.connect('$DB'); c.execute('PRAGMA wal_checkpoint(TRUNCATE)'); c.close()"
  if [ "$(digest)" = "$(cat "$MARK")" ]; then
    echo "State unchanged; nothing pushed."
    return
  fi
  upload
}

upload() {
  tmp="$(mktemp)"
  crypt -salt -in "$DB" -out "$tmp"
  blob="$(git hash-object -w "$tmp")"
  tree="$(printf '100644 blob %s\t%s\n' "$blob" "$ENC" | git mktree)"
  commit="$(GIT_AUTHOR_NAME=xdigest-bot GIT_AUTHOR_EMAIL=xdigest-bot@users.noreply.github.com \
    GIT_COMMITTER_NAME=xdigest-bot GIT_COMMITTER_EMAIL=xdigest-bot@users.noreply.github.com \
    git commit-tree "$tree" -m "chore: update state")"
  git push --quiet --force origin "$commit:refs/heads/$BRANCH"
  rm -f "$tmp"
  echo "State saved to the $BRANCH branch."
}

case "${1:-}" in
  pull) pull ;;
  push) push ;;
  seed) seed ;;
  *) echo "Usage: scripts/state.sh pull|push" >&2; exit 2 ;;
esac
