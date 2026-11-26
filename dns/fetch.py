#!/usr/bin/env python3

from __future__ import annotations
import traceback
import argparse
import ipaddress
import json
import subprocess
import sys
import tempfile
import idna
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, List, Set


HOSTNAME_FIELDS = {
    "answer",
    "ns",
    "target",
    "exchange",
    "mx",
    "mname",
}


FIRST_PASS_RECORD_TYPES = [
    "A",
    "AAAA",
    "MX",
    "NS",
    "TXT",
    "SOA",
    "DMARC",
    "DNSKEY",
    "DS",
    "TLSA",
]

FOLLOWUP_RECORD_TYPES = [
    "A",
    "AAAA",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run first-pass and follow-up ZDNS lookups and enrich results with "
            "resolved hostname targets."
        )
    )
    parser.add_argument(
        "-i", "--input",
        required=True,
        help="Path to input domain list file (one domain per line).",
    )
    parser.add_argument(
        "-o", "--output",
        required=True,
        help="Path to output enriched JSONL file.",
    )
    parser.add_argument(
        "--zdns-bin",
        default="zdns",
        help="Path to the zdns binary (default: zdns).",
    )
    parser.add_argument(
        "--first-types",
        default=",".join(FIRST_PASS_RECORD_TYPES),
        help="Comma-separated first-pass record types.",
    )
    parser.add_argument(
        "--followup-types",
        default=",".join(FOLLOWUP_RECORD_TYPES),
        help="Comma-separated follow-up record types.",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Print progress information to stderr.",
    )
    return parser.parse_args()


def is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


def normalize_hostname(value: str) -> str:
    return value.rstrip(".").strip().lower()


import re
from typing import Any

DNS_NAME_LABEL_RE = re.compile(r"^[A-Za-z0-9_](?:[A-Za-z0-9_-]{0,61}[A-Za-z0-9_])?$")


def looks_like_hostname(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    v = value.strip()
    if not v:
        return False
    if v.endswith("."):
        v = v[:-1]
    if not v:
        return False
    if is_ip(v):
        return False
    if len(v) > 253:
        return False
    labels = v.split(".")
    if len(labels) < 2:
        return False
    for label in labels:
        if not label:
            return False
        if len(label) > 63:
            return False
        if not DNS_NAME_LABEL_RE.fullmatch(label):
            return False
        if label.startswith("-") or label.endswith("-"):
            return False
    return True


def extract_hostnames_from_obj(obj: Any, found: Set[str]) -> None:
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in HOSTNAME_FIELDS and looks_like_hostname(value):
                found.add(normalize_hostname(value))
            extract_hostnames_from_obj(value, found)
    elif isinstance(obj, list):
        for item in obj:
            extract_hostnames_from_obj(item, found)


def build_multi_config(record_types: List[str]) -> str:
    lines = ["[Application Options]", "name-servers=1.1.1.1"]
    for record_type in record_types:
        lines.append(f"[{record_type}]")
    return "\n".join(lines) + "\n"


def run_zdns_multiple(
    names: List[str],
    record_types: List[str],
    zdns_bin: str,
    verbose: bool = False,
) -> List[Dict[str, Any]]:
    if not names:
        return []

    config_text = build_multi_config(record_types)

    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        suffix=".ini",
        delete=True,
    ) as tmp_config:
        tmp_config.write(config_text)
        tmp_config.flush()

        cmd = [zdns_bin, "MULTIPLE", f"--multi-config-file={tmp_config.name}", "--timeout=15", "--retries=10"]

        if verbose:
            print(
                f"[+] Running: {' '.join(cmd)} on {len(names)} name(s)",
                file=sys.stderr,
            )

        proc = subprocess.run(
            cmd,
            input="\n".join(names) + "\n",
            text=True,
            capture_output=True,
            check=False,
        )

        if proc.returncode != 0:
            raise RuntimeError(
                f"zdns failed with exit code {proc.returncode}\n"
                f"STDERR:\n{proc.stderr}"
            )

    rows: List[Dict[str, Any]] = []
    for lineno, line in enumerate(proc.stdout.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                f"Failed to decode zdns output line {lineno}: {exc}\nLine: {line}"
            ) from exc

    return rows


