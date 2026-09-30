#!/usr/bin/env bash
# Fill the model placeholders in rig.yaml (models used to BUILD the app).
# Usage: scripts/set-models.sh <owner-model> <resume-model> <reviewer-model>
# Each is a full Pi model id, provider first. Providers can be mixed:
#   openrouter/<vendor>/<model>   (needs OPENROUTER_API_KEY)
#   anthropic/<model>             (needs ANTHROPIC_API_KEY)
#   openai/<model>                (needs OPENAI_API_KEY)
# List candidates with:  pi --list-models <provider>
# Tip: reviewer on a different model family than the builders.
set -euo pipefail
[ $# -eq 3 ] || { echo "usage: $0 <owner> <resume> <reviewer>"; exit 1; }
for m in "$@"; do
  case "$m" in openrouter/*|anthropic/*|openai/*) ;;
    *) echo "unknown provider in '$m' (use openrouter/, anthropic/ or openai/)"; exit 1;; esac
done
# Works on a fresh rig.yaml or one already set (replaces the model line per seat).
python3 - "$@" <<'PY'
import re, sys
owner, resume, reviewer = sys.argv[1:4]
s = open("rig.yaml").read()
for seat, model in (("owner", owner), ("resume", resume), ("reviewer", reviewer)):
    s, n = re.subn(rf"(- id: {seat}\n(?:\s+.*\n)*?\s+model: )\S+", rf"\g<1>{model}", s, count=1)
    if n != 1:
        sys.exit(f"could not find model line for seat {seat}")
open("rig.yaml", "w").write(s)
PY
grep -n "model:" rig.yaml
