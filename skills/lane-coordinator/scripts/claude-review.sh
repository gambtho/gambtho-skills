#!/usr/bin/env bash
# Independent review for work a GPT-family lane wrote.
# Usage: claude-review.sh <prompt-file> <out-prefix>
# Set REVIEW_MODEL_AUTHOR_FAMILY when another family wrote the work. review-model picks the
# reviewer from review-models.json, so the script's name does not decide which CLI runs.
set -euo pipefail

if [[ $# -ne 2 ]]; then
  echo "usage: claude-review.sh <prompt-file> <out-prefix>" >&2
  exit 2
fi
source "$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)/review-run.sh"
review_run claude-review.sh "${REVIEW_MODEL_AUTHOR_FAMILY:-gpt}" "$1" "$2"
