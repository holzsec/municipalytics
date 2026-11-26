"""Changes between the first and the last month: hosting category moves and provider gains and losses."""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path


CATEGORIES = {"external", "in_country", "eu"}


PROVIDER_FIELDS = {
    "web": ("web_asn", "web_org"),
    "mail": ("mail_asn", "mail_mx_org"),
    "dns": ("dns_provider", "dns_org"),
}


def value_at_date(series, date: str):
    if not isinstance(series, dict):
        return series
    value = None
    for key, candidate in series.items():
        if key <= date:
            value = candidate
    return value


def provider_jurisdictions(data_dir: Path, current: str) -> dict[str, str]:
    source = data_dir / "dns_orgs_full.json"
    if not source.exists():
        return {}
    result = {}
    for technologies in json.loads(source.read_text(encoding="utf-8")).values():
        for technology in PROVIDER_FIELDS:
            for provider in value_at_date(technologies.get(technology, {}), current) or []:
                name, country = provider.get("name"), provider.get("cc")
                if name and country:
                    result[name] = country
    return result


def named_providers(technologies: dict, technology: str, date: str) -> dict:
    named = defaultdict(lambda: {"cc": "", "count": 0})
    for provider in value_at_date(technologies.get(technology, {}), date) or []:
        name = provider.get("name")
        if not name or provider.get("asn") == "other":
            continue
        named[name]["cc"] = provider.get("cc") or named[name]["cc"]
        named[name]["count"] += int(provider.get("count") or 0)
    return named


def provider_leader(named: dict, total: int) -> dict | None:
    if not named or not total:
        return None
    name, row = max(named.items(), key=lambda item: (item[1]["count"], item[0]))
    return {
        "name": name,
        "cc": row["cc"],
        "count": row["count"],
        "total": total,
        "share": round(row["count"] / total * 100, 1),
    }


def build_operator_services(data_dir: Path, current: str, jurisdictions: dict) -> dict:
    hosting_dir = data_dir / "evaluations" / "hosting" / "munis_nuts3"
    ipv6_dir = data_dir / "evaluations" / "ipv6" / "munis_nuts3"
    providers = defaultdict(lambda: {
        "cc": "", "count": 0, "countries": set(),
        "services": defaultdict(lambda: {"count": 0, "ipv6_ready": 0}),
        "country_services": defaultdict(
            lambda: defaultdict(lambda: {"count": 0, "ipv6_ready": 0})
        ),
    })
    for hosting_path in sorted(hosting_dir.glob("*.json")):
        ipv6_path = ipv6_dir / hosting_path.name
        if not ipv6_path.exists():
            continue
        hosting = json.loads(hosting_path.read_text(encoding="utf-8"))
        ipv6 = json.loads(ipv6_path.read_text(encoding="utf-8"))
        for gisco_id, record in hosting.items():
            country = gisco_id.split("_", 1)[0]
            ipv6_record = ipv6.get(gisco_id, {})
            for technology, (provider_field, _) in PROVIDER_FIELDS.items():
                name = value_at_date(record.get(provider_field), current)
                if not name:
                    continue
                target = providers[name]
                target["cc"] = jurisdictions.get(name, target["cc"])
                target["count"] += 1
                target["countries"].add(country)
                target["services"][technology]["count"] += 1
                target["country_services"][country][technology]["count"] += 1
                if value_at_date(ipv6_record.get(technology), current) is True:
                    target["services"][technology]["ipv6_ready"] += 1
                    target["country_services"][country][technology]["ipv6_ready"] += 1

    def serialise(name: str, row: dict, country: str | None = None) -> dict:
        services = row["country_services"][country] if country else row["services"]
        return {
            "name": name,
            "cc": row["cc"],
            "count": sum(service["count"] for service in services.values()),
            "country_count": len(row["countries"]),
            "services": {
                technology: {
                    **services.get(technology, {"count": 0, "ipv6_ready": 0}),
                    "ipv6_pct": round(
                        services[technology]["ipv6_ready"] / services[technology]["count"] * 100,
                        1,
                    ) if services.get(technology, {}).get("count") else None,
                }
                for technology in PROVIDER_FIELDS
            },
        }

    top20 = sorted(
        (serialise(name, row) for name, row in providers.items()),
        key=lambda row: (-row["country_count"], -row["count"], row["name"]),
    )[:20]
    countries = {}
    country_codes = sorted({country for row in providers.values() for country in row["countries"]})
    for country in country_codes:
        rows = [
            serialise(name, row, country)
            for name, row in providers.items()
            if country in row["country_services"]
        ]
        countries[country] = sorted(
            rows, key=lambda row: (-row["count"], row["name"])
        )[:5]
    return {"overall": top20, "countries": countries}


