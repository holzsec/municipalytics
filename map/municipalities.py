"""Per-municipality records of one month, rebuilt from an export."""
from __future__ import annotations

import csv
import gzip
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

csv.field_size_limit(sys.maxsize)


EU_EEA_ISO: frozenset[str] = frozenset([
    "AT", "BE", "BG", "CY", "CZ", "DE", "DK", "EE", "GR", "ES",
    "FI", "FR", "HR", "HU", "IE", "IT", "LT", "LU", "LV", "MT",
    "NL", "PL", "PT", "RO", "SE", "SI", "SK",   # EU-27
    "IS", "LI", "NO",                             # EEA non-EU
])


EUROSTAT_TO_ISO: dict[str, str] = {
    "EL": "GR",
}


_CAIDA_NAMES: dict[str, str] = {}


@dataclass
class Month:
    month: str
    rows: dict[str, dict]
    web_email: dict[str, dict]
    gisco_to_meta: dict[str, dict]
    nuts3_to_giscos: dict[str, list]
    results: dict[str, dict]


def load_month(month: str, rows: dict[str, dict], data_dir: Path) -> Month:
    """Build the per-municipality records for one export month."""
    gisco_to_meta, nuts3_to_giscos = load_muni_index(data_dir, rows)
    results = process_export(rows, gisco_to_meta)
    print(f"  {len(results)} municipalities with DNS data", flush=True)
    return Month(month, rows, web_email_rows(rows), gisco_to_meta, nuts3_to_giscos, results)


def read_export(path: Path) -> dict[str, dict]:
    with gzip.open(path, "rt", encoding="utf-8", newline="") as handle:
        return {row["gisco_id"]: row for row in csv.DictReader(handle, delimiter="|")}


def _json(row: dict, key: str) -> list:
    value = row.get(key)
    return json.loads(value) if value else []


def web_email_rows(rows: dict[str, dict]) -> dict[str, dict]:
    """Per municipality: Wikidata websites, e-mails and their domains as ';'-joined strings."""
    return {
        gisco_id: {
            "country_code": row["country_code"],
            "websites": ";".join(_json(row, "wikidata_websites_json")),
            "emails": ";".join(_json(row, "wikidata_emails_json")),
            "web_domains": ";".join(_json(row, "wikidata_web_domains_json")),
            "email_domains": ";".join(_json(row, "wikidata_email_domains_json")),
        }
        for gisco_id, row in rows.items()
    }


def _ip(address: dict) -> dict:
    """Address entry with ASN, hosting country and operator country."""
    ipinfo = address.get("ipinfo") or {}
    caida = address.get("caida") or {}
    if caida.get("asn") and caida.get("organization_name"):
        _CAIDA_NAMES.setdefault(caida["asn"], caida["organization_name"])
    return {
        "ip": address.get("address"),
        "record_type": address.get("record_type"),
        "asn": ipinfo.get("asn"),
        "hosted_country": ipinfo.get("country_code"),
        "organization_country": caida.get("country_code"),
    }


def _countries(ips: list[dict]) -> dict:
    return {
        "hosted_countries": sorted({ip["hosted_country"] for ip in ips if ip.get("hosted_country")}),
        "organization_countries": sorted({ip["organization_country"] for ip in ips if ip.get("organization_country")}),
    }


