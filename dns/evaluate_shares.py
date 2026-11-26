#!/usr/bin/env python3

import argparse
import ipaddress
import json
from typing import Any, Dict, List, Optional, Set, Tuple

ALLOWED_COUNTRIES: Set[str] = {
    "AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR",
    "HU", "IE", "IT", "LV", "LT", "LU", "MT", "NL", "PL", "PT", "RO", "SK",
    "SI", "ES", "SE",
    "IS", "LI", "NO",
    "GB", "CH",
}

LAYERS = ["domain_ip", "mx", "ns", "spf", "overall"]
BOOLEAN_METRICS = [
    "ipv6_supported",
    "any_outside_current_country",
    "any_outside_allowed_countries",
    "all_within_allowed_countries",
    "all_within_external_countries",
    "all_within_current_country",
]
DIMENSIONS = ["hosting", "organization"]


def normalize_country(code: Optional[str]) -> Optional[str]:
    if code is None:
        return None
    code = str(code).strip().upper()
    return code if code else None


def is_ipv6_value(value: Optional[str]) -> bool:
    if not value:
        return False

    text = str(value).strip()
    if not text:
        return False

    try:
        if "/" in text:
            net = ipaddress.ip_network(text, strict=False)
            return net.version == 6
        addr = ipaddress.ip_address(text)
        return addr.version == 6
    except ValueError:
        return False


def analyze_country_set(
    countries: Set[str],
    current_country: str,
    allowed_countries: Set[str],
) -> Dict[str, Any]:
    clean = {c for c in countries if c}
    allowed = {c for c in clean if c in allowed_countries}

    current = {c for c in clean if c == current_country}
    outside_current = clean - current

    inside_allowed = clean.intersection(allowed)
    outside_allowed = clean - allowed

    return {
        "countries": sorted(clean),
        "country_count": len(clean),
        "any_outside_current_country": bool(clean) and bool(outside_current),
        "any_outside_allowed_countries": bool(clean) and bool(outside_allowed),
        "all_within_allowed_countries": bool(clean) and bool(not outside_allowed),
        "all_within_external_countries": bool(clean) and bool(outside_allowed),
        "all_within_current_country": bool(clean) and bool(not outside_current),
    }


def extract_country_pair_and_ipv6_from_ip_items(
    items: List[Dict[str, Any]]
) -> Tuple[Set[str], Set[str], bool]:
    hosted_countries: Set[str] = set()
    organization_countries: Set[str] = set()
    ipv6_supported = False

    for item in items:
        hosted = normalize_country(item.get("hosted_country"))
        if hosted:
            hosted_countries.add(hosted)

        org = normalize_country(item.get("organization_country"))
        if org:
            organization_countries.add(org)

        record_type = str(item.get("record_type", "")).strip().upper()
        ip_value = item.get("ip")
        if record_type == "AAAA" or is_ipv6_value(ip_value):
            ipv6_supported = True

    return hosted_countries, organization_countries, ipv6_supported


def extract_domain_ip_data(record: Dict[str, Any]) -> Tuple[Set[str], Set[str], bool]:
    analysis = record.get("domain_ip_analysis", {}) or {}
    ips = analysis.get("ips", []) or []
    return extract_country_pair_and_ipv6_from_ip_items(ips)


def extract_mx_data(record: Dict[str, Any]) -> Tuple[Set[str], Set[str], bool]:
    hosted_countries: Set[str] = set()
    organization_countries: Set[str] = set()
    ipv6_supported = False

    analysis = record.get("mx_analysis", {}) or {}
    mx_hosts = analysis.get("mx_hosts", []) or []

    for mx in mx_hosts:
        ips = mx.get("ips", []) or []
        hosted, org, v6 = extract_country_pair_and_ipv6_from_ip_items(ips)
        hosted_countries.update(hosted)
        organization_countries.update(org)
        ipv6_supported = ipv6_supported or v6

    return hosted_countries, organization_countries, ipv6_supported