def build_provider_report(data_dir: Path, baseline: str, current: str) -> dict:
    source = data_dir / "dns_orgs_full.json"
    if not source.exists():
        return {}
    raw = json.loads(source.read_text(encoding="utf-8"))
    hosting_path = data_dir / "evaluations" / "hosting" / "country.json"
    hosting = json.loads(hosting_path.read_text(encoding="utf-8")) if hosting_path.exists() else {}
    total_fields = {"web": "web_org_total", "mail": "mail_mx_org_total", "dns": "dns_org_total"}
    countries = {}
    overall = defaultdict(lambda: defaultdict(lambda: {"cc": "", "count": 0, "countries": {}}))
    for country, technologies in raw.items():
        country_report = {}
        for technology in PROVIDER_FIELDS:
            named = named_providers(technologies, technology, current)
            previous_named = named_providers(technologies, technology, baseline)
            named_total = sum(row["count"] for row in named.values())
            total = value_at_date(hosting.get(country, {}).get(total_fields[technology], {}), current) or named_total
            total = max(int(total), named_total)
            previous_named_total = sum(row["count"] for row in previous_named.values())
            previous_total = value_at_date(
                hosting.get(country, {}).get(total_fields[technology], {}), baseline
            ) or previous_named_total
            previous_total = max(int(previous_total), previous_named_total)
            leader = provider_leader(named, total)
            previous_leader = provider_leader(previous_named, previous_total)
            if leader:
                country_report[technology] = {
                    **leader,
                    "named_total": named_total,
                    "unattributed": total - named_total,
                    "previous": previous_leader,
                    "leader_changed": bool(
                        previous_leader and previous_leader["name"] != leader["name"]
                    ),
                    "share_change": round(
                        leader["share"] - (
                            previous_leader["share"] if previous_leader and previous_leader["name"] == leader["name"] else 0
                        ),
                        1,
                    ),
                }
            for name, row in named.items():
                target = overall[technology][name]
                target["cc"] = row["cc"] or target["cc"]
                target["count"] += row["count"]
                target["countries"][country] = {
                    "count": row["count"],
                    "total": total,
                    "share": round(row["count"] / total * 100, 1) if total else 0.0,
                }
        if country_report:
            countries[country] = country_report
    top_overall = {}
    for technology, providers in overall.items():
        rows = [
            {
                "name": name,
                **row,
                "country_count": len(row["countries"]),
                "country_total": sum(
                    1
                    for country in countries.values()
                    if country.get(technology, {}).get("total", 0)
                ),
            }
            for name, row in providers.items()
        ]
        top_overall[technology] = sorted(
            rows,
            key=lambda row: (-row["country_count"], -row["count"], row["name"]),
        )[:10]
    overall_totals = {}
    for technology in PROVIDER_FIELDS:
        total = sum(country.get(technology, {}).get("total", 0) for country in countries.values())
        top_count = sum(row["count"] for row in top_overall.get(technology, []))
        overall_totals[technology] = {
            "total": total,
            "top10": top_count,
            "other": max(0, total - top_count),
        }
        for row in top_overall.get(technology, []):
            row["share"] = round(row["count"] / total * 100, 1) if total else 0.0
            row["coverage_pct"] = round(
                row["country_count"] / row["country_total"] * 100, 1
            ) if row["country_total"] else 0.0
    jurisdictions = provider_jurisdictions(data_dir, current)
    return {
        "baseline": baseline,
        "date": current,
        "countries": countries,
        "overall": top_overall,
        "overall_totals": overall_totals,
        "services": build_operator_services(data_dir, current, jurisdictions),
    }