def domain_entries(row: dict, domains: list[str]) -> tuple[dict[str, dict], dict[str, dict]]:
    """Rebuild processed-DNS entries and SPF entries per domain for one municipality."""
    entries: dict[str, dict] = {}
    spf: dict[str, dict] = {}

    def entry(domain: str) -> dict:
        return entries.setdefault(domain, {"name": domain, "domain_ip_analysis": {"ips": []}})

    for domain in domains:
        entry(domain)

    for key, record_type in (("dns_a_json", "A"), ("dns_aaaa_json", "AAAA")):
        for item in _json(row, key):
            domain = item.get("queried_domain") or item["domain"]
            entry(domain)["domain_ip_analysis"]["ips"].extend(_ip(a) for a in item.get(record_type) or [])
    for value in entries.values():
        value["domain_ip_analysis"].update(_countries(value["domain_ip_analysis"]["ips"]))

    for item in _json(row, "dns_mx_json"):
        hosts = [{"mx_host": record["host"], "ips": [_ip(a) for a in record.get("addresses") or []]}
                 for record in item.get("records") or []]
        all_ips = [ip for host in hosts for ip in host["ips"]]
        entry(item["domain"])["mx_analysis"] = {"mx_hosts": hosts, **_countries(all_ips)}

    for item in _json(row, "dns_spf_json"):
        hosts = []
        for provider in item.get("providers") or []:
            ipinfo = provider.get("ipinfo") or {}
            caida = provider.get("caida") or {}
            if caida.get("asn") and caida.get("organization_name"):
                _CAIDA_NAMES.setdefault(caida["asn"], caida["organization_name"])
            hosts.append({
                "asn": ipinfo.get("asn"),
                "hosted_country": ipinfo.get("country_code"),
                "organization_country": caida.get("country_code"),
            })
        entry(item["domain"])["spf_analysis"] = {"spf_hosts": hosts, **_countries(hosts)}
        spf[item["domain"]] = {"includes": item.get("includes") or [], "record": item.get("record")}

    for item in _json(row, "dns_ns_json"):
        hosts = []
        for record in item.get("NS") or []:
            ips = [_ip(a) for a in record.get("addresses") or []]
            hosts.append({"ns_host": record["host"], "ips": ips, **_countries(ips)})
        entry(item["domain"])["ns_analysis"] = {"ns_hosts": hosts}

    return entries, spf


def load_muni_index(data_dir: Path, rows: dict[str, dict]) -> tuple[dict, dict]:
    """Country, NUTS and domains per municipality."""
    gisco_to_meta: dict[str, dict] = {}
    nuts3_to_giscos: dict[str, list] = {}
    for geo_path in sorted((data_dir / "munis_nuts3").glob("*.geojson")):
        for feature in json.loads(geo_path.read_text(encoding="utf-8"))["features"]:
            p = feature["properties"]
            gid = p["GISCO_ID"]
            nuts3 = p.get("nuts3_id") or ""
            row = rows.get(gid, {})
            web_domains = list(_json(row, "wikidata_web_domains_json"))
            fallback_domain = p.get("domain")
            if fallback_domain and fallback_domain not in web_domains:
                web_domains.append(fallback_domain)
            gisco_to_meta[gid] = {
                "cntr_code": p["CNTR_CODE"],
                "nuts3_id": nuts3,
                "nuts2_id": nuts3[:4] if nuts3 else "",
                "websites": _json(row, "wikidata_websites_json"),
                "emails": _json(row, "wikidata_emails_json"),
                "web_domains": web_domains,
                "email_domains": _json(row, "wikidata_email_domains_json"),
                "primary_domain": fallback_domain or (web_domains[0] if web_domains else None),
            }
            if nuts3:
                nuts3_to_giscos.setdefault(nuts3, []).append(gid)
    return gisco_to_meta, nuts3_to_giscos


def asn_display_name(asn: str, org_country: str) -> str:
    """Organization name of an ASN, or 'ASN (CC)'."""
    return _CAIDA_NAMES.get(asn) or (f"{asn} ({org_country})" if org_country else asn)


def combine_hosting(a: str | None, b: str | None) -> str | None:
    """Worst case of several classifications."""
    ranking = {"in_country": 0, "eu": 1, "external": 2}
    values = [v for v in [a, b] if v in ranking]
    if not values:
        return None
    return max(values, key=lambda v: ranking[v])


def classify_hosting(countries: list[str], own_iso: str) -> str | None:
    """Classify addresses as external (any outside the EU/EEA), in_country or eu."""
    if not countries:
        return None
    if any(c not in EU_EEA_ISO for c in countries):
        return "external"
    if own_iso in countries:
        return "in_country"
    return "eu"


def fmt_countries(countries: list[str]) -> str | None:
    return ", ".join(sorted(set(countries))) or None if countries else None


