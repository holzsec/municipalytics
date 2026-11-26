"""IPv6: whether the web, mail and DNS servers have an AAAA record."""
from __future__ import annotations

from ..common import group_values, write_aggregates, write_tiles


def ipv6_agg(values: list[bool | None]) -> dict:
    with_data = [v for v in values if v is not None]
    positive  = sum(1 for v in with_data if v)
    total     = len(with_data)
    return {"pct": round(positive / total * 100, 1) if total else 0.0,
            "total": total, "positive": positive}

FIELDS = ("web", "mail", "dns")
TILE_FIELDS = {"web", "mail", "dns",
    "website", "email", "domain", "web_domains", "email_domains", "mail_domain", "web_eval_domain", "web_domain_source", "mx_host", "ns_host",
    "web_ipv6", "mail_ipv6", "ns_ipv6",
    "web_asn", "mail_asn", "dns_provider"}


def build(month, data_dir) -> None:
    base = data_dir / "evaluations" / "ipv6"
    groups = group_values(month, FIELDS)
    rows = {}
    for level, values in groups.items():
        rows[level] = {}
        for key, fields in values.items():
            row = {}
            for f in FIELDS:
                a = ipv6_agg(fields[f])
                row[f"{f}_pct"]      = a["pct"]
                row[f"{f}_total"]    = a["total"]
                row[f"{f}_positive"] = a["positive"]
            rows[level][key] = row
    write_aggregates(base, rows)
    write_tiles(month, base, TILE_FIELDS)
