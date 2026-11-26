#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: run_all.sh --psv FILE --out-dir DIR [--python PYTHON] [--zdns-bin FILE]

Runs the Municipalytics ZDNS resolver for every country in a web/email PSV.
The output directory should be the timestamped directory created by run_dns.py.
An existing ipinfo_lite.mmdb is reused. Set IPINFO_TOKEN to refresh it.
EOF
}

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PSV_FILE=""
OUT_DIR=""
PYTHON_BIN="python3"
ZDNS_BIN="${MUNICIPALYTICS_ZDNS_BIN:-$SCRIPT_DIR/zdns}"
while (($#)); do
  case "$1" in
    --psv) PSV_FILE="${2:?missing value for --psv}"; shift 2 ;;
    --out-dir) OUT_DIR="${2:?missing value for --out-dir}"; shift 2 ;;
    --python) PYTHON_BIN="${2:?missing value for --python}"; shift 2 ;;
    --zdns-bin) ZDNS_BIN="${2:?missing value for --zdns-bin}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

for value in PSV_FILE OUT_DIR; do
  if [[ -z "${!value}" ]]; then
    echo "Missing required argument for $value" >&2
    usage >&2
    exit 2
  fi
done
if [[ ! -f "$PSV_FILE" ]]; then
  echo "Missing PSV: $PSV_FILE" >&2
  exit 1
fi
for file in fetch.py fetch_spf.py analyze.py evaluate_shares.py fetch_ipinfo.sh; do
  if [[ ! -f "$SCRIPT_DIR/$file" ]]; then
    echo "Missing resolver component: $SCRIPT_DIR/$file" >&2
    exit 1
  fi
done
if [[ ! -x "$ZDNS_BIN" ]]; then
  echo "Missing executable ZDNS binary: $ZDNS_BIN" >&2
  exit 1
fi
command -v "$PYTHON_BIN" >/dev/null
command -v jq >/dev/null

mkdir -p "$OUT_DIR"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

(cd "$SCRIPT_DIR" && bash ./fetch_ipinfo.sh)

mapfile -t countries < <(
  awk -F'|' 'NR > 1 && $1 != "" { print $1 }' "$PSV_FILE" | sort -u
)
if ((${#countries[@]} == 0)); then
  echo "No countries found in $PSV_FILE" >&2
  exit 1
fi

processed=0
for country in "${countries[@]}"; do
  country_lc="$(printf '%s' "$country" | tr '[:upper:]' '[:lower:]')"
  domains_tmp="$TMP_DIR/${country_lc}_domains.txt"
  results_out="$OUT_DIR/${country}_results.json"
  spf_out="$OUT_DIR/${country}_spf.json"
  analyzed_out="$OUT_DIR/${country}_processed.json"
  shares_out="$OUT_DIR/${country}_shares.json"
  condensed_out="$OUT_DIR/${country}_condensed.txt"

  echo "=== Resolving $country ==="
  awk -F'|' -v c="$country" '
    NR == 1 {
      for (i = 1; i <= NF; i++) {
        if ($i == "country_code") country_col = i
        if ($i == "web_domains") web_col = i
        if ($i == "email_domains") email_col = i
      }
      if (!country_col || !web_col || !email_col) {
        print "Required PSV columns are missing" > "/dev/stderr"
        exit 1
      }
      next
    }
    $country_col == c {
      if ($web_col != "") {
        n = split($web_col, web, ";")
        for (i = 1; i <= n; i++) {
          gsub(/^[[:space:]]+|[[:space:]]+$/, "", web[i])
          if (web[i] != "") {
            print web[i]
            if (web[i] ~ /^www\./) print substr(web[i], 5)
            else print "www." web[i]
          }
        }
      }
      if ($email_col != "") {
        n = split($email_col, mail, ";")
        for (i = 1; i <= n; i++) {
          gsub(/^[[:space:]]+|[[:space:]]+$/, "", mail[i])
          if (mail[i] != "") print mail[i]
        }
      }
    }
  ' "$PSV_FILE" | sort -u > "$domains_tmp"

  if [[ ! -s "$domains_tmp" ]]; then
    echo "No domains for $country; skipping"
    continue
  fi

  "$PYTHON_BIN" "$SCRIPT_DIR/fetch.py" \
    -i "$domains_tmp" -o "$results_out" --zdns-bin "$ZDNS_BIN" --verbose
  "$PYTHON_BIN" "$SCRIPT_DIR/fetch_spf.py" \
    -i "$domains_tmp" -o "$spf_out" --zdns-bin "$ZDNS_BIN" --verbose
  (cd "$SCRIPT_DIR" && "$PYTHON_BIN" ./analyze.py "$results_out" "$spf_out") > "$analyzed_out"
  if [[ ! -s "$analyzed_out" ]]; then
    echo "Analysis produced no records for $country" >&2
    exit 1
  fi
  "$PYTHON_BIN" "$SCRIPT_DIR/evaluate_shares.py" \
    --current-country "$country" "$analyzed_out" "$shares_out"
  jq -c '
    {name,
     domain:{org:.domain_ip_analysis.organization_countries,hosted:.domain_ip_analysis.hosted_countries},
     mx:{org:.mx_analysis.organization_countries,hosted:.mx_analysis.hosted_countries},
     ns:{org:.ns_analysis.organization_countries,hosted:.ns_analysis.hosted_countries},
     spf:{org:((.spf_analysis // {}).organization_countries // []),
          hosted:((.spf_analysis // {}).hosted_countries // [])}}
  ' "$analyzed_out" > "$condensed_out"
  processed=$((processed + 1))
done

if ((processed == 0)); then
  echo "Resolver produced no country outputs" >&2
  exit 1
fi
echo "DNS resolution complete: $processed countries in $OUT_DIR"
