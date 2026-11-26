"""Providers: share of the five largest providers and EMD concentration per region, plus the provider rankings."""
from __future__ import annotations

from collections import Counter, defaultdict

from municipalities import asn_display_name

from ..common import write_json


def build(month, data_dir) -> None:
    dns_orgs = build_dns_orgs(month.gisco_to_meta, month.results)
    write_json(data_dir / "dns_orgs_top10.json", dns_orgs["top10"])
    write_json(data_dir / "dns_orgs_full.json", dns_orgs["full"])
    write_json(data_dir / "dns_orgs.json", dns_orgs["top10"])

    providers = build_provider_diversity_agg(month.gisco_to_meta, month.results, dns_orgs["top10"])
    for level in ("country", "nuts2", "nuts3"):
        write_json(data_dir / "evaluations" / "providers" / f"{level}.json", providers[level])


def build_dns_orgs(
    gisco_to_meta: dict[str, dict],
    results: dict[str, dict],
) -> dict[str, dict]:
    """Provider rankings per country and service: top 10 plus Other, and the full list."""
    web_counters:  dict[str, Counter] = defaultdict(Counter)
    mail_counters: dict[str, Counter] = defaultdict(Counter)
    dns_counters:  dict[str, Counter] = defaultdict(Counter)
    asn_meta: dict[str, dict] = {}

    for gisco_id, meta in gisco_to_meta.items():
        cc = meta["cntr_code"]
        r  = results.get(gisco_id, {})

        web_asn_raw = r.get("_web_asn_raw")
        web_asn_cc  = r.get("_web_asn_cc", "")
        if web_asn_raw:
            web_counters[cc][web_asn_raw] += 1
            if web_asn_raw not in asn_meta:
                asn_meta[web_asn_raw] = {
                    "name": asn_display_name(web_asn_raw, web_asn_cc),
                    "cc":   web_asn_cc,
                }

        mail_asn_raw = r.get("_mail_asn_raw")
        mail_asn_cc  = r.get("_mail_asn_cc", "")
        if mail_asn_raw:
            mail_counters[cc][mail_asn_raw] += 1
            if mail_asn_raw not in asn_meta:
                asn_meta[mail_asn_raw] = {
                    "name": asn_display_name(mail_asn_raw, mail_asn_cc),
                    "cc":   mail_asn_cc,
                }

        dns_asn_raw = r.get("_dns_asn_raw")
        dns_asn_cc  = r.get("_dns_asn_cc", "")
        if dns_asn_raw:
            dns_counters[cc][dns_asn_raw] += 1
            if dns_asn_raw not in asn_meta:
                asn_meta[dns_asn_raw] = {
                    "name": asn_display_name(dns_asn_raw, dns_asn_cc),
                    "cc":   dns_asn_cc,
                }

    def asn_list(counter: Counter, top_n: int | None = 10) -> list[dict]:
        name_counts: Counter = Counter()
        name_to_asn: dict[str, str] = {}
        name_to_cc:  dict[str, str] = {}
        for asn, count in counter.items():
            m    = asn_meta.get(asn, {"name": asn, "cc": ""})
            name = m["name"]
            name_counts[name] += count
            if name not in name_to_asn:
                name_to_asn[name] = asn
                name_to_cc[name]  = m["cc"]

        if top_n is None:
            ranked = name_counts.most_common()
            return [{"asn": name_to_asn[name], "name": name,
                     "cc": name_to_cc[name], "count": count}
                    for name, count in ranked]

        top = name_counts.most_common(top_n)
        other_count = sum(name_counts.values()) - sum(c for _, c in top)
        items = []
        for name, count in top:
            items.append({"asn": name_to_asn[name], "name": name,
                          "cc": name_to_cc[name], "count": count})
        if other_count > 0:
            items.append({"asn": "other", "name": "Other", "cc": "", "count": other_count})
        return items

    all_ccs = set(web_counters.keys()) | set(mail_counters.keys()) | set(dns_counters.keys())

    def build(top_n: int | None) -> dict[str, dict]:
        return {
            cc: {
                "web":  asn_list(web_counters[cc],  top_n),
                "mail": asn_list(mail_counters[cc], top_n),
                "dns":  asn_list(dns_counters[cc],  top_n),
            }
            for cc in sorted(all_ccs)
        }

    return {"top10": build(10), "full": build(None)}


def top5_concentration(counter: Counter) -> tuple[float | None, int]:
    """Return the share served by the five largest providers and the total."""
    total = sum(counter.values())
    if total == 0:
        return None, 0
    top5 = sum(v for _, v in counter.most_common(5))
    return round(top5 / total * 100, 1), total


