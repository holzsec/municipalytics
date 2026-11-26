#!/usr/bin/env python3

from __future__ import annotations

import argparse
import ipaddress
import json
import re
import subprocess
import sys
import tempfile
import idna
from collections import OrderedDict, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple


DNS_NAME_LABEL_RE = re.compile(
    r"^[A-Za-z0-9_](?:[A-Za-z0-9_-]{0,61}[A-Za-z0-9_])?$"
)

SPF_INCLUDE_RE = re.compile(r"(?<!\S)[+\-~?]?include:([^\s]+)", re.IGNORECASE)
SPF_REDIRECT_RE = re.compile(r"\bredirect=([^\s]+)", re.IGNORECASE)

SPF_A_RE = re.compile(
    r"(?<!\S)[+\-~?]?a(?::([^\s/]+))?(?:/\d{1,3})?(?://\d{1,3})?(?=\s|$)",
    re.IGNORECASE,
)
SPF_MX_RE = re.compile(
    r"(?<!\S)[+\-~?]?mx(?::([^\s/]+))?(?:/\d{1,3})?(?://\d{1,3})?(?=\s|$)",
    re.IGNORECASE,
)
SPF_EXISTS_RE = re.compile(r"(?<!\S)[+\-~?]?exists:([^\s]+)", re.IGNORECASE)
SPF_PTR_RE = re.compile(r"(?<!\S)[+\-~?]?ptr(?::([^\s]+))?(?=\s|$)", re.IGNORECASE)

SPF_IP4_RE = re.compile(
    r"(?<!\S)[+\-~?]?ip4:([0-9.]+(?:/\d{1,2})?)(?=\s|$)", re.IGNORECASE
)
SPF_IP6_RE = re.compile(
    r"(?<!\S)[+\-~?]?ip6:([0-9A-Fa-f:]+(?:/\d{1,3})?)(?=\s|$)", re.IGNORECASE
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Standalone SPF resolver/enricher using ZDNS only."
    )
    parser.add_argument("-i", "--input", required=True, help="Input file with one domain per line.")
    parser.add_argument("-o", "--output", required=True, help="Output JSON file.")
    parser.add_argument("--zdns-bin", default="zdns", help="Path to zdns binary.")
    parser.add_argument("--name-server", default="1.1.1.1", help="Resolver IP for ZDNS.")
    parser.add_argument("--spf-max-lookups", type=int, default=10,
                        help="Maximum recursive SPF include/redirect lookups per root domain.")
    parser.add_argument("--timeout", type=int, default=15, help="ZDNS timeout.")
    parser.add_argument("--retries", type=int, default=10, help="ZDNS retries.")
    parser.add_argument("--verbose", action="store_true", help="Verbose logging to stderr.")
    return parser.parse_args()


def is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


def normalize_hostname(value: str) -> str:
    return value.rstrip(".").strip().lower()


