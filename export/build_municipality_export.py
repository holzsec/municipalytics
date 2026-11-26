#!/usr/bin/env python3
from __future__ import annotations

import csv
import gzip
import hashlib
import ipaddress
import io
import json
import os
import re
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable

import idna


PSV_FIELDS = (
    "country_code", "gisco_id", "lau_name_local", "lau_name_latin", "nuts3_id",
    "wikidata_qid", "wikidata_websites_json",
    "wikidata_emails_json", "wikidata_web_domains_json", "wikidata_email_domains_json",
    "dns_a_json", "dns_mx_json", "dns_spf_json", "dns_ns_json", "dns_aaaa_json",
)


def compact_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def split_values(value: str | None) -> list[str]:
    return [part.strip() for part in (value or "").split(";") if part.strip()]


def normalize_domain(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip().strip(".").lower()
    if not value:
        return None
    try:
        return idna.decode(value)
    except (idna.IDNAError, UnicodeError):
        return value


def unique_dicts(values: Iterable[dict]) -> list[dict]:
    result: list[dict] = []
    seen: set[str] = set()
    for value in values:
        key = compact_json(value)
        if key not in seen:
            seen.add(key)
            result.append(value)
    return result


def load_psv(path: Path, key: str) -> tuple[list[str], dict[str, dict[str, str]]]:
    order: list[str] = []
    rows: dict[str, dict[str, str]] = {}
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="|"):
            value = (row.get(key) or "").strip()
            if value:
                order.append(value)
                rows[value] = row
    return order, rows


def load_caida(path: Path) -> tuple[dict[str, dict[str, str]], str | None]:
    orgs: dict[str, tuple[str, str]] = {}
    asn_org: dict[str, str] = {}
    dataset_date: str | None = None
    mode: str | None = None
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as handle:
        for raw_line in handle:
            line = raw_line.rstrip("\n")
            if line.startswith("# date:"):
                dataset_date = line.partition(":")[2].strip() or None
            if line.startswith("# format:org_id"):
                mode = "org"
                continue
            if line.startswith("# format:aut|"):
                mode = "asn"
                continue
            if not line or line.startswith("#"):
                continue
            parts = line.split("|")
            if mode == "org" and len(parts) >= 4:
                orgs[parts[0].strip()] = (parts[2].strip(), parts[3].strip())
            elif mode == "asn" and len(parts) >= 4:
                asn_org[f"AS{parts[0].strip()}"] = parts[3].strip()

    result: dict[str, dict[str, str]] = {}
    for asn, org_id in asn_org.items():
        name, country = orgs.get(org_id, ("", ""))
        if name or country:
            result[asn] = {"organization_name": name, "country_code": country}
    return result, dataset_date


def ip_record(entry: dict) -> dict | None:
    ip = entry.get("ip")
    if not isinstance(ip, str) or not ip:
        return None
    result = {"ip": ip}
    try:
        result["address_family"] = f"IPv{ipaddress.ip_network(ip, strict=False).version}"
    except ValueError:
        pass
    for source, target in (
        ("hosted_country", "country_code"),
        ("asn", "asn"),
        ("as_name", "as_name"),
    ):
        value = entry.get(source)
        if value not in (None, ""):
            result[target] = value
    return result


