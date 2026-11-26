#!/usr/bin/env python3

from __future__ import annotations
import argparse
import csv
import json
import re
import sys
import time
import unicodedata
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlparse, urlencode
import urllib.request
import urllib.error

INPUT_PSV        = Path("output/wikidata_step2_gdpr.psv")
FALLBACK_INPUT_PSV = Path("output/wikidata_full.psv")
OUTPUT_PSV       = Path("output/wikidata_web_email.psv")
CHECKPOINT_JSON  = Path("output/wikidata_web_email_checkpoint.json")

ENDPOINT = "https://query.wikidata.org/sparql"
HEADERS  = {
    "User-Agent": "municipalytics-web-email-crawl/1.0 (https://github.com/holzsec/municipalytics)",
    "Accept":     "application/json",
}
BATCH_SIZE       = 1000
POST_BATCH_SIZE  = 500
SLEEP_BETWEEN    = 0.5
MAX_RETRIES      = 5
FAILED: list[dict] = []
USE_POST         = False
LAST_REQUEST_AT: float | None = None

COUNTRY_PID: dict[str, str] = {
    "AT": "P964",  "BE": "P1567", "BG": "P3990", "CY": "P4812",
    "CZ": "P7606", "DE": "P439",  "DK": "P1168", "EE": "P1140",
    "ES": "P772",  "FI": "P1203", "FR": "P374",
    "HU": "P939",  "IE": "P782",  "IS": "P782",  "IT": "P635",
    "LI": "P300",  "LT": "P300",  "LU": "P782",  "LV": "P1115",
    "MT": "P300",  "NL": "P382",  "NO": "P2504",
    "PT": "P6324", "RO": "P843",  "SE": "P525",  "SI": "P300",
    "SK": "P782",
}

COUNTRY_WIKIDATA_QIDS: dict[str, str] = {
    "AT": "Q40",  "BE": "Q31",  "BG": "Q219", "CY": "Q229", "CZ": "Q213",
    "DE": "Q183", "DK": "Q35",  "EE": "Q191", "ES": "Q29",  "FI": "Q33",
    "FR": "Q142", "HR": "Q224", "HU": "Q28",  "IE": "Q27",  "IS": "Q189",
    "IT": "Q38",  "LI": "Q347", "LT": "Q37",  "LU": "Q32",  "LV": "Q211",
    "MT": "Q233", "NL": "Q55",  "NO": "Q20",  "PL": "Q36",  "PT": "Q45",
    "RO": "Q218", "SE": "Q34",  "SI": "Q215", "SK": "Q214",
}

PID_ALIAS_COUNTRIES: set[str] = {"LI", "LT", "MT", "SI"}


HOSTNAME_RE = re.compile(r"(?!-)[a-z0-9-]{1,63}(?<!-)(\.(?!-)[a-z0-9-]{1,63}(?<!-))+")
EMAIL_SPLIT_RE = re.compile(r"[;,\s]+")


def normalize_domain(value: str | None) -> str | None:
    if not value:
        return None
    domain = unicodedata.normalize("NFKC", value).strip().strip(".").lower()
    if not domain:
        return None
    try:
        ascii_domain = domain.encode("idna").decode("ascii")
    except UnicodeError:
        ascii_domain = ""
    if not HOSTNAME_RE.fullmatch(ascii_domain):
        print(f"  skipping invalid domain {value!r}", file=sys.stderr)
        return None
    return domain


def extract_domain_from_url(url: str) -> str | None:
    try:
        h = urlparse(url.strip()).hostname
    except Exception:
        return None
    return normalize_domain(h.removeprefix("www.") if h else None)


def extract_domains_from_email(email: str) -> list[str]:
    domains = []
    for address in EMAIL_SPLIT_RE.split(email.strip().removeprefix("mailto:")):
        address = address.strip().removeprefix("mailto:").split("?", 1)[0]
        if "@" in address:
            domain = normalize_domain(address.rsplit("@", 1)[1])
            if domain and domain not in domains:
                domains.append(domain)
    return domains


