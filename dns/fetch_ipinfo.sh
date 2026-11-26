#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
lite_db="$SCRIPT_DIR/ipinfo_lite.mmdb"

if [[ -z "${IPINFO_TOKEN:-}" ]]; then
  if [[ -f "$lite_db" ]]; then
    echo "Using existing IPinfo Lite database: $lite_db"
    exit 0
  fi
  echo "Missing $lite_db; provide it locally or set IPINFO_TOKEN to download it" >&2
  exit 1
fi

lite_tmp="$SCRIPT_DIR/.ipinfo_lite.mmdb.tmp"
trap 'rm -f "$lite_tmp"' EXIT

# Hand the token to curl on stdin so it never appears in the process list or logs.
printf 'url = "https://ipinfo.io/data/ipinfo_lite.mmdb?token=%s"\n' "$IPINFO_TOKEN" |
  curl --config - --fail --location --silent --show-error --output "$lite_tmp"

mv "$lite_tmp" "$lite_db"
echo "Updated IPinfo Lite database: $lite_db"