def load_processed_dns(dns_dir: Path) -> dict[str, dict]:
    domains: dict[str, dict] = {}
    for path in sorted(dns_dir.glob("*_processed.json")):
        with path.open(encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                try:
                    source = json.loads(line)
                except json.JSONDecodeError as error:
                    raise ValueError(f"Invalid JSON in {path}:{line_number}: {error}") from error
                domain = normalize_domain(source.get("name"))
                if not domain:
                    continue
                record = domains.setdefault(domain, {})

                direct = (source.get("domain_ip_analysis") or {}).get("ips") or []
                record["a"] = unique_dicts(
                    item for entry in direct
                    if entry.get("record_type") == "A" and (item := ip_record(entry))
                )
                record["aaaa"] = unique_dicts(
                    item for entry in direct
                    if entry.get("record_type") == "AAAA" and (item := ip_record(entry))
                )

                for service, analysis_key, hosts_key, host_key in (
                    ("mx", "mx_analysis", "mx_hosts", "mx_host"),
                    ("ns", "ns_analysis", "ns_hosts", "ns_host"),
                ):
                    hosts = []
                    for host in (source.get(analysis_key) or {}).get(hosts_key) or []:
                        hostname = normalize_domain(host.get(host_key))
                        if hostname:
                            hosts.append({
                                "host": hostname,
                                "ips": unique_dicts(
                                    item for entry in host.get("ips") or []
                                    if (item := ip_record(entry))
                                ),
                            })
                    record[service] = unique_dicts(hosts)

                spf_hosts = []
                for entry in (source.get("spf_analysis") or {}).get("spf_hosts") or []:
                    item = ip_record(entry)
                    if item:
                        item["source_domain"] = normalize_domain(entry.get("domain")) or domain
                        spf_hosts.append(item)
                record["spf_address_count"] = len(unique_dicts(spf_hosts))
                record["spf_ips"] = summarize_ipinfo(spf_hosts)
    return domains


def load_spf(dns_dir: Path, domains: dict[str, dict]) -> None:
    for path in sorted(dns_dir.glob("*_spf.json")):
        with path.open(encoding="utf-8") as handle:
            source = json.load(handle)
        for raw_domain, spf in source.items():
            domain = normalize_domain(raw_domain)
            if not domain or domain not in domains or not isinstance(spf, dict):
                continue
            record = domains[domain]
            text = spf.get("spf_record")
            record["spf_record"] = " ".join(text.split()) if isinstance(text, str) else None
            record["spf_includes"] = sorted({
                normalized
                for mechanism in spf.get("spf_mechanisms") or []
                if mechanism.get("mechanism") in {"include", "redirect"}
                and (normalized := normalize_domain(mechanism.get("domain")))
            })
            qualifier = None
            if record["spf_record"]:
                match = re.search(r"([-~+?])\s*all\b", record["spf_record"], re.IGNORECASE)
                qualifier = match.group(1) + "all" if match else None
            record["spf_qualifier"] = qualifier


def domain_has_web_address(record: dict | None) -> bool:
    return bool(record and (record.get("a") or record.get("aaaa")))


def web_queries(source_domains: list[str], dns: dict[str, dict]) -> list[tuple[str, str]]:
    result = []
    for source in source_domains:
        queried = source
        if not domain_has_web_address(dns.get(source)) and not source.startswith("www."):
            fallback = "www." + source
            if domain_has_web_address(dns.get(fallback)):
                queried = fallback
        result.append((source, queried))
    return result


def summarize_ipinfo(records: list[dict]) -> list[dict]:
    values = []
    for source in records:
        item = {
            key: source[key]
            for key in ("asn", "as_name", "country_code")
            if source.get(key) not in (None, "")
        }
        if item:
            values.append(item)
    return unique_dicts(values)


def enrich_address(source: dict, caida: dict[str, dict[str, str]]) -> dict:
    result = {
        "address": source["ip"],
        "record_type": "AAAA" if source.get("address_family") == "IPv6" else "A",
    }
    ipinfo = {
        key: source[key]
        for key in ("country_code", "asn", "as_name")
        if source.get(key) not in (None, "")
    }
    result["ipinfo"] = ipinfo or None
    organization = caida.get(str(source.get("asn")), {})
    result["caida"] = ({"asn": source["asn"], **organization}
                       if source.get("asn") and organization else None)
    return result


def enrich_provider(source: dict, caida: dict[str, dict[str, str]]) -> dict:
    organization = caida.get(str(source.get("asn")), {})
    return {
        "ipinfo": source,
        "caida": ({"asn": source["asn"], **organization}
                  if source.get("asn") and organization else None),
    }


def psv_row(record: dict) -> dict[str, str]:
    municipality = record["municipality"]
    wikidata = record["wikidata"]
    infrastructure = record["infrastructure"]
    web = infrastructure["web"]
    mail = infrastructure["mail"]
    nameservers = infrastructure["nameservers"]
    return {
        "country_code": municipality["country_code"],
        "gisco_id": municipality["gisco_id"],
        "lau_name_local": municipality["name"]["local"],
        "lau_name_latin": municipality["name"]["latin"],
        "nuts3_id": municipality["nuts3_id"],
        "wikidata_qid": wikidata["qid"],
        "wikidata_websites_json": compact_json(wikidata["websites"]),
        "wikidata_emails_json": compact_json(wikidata["emails"]),
        "wikidata_web_domains_json": compact_json(wikidata["web_domains"]),
        "wikidata_email_domains_json": compact_json(wikidata["email_domains"]),
        "dns_a_json": compact_json([
            {key: value for key, value in item.items() if key != "AAAA"}
            for item in web if item["A"]
        ]),
        "dns_mx_json": compact_json([
            {"domain": item["domain"], "records": item["MX"]}
            for item in mail if item["MX"]
        ]),
        "dns_spf_json": compact_json([
            {"domain": item["domain"], **item["SPF"]}
            for item in mail if item["SPF"] is not None
        ]),
        "dns_ns_json": compact_json(nameservers),
        "dns_aaaa_json": compact_json([
            {key: value for key, value in item.items() if key != "A"}
            for item in web if item["AAAA"]
        ]),
    }


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@contextmanager
def text_output(path: Path, *, compressed: bool, archive_name: str):
    if not compressed:
        with path.open("w", encoding="utf-8", newline="") as handle:
            yield handle
        return
    with path.open("wb") as raw:
        with gzip.GzipFile(
            filename=archive_name, mode="wb", fileobj=raw,
            compresslevel=9, mtime=0,
        ) as compressed:
            with io.TextIOWrapper(compressed, encoding="utf-8", newline="") as handle:
                yield handle


def build(
    *, snapshot_date: str, base_path: Path, web_email_path: Path, dns_dir: Path,
    lau_metadata: dict[str, dict], caida_path: Path, output: Path,
    output_format: str = "psv",
) -> dict:
    if output_format not in {"psv", "json"}:
        raise ValueError(f"Unsupported output format: {output_format}")
    order, base = load_psv(base_path, "gisco_id")
    _, web_email = load_psv(web_email_path, "gisco_id")
    dns = load_processed_dns(dns_dir)
    load_spf(dns_dir, dns)
    caida, caida_date = load_caida(caida_path)

    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.name}.{os.getpid()}.tmp")
    rows_with_dns = 0
    try:
        with text_output(
            temporary,
            compressed=output.suffix == ".gz",
            archive_name=output.name.removesuffix(".gz"),
        ) as handle:
            writer = None
            if output_format == "psv":
                writer = csv.DictWriter(
                    handle, fieldnames=PSV_FIELDS, delimiter="|", lineterminator="\n"
                )
                writer.writeheader()
            for gisco_id in order:
                identity = base[gisco_id]
                wiki = web_email.get(gisco_id, {})
                web_domains = [d for value in split_values(wiki.get("web_domains")) if (d := normalize_domain(value))]
                email_domains = [d for value in split_values(wiki.get("email_domains")) if (d := normalize_domain(value))]
                queries = web_queries(web_domains, dns)
                mail_domains = email_domains or web_domains

                web_records = []
                for source_domain, queried_domain in queries:
                    record = dns.get(queried_domain, {})
                    item = {
                        "domain": source_domain,
                        "A": [enrich_address(address, caida) for address in record.get("a", [])],
                        "AAAA": [enrich_address(address, caida) for address in record.get("aaaa", [])],
                    }
                    if source_domain != queried_domain:
                        item["queried_domain"] = queried_domain
                    web_records.append(item)

                mail_records = []
                for domain in mail_domains:
                    record = dns.get(domain, {})
                    spf = None
                    if record.get("spf_record") or record.get("spf_ips"):
                        spf = {
                            "record": record.get("spf_record"),
                            "qualifier": record.get("spf_qualifier"),
                            "includes": record.get("spf_includes", []),
                            "resolved_address_count": record.get("spf_address_count", 0),
                            "providers": [enrich_provider(provider, caida)
                                          for provider in record.get("spf_ips", [])],
                        }
                    mail_records.append({
                        "domain": domain,
                        "MX": [{
                            "host": host["host"],
                            "addresses": [enrich_address(address, caida)
                                          for address in host.get("ips", [])],
                        } for host in record.get("mx", [])],
                        "SPF": spf,
                    })

                nameserver_records = [{
                    "domain": domain,
                    "NS": [{
                        "host": host["host"],
                        "addresses": [enrich_address(address, caida)
                                      for address in host.get("ips", [])],
                    } for host in dns.get(domain, {}).get("ns", [])],
                } for domain in web_domains if dns.get(domain, {}).get("ns")]

                if any(item["A"] or item["AAAA"] for item in web_records) or any(
                    item["MX"] or item["SPF"] for item in mail_records
                ) or nameserver_records:
                    rows_with_dns += 1

                meta = lau_metadata.get(gisco_id, {})
                row = {
                    "municipality": {
                        "country_code": identity.get("country_code", ""),
                        "gisco_id": gisco_id,
                        "name": {
                            "local": meta.get("LAU_NAME_LOCAL") or identity.get("lau_name", ""),
                            "latin": meta.get("LAU_NAME_EN", ""),
                        },
                        "nuts3_id": meta.get("nuts3_id", ""),
                    },
                    "wikidata": {
                        "qid": identity.get("wd_qid", ""),
                        "websites": split_values(wiki.get("websites")),
                        "emails": split_values(wiki.get("emails")),
                        "web_domains": web_domains,
                        "email_domains": email_domains,
                    },
                    "infrastructure": {
                        "web": web_records,
                        "mail": mail_records,
                        "nameservers": nameserver_records,
                    },
                }
                if writer is not None:
                    writer.writerow(psv_row(row))
                else:
                    handle.write(compact_json(row) + "\n")
        os.replace(temporary, output)
    finally:
        if temporary.exists():
            temporary.unlink()

    digest = sha256_file(output)
    return {
        "schema_version": 3,
        "format": output_format + ("+gzip" if output.suffix == ".gz" else ""),
        "snapshot_date": snapshot_date,
        "rows": len(order),
        "rows_with_dns": rows_with_dns,
        "bytes": output.stat().st_size,
        "sha256": digest,
        "caida_dataset_date": caida_date,
        "output": str(output),
    }