def build_domain_record(domain: str, entry: dict, spf_entry: dict, own_iso: str) -> dict:
    dom      = entry.get("domain_ip_analysis") or {}
    mx_data  = entry.get("mx_analysis") or {}

    web_ips  = dom.get("ips", [])
    web_aaaa = [ip["ip"] for ip in web_ips if ip.get("record_type") == "AAAA"]
    web_a    = [ip["ip"] for ip in web_ips if ip.get("record_type") == "A"]
    web_ipv6 = True if web_aaaa else (False if web_a else None)

    web_real    = next((ip for ip in web_ips if ip.get("asn")), None)
    web_asn_raw = web_real.get("asn", "") if web_real else ""
    web_asn_cc  = web_real.get("organization_country", "") if web_real else ""
    web_asn     = asn_display_name(web_asn_raw, web_asn_cc) if web_asn_raw else None

    mx_hosts  = mx_data.get("mx_hosts", [])
    all_mx_ip = [ip for mx in mx_hosts for ip in mx.get("ips", [])]
    mx_aaaa   = [ip["ip"] for ip in all_mx_ip if ip.get("record_type") == "AAAA"]
    mx_a      = [ip["ip"] for ip in all_mx_ip if ip.get("record_type") == "A"]
    mail_ipv6 = True if mx_aaaa else (False if (mx_a or mx_hosts) else None)
    first_mx  = mx_hosts[0]["mx_host"] if mx_hosts else None

    first_mx_ips = mx_hosts[0].get("ips", []) if mx_hosts else []
    mx_real      = next((ip for ip in first_mx_ips if ip.get("asn")), None)
    mail_asn_raw = mx_real.get("asn", "") if mx_real else ""
    mail_asn_cc  = mx_real.get("organization_country", "") if mx_real else ""
    mail_asn     = asn_display_name(mail_asn_raw, mail_asn_cc) if mail_asn_raw else None

    web_hosted_cc  = dom.get("hosted_countries", [])
    web_org_cc     = dom.get("organization_countries", [])
    mx_hosted_cc   = mx_data.get("hosted_countries", [])
    mx_org_cc      = mx_data.get("organization_countries", [])

    web_loc      = classify_hosting(web_hosted_cc, own_iso)
    web_org      = classify_hosting(web_org_cc, own_iso)
    mail_mx_loc  = classify_hosting(mx_hosted_cc, own_iso)
    mail_mx_org  = classify_hosting(mx_org_cc, own_iso)

    spf_data    = entry.get("spf_analysis") or {}
    spf_hosts   = spf_data.get("spf_hosts", [])
    include_domains = spf_entry.get("includes") or []
    spf_record_raw  = spf_entry.get("record") or None

    if spf_hosts:
        spf_hosted_cc = spf_data.get("hosted_countries", [])
        spf_org_cc    = spf_data.get("organization_countries", [])
        mail_spf_loc  = classify_hosting(spf_hosted_cc, own_iso) if spf_hosted_cc else None
        mail_spf_org  = classify_hosting(spf_org_cc, own_iso) if spf_org_cc else None
        asn_counts = Counter(h.get("asn", "") for h in spf_hosts if h.get("asn"))
        asn_parts = []
        for asn_raw, _ in asn_counts.most_common():
            asn_cc = next((h.get("organization_country", "") for h in spf_hosts if h.get("asn") == asn_raw), "")
            asn_parts.append(asn_display_name(asn_raw, asn_cc))
        mail_spf_asn = ", ".join(asn_parts) if asn_parts else None
    else:
        mail_spf_loc  = None
        mail_spf_org  = None
        mail_spf_asn  = None

    spf_includes_str = ", ".join(include_domains) if include_domains else None
    spf_record_str = " ".join(spf_record_raw.split()) if spf_record_raw else None
    spf_qualifier = None
    if spf_record_str:
        m = re.search(r'([-~+?])\s*all\b', spf_record_str, re.IGNORECASE)
        if m:
            spf_qualifier = m.group(1) + "all"

    ns_data      = entry.get("ns_analysis") or {}
    ns_hosts_list = ns_data.get("ns_hosts", [])
    ns_host = ns_hosts_list[0]["ns_host"] if ns_hosts_list else None
    primary_ns   = ns_hosts_list[0] if ns_hosts_list else {}
    primary_ips  = primary_ns.get("ips", [])
    ns_aaaa_ips  = [ip["ip"] for ip in primary_ips if ip.get("record_type") == "AAAA"]
    ns_a_ips     = [ip["ip"] for ip in primary_ips if ip.get("record_type") == "A"]
    if ns_aaaa_ips:
        dns_ipv6, ns_ipv6_addr = True, ns_aaaa_ips[0]
    elif ns_a_ips or primary_ips:
        dns_ipv6, ns_ipv6_addr = False, None
    else:
        dns_ipv6, ns_ipv6_addr = None, None

    ns_hosted_cc = primary_ns.get("hosted_countries", [])
    ns_org_cc    = primary_ns.get("organization_countries", [])
    if ns_hosted_cc:
        dns_loc = classify_hosting(ns_hosted_cc, own_iso)
        dns_org = classify_hosting(ns_org_cc, own_iso) if ns_org_cc else dns_loc
    else:
        dns_loc = None
        dns_org = None

    ns_asn_counts = Counter(ip.get("asn", "") for ip in primary_ips if ip.get("asn"))
    if ns_asn_counts:
        top_ns_asn = ns_asn_counts.most_common(1)[0][0]
        top_ns_cc  = next((ip.get("organization_country", "") for ip in primary_ips if ip.get("asn") == top_ns_asn), "")
        dns_provider = asn_display_name(top_ns_asn, top_ns_cc)
        dns_asn_raw  = top_ns_asn
        dns_asn_cc   = top_ns_cc
    else:
        dns_provider = None
        dns_asn_raw  = None
        dns_asn_cc   = ""

    mail_any_loc = combine_hosting(mail_mx_loc, mail_spf_loc)
    mail_any_org = combine_hosting(mail_mx_org, mail_spf_org)

    return {
        "domain": domain,
        "web": web_ipv6,
        "mail": mail_ipv6,
        "mx_host": first_mx,
        "web_ipv6": ", ".join(web_aaaa) or None,
        "mail_ipv6": ", ".join(mx_aaaa) or None,
        "web_asn": web_asn,
        "mail_asn": mail_asn,
        "web_loc": web_loc,
        "web_org": web_org,
        "mail_mx_loc": mail_mx_loc,
        "mail_mx_org": mail_mx_org,
        "mail_spf_loc": mail_spf_loc,
        "mail_spf_org": mail_spf_org,
        "mail_spf_asn": mail_spf_asn,
        "web_hosted": fmt_countries(web_hosted_cc),
        "web_operated": fmt_countries(web_org_cc),
        "mail_hosted": fmt_countries(mx_hosted_cc),
        "mail_operated": fmt_countries(mx_org_cc),
        "spf_includes": spf_includes_str,
        "spf_record": spf_record_str,
        "spf_qualifier": spf_qualifier,
        "_web_asn_raw": web_asn_raw or None,
        "_mail_asn_raw": mail_asn_raw or None,
        "_web_asn_cc": web_asn_cc or None,
        "_mail_asn_cc": mail_asn_cc or None,
        "dns": dns_ipv6,
        "ns_host": ns_host,
        "ns_ipv6": ns_ipv6_addr,
        "dns_loc": dns_loc,
        "dns_org": dns_org,
        "dns_provider": dns_provider,
        "dns_hosted": fmt_countries(ns_hosted_cc),
        "dns_operated": fmt_countries(ns_org_cc),
        "mail_any_loc": mail_any_loc,
        "mail_any_org": mail_any_org,
        "_dns_asn_raw": dns_asn_raw or None,
        "_dns_asn_cc": dns_asn_cc or None,
        "_web_has_a": bool(web_a),
        "_web_has_aaaa": bool(web_aaaa),
    }