def extract_ns_data(record: Dict[str, Any]) -> Tuple[Set[str], Set[str], bool]:
    hosted_countries: Set[str] = set()
    organization_countries: Set[str] = set()
    ipv6_supported = False

    analysis = record.get("ns_analysis", {}) or {}
    ns_hosts = analysis.get("ns_hosts", []) or []

    for ns in ns_hosts:
        ips = ns.get("ips", []) or []
        hosted, org, v6 = extract_country_pair_and_ipv6_from_ip_items(ips)
        hosted_countries.update(hosted)
        organization_countries.update(org)
        ipv6_supported = ipv6_supported or v6

    return hosted_countries, organization_countries, ipv6_supported


def extract_spf_data(record: Dict[str, Any]) -> Tuple[Set[str], Set[str], bool]:
    analysis = record.get("spf_analysis", {}) or {}
    spf_hosts = analysis.get("spf_hosts", []) or []

    hosted_countries: Set[str] = set()
    organization_countries: Set[str] = set()
    ipv6_supported = False

    for item in spf_hosts:
        hosted = normalize_country(item.get("hosted_country"))
        if hosted:
            hosted_countries.add(hosted)

        org = normalize_country(item.get("organization_country"))
        if org:
            organization_countries.add(org)

        if is_ipv6_value(item.get("ip")):
            ipv6_supported = True

    return hosted_countries, organization_countries, ipv6_supported


def build_layer_result(
    hosted_countries: Set[str],
    organization_countries: Set[str],
    ipv6_supported: bool,
    current_country: str,
    allowed_countries: Set[str],
) -> Dict[str, Any]:
    hosting = analyze_country_set(
        hosted_countries,
        current_country=current_country,
        allowed_countries=allowed_countries,
    )
    organization = analyze_country_set(
        organization_countries,
        current_country=current_country,
        allowed_countries=allowed_countries,
    )

    has_response = (
        hosting["country_count"] > 0
        or organization["country_count"] > 0
        or ipv6_supported
    )

    return {
        "has_response": has_response,
        "ipv6_supported": ipv6_supported,
        "hosting": hosting,
        "organization": organization,
    }


def process_record(
    record: Dict[str, Any],
    current_country: str,
    allowed_countries: Set[str],
) -> Dict[str, Any]:
    name = record.get("name", "")

    domain_hosted, domain_org, domain_ipv6 = extract_domain_ip_data(record)
    mx_hosted, mx_org, mx_ipv6 = extract_mx_data(record)
    ns_hosted, ns_org, ns_ipv6 = extract_ns_data(record)
    spf_hosted, spf_org, spf_ipv6 = extract_spf_data(record)

    overall_hosted = domain_hosted | mx_hosted | ns_hosted | spf_hosted
    overall_org = domain_org | mx_org | ns_org | spf_org
    overall_ipv6 = domain_ipv6 or mx_ipv6 or ns_ipv6 or spf_ipv6

    return {
        "name": name,
        "layers": {
            "domain_ip": build_layer_result(
                domain_hosted, domain_org, domain_ipv6, current_country, allowed_countries
            ),
            "mx": build_layer_result(
                mx_hosted, mx_org, mx_ipv6, current_country, allowed_countries
            ),
            "ns": build_layer_result(
                ns_hosted, ns_org, ns_ipv6, current_country, allowed_countries
            ),
            "spf": build_layer_result(
                spf_hosted, spf_org, spf_ipv6, current_country, allowed_countries
            ),
            "overall": build_layer_result(
                overall_hosted, overall_org, overall_ipv6, current_country, allowed_countries
            ),
        },
    }


def empty_count_block() -> Dict[str, Any]:
    return {
        "true": 0,
        "false": 0,
        "true_pct": None,
        "false_pct": None,
        "base_n": 0,
    }


