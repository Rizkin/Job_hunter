#!/usr/bin/env bash
# User-level WSL setup for the OpenRig build (no sudo). Safe to re-run.
# Run inside Ubuntu:  bash /mnt/d/Job_hunter/scripts/wsl-bootstrap.sh
# The sudo part (apt: tmux git build-essential curl libreoffice-writer) is separate.
set -euo pipefail

export NVM_DIR="$HOME/.nvm"
if [ ! -s "$NVM_DIR/nvm.sh" ]; then
  curl -fsSo- https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.3/install.sh | bash
fi
# shellcheck disable=SC1091
. "$NVM_DIR/nvm.sh"
nvm install 22 >/dev/null
nvm alias default 22 >/dev/null

if ! command -v uv >/dev/null && [ ! -x "$HOME/.local/bin/uv" ]; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi

npm install -g @openrig/cli @earendil-works/pi-coding-agent

# Copy the project onto the Linux filesystem (skip if already there).
SRC=/mnt/d/Job_hunter
DEST="$HOME/code/job-hunter"
if [ ! -d "$DEST" ]; then
  mkdir -p "$HOME/code"
  cp -r "$SRC" "$DEST"
  echo "copied project to $DEST"
else
  echo "$DEST exists; not overwriting (sync by hand if needed)"
fi

echo "--- versions"
node --version
"$HOME/.local/bin/uv" --version 2>/dev/null || uv --version
rig --version || true
pi --version || true