def domain_has_web_dns(record: dict | None) -> bool:
    if not record:
        return False
    return bool(record.get("_web_has_a") or record.get("_web_has_aaaa"))


def domain_has_ns(record: dict | None) -> bool:
    if not record:
        return False
    return record.get("dns_loc") is not None


def pick_first_record(domain_records: dict[str, dict], domains: list[str]) -> tuple[str | None, dict | None]:
    for domain in domains:
        record = domain_records.get(domain)
        if record and domain_has_web_dns(record):
            return domain, record
    for domain in domains:
        record = domain_records.get(domain)
        if record:
            return domain, record
    return None, None


def pick_first_record_ns(domain_records: dict[str, dict], domains: list[str]) -> tuple[str | None, dict | None]:
    for domain in domains:
        record = domain_records.get(domain)
        if record and domain_has_ns(record):
            return domain, record
    for domain in domains:
        record = domain_records.get(domain)
        if record:
            return domain, record
    return None, None


def pick_web_record(
    domain_records: dict[str, dict], domains: list[str]
) -> tuple[str | None, dict | None, str | None]:
    """Pick the web domain: the bare domain if it resolves, else its www. variant, else any indexed record."""
    for domain in domains:
        record = domain_records.get(domain)
        if record and domain_has_web_dns(record):
            return domain, record, "primary"
    for domain in domains:
        if domain.startswith("www."):
            continue
        www = "www." + domain
        record = domain_records.get(www)
        if record and domain_has_web_dns(record):
            return www, record, "www"
    for domain in domains:
        record = domain_records.get(domain)
        if record:
            return domain, record, "primary"
    for domain in domains:
        if domain.startswith("www."):
            continue
        record = domain_records.get("www." + domain)
        if record:
            return "www." + domain, record, "www"
    return None, None, None


