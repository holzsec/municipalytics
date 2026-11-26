"""Hosting: whether web, mail and DNS servers are located (IPinfo) and operated (CAIDA) in the own country, the EU/EEA or outside."""
from __future__ import annotations

from ..common import group_values, write_aggregates, write_tiles


def hosting_agg(values: list[str | None]) -> dict:
    with_data  = [v for v in values if v is not None]
    in_country = sum(1 for v in with_data if v == "in_country")
    eu         = sum(1 for v in with_data if v == "eu")
    external   = sum(1 for v in with_data if v == "external")
    total      = len(with_data)
    positive   = in_country + eu
    return {"pct_eu": round(positive / total * 100, 1) if total else 0.0,
            "pct_incountry": round(in_country / total * 100, 1) if total else 0.0,
            "pct_external":  round(external   / total * 100, 1) if total else 0.0,
            "total": total, "positive": positive,
            "in_country": in_country, "eu": eu, "external": external}

FIELDS = (
    "web_loc", "web_org",
    "mail_mx_loc", "mail_mx_org",
    "mail_spf_loc", "mail_spf_org",
    "mail_any_loc", "mail_any_org",
    "dns_loc", "dns_org",
)
TILE_FIELDS = {"web_loc", "web_org",
    "mail_mx_loc", "mail_mx_org",
    "mail_spf_loc", "mail_spf_org",
    "mail_any_loc", "mail_any_org",
    "dns_loc", "dns_org",
    "website", "email", "domain", "web_domains", "email_domains", "mail_domain", "web_eval_domain", "web_domain_source", "mx_host", "ns_host",
    "web_hosted", "web_operated",
    "mail_hosted", "mail_operated",
    "spf_includes", "spf_record", "spf_qualifier", "web_asn", "mail_asn", "mail_spf_asn",
    "dns_provider", "dns_hosted", "dns_operated"}


def build(month, data_dir) -> None:
    base = data_dir / "evaluations" / "hosting"
    groups = group_values(month, FIELDS)
    rows = {}
    for level, values in groups.items():
        rows[level] = {}
        for key, fields in values.items():
            row = {}
            for f in FIELDS:
                a = hosting_agg(fields[f])
                row[f"{f}_pct_eu"]        = a["pct_eu"]
                row[f"{f}_pct_incountry"] = a["pct_incountry"]
                row[f"{f}_pct_external"]  = a["pct_external"]
                row[f"{f}_total"]         = a["total"]
                row[f"{f}_positive"]      = a["positive"]
                row[f"{f}_in_country"]    = a["in_country"]
                row[f"{f}_eu"]            = a["eu"]
                row[f"{f}_external"]      = a["external"]
            rows[level][key] = row
    write_aggregates(base, rows)
    write_tiles(month, base, TILE_FIELDS)