def _emd(counts: list[int]) -> float | None:
    """EMD score: HHI minus the value of a perfectly fragmented market."""
    C = sum(counts)
    if C == 0:
        return None
    hhi = sum((c / C) ** 2 for c in counts)
    return round(hhi - 1 / C, 4)


def emd_full(counter: Counter) -> float | None:
    """EMD over all providers."""
    return _emd(list(counter.values()))


def emd_from_entries(entries: list[dict]) -> float | None:
    """EMD over a ranking with an Other bucket."""
    return _emd([e.get("count", 0) for e in (entries or []) if e.get("count", 0) > 0])


def build_provider_diversity_agg(
    gisco_to_meta: dict[str, dict],
    results: dict[str, dict],
    dns_orgs: dict | None = None,
) -> dict:
    """Top-5 share and EMD per country, NUTS2 and NUTS3 (country level uses the ranking, regions all providers)."""
    dns_orgs = dns_orgs or {}
    country_web:  dict[str, Counter] = defaultdict(Counter)
    country_mail: dict[str, Counter] = defaultdict(Counter)
    country_dns:  dict[str, Counter] = defaultdict(Counter)
    nuts2_web:    dict[str, Counter] = defaultdict(Counter)
    nuts2_mail:   dict[str, Counter] = defaultdict(Counter)
    nuts2_dns:    dict[str, Counter] = defaultdict(Counter)
    nuts3_web:    dict[str, Counter] = defaultdict(Counter)
    nuts3_mail:   dict[str, Counter] = defaultdict(Counter)
    nuts3_dns:    dict[str, Counter] = defaultdict(Counter)

    for gisco_id, meta in gisco_to_meta.items():
        cc = meta["cntr_code"]
        n2 = meta["nuts2_id"]
        n3 = meta["nuts3_id"]
        r  = results.get(gisco_id, {})

        web_asn      = r.get("_web_asn_raw") or r.get("web_asn")
        mail_asn     = r.get("_mail_asn_raw") or r.get("mail_asn")
        dns_provider = r.get("dns_provider")

        if web_asn:
            country_web[cc][web_asn] += 1
            if n2: nuts2_web[n2][web_asn] += 1
            if n3: nuts3_web[n3][web_asn] += 1
        if mail_asn:
            country_mail[cc][mail_asn] += 1
            if n2: nuts2_mail[n2][mail_asn] += 1
            if n3: nuts3_mail[n3][mail_asn] += 1
        if dns_provider:
            country_dns[cc][dns_provider] += 1
            if n2: nuts2_dns[n2][dns_provider] += 1
            if n3: nuts3_dns[n3][dns_provider] += 1

    def make_row(web_c, mail_c, dns_c, cc_entries=None):
        web_pct,  web_tot  = top5_concentration(web_c)
        mail_pct, mail_tot = top5_concentration(mail_c)
        dns_pct,  dns_tot  = top5_concentration(dns_c)
        web_emd_full  = emd_full(web_c)
        mail_emd_full = emd_full(mail_c)
        dns_emd_full  = emd_full(dns_c)
        if cc_entries is not None:
            web_emd  = emd_from_entries(cc_entries.get("web"))
            mail_emd = emd_from_entries(cc_entries.get("mail"))
            dns_emd  = emd_from_entries(cc_entries.get("dns"))
        else:
            web_emd, mail_emd, dns_emd = web_emd_full, mail_emd_full, dns_emd_full
        return {
            "web_top5_pct":  web_pct,
            "web_total":     web_tot,
            "mail_top5_pct": mail_pct,
            "mail_total":    mail_tot,
            "dns_top5_pct":  dns_pct,
            "dns_total":     dns_tot,
            "web_emd":       web_emd,
            "mail_emd":      mail_emd,
            "dns_emd":       dns_emd,
            "web_emd_full":  web_emd_full,
            "mail_emd_full": mail_emd_full,
            "dns_emd_full":  dns_emd_full,
        }

    all_ccs = set(country_web) | set(country_mail) | set(country_dns)
    all_n2  = set(nuts2_web)   | set(nuts2_mail)   | set(nuts2_dns)
    all_n3  = set(nuts3_web)   | set(nuts3_mail)   | set(nuts3_dns)

    return {
        "country": {cc: make_row(country_web[cc], country_mail[cc], country_dns[cc], dns_orgs.get(cc, {})) for cc in sorted(all_ccs)},
        "nuts2":   {n2: make_row(nuts2_web[n2],   nuts2_mail[n2],   nuts2_dns[n2])   for n2 in sorted(all_n2)},
        "nuts3":   {n3: make_row(nuts3_web[n3],   nuts3_mail[n3],   nuts3_dns[n3])   for n3 in sorted(all_n3)},
    }