def wait_for_rate_limit() -> None:
    global LAST_REQUEST_AT
    if LAST_REQUEST_AT is not None:
        elapsed = time.monotonic() - LAST_REQUEST_AT
        wait = SLEEP_BETWEEN - elapsed
        if wait > 0:
            print(f"  waiting {wait:.1f}s for WDQS rate limit")
            time.sleep(wait)
    LAST_REQUEST_AT = time.monotonic()


def run_sparql(query: str) -> dict:
    params = urlencode({"query": query, "format": "json"})
    url = f"{ENDPOINT}?{params}"
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            wait_for_rate_limit()
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as e:
            if e.code in {429, 500, 502, 503, 504} and attempt < MAX_RETRIES:
                retry_after = e.headers.get("Retry-After") if e.headers else None
                try:
                    wait = float(retry_after) if retry_after else 2 ** attempt
                except ValueError:
                    wait = 2 ** attempt
                print(f"  HTTP {e.code}, retry {attempt}/{MAX_RETRIES} in {wait}s")
                time.sleep(wait)
            else:
                raise
        except Exception as e:
            if attempt < MAX_RETRIES:
                wait = 2 ** attempt
                print(f"  {e}, retry {attempt}/{MAX_RETRIES} in {wait}s")
                time.sleep(wait)
            else:
                raise