def process_export(rows: dict[str, dict], gisco_to_meta: dict[str, dict]) -> dict[str, dict]:
    """Select and classify the web, mail and DNS domain of every municipality."""
    results: dict[str, dict] = {}
    for gisco_id, meta in gisco_to_meta.items():
        row = rows.get(gisco_id)
        if row is None:
            continue
        own_iso = EUROSTAT_TO_ISO.get(meta["cntr_code"], meta["cntr_code"])
        web_domains = meta.get("web_domains", [])
        email_domains = meta.get("email_domains", [])
        entries, spf = domain_entries(row, web_domains + email_domains)
        domain_records = {
            domain: build_domain_record(domain, entry, spf.get(domain, {}), own_iso)
            for domain, entry in entries.items()
        }

        primary_web_domain, primary_web_record, web_domain_source = pick_web_record(domain_records, web_domains)
        primary_mail_domain, primary_mail_record = pick_first_record(domain_records, email_domains)
        if not primary_mail_record:
            primary_mail_domain, primary_mail_record = pick_first_record(domain_records, web_domains)
        primary_dns_domain, primary_dns_record = pick_first_record_ns(domain_records, web_domains)

        record = {
            "website": (meta.get("websites") or [None])[0],
            "email": (meta.get("emails") or [None])[0],
            "domain": primary_web_domain or meta.get("primary_domain"),
            "web_domains": ", ".join(web_domains) or None,
            "email_domains": ", ".join(email_domains) or None,
            "mail_domain": primary_mail_domain,
            "web_eval_domain": primary_web_domain,
            "web_domain_source": web_domain_source if primary_web_domain else None,
        }
        for field in (
            "web", "web_ipv6", "web_asn", "web_loc", "web_org",
            "web_hosted", "web_operated", "_web_asn_raw", "_web_asn_cc",
        ):
            record[field] = primary_web_record.get(field) if primary_web_record else None
        for field in (
            "mail", "mx_host", "mail_ipv6", "mail_asn",
            "mail_mx_loc", "mail_mx_org", "mail_spf_loc", "mail_spf_org",
            "mail_spf_asn", "mail_hosted", "mail_operated",
            "spf_includes", "spf_record", "spf_qualifier",
            "mail_any_loc", "mail_any_org",
            "_mail_asn_raw", "_mail_asn_cc",
        ):
            record[field] = primary_mail_record.get(field) if primary_mail_record else None
        for field in (
            "dns", "ns_host", "ns_ipv6", "dns_loc", "dns_org",
            "dns_provider", "dns_hosted", "dns_operated",
            "_dns_asn_raw", "_dns_asn_cc",
        ):
            record[field] = primary_dns_record.get(field) if primary_dns_record else None

        if any(record.get(field) is not None for field in ("web", "mail", "dns")):
            results[gisco_id] = record
    return results
