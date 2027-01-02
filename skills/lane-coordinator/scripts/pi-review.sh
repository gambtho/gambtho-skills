#!/usr/bin/env bash
# Independent review with the author's family given as an argument.
# Usage: pi-review.sh <author-family> <prompt-file> <out-prefix>
set -euo pipefail

if [[ $# -ne 3 ]]; then
  echo "usage: pi-review.sh <author-family> <prompt-file> <out-prefix>" >&2
  exit 2
fi
source "$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)/review-run.sh"
review_run pi-review.sh "$1" "$2" "$3"