def finalise_provider_gains(totals: dict, by_country: dict, within: dict, jurisdictions: dict) -> dict:
    result = {}
    for technology, buckets in totals.items():
        result[technology] = {}
        for bucket, providers in buckets.items():
            rows = []
            for key, counts in providers.items():
                delta = counts["after"] - counts["before"]
                if delta > 0:
                    country_rows = []
                    country_keys = set(by_country[technology][bucket][key]) | set(within[technology][bucket][key])
                    for country in country_keys:
                        country_counts = by_country[technology][bucket][key][country]
                        country_within = within[technology][bucket][key][country]
                        country_delta = country_counts["after"] - country_counts["before"]
                        if country_delta or country_within:
                            country_rows.append({
                                "country": country,
                                **country_counts,
                                "increase": country_delta,
                                "within_category": country_within,
                            })
                    country_rows.sort(key=lambda row: (-row["increase"], -row["within_category"], row["country"]))
                    rows.append({
                        "name": key,
                        "cc": jurisdictions.get(key, ""),
                        **counts,
                        "increase": delta,
                        "within_category": sum(within[technology][bucket][key].values()),
                        "countries": country_rows,
                    })
            result[technology][bucket] = sorted(
                rows, key=lambda row: (-row["increase"], -row["after"], row["name"])
            )[:3]
    return result


def build_change_stats(data_dir: Path) -> Path | None:
    timeline = json.loads((data_dir / "timeline.json").read_text(encoding="utf-8"))
    if len(timeline) < 2:
        return None
    baseline, current = timeline[0]["date"], timeline[-1]["date"]
    fields: dict[str, dict[str, dict[str, int]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(int))
    )
    provider_counts = defaultdict(
        lambda: defaultdict(lambda: defaultdict(lambda: {"before": 0, "after": 0}))
    )
    provider_country_counts = defaultdict(
        lambda: defaultdict(lambda: defaultdict(lambda: defaultdict(lambda: {"before": 0, "after": 0})))
    )
    provider_within = defaultdict(
        lambda: defaultdict(lambda: defaultdict(lambda: defaultdict(int)))
    )
    provider_country_changes = defaultdict(lambda: defaultdict(lambda: defaultdict(int)))
    tiles = data_dir / "evaluations" / "hosting" / "munis_nuts3"
    for path in sorted(tiles.glob("*.json")):
        for gisco_id, record in json.loads(path.read_text(encoding="utf-8")).items():
            country = gisco_id.split("_", 1)[0]
            for field, series in record.items():
                before, after = value_at_date(series, baseline), value_at_date(series, current)
                if before not in CATEGORIES and after not in CATEGORIES:
                    continue
                stats = fields[field][country]
                if before == "external":
                    stats["baseline_external"] += 1
                if before == "external" and after == "in_country":
                    stats["to_in_country"] += 1
                elif before == "external" and after == "eu":
                    stats["to_eu"] += 1
                elif before in {"in_country", "eu"} and after == "external":
                    stats["to_external"] += 1
                if before != after:
                    stats["changed"] += 1
            for technology, (provider_field, category_field) in PROVIDER_FIELDS.items():
                before_provider = value_at_date(record.get(provider_field), baseline)
                after_provider = value_at_date(record.get(provider_field), current)
                before_category = value_at_date(record.get(category_field), baseline)
                after_category = value_at_date(record.get(category_field), current)
                change = provider_country_changes[technology][country]
                if before_provider and after_provider:
                    for period, provider, category in (
                        ("before", before_provider, before_category),
                        ("after", after_provider, after_category),
                    ):
                        if category in CATEGORIES:
                            provider_counts[technology][category][provider][period] += 1
                            provider_country_counts[technology][category][provider][country][period] += 1
                if before_provider and after_provider and before_provider != after_provider:
                    change["changed"] += 1
                    change["switched"] += 1
                    if before_category == after_category and after_category in CATEGORIES:
                        change["within_category"] += 1
                        provider_within[technology][after_category][after_provider][country] += 1
                elif not before_provider and after_provider:
                    change["gained"] += 1
                elif before_provider and not after_provider:
                    change["lost"] += 1

    output_fields = {}
    for field, countries in fields.items():
        output_fields[field] = {}
        for country, raw in countries.items():
            row = dict(raw)
            row["external_to_inside"] = row.get("to_in_country", 0) + row.get("to_eu", 0)
            row["net_inside"] = row["external_to_inside"] - row.get("to_external", 0)
            denominator = row.get("baseline_external", 0)
            row["conversion_pct"] = round(row["external_to_inside"] / denominator * 100, 1) if denominator else 0.0
            output_fields[field][country] = row
    result = {
        "baseline": baseline,
        "current": current,
        "fields": output_fields,
        "provider_gains": finalise_provider_gains(
            provider_counts,
            provider_country_counts,
            provider_within,
            provider_jurisdictions(data_dir, current),
        ),
        "provider_country_changes": provider_country_changes,
        "provider_report": build_provider_report(data_dir, baseline, current),
    }
    output = data_dir / "change_stats.json"
    output.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return output
