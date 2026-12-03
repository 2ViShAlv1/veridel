#!/usr/bin/env bash
# Publish the committed tree as a Hugging Face Docker Space (the public demo).
#   scripts/deploy_hf_space.sh <hf-username>/<space-name>
# Needs `hf auth login` with a write token. Uploads only what `git archive HEAD` contains, so nothing ignored or
# uncommitted (.env, demo/data, .venv) can leak.
set -euo pipefail
SPACE=${1:?usage: scripts/deploy_hf_space.sh <user>/<space>}
HF=${HF:-hf}
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
git archive HEAD | tar -x -C "$STAGE"
cp deploy/hf/Dockerfile "$STAGE/Dockerfile"
cp deploy/hf/SPACE_README.md "$STAGE/README.md"
rm -rf "$STAGE/docs/screenshots" "$STAGE/eval" "$STAGE"/*.pdf "$STAGE/VERIDEL_MASTER_PROMPT.md"
$HF repos create "$SPACE" --repo-type space --space-sdk docker --public --flavor cpu-basic --exist-ok
$HF upload "$SPACE" "$STAGE" . --repo-type space --commit-message "Deploy $(git rev-parse --short HEAD)"
echo "Space: https://huggingface.co/spaces/$SPACE   App: https://${SPACE/\//-}.hf.space"
