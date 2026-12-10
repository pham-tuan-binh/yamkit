#!/usr/bin/env bash
# Copy this project, and the Portal checkout it depends on, to the robot machine.
#
#   scripts/rsync_robot.sh user@host [remote workspace dir, default ~/workspace]
#
# The project goes to <workspace>/yamkit, the ABC repo (abc-sim) is cloned next to it
# at ABC_COMMIT, and Portal goes to <workspace>/portal/portal at PORTAL_COMMIT, from the
# local checkout's history: uncommitted edits stay here.
#
# .env and .env.local go too: the robot needs the LiveKit credentials.
# Portal's native library is not copied: it is rebuilt on the robot when PORTAL_COMMIT changes.
set -euo pipefail

HOST="${1:?usage: scripts/rsync_robot.sh user@host [remote workspace dir]}"
REMOTE="${2:-workspace}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
PORTAL="$HERE/../portal/portal"
NAME=yamkit
ABC_COMMIT=d0832d1
PORTAL_COMMIT=b6ec669  # bump to move the robot to a newer Portal

ssh "$HOST" "mkdir -p $REMOTE/$NAME $REMOTE/portal/portal
  [ -d $REMOTE/abc ] || git clone -q https://github.com/amazon-far/abc.git $REMOTE/abc
  git -C $REMOTE/abc fetch -q origin && git -C $REMOTE/abc checkout -q $ABC_COMMIT"

rsync -az --delete --exclude .venv --exclude .git --exclude node_modules --filter='-p __pycache__/' \
    "$HERE/" "$HOST:$REMOTE/$NAME/"

# Portal exactly at PORTAL_COMMIT: its committed files, never the working tree's edits.
# Its generated bindings aren't in git, so the ones built on the robot stay.
PORTAL_SHA=$(git -C "$PORTAL" rev-parse "$PORTAL_COMMIT^{commit}")
git -C "$PORTAL" archive --format=tar "$PORTAL_SHA" | ssh "$HOST" "tar -x -C $REMOTE/portal/portal"

# The native library is built on the robot: rebuild it once per pinned commit.
BUILT=$(ssh "$HOST" "cat $REMOTE/portal/portal/.ffi-built-from 2>/dev/null || true")
if [ "$PORTAL_SHA" != "$BUILT" ]; then
    echo "Portal is now at $PORTAL_COMMIT: rebuilding its native library on $HOST (a few minutes)"
    ssh "$HOST" "source ~/.cargo/env 2>/dev/null; cd $REMOTE/portal/portal &&
      CC=clang-21 CXX=clang++-21 bash scripts/build_ffi_python.sh >/tmp/portal-ffi-build.log 2>&1 &&
      echo $PORTAL_SHA > .ffi-built-from" || { echo "build failed: see /tmp/portal-ffi-build.log on $HOST"; exit 1; }
fi

echo "synced to $HOST:$REMOTE/$NAME; first time, download the task's sim assets:"
echo "  cd $REMOTE/$NAME && uv run --extra robot python ../abc/prepare.py --sim-task put_bottles"
