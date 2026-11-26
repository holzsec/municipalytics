#!/usr/bin/env python3
import json
import sys
import ipaddress
import idna
from collections import Counter
from ipinfo_db.reader import Reader
ip_db = Reader('ipinfo_lite.mmdb')

from asn_lookup import ASNLookup
asn_lookup = ASNLookup()

def get_organization_country(ip: str):
    try:
        ip = normalize_ip_for_lookup(ip)
        return asn_lookup.lookup_country(ip_db.get(ip).get("asn"))
    except:
        return None

def get_hosted_country(ip: str):
    try:
        ip = normalize_ip_for_lookup(ip)
        return ip_db.get(ip).get("country_code")
    except:
        return None

def get_asn(ip: str):
    try:
        ip = normalize_ip_for_lookup(ip)
        return ip_db.get(ip).get("asn")
    except:
        return None

def get_as_name(ip: str):
    try:
        ip = normalize_ip_for_lookup(ip)
        return ip_db.get(ip).get("as_name")
    except:
        return None

def normalize_ip_for_lookup(value: str):
    if not isinstance(value, str):
        return None

    value = value.strip()
    if not value:
        return None

    try:
        if "/" in value:
            net = ipaddress.ip_network(value, strict=False)
            return str(net.network_address)
        return str(ipaddress.ip_address(value))
    except ValueError:
        return None

def normalize_domain(domain: str):
    if not isinstance(domain, str):
        return None
    domain = domain.strip().strip(".").lower()
    try:
        domain = idna.decode(domain)
    except:
        pass
    return domain or None

def get_answers(row: dict, record_type: str):
    results = row.get("results")
    if not isinstance(results, dict):
        return []
    record = results.get(record_type)
    if not isinstance(record, dict):
        return []
    data = record.get("data")
    if not isinstance(data, dict):
        return []
    answers = data.get("answers")
    if not isinstance(answers, list):
        return []
    return answers

def get_authorities(row: dict, record_type: str):
    results = row.get("results")
    if not isinstance(results, dict):
        return []

    record = results.get(record_type)
    if not isinstance(record, dict):
        return []

    data = record.get("data")
    if not isinstance(data, dict):
        return []

    authorities = data.get("authorities")
    if not isinstance(authorities, list):
        return []

    return authorities

def extract_ips_from_answers(answers: list):
    ips = []
    for answer in answers:
        ip = answer.get("answer")
        if isinstance(ip, str):
            ips.append(ip)
    return ips

def analyze_ip(record_type: str, ip: str):
    return {
        "record_type": record_type,
        "ip": ip,
        "organization_country": get_organization_country(ip),
        "hosted_country": get_hosted_country(ip),
        "asn" : get_asn(ip),
        "as_name": get_as_name(ip)
    }


def analyze_domain_ips(row: dict):
    a_ips = extract_ips_from_answers(get_answers(row, "A"))
    aaaa_ips = extract_ips_from_answers(get_answers(row, "AAAA"))

    analyzed = []

    for ip in a_ips:
        analyzed.append(analyze_ip("A", ip))

    for ip in aaaa_ips:
        analyzed.append(analyze_ip("AAAA", ip))

    organization_countries = sorted({
        entry["organization_country"]
        for entry in analyzed
        if entry["organization_country"]
    })

    hosted_countries = sorted({
        entry["hosted_country"]
        for entry in analyzed
        if entry["hosted_country"]
    })

    return {
        "ips": analyzed,
        "organization_countries": organization_countries,
        "hosted_countries": hosted_countries,
    }

def extract_hosts(row: dict, record_type: str):
    answers = get_answers(row, record_type)
    hosts = []

    for answer in answers:
        host = answer.get("answer")
        if isinstance(host, str):
            hosts.append(host.rstrip(".").lower())

    if record_type == "NS" and not hosts:
        for authority in get_authorities(row, "NS"):
            host = authority.get("ns")
            if isinstance(host, str):
                hosts.append(host.rstrip(".").lower())

        if not hosts:
            for authority in get_authorities(row, "SOA"):
                host = authority.get("ns")
                if isinstance(host, str):
                    hosts.append(host.rstrip(".").lower())
    normalize_hosts = [normalize_domain(h) for h in hosts if h]
    return sorted(set(normalize_hosts))