def run_sparql_post(query: str) -> dict:
    data = urlencode({"query": query, "format": "json"}).encode("utf-8")
    headers = {
        **HEADERS,
        "Content-Type": "application/x-www-form-urlencoded; charset=utf-8",
    }
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            wait_for_rate_limit()
            req = urllib.request.Request(ENDPOINT, data=data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as e:
            if e.code in {429, 500, 502, 503, 504} and attempt < MAX_RETRIES:
                retry_after = e.headers.get("Retry-After") if e.headers else None
                try:
                    wait = float(retry_after) if retry_after else 2 ** attempt
                except ValueError:
                    wait = 2 ** attempt
                print(f"  HTTP {e.code}, POST retry {attempt}/{MAX_RETRIES} in {wait}s")
                time.sleep(wait)
            else:
                raise
        except Exception as e:
            if attempt < MAX_RETRIES:
                wait = 2 ** attempt
                print(f"  {e}, POST retry {attempt}/{MAX_RETRIES} in {wait}s")
                time.sleep(wait)
            else:
                raise


def safe_sparql(query: str, cc: str, gisco_ids: list[str], runner=None) -> dict:
    try:
        if runner is None:
            runner = run_sparql_post if USE_POST else run_sparql
        return runner(query)
    except Exception as e:
        FAILED.append({"cc": cc, "gisco_ids": list(gisco_ids), "error": str(e)})
        print(f"  [{cc}] batch FAILED after {MAX_RETRIES} retries "
              f"({len(gisco_ids)} municipalities): {e}")
        return {"results": {"bindings": []}}


def safe_sparql_post(query: str, cc: str, gisco_ids: list[str]) -> dict:
    return safe_sparql(query, cc, gisco_ids, runner=run_sparql_post)


def qid_batch_query(qids: list[str]) -> str:
    values = " ".join(f"wd:{q}" for q in qids)
    return f"""
SELECT ?item ?website ?email WHERE {{
  VALUES ?item {{ {values} }}
  OPTIONAL {{ ?item wdt:P856 ?website. }}
  OPTIONAL {{ ?item wdt:P968 ?email. }}
}}
"""


def code_lookup_value(cc: str, row: dict) -> str:
    if cc in PID_ALIAS_COUNTRIES and row.get("alias_1"):
        return row["alias_1"]
    return row["lookup_id"]


def code_batch_query(cc: str, pid: str, rows: list[dict]) -> str:
    code_values = " ".join(f'"{code_lookup_value(cc, r)}"' for r in rows)
    country_qid = COUNTRY_WIKIDATA_QIDS.get(cc, "")
    country_filter = f"?item wdt:P17 wd:{country_qid} ." if country_qid else ""
    return f"""
SELECT ?codeValue ?item ?website ?email WHERE {{
  VALUES ?codeValue {{ {code_values} }}
  ?item wdt:{pid} ?codeValue .
  {country_filter}
  OPTIONAL {{ ?item wdt:P856 ?website. }}
  OPTIONAL {{ ?item wdt:P968 ?email. }}
}}
"""


def parse_qid_results(bindings: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = defaultdict(lambda: {
        "websites": [], "emails": [], "web_domains": [], "email_domains": []
    })
    for b in bindings:
        qid = b["item"]["value"].rsplit("/", 1)[-1]
        r = out[qid]
        if "website" in b:
            url = b["website"]["value"]
            if url not in r["websites"]:
                r["websites"].append(url)
            d = extract_domain_from_url(url)
            if d and d not in r["web_domains"]:
                r["web_domains"].append(d)
        if "email" in b:
            email = b["email"]["value"]
            if email not in r["emails"]:
                r["emails"].append(email)
            for d in extract_domains_from_email(email):
                if d not in r["email_domains"]:
                    r["email_domains"].append(d)
    return dict(out)


def parse_code_results(bindings: list[dict], rows: list[dict], cc: str) -> dict[str, dict]:
    lookup_to_gisco = {code_lookup_value(cc, r): r["gisco_id"] for r in rows}

    out: dict[str, dict] = defaultdict(lambda: {
        "websites": [], "emails": [], "web_domains": [], "email_domains": []
    })
    for b in bindings:
        code_value = b.get("codeValue", {}).get("value")
        gisco = lookup_to_gisco.get(code_value)
        if not gisco:
            continue
        r = out[gisco]
        if "website" in b:
            url = b["website"]["value"]
            if url not in r["websites"]:
                r["websites"].append(url)
            d = extract_domain_from_url(url)
            if d and d not in r["web_domains"]:
                r["web_domains"].append(d)
        if "email" in b:
            email = b["email"]["value"]
            if email not in r["emails"]:
                r["emails"].append(email)
            for d in extract_domains_from_email(email):
                if d not in r["email_domains"]:
                    r["email_domains"].append(d)
    return dict(out)


def crawl_country_by_qid(cc: str, munis: list[dict], done: set[str]) -> dict[str, dict]:
    rows = [m for m in munis if m["wd_qid"] and m["gisco_id"] not in done]
    if not rows:
        return {}

    results: dict[str, dict] = {}
    qid_to_giscos: dict[str, list[str]] = defaultdict(list)
    for m in rows:
        qid_to_giscos[m["wd_qid"]].append(m["gisco_id"])

    for i in range(0, len(rows), BATCH_SIZE):
        batch = rows[i:i + BATCH_SIZE]
        qids  = sorted({m["wd_qid"] for m in batch})
        print(f"  [{cc}] QID batch {i+1}–{min(i+BATCH_SIZE, len(rows))}/{len(rows)}")
        data  = safe_sparql(qid_batch_query(qids), cc, [m["gisco_id"] for m in batch])
        parsed = parse_qid_results(data["results"]["bindings"])
        for qid, enrichment in parsed.items():
            for gisco in qid_to_giscos.get(qid, []):
                results[gisco] = enrichment
        for m in batch:
            if m["gisco_id"] not in results:
                results[m["gisco_id"]] = {
                    "websites": [], "emails": [], "web_domains": [], "email_domains": []
                }
    return results


def crawl_country_by_code(cc: str, munis: list[dict], done: set[str]) -> dict[str, dict]:
    pid = COUNTRY_PID.get(cc)
    rows = [m for m in munis if not m["wd_qid"] and m["gisco_id"] not in done]
    if not rows or not pid:
        if rows and not pid:
            print(f"  [{cc}] no bridge property known, skipping {len(rows)} munis without QID")
        return {}

    results: dict[str, dict] = {}
    for i in range(0, len(rows), BATCH_SIZE):
        batch = rows[i:i + BATCH_SIZE]
        print(f"  [{cc}] code batch {i+1}–{min(i+BATCH_SIZE, len(rows))}/{len(rows)} (pid={pid})")
        data = safe_sparql(code_batch_query(cc, pid, batch), cc, [m["gisco_id"] for m in batch])
        parsed = parse_code_results(data["results"]["bindings"], batch, cc)
        results.update(parsed)
        for m in batch:
            if m["gisco_id"] not in results:
                results[m["gisco_id"]] = {
                    "websites": [], "emails": [], "web_domains": [], "email_domains": []
                }
    return results


def post_one_batch(cc: str, munis: list[dict], done: set[str], batch_size: int) -> tuple[str, list[dict], dict[str, dict]]:
    pid = COUNTRY_PID.get(cc)
    if pid:
        batch = [dict(m, wd_qid="") for m in munis if m["gisco_id"] not in done][:batch_size]
        data = safe_sparql_post(code_batch_query(cc, pid, batch), cc, [m["gisco_id"] for m in batch])
        parsed = parse_code_results(data["results"]["bindings"], batch, cc)
        return f"code pid={pid}", batch, parsed

    batch = [m for m in munis if m["wd_qid"] and m["gisco_id"] not in done][:batch_size]
    data = safe_sparql_post(qid_batch_query([m["wd_qid"] for m in batch]), cc, [m["gisco_id"] for m in batch])
    parsed_by_qid = parse_qid_results(data["results"]["bindings"])
    qid_to_giscos: dict[str, list[str]] = defaultdict(list)
    for m in batch:
        qid_to_giscos[m["wd_qid"]].append(m["gisco_id"])
    parsed = {}
    for qid, enrichment in parsed_by_qid.items():
        for gisco in qid_to_giscos.get(qid, []):
            parsed[gisco] = enrichment
    return "qid", batch, parsed


OUTPUT_FIELDS = [
    "country_code", "gisco_id", "lau_name", "wd_qid",
    "websites", "emails", "web_domains", "email_domains",
    "n_websites", "n_emails",
]


def load_input(path: Path, countries: list[str] | None) -> dict[str, list[dict]]:
    by_country: dict[str, list[dict]] = defaultdict(list)
    with open(path) as f:
        reader = csv.DictReader(f, delimiter="|")
        for row in reader:
            cc = row["country_code"]
            if countries and cc not in countries:
                continue
            aliases = []
            lookup_id = row["lookup_id"]
            digits_lookup = row["digits_lookup"]
            lau_name  = row["lau_name"]
            wd_qid    = row.get("wd_qid", "").strip()
            by_country[cc].append({
                "gisco_id":      row["gisco_id"],
                "lau_name":      lau_name,
                "country_code":  cc,
                "wd_qid":        wd_qid,
                "lookup_id":     lookup_id,
                "digits_lookup": digits_lookup,
                "alias_1":       row.get("wd_iso3166_2", "").strip() or "",
                "alias_2":       "",
            })
    return dict(by_country)


def existing_input_path() -> Path:
    if INPUT_PSV.exists():
        return INPUT_PSV
    if FALLBACK_INPUT_PSV.exists():
        return FALLBACK_INPUT_PSV
    raise FileNotFoundError(f"Neither {INPUT_PSV} nor {FALLBACK_INPUT_PSV} exists")


def load_checkpoint(path: Path) -> dict[str, dict]:
    if path.exists():
        with open(path) as f:
            return json.load(f)
    return {}


def save_checkpoint(path: Path, results: dict[str, dict]) -> None:
    with open(path, "w") as f:
        json.dump(results, f)


def load_existing_rows_except(path: Path, excluded_countries: list[str] | None) -> list[dict]:
    if not path.exists() or not excluded_countries:
        return []
    excluded = set(excluded_countries)
    with open(path, newline="") as f:
        reader = csv.DictReader(f, delimiter="|")
        return [row for row in reader if row.get("country_code") not in excluded]


def merge_subset_output(path: Path, retained_rows: list[dict]) -> None:
    if not retained_rows or not path.exists():
        return
    with open(path, newline="") as f:
        reader = csv.DictReader(f, delimiter="|")
        fresh_rows = list(reader)
        fieldnames = reader.fieldnames or OUTPUT_FIELDS
    combined = retained_rows + fresh_rows
    combined.sort(key=lambda r: (r.get("country_code", ""), r.get("gisco_id", "")))
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, delimiter="|", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(combined)


def write_country(path: Path, munis: list[dict], results: dict[str, dict], first: bool) -> None:
    mode = "w" if first else "a"
    with open(path, mode, newline="") as f:
        writer = csv.DictWriter(f, fieldnames=OUTPUT_FIELDS, delimiter="|", extrasaction="ignore")
        if first:
            writer.writeheader()
        for m in munis:
            r = results.get(m["gisco_id"], {})
            websites      = r.get("websites", [])
            emails        = r.get("emails", [])
            web_domains   = r.get("web_domains", [])
            email_domains = r.get("email_domains", [])
            writer.writerow({
                "country_code":  m["country_code"],
                "gisco_id":      m["gisco_id"],
                "lau_name":      m["lau_name"],
                "wd_qid":        m["wd_qid"],
                "websites":      ";".join(websites),
                "emails":        ";".join(emails),
                "web_domains":   ";".join(web_domains),
                "email_domains": ";".join(email_domains),
                "n_websites":    len(websites),
                "n_emails":      len(emails),
            })


def main() -> None:
    global BATCH_SIZE, CHECKPOINT_JSON, MAX_RETRIES, OUTPUT_PSV, SLEEP_BETWEEN, USE_POST
    parser = argparse.ArgumentParser(description="Crawl Wikidata P856/P968 for all municipalities")
    parser.add_argument("--resume",  action="store_true", help="Resume from checkpoint")
    parser.add_argument("--country", nargs="+", metavar="CC", help="Limit to these country codes")
    parser.add_argument("--output-dir", default="output",
                        help="Directory for wikidata_web_email.psv and checkpoint (default output)")
    parser.add_argument("--post", action="store_true",
                        help="Use SPARQL POST requests for the normal crawl")
    parser.add_argument("--prefer-code", action="store_true",
                        help="Probe country code bridges before QID lookup; default is QID-first")
    parser.add_argument("--batch-size", type=int, default=BATCH_SIZE,
                        help=f"Rows per normal crawl batch (default {BATCH_SIZE})")
    parser.add_argument("--sleep-between", type=float, default=SLEEP_BETWEEN,
                        help=f"Seconds to wait between normal crawl batches (default {SLEEP_BETWEEN})")
    parser.add_argument("--max-retries", type=int, default=5,
                        help="Max SPARQL retries per batch before giving up (default 5); "
                             "batches that still fail are logged to err.log, not fatal")
    parser.add_argument("--err-log", default="err.log",
                        help="File to write failed (gisco_id, error) lines to (default err.log)")
    parser.add_argument("--post-500-one-batch", action="store_true",
                        help="Dry-test one 500-row SPARQL POST batch, then exit without writing output")
    parser.add_argument("--post-batch-size", type=int, default=POST_BATCH_SIZE,
                        help=f"Batch size for --post-500-one-batch dry tests (default {POST_BATCH_SIZE})")
    args = parser.parse_args()
    BATCH_SIZE = args.batch_size
    MAX_RETRIES = args.max_retries
    SLEEP_BETWEEN = args.sleep_between
    USE_POST = args.post

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    OUTPUT_PSV = output_dir / "wikidata_web_email.psv"
    CHECKPOINT_JSON = output_dir / "wikidata_web_email_checkpoint.json"

    input_path = existing_input_path()
    print(f"Reading {input_path}")
    all_munis = load_input(input_path, args.country)
    total = sum(len(v) for v in all_munis.values())
    print(f"Loaded {total} municipalities across {len(all_munis)} countries")

    retained_rows = load_existing_rows_except(OUTPUT_PSV, args.country)
    if retained_rows:
        print(f"Retaining {len(retained_rows)} existing rows outside selected countries")

    results: dict[str, dict] = {}
    if args.resume:
        results = load_checkpoint(CHECKPOINT_JSON)
        print(f"Resumed {len(results)} already-done municipalities from checkpoint")

    done = set(results.keys())

    ordered = sorted(all_munis.items(), key=lambda kv: len(kv[1]))

    if args.post_500_one_batch:
        if not ordered:
            raise SystemExit("No municipalities selected for --post-500-one-batch")
        cc, munis = ordered[0]
        mode, batch, parsed = post_one_batch(cc, munis, done, args.post_batch_size)
        n_web = sum(1 for r in parsed.values() if r.get("web_domains"))
        n_email = sum(1 for r in parsed.values() if r.get("email_domains"))
        print(f"[{cc}] POST {args.post_batch_size} one-batch test via {mode}")
        print(f"  sent: {len(batch)} municipalities")
        print(f"  matched: {len(parsed)} municipalities")
        print(f"  with website domain: {n_web}")
        print(f"  with email domain: {n_email}")
        if FAILED:
            print(f"  failed batch requests: {len(FAILED)}")
        return

    already_done = {cc for cc, munis in ordered if all(m["gisco_id"] in done for m in munis)}

    first_write = True
    for cc, munis in ordered:
        if cc in already_done:
            write_country(OUTPUT_PSV, munis, results, first=first_write)
            first_write = False
            print(f"[{cc}] already done, written to output")

    for cc, munis in ordered:
        if cc in already_done:
            continue
        remaining = [m for m in munis if m["gisco_id"] not in done]
        print(f"[{cc}] {len(remaining)}/{len(munis)} municipalities to crawl")

        pid = COUNTRY_PID.get(cc)
        if pid and args.prefer_code:
            probe = [dict(m, wd_qid="") for m in munis if m["gisco_id"] not in done][:BATCH_SIZE]
            probe_data = safe_sparql(code_batch_query(cc, pid, probe), cc, [m["gisco_id"] for m in probe])
            probe_parsed = parse_code_results(probe_data["results"]["bindings"], probe, cc)
            n_items = sum(1 for b in probe_data["results"]["bindings"]
                          if b.get("item", {}).get("value"))
            if n_items > 0:
                print(f"  [{cc}] code path works ({n_items} items in probe), continuing")
                remaining_after_probe = [dict(m, wd_qid="") for m in munis
                                         if m["gisco_id"] not in done
                                         and m["gisco_id"] not in probe_parsed]
                rest_results = crawl_country_by_code(cc, remaining_after_probe, done | set(probe_parsed.keys()))
                country_results = {**probe_parsed, **rest_results}
                for m in probe:
                    country_results.setdefault(m["gisco_id"], {
                        "websites": [], "emails": [], "web_domains": [], "email_domains": []
                    })
            else:
                print(f"  [{cc}] code path returned 0 items, falling back to QID")
                country_results = crawl_country_by_qid(cc, munis, done)
        else:
            qid_results = crawl_country_by_qid(cc, munis, done)
            country_results = dict(qid_results)
            if pid:
                code_results = crawl_country_by_code(cc, munis, done | set(qid_results))
                country_results.update(code_results)

        results.update(country_results)
        done = set(results.keys())

        save_checkpoint(CHECKPOINT_JSON, results)
        write_country(OUTPUT_PSV, munis, results, first=first_write)
        first_write = False
        print(f"[{cc}] done — {len(results)} total")

    n_with_web   = sum(1 for r in results.values() if r.get("web_domains"))
    n_with_email = sum(1 for r in results.values() if r.get("email_domains"))
    n_multi_web  = sum(1 for r in results.values() if len(r.get("web_domains", [])) > 1)
    n_multi_email = sum(1 for r in results.values() if len(r.get("email_domains", [])) > 1)
    merge_subset_output(OUTPUT_PSV, retained_rows)

    print(f"\nDone.")
    print(f"  {n_with_web:>6} municipalities with ≥1 website   ({n_multi_web} with >1)")
    print(f"  {n_with_email:>6} municipalities with ≥1 email     ({n_multi_email} with >1)")

    if FAILED:
        seen: dict[str, tuple[str, str]] = {}
        for f in FAILED:
            for gid in f["gisco_ids"]:
                seen.setdefault(gid, (f["cc"], f["error"]))
        print(f"\n⚠ {len(FAILED)} batch request(s) failed after {MAX_RETRIES} retries, "
              f"covering {len(seen)} distinct municipalities. Re-run (--resume, or "
              f"--country for the affected codes) once WDQS is healthy:")
        with open(args.err_log, "w", encoding="utf-8") as fh:
            fh.write(f"# cc\tgisco_id\terror — {len(FAILED)} failed batch requests, "
                     f"{len(seen)} municipalities\n")
            for gid, (cc, err) in sorted(seen.items()):
                line = f"{cc}\t{gid}\t{err}"
                print(f"  {line}")
                fh.write(line + "\n")
        print(f"  → written to {args.err_log}")
    else:
        print("  All batches succeeded (no failed municipalities).")


if __name__ == "__main__":
    main()