def read_domains(path: Path) -> List[str]:
    domains: List[str] = []
    with path.open("r", encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            raw = line.strip().strip(".")
            if not raw:
                continue
            try:
                domain = idna.encode(raw, uts46=True).decode()
            except (idna.IDNAError, UnicodeError) as exc:
                print(f"[!] Skipping invalid domain on line {lineno}: {raw!r} ({exc})", file=sys.stderr)
                continue
            domains.append(domain)
    return domains


def collect_followup_targets(rows: List[Dict[str, Any]]) -> List[str]:
    targets: Set[str] = set()
    for row in rows:
        extract_hostnames_from_obj(row.get("results", {}), targets)

    cleaned = sorted(
        t for t in targets
        if t and not is_ip(t) and " " not in t and len(t) <= 253
    )
    return cleaned


def build_resolved_map(rows: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    resolved_map: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        name = normalize_hostname(row.get("name", ""))
        if name:
            resolved_map[name] = row
    return resolved_map


def attach_followup_results(
    rows: List[Dict[str, Any]],
    resolved_map: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    enriched_rows: List[Dict[str, Any]] = []

    for row in rows:
        local_targets: Set[str] = set()
        extract_hostnames_from_obj(row.get("results", {}), local_targets)

        resolved_targets: "OrderedDict[str, Any]" = OrderedDict()
        for target in sorted(normalize_hostname(t) for t in local_targets):
            if target in resolved_map:
                resolved_targets[target] = resolved_map[target]

        new_row = dict(row)
        new_row["resolved_targets"] = resolved_targets
        enriched_rows.append(new_row)

    return enriched_rows


def write_jsonl(path: Path, rows: List[Dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")


def main() -> int:
    args = parse_args()

    input_path = Path(args.input)
    output_path = Path(args.output)

    first_pass_types = [t.strip().upper() for t in args.first_types.split(",") if t.strip()]
    followup_types = [t.strip().upper() for t in args.followup_types.split(",") if t.strip()]

    if not input_path.exists():
        print(f"[-] Input file does not exist: {input_path}", file=sys.stderr)
        return 1

    if not first_pass_types:
        print("[-] No first-pass record types specified.", file=sys.stderr)
        return 1

    if not followup_types:
        print("[-] No follow-up record types specified.", file=sys.stderr)
        return 1

    try:
        domains = read_domains(input_path)
        if args.verbose:
            print(f"[+] Loaded {len(domains)} domain(s) from {input_path}", file=sys.stderr)

        if not domains:
            print("[-] Input file contains no domains.", file=sys.stderr)
            return 1

        first_pass_rows = run_zdns_multiple(
            names=domains,
            record_types=first_pass_types,
            zdns_bin=args.zdns_bin,
            verbose=args.verbose,
        )

        if args.verbose:
            print(f"[+] First pass produced {len(first_pass_rows)} JSON row(s)", file=sys.stderr)

        targets = collect_followup_targets(first_pass_rows)
        if args.verbose:
            print(f"[+] Found {len(targets)} unique hostname target(s) for follow-up", file=sys.stderr)

        resolved_map: Dict[str, Dict[str, Any]] = {}
        if targets:
            followup_rows = run_zdns_multiple(
                names=targets,
                record_types=followup_types,
                zdns_bin=args.zdns_bin,
                verbose=args.verbose,
            )
            resolved_map = build_resolved_map(followup_rows)

            if args.verbose:
                print(f"[+] Follow-up pass produced {len(followup_rows)} JSON row(s)", file=sys.stderr)

        enriched_rows = attach_followup_results(first_pass_rows, resolved_map)
        write_jsonl(output_path, enriched_rows)

        if args.verbose:
            print(f"[+] Wrote enriched output to {output_path}", file=sys.stderr)

        return 0

    except KeyboardInterrupt:
        print("\n[-] Interrupted.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"[-] Error: {exc}", file=sys.stderr)
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
