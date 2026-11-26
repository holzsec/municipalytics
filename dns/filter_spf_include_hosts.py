#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path


def pair(record: dict) -> tuple[str, str]:
    return str(record.get("domain", "")), str(record.get("ip", ""))


def atomic_json(path: Path, value, *, pretty: bool) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(
            value,
            handle,
            ensure_ascii=False,
            indent=2 if pretty else None,
            separators=None if pretty else (",", ":"),
        )
        handle.write("\n")
    os.replace(temporary, path)


def filter_country(spf_path: Path, processed_path: Path, apply: bool) -> dict:
    with spf_path.open(encoding="utf-8") as handle:
        spf_data = json.load(handle)

    invalid_by_root: dict[str, set[tuple[str, str]]] = {}
    spf_removed = 0
    affected_domains = 0
    for root_domain, data in spf_data.items():
        expanded = data.get("spf") or []
        mechanisms_by_pair: dict[tuple[str, str], set[str]] = {}
        for record in expanded:
            mechanisms_by_pair.setdefault(pair(record), set()).add(str(record.get("mechanism", "")))
        invalid = {
            address for address, mechanisms in mechanisms_by_pair.items()
            if mechanisms == {"include"}
        }
        if not invalid:
            continue
        filtered = [
            record for record in expanded
            if not (record.get("mechanism") == "include" and pair(record) in invalid)
        ]
        removed = len(expanded) - len(filtered)
        if removed:
            invalid_by_root[root_domain] = invalid
            data["spf"] = filtered
            spf_removed += removed
            affected_domains += 1

    processed_removed = 0
    processed_affected = 0
    temporary = processed_path.with_name(f".{processed_path.name}.tmp")
    output = temporary.open("w", encoding="utf-8") if apply else None
    try:
        with processed_path.open(encoding="utf-8") as source:
            for line in source:
                if not line.strip():
                    continue
                record = json.loads(line)
                invalid = invalid_by_root.get(record.get("name", ""), set())
                analysis = record.get("spf_analysis") or {}
                hosts = analysis.get("spf_hosts") or []
                filtered = [host for host in hosts if pair(host) not in invalid]
                removed = len(hosts) - len(filtered)
                if removed:
                    analysis["spf_hosts"] = filtered
                    analysis["organization_countries"] = sorted({
                        host["organization_country"] for host in filtered
                        if host.get("organization_country")
                    })
                    analysis["hosted_countries"] = sorted({
                        host["hosted_country"] for host in filtered
                        if host.get("hosted_country")
                    })
                    processed_removed += removed
                    processed_affected += 1
                if output:
                    output.write(json.dumps(record, ensure_ascii=False) + "\n")
    finally:
        if output:
            output.close()

    if apply:
        atomic_json(spf_path, spf_data, pretty=True)
        os.replace(temporary, processed_path)
    elif temporary.exists():
        temporary.unlink()

    return {
        "country": spf_path.name.split("_", 1)[0],
        "spf_records_removed": spf_removed,
        "processed_hosts_removed": processed_removed,
        "spf_domains_affected": affected_domains,
        "processed_domains_affected": processed_affected,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Remove apex A/AAAA records incorrectly emitted for SPF include targets.")
    parser.add_argument("--dns-dir", required=True)
    parser.add_argument("--apply", action="store_true", help="Atomically rewrite the SPF and processed files")
    args = parser.parse_args()
    dns_dir = Path(args.dns_dir).resolve()
    if not dns_dir.is_dir():
        raise SystemExit(f"missing DNS directory: {dns_dir}")

    stats = []
    for spf_path in sorted(dns_dir.glob("*_spf.json")):
        country = spf_path.name.removesuffix("_spf.json")
        processed_path = dns_dir / f"{country}_processed.json"
        if not processed_path.exists():
            print(f"{country}: skipped (no processed file)")
            continue
        result = filter_country(spf_path, processed_path, args.apply)
        stats.append(result)
        print(
            f"{country}: SPF -{result['spf_records_removed']}, "
            f"processed -{result['processed_hosts_removed']} hosts "
            f"across {result['processed_domains_affected']} domains"
        )

    summary = {
        "applied": args.apply,
        "rule": "remove SPF entries whose (domain, IP) provenance is exclusively mechanism=include",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "countries": stats,
        "totals": {
            key: sum(item[key] for item in stats)
            for key in (
                "spf_records_removed", "processed_hosts_removed",
                "spf_domains_affected", "processed_domains_affected",
            )
        },
    }
    print(json.dumps(summary["totals"], indent=2))
    if args.apply:
        atomic_json(dns_dir / "spf_include_filter_manifest.json", summary, pretty=True)
        print(f"Wrote {dns_dir / 'spf_include_filter_manifest.json'}")
    else:
        print("Dry run only; pass --apply to rewrite files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
