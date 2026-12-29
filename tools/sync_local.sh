#!/usr/bin/env bash
# Extract the saved DefiLlama captures and push them to the private data repo.
#
# The captures are DefiLlama's data, and solana-dashboard is a public repo, so
# they are kept out of it — committing them would leave a permanently
# downloadable copy of their dataset in git history, which is the same reason
# data.json is gitignored. They live in a private repo instead, and the build
# checks that out at deploy time.
#
# Run this after saving a fresh __NEXT_DATA__ payload:
#   tools/sync_local.sh
#
# Nothing here is scheduled and nothing fetches from DefiLlama — capturing the
# payload is a manual step you do in a browser.

set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CAPTURES="${LLAMA_CAPTURES:-$HOME/Documents/defillama_data}"
DATA_REPO="${LLAMA_DATA_REPO:-$HOME/solana-dashboard-data}"

if [ ! -d "$DATA_REPO/.git" ]; then
  echo "no data repo at $DATA_REPO — git clone the private repo there first" >&2
  exit 1
fi

cd "$REPO"
built=()

# Perps comes from the one all-chains page. RWA needs a capture per chain: its
# all-chains page buckets everything outside a top-N into "Others", so it can
# only ever yield five of the ten this card shows.
if [ -f "$CAPTURES/next_data_latest.json" ]; then
  python3 tools/llama_local.py perps "$CAPTURES/next_data_latest.json"
  built+=(perps)
else
  echo "  skip perps — no capture at $CAPTURES/next_data_latest.json" >&2
fi

if ls "$CAPTURES"/rwa_chain_*.json >/dev/null 2>&1; then
  python3 tools/llama_local.py rwa-chains "$CAPTURES"
  built+=(rwa)
else
  echo "  skip rwa — no rwa_chain_*.json captures in $CAPTURES" >&2
fi

if [ ${#built[@]} -eq 0 ]; then
  echo "nothing to sync" >&2
  exit 1
fi

mkdir -p "$DATA_REPO/local"

# Copy only where the *data* changed. Every extraction stamps a fresh
# `captured` time, so a plain copy always differs and would push a commit and
# spend a build on re-capturing an identical day — which the folder watcher
# would do on any save at all.
for f in local/*.json; do
  dest="$DATA_REPO/$f"
  if [ -f "$dest" ] && python3 -c "
import json, sys
a = json.load(open('$f')); b = json.load(open('$dest'))
sys.exit(0 if (a['chains'], a['last']) == (b['chains'], b['last']) else 1)"; then
    continue
  fi
  cp "$f" "$dest"
done

cd "$DATA_REPO"
git add local
if git diff --cached --quiet; then
  # Exit 2, not 0: the caller needs to tell "nothing to do" apart from "pushed",
  # so a re-save of the same day does not spend a build.
  echo "no change — captures already current"
  exit 2
fi
# Date the commit by the data, not the clock: a capture taken after midnight
# local time still describes the previous UTC day.
git commit -qm "captures through $(python3 -c "
import json,glob
print(max(json.load(open(f)).get('last', '') for f in glob.glob('local/*.json')))")"
git push -q origin HEAD
echo "pushed $(git rev-parse --short HEAD) to $(git remote get-url origin)"
