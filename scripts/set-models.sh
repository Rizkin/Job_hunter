#!/usr/bin/env bash
# Set the model of each runtime seat in rig.yaml.
# Usage: scripts/set-models.sh <scout> <screener> <tailor> <critic> <answers>
# Each is a full Pi model id, provider first (OpenRouter by default):
#   openrouter/<vendor>/<model>   (needs OPENROUTER_API_KEY)
# List candidates with:  pi --list-models openrouter
# The tailor and the critic must come from different vendors (the critic is a cross-check).
# Which model a seat uses is the user's decision (CLAUDE.md rule 3); this script only applies it.
set -euo pipefail
[ $# -eq 5 ] || { echo "usage: $0 <scout> <screener> <tailor> <critic> <answers>"; exit 1; }
for m in "$@"; do
  case "$m" in openrouter/*|anthropic/*|openai/*) ;;
    *) echo "unknown provider in '$m' (use openrouter/, anthropic/ or openai/)"; exit 1;; esac
done
# vendor = the segment after openrouter/, or the first segment of anthropic/... and openai/...
vendor() { case "$1" in openrouter/*) echo "$1" | cut -d/ -f2;; *) echo "$1" | cut -d/ -f1;; esac; }
if [ "$(vendor "$3")" = "$(vendor "$4")" ]; then
  echo "refused: tailor ($3) and critic ($4) are both from '$(vendor "$3")'; pick another vendor for the critic"
  exit 1
fi
python3 - "$@" <<'PY'
import re, sys
seats = ("scout", "screener", "tailor", "critic", "answers")
s = open("rig.yaml").read()
for seat, model in zip(seats, sys.argv[1:6]):
    s, n = re.subn(rf"(- id: {seat}\n(?:[ \t]*.*\n)*?[ \t]*model: )\S+", rf"\g<1>{model}", s, count=1)
    if n != 1:
        sys.exit(f"could not find model line for seat {seat}")
open("rig.yaml", "w").write(s)
PY
grep -n "model:" rig.yaml