def analyze_resolved_host_set(row: dict, record_type: str, host_key: str):
    resolved_targets = row.get("resolved_targets", {})
    hosts = extract_hosts(row, record_type)

    host_analysis = []

    for host in hosts:
        target_row = resolved_targets.get(host, {})
        a_ips = extract_ips_from_answers(get_answers(target_row, "A"))
        aaaa_ips = extract_ips_from_answers(get_answers(target_row, "AAAA"))

        ips = []
        for ip in a_ips:
            ips.append(analyze_ip("A", ip))

        for ip in aaaa_ips:
            ips.append(analyze_ip("AAAA", ip))

        host_analysis.append({
            host_key: host,
            "ips": ips,
            "organization_countries": sorted({
                entry["organization_country"]
                for entry in ips
                if entry["organization_country"]
            }),
            "hosted_countries": sorted({
                entry["hosted_country"]
                for entry in ips
                if entry["hosted_country"]
            }),
        })

    all_organization_countries = sorted({
        entry["organization_country"]
        for item in host_analysis
        for entry in item["ips"]
        if entry["organization_country"]
    })

    all_hosted_countries = sorted({
        entry["hosted_country"]
        for item in host_analysis
        for entry in item["ips"]
        if entry["hosted_country"]
    })

    return {
        f"{record_type.lower()}_hosts": host_analysis,
        "organization_countries": all_organization_countries,
        "hosted_countries": all_hosted_countries,
    }

def analyze_mx_ips(row: dict):
    return analyze_resolved_host_set(row, "MX", "mx_host")


def analyze_ns_ips(row: dict):
    return analyze_resolved_host_set(row, "NS", "ns_host")

def analyze_spf(domain_name: str, spf_scan: dict):
    normalized_domain = normalize_domain(domain_name)
    if not normalized_domain:
        return {
            "spf_hosts": [],
            "organization_countries": [],
            "hosted_countries": [],
        }

    spf_row = spf_scan.get(normalized_domain)
    if not isinstance(spf_row, dict):
        return {
            "spf_hosts": [],
            "organization_countries": [],
            "hosted_countries": [],
        }

    spf_entries = spf_row.get("spf")
    if not isinstance(spf_entries, list):
        return {
            "spf_hosts": [],
            "organization_countries": [],
            "hosted_countries": [],
        }

    spf_hosts = []
    for entry in spf_entries:
        if not isinstance(entry, dict):
            continue

        domain = normalize_domain(entry.get("domain"))
        ip = entry.get("ip")

        if not domain or not isinstance(ip, str):
            continue

        spf_hosts.append({
            "domain": domain,
            "ip": ip,
            "organization_country": get_organization_country(ip),
            "hosted_country": get_hosted_country(ip),
            "asn": get_asn(ip),
            "as_name": get_as_name(ip),
        })

    organization_countries = sorted({
        entry["organization_country"]
        for entry in spf_hosts
        if entry["organization_country"]
    })

    hosted_countries = sorted({
        entry["hosted_country"]
        for entry in spf_hosts
        if entry["hosted_country"]
    })

    return {
        "spf_hosts": spf_hosts,
        "organization_countries": organization_countries,
        "hosted_countries": hosted_countries,
    }

def analyze_row(row: dict, spf_scan: dict):
    domain_name = normalize_domain(row.get("name"))
    return {
        "name": domain_name,
        "domain_ip_analysis": analyze_domain_ips(row),
        "mx_analysis": analyze_mx_ips(row),
        "ns_analysis": analyze_ns_ips(row),
        "spf_analysis": analyze_spf(domain_name, spf_scan),
    }

def load_spf_scan(path: str):
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("SPF scan file must contain a JSON object keyed by domain")
        return data


def main():
    if len(sys.argv) not in (2, 3):
        print(f"usage: {sys.argv[0]} results_enriched.json [spf_scan.json]", file=sys.stderr)
        sys.exit(1)

    input_file = sys.argv[1]
    spf_scan = {}

    if len(sys.argv) == 3:
        spf_scan = load_spf_scan(sys.argv[2])

    with open(input_file, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue

            row = json.loads(line)
            analysis = analyze_row(row, spf_scan)
            print(json.dumps(analysis, ensure_ascii=False))


if __name__ == "__main__":
    main()