def init_statistics() -> Dict[str, Any]:
    stats: Dict[str, Any] = {"layers": {}}

    for layer in LAYERS:
        stats["layers"][layer] = {
            "response_coverage": {
                "domains_with_responses": 0,
                "domains_without_responses": 0,
                "response_share_pct": 0.0,
                "no_response_share_pct": 0.0,
                "total_domains": 0,
            },
            "ipv6_supported": empty_count_block(),
            "hosting": {},
            "organization": {},
        }

        for dimension in DIMENSIONS:
            for metric in BOOLEAN_METRICS[1:]:
                stats["layers"][layer][dimension][metric] = empty_count_block()

    return stats


def compute_statistics(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    stats = init_statistics()
    total_domains = len(results)

    for layer in LAYERS:
        stats["layers"][layer]["response_coverage"]["total_domains"] = total_domains

    for result in results:
        for layer in LAYERS:
            layer_obj = result["layers"][layer]
            has_response = bool(layer_obj["has_response"])

            coverage = stats["layers"][layer]["response_coverage"]
            if has_response:
                coverage["domains_with_responses"] += 1

                ipv6_value = bool(layer_obj["ipv6_supported"])
                stats["layers"][layer]["ipv6_supported"]["true" if ipv6_value else "false"] += 1

                for dimension in DIMENSIONS:
                    dim_obj = layer_obj[dimension]
                    for metric in BOOLEAN_METRICS[1:]:
                        value = bool(dim_obj[metric])
                        stats["layers"][layer][dimension][metric]["true" if value else "false"] += 1
            else:
                coverage["domains_without_responses"] += 1

    for layer in LAYERS:
        coverage = stats["layers"][layer]["response_coverage"]
        with_responses = coverage["domains_with_responses"]
        without_responses = coverage["domains_without_responses"]

        if total_domains > 0:
            coverage["response_share_pct"] = round(with_responses / total_domains * 100, 2)
            coverage["no_response_share_pct"] = round(without_responses / total_domains * 100, 2)

        ipv6_counts = stats["layers"][layer]["ipv6_supported"]
        ipv6_counts["base_n"] = with_responses
        if with_responses > 0:
            ipv6_counts["true_pct"] = round(ipv6_counts["true"] / with_responses * 100, 2)
            ipv6_counts["false_pct"] = round(ipv6_counts["false"] / with_responses * 100, 2)

        for dimension in DIMENSIONS:
            for metric in BOOLEAN_METRICS[1:]:
                counts = stats["layers"][layer][dimension][metric]
                counts["base_n"] = with_responses
                if with_responses > 0:
                    counts["true_pct"] = round(counts["true"] / with_responses * 100, 2)
                    counts["false_pct"] = round(counts["false"] / with_responses * 100, 2)

    stats["total_domains"] = total_domains
    return stats


def read_jsonl(path: str) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    with open(path, "r", encoding="utf-8") as f:
        for line_no, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as e:
                raise ValueError(f"Invalid JSON on line {line_no}: {e}") from e
    return records


def write_json(path: str, payload: Dict[str, Any]) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
        f.write("\n")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("input_file", help="Path to JSONL input file")
    parser.add_argument("output_json", help="Path to output JSON file")
    parser.add_argument(
        "--current-country",
        required=True,
        help="Reference country code, e.g. IE",
    )
    args = parser.parse_args()

    current_country = normalize_country(args.current_country)
    if not current_country:
        raise ValueError("Invalid --current-country")

    records = read_jsonl(args.input_file)
    results = [
        process_record(record, current_country, ALLOWED_COUNTRIES)
        for record in records
    ]
    statistics = compute_statistics(results)

    payload = {
        "current_country": current_country,
        "allowed_countries": sorted(ALLOWED_COUNTRIES),
        "total_domains": len(results),
        "statistics": statistics,
        "results": results,
    }

    write_json(args.output_json, payload)

    print(f"Processed {len(results)} domains")
    print(f"Wrote results to {args.output_json}")


if __name__ == "__main__":
    main()