def looks_like_hostname(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    v = value.strip()
    if not v:
        return False
    if v.endswith("."):
        v = v[:-1]
    if not v or is_ip(v) or len(v) > 253:
        return False

    labels = v.split(".")
    if len(labels) < 2:
        return False

    for label in labels:
        if not label or len(label) > 63:
            return False
        if not DNS_NAME_LABEL_RE.fullmatch(label):
            return False
        if label.startswith("-") or label.endswith("-"):
            return False
    return True


def has_spf_macro(value: str) -> bool:
    return "%" in value


def clean_spf_domain(value: str) -> str:
    return normalize_hostname(value).split("/")[0]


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


def write_json(path: Path, obj: Any) -> None:
    with path.open("w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)


def build_multi_config(name_server: str, record_types: List[str]) -> str:
    lines = ["[Application Options]", f"name-servers={name_server}"]
    for record_type in record_types:
        lines.append(f"[{record_type}]")
    return "\n".join(lines) + "\n"


def run_zdns_multiple(
    names: List[str],
    record_types: List[str],
    zdns_bin: str,
    name_server: str,
    timeout: int,
    retries: int,
    verbose: bool = False,
) -> List[Dict[str, Any]]:
    if not names:
        return []

    config_text = build_multi_config(name_server, record_types)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".ini", delete=True) as tmp_config:
        tmp_config.write(config_text)
        tmp_config.flush()

        cmd = [
            zdns_bin,
            "MULTIPLE",
            f"--multi-config-file={tmp_config.name}",
            f"--timeout={timeout}",
            f"--retries={retries}",
        ]

        if verbose:
            print(f"[+] Running: {' '.join(cmd)} on {len(names)} name(s)", file=sys.stderr)

        proc = subprocess.run(
            cmd,
            input="\n".join(names) + "\n",
            text=True,
            capture_output=True,
            check=False,
        )

        if proc.returncode != 0:
            raise RuntimeError(
                f"zdns MULTIPLE failed with exit code {proc.returncode}\nSTDERR:\n{proc.stderr}"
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
                f"Failed to decode zdns MULTIPLE output line {lineno}: {exc}\nLine: {line}"
            ) from exc
    return rows


def run_zdns_module(
    names: List[str],
    module: str,
    zdns_bin: str,
    name_server: str,
    timeout: int,
    retries: int,
    verbose: bool = False,
) -> List[Dict[str, Any]]:
    if not names:
        return []

    cmd = [
        zdns_bin,
        f"--name-servers={name_server}",
        module,
        f"--timeout={timeout}",
        f"--retries={retries}",
    ]

    if verbose:
        print(f"[+] Running: {' '.join(cmd)} on {len(names)} name(s)", file=sys.stderr)

    proc = subprocess.run(
        cmd,
        input="\n".join(names) + "\n",
        text=True,
        capture_output=True,
        check=False,
    )

    if proc.returncode != 0:
        raise RuntimeError(
            f"zdns {module} failed with exit code {proc.returncode}\nSTDERR:\n{proc.stderr}"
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
                f"Failed to decode zdns {module} output line {lineno}: {exc}\nLine: {line}"
            ) from exc
    return rows


def build_name_to_row(rows: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        name = normalize_hostname(row.get("name", ""))
        if name:
            out[name] = row
    return out


def extract_spf_record_from_spf_row(row: Dict[str, Any]) -> str:
    try:
        spf = row["results"]["SPF"]["data"]["spf"]
        if isinstance(spf, str):
            return spf.strip()
    except (KeyError, TypeError):
        pass
    return ""


def parse_spf_record(spf_record: str, current_domain: str) -> Dict[str, Any]:
    recursive_domains: List[str] = []
    mechanism_domains: List[Dict[str, str]] = []
    literal_ips: List[Dict[str, str]] = []

    if not spf_record:
        return {
            "recursive_domains": [],
            "mechanism_domains": [],
            "literal_ips": [],
        }

    for raw in SPF_INCLUDE_RE.findall(spf_record):
        dom = clean_spf_domain(raw)
        if looks_like_hostname(dom) and not has_spf_macro(dom):
            recursive_domains.append(dom)
            mechanism_domains.append({"mechanism": "include", "domain": dom})

    for raw in SPF_REDIRECT_RE.findall(spf_record):
        dom = clean_spf_domain(raw)
        if looks_like_hostname(dom) and not has_spf_macro(dom):
            recursive_domains.append(dom)
            mechanism_domains.append({"mechanism": "redirect", "domain": dom})

    for raw in SPF_A_RE.findall(spf_record):
        dom = clean_spf_domain(raw) if raw else current_domain
        if looks_like_hostname(dom) and not has_spf_macro(dom):
            mechanism_domains.append({"mechanism": "a", "domain": dom})

    for raw in SPF_MX_RE.findall(spf_record):
        dom = clean_spf_domain(raw) if raw else current_domain
        if looks_like_hostname(dom) and not has_spf_macro(dom):
            mechanism_domains.append({"mechanism": "mx", "domain": dom})

    for raw in SPF_EXISTS_RE.findall(spf_record):
        dom = clean_spf_domain(raw)
        if looks_like_hostname(dom) and not has_spf_macro(dom):
            mechanism_domains.append({"mechanism": "exists", "domain": dom})

    for raw in SPF_PTR_RE.findall(spf_record):
        dom = clean_spf_domain(raw) if raw else current_domain
        if looks_like_hostname(dom) and not has_spf_macro(dom):
            mechanism_domains.append({"mechanism": "ptr", "domain": dom})

    for raw in SPF_IP4_RE.findall(spf_record):
        literal_ips.append({"mechanism": "ip4", "value": raw})

    for raw in SPF_IP6_RE.findall(spf_record):
        literal_ips.append({"mechanism": "ip6", "value": raw})

    recursive_domains = list(OrderedDict.fromkeys(recursive_domains))

    dedup_mech: List[Dict[str, str]] = []
    seen_mech: Set[Tuple[str, str]] = set()
    for item in mechanism_domains:
        key = (item["mechanism"], item["domain"])
        if key not in seen_mech:
            seen_mech.add(key)
            dedup_mech.append(item)

    dedup_ips: List[Dict[str, str]] = []
    seen_ips: Set[Tuple[str, str]] = set()
    for item in literal_ips:
        key = (item["mechanism"], item["value"])
        if key not in seen_ips:
            seen_ips.add(key)
            dedup_ips.append(item)

    return {
        "recursive_domains": recursive_domains,
        "mechanism_domains": dedup_mech,
        "literal_ips": dedup_ips,
    }


def extract_ip_entries_from_multiple_row(
    row: Dict[str, Any],
    mechanism: str | None = None,
) -> List[Dict[str, str]]:
    entries: List[Dict[str, str]] = []
    domain = normalize_hostname(row.get("name", ""))
    results = row.get("results", {})

    for rrtype in ("A", "AAAA"):
        rr = results.get(rrtype, {})
        answers = rr.get("data", {}).get("answers", [])
        for ans in answers:
            if not isinstance(ans, dict):
                continue
            answer = ans.get("answer")
            if isinstance(answer, str) and is_ip(answer):
                item = {"domain": domain, "record_type": rrtype, "ip": answer}
                if mechanism:
                    item["mechanism"] = mechanism
                entries.append(item)

    return entries


def extract_mx_hostnames_from_row(row: Dict[str, Any]) -> List[str]:
    hostnames: List[str] = []
    results = row.get("results", {})
    mx = results.get("MX", {})
    answers = mx.get("data", {}).get("answers", [])

    for ans in answers:
        if not isinstance(ans, dict):
            continue
        answer = ans.get("answer")
        if isinstance(answer, str) and looks_like_hostname(answer):
            hostnames.append(normalize_hostname(answer))

    return list(OrderedDict.fromkeys(hostnames))


def dedupe_result_entries(items: List[Dict[str, str]]) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    seen = set()
    for item in items:
        key = (
            item.get("domain"),
            item.get("record_type"),
            item.get("ip"),
            item.get("mechanism"),
            item.get("mx_source_domain"),
        )
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out


def resolve_spf_for_domains(
    domains: List[str],
    zdns_bin: str,
    name_server: str,
    timeout: int,
    retries: int,
    max_lookups: int = 10,
    verbose: bool = False,
) -> Dict[str, Any]:
    normalized_domains = [normalize_hostname(d) for d in domains]
    normalized_domains = list(OrderedDict.fromkeys(normalized_domains))

    results: Dict[str, Any] = OrderedDict()
    for domain in normalized_domains:
        results[domain] = {
            "spf_record": "",
            "spf_domains": [],
            "spf_mechanisms": [],
            "spf_literals": [],
            "spf": [],
        }

    spf_record_cache: Dict[str, str] = {}
    parsed_cache: Dict[str, Dict[str, Any]] = {}

    recursive_domains_by_root: Dict[str, List[str]] = {d: [] for d in normalized_domains}

    recursive_lookup_count: Dict[str, int] = {d: 0 for d in normalized_domains}

    mechanism_domains_by_root: Dict[str, List[Dict[str, str]]] = {d: [] for d in normalized_domains}
    literal_ips_by_root: Dict[str, List[Dict[str, str]]] = {d: [] for d in normalized_domains}

    frontier_map: Dict[str, Set[str]] = {d: {d} for d in normalized_domains}
    queried_spf_domains: Set[str] = set()

    round_idx = 0
    while frontier_map:
        round_idx += 1
        frontier = sorted(d for d in frontier_map.keys() if d not in queried_spf_domains)
        if not frontier:
            break

        if verbose:
            print(f"[+] SPF recursion round {round_idx}: querying {len(frontier)} domain(s)", file=sys.stderr)

        queried_spf_domains.update(frontier)

        spf_rows = run_zdns_module(
            names=frontier,
            module="SPF",
            zdns_bin=zdns_bin,
            name_server=name_server,
            timeout=timeout,
            retries=retries,
            verbose=verbose,
        )
        spf_map = build_name_to_row(spf_rows)

        next_frontier_map: Dict[str, Set[str]] = defaultdict(set)

        for domain in frontier:
            row = spf_map.get(domain, {})
            spf_record = extract_spf_record_from_spf_row(row)
            spf_record_cache[domain] = spf_record

            parsed = parse_spf_record(spf_record, domain)
            parsed_cache[domain] = parsed

            roots = frontier_map.get(domain, set())
            for root in roots:
                if root == domain and results[root]["spf_record"] == "":
                    results[root]["spf_record"] = spf_record

                mechanism_domains_by_root[root].extend(parsed["mechanism_domains"])
                literal_ips_by_root[root].extend(parsed["literal_ips"])

                for dep in parsed["recursive_domains"]:
                    if dep not in recursive_domains_by_root[root]:
                        if recursive_lookup_count[root] < max_lookups:
                            recursive_domains_by_root[root].append(dep)
                            recursive_lookup_count[root] += 1
                            next_frontier_map[dep].add(root)

        frontier_map = next_frontier_map

    a_aaaa_domains: Set[str] = set()
    mx_source_domains: Set[str] = set()

    for root in normalized_domains:
        dedup_mech: List[Dict[str, str]] = []
        seen_mech: Set[Tuple[str, str]] = set()
        for item in mechanism_domains_by_root[root]:
            key = (item["mechanism"], item["domain"])
            if key not in seen_mech:
                seen_mech.add(key)
                dedup_mech.append(item)

        dedup_ips: List[Dict[str, str]] = []
        seen_ips: Set[Tuple[str, str]] = set()
        for item in literal_ips_by_root[root]:
            key = (item["mechanism"], item["value"])
            if key not in seen_ips:
                seen_ips.add(key)
                dedup_ips.append(item)

        results[root]["spf_domains"] = recursive_domains_by_root[root]
        results[root]["spf_mechanisms"] = dedup_mech
        results[root]["spf_literals"] = dedup_ips

        a_aaaa_domains.add(root)
        for item in dedup_mech:
            mech = item["mechanism"]
            dom = item["domain"]
            if mech in {"a", "exists", "ptr", "include", "redirect"}:
                a_aaaa_domains.add(dom)
            elif mech == "mx":
                mx_source_domains.add(dom)

    mx_rows: List[Dict[str, Any]] = []
    mx_map: Dict[str, Dict[str, Any]] = {}
    mx_target_hosts: Set[str] = set()

    if mx_source_domains:
        if verbose:
            print(f"[+] Bulk MX lookup for {len(mx_source_domains)} domain(s)", file=sys.stderr)

        mx_rows = run_zdns_multiple(
            names=sorted(mx_source_domains),
            record_types=["MX"],
            zdns_bin=zdns_bin,
            name_server=name_server,
            timeout=timeout,
            retries=retries,
            verbose=verbose,
        )
        mx_map = build_name_to_row(mx_rows)

        for row in mx_rows:
            for host in extract_mx_hostnames_from_row(row):
                mx_target_hosts.add(host)

    aa_map: Dict[str, Dict[str, Any]] = {}
    all_aa_names = sorted(a_aaaa_domains | mx_target_hosts)
    if all_aa_names:
        if verbose:
            print(f"[+] Bulk A/AAAA lookup for {len(all_aa_names)} domain(s)", file=sys.stderr)

        aa_rows = run_zdns_multiple(
            names=all_aa_names,
            record_types=["A", "AAAA"],
            zdns_bin=zdns_bin,
            name_server=name_server,
            timeout=timeout,
            retries=retries,
            verbose=verbose,
        )
        aa_map = build_name_to_row(aa_rows)

    for root in normalized_domains:
        spf_entries: List[Dict[str, str]] = []

        for mech_item in results[root]["spf_mechanisms"]:
            mech = mech_item["mechanism"]
            dom = mech_item["domain"]

            if mech in {"a", "exists", "ptr", "include", "redirect"}:
                row = aa_map.get(dom)
                if row:
                    spf_entries.extend(extract_ip_entries_from_multiple_row(row, mechanism=mech))

            elif mech == "mx":
                mx_row = mx_map.get(dom)
                if not mx_row:
                    continue
                for host in extract_mx_hostnames_from_row(mx_row):
                    aa_row = aa_map.get(host)
                    if not aa_row:
                        continue
                    host_entries = extract_ip_entries_from_multiple_row(aa_row, mechanism="mx")
                    for entry in host_entries:
                        entry["mx_source_domain"] = dom
                    spf_entries.extend(host_entries)

        for lit in results[root]["spf_literals"]:
            if lit["mechanism"] == "ip4":
                spf_entries.append({
                    "domain": root,
                    "record_type": "IP4",
                    "ip": lit["value"],
                    "mechanism": "ip4",
                })
            elif lit["mechanism"] == "ip6":
                spf_entries.append({
                    "domain": root,
                    "record_type": "IP6",
                    "ip": lit["value"],
                    "mechanism": "ip6",
                })

        results[root]["spf"] = dedupe_result_entries(spf_entries)

    return results


def main() -> int:
    args = parse_args()
    input_path = Path(args.input)
    output_path = Path(args.output)

    if not input_path.exists():
        print(f"[-] Input file does not exist: {input_path}", file=sys.stderr)
        return 1

    try:
        domains = read_domains(input_path)
        if args.verbose:
            print(f"[+] Loaded {len(domains)} domain(s) from {input_path}", file=sys.stderr)

        if not domains:
            print("[-] Input file contains no domains.", file=sys.stderr)
            return 1

        results = resolve_spf_for_domains(
            domains=domains,
            zdns_bin=args.zdns_bin,
            name_server=args.name_server,
            timeout=args.timeout,
            retries=args.retries,
            max_lookups=args.spf_max_lookups,
            verbose=args.verbose,
        )

        write_json(output_path, results)

        if args.verbose:
            print(f"[+] Wrote SPF output to {output_path}", file=sys.stderr)

        return 0

    except KeyboardInterrupt:
        print("\n[-] Interrupted.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"[-] Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
