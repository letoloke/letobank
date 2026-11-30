#!/usr/bin/env bash
# Update a git checkout of LetoBank and refresh the launcher entry.
#
#   ./update.sh          pull the latest main and reinstall
#   ./update.sh --check  only say whether an update is available
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"

CHECK_ONLY=0
case "${1:-}" in
    --check|-c) CHECK_ONLY=1 ;;
    "") ;;
    *)
        echo "usage: $(basename "$0") [--check]" >&2
        exit 2
        ;;
esac

fail() {
    echo "update: $*" >&2
    exit 1
}

[ -d .git ] || fail "this copy was not installed from git; use the release zip instead"

read_version() {
    sed -n 's/^__version__ = "\(.*\)"$/\1/p' "$1"
}

BRANCH="$(git rev-parse --abbrev-ref HEAD)"
[ "$BRANCH" = "main" ] || fail "switch to main first: git switch main"

if ! git fetch --quiet origin main --tags; then
    fail "could not reach GitHub; check your connection and try again"
fi

LOCAL="$(git rev-parse HEAD)"
REMOTE="$(git rev-parse origin/main)"
BEFORE="$(read_version contapy/__init__.py)"

if [ "$LOCAL" = "$REMOTE" ]; then
    echo "LetoBank $BEFORE is already up to date."
    exit 0
fi

AFTER="$(
    git show origin/main:contapy/__init__.py \
        | sed -n 's/^__version__ = "\(.*\)"$/\1/p'
)"

if [ "$CHECK_ONLY" = 1 ]; then
    echo "Update available: $BEFORE -> $AFTER"
    exit 0
fi

if ! git diff --quiet || ! git diff --cached --quiet; then
    echo "Local changes in tracked files:" >&2
    git status --short >&2
    fail "commit or stash them, then run the update again"
fi

if ! git merge-base --is-ancestor HEAD origin/main; then
    fail "main has diverged from origin/main; rebase or reset it first"
fi

echo "Updating LetoBank $BEFORE -> $AFTER…"
git pull --quiet --ff-only origin main

echo "Refreshing dependencies and the launcher…"
"$APP_DIR/install.sh"

echo
echo "LetoBank $AFTER is installed."
echo "Close and reopen LetoBank to use the new version."
