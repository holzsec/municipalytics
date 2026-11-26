"""Helpers shared by several evaluations."""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

LEVELS = ("country", "nuts2", "nuts3")


def write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))


def first(value: str | None) -> str | None:
    return next((part.strip() for part in (value or "").split(";") if part.strip()), None)


def group_values(month, fields: tuple[str, ...]) -> dict[str, dict]:
    """Collect each field's municipality values per country, NUTS2 and NUTS3."""
    groups = {level: defaultdict(lambda: defaultdict(list)) for level in LEVELS}
    for gisco_id, meta in month.gisco_to_meta.items():
        record = month.results.get(gisco_id, {})
        keys = {"country": meta["cntr_code"], "nuts2": meta["nuts2_id"], "nuts3": meta["nuts3_id"]}
        for field in fields:
            value = record.get(field)
            for level, key in keys.items():
                if key:
                    groups[level][key][field].append(value)
    return groups


def write_aggregates(base: Path, rows_by_level: dict[str, dict]) -> None:
    for level in LEVELS:
        write_json(base / f"{level}.json", rows_by_level[level])


def write_tiles(month, base: Path, fields: set[str]) -> None:
    """Write munis_nuts3/<NUTS3>.json with the given fields and the website metadata of each municipality."""
    tiles = base / "munis_nuts3"
    tiles.mkdir(parents=True, exist_ok=True)
    for nuts3_id, gisco_ids in month.nuts3_to_giscos.items():
        tile = {gid: {k: v for k, v in month.results[gid].items() if k in fields}
                for gid in gisco_ids if gid in month.results}
        if tile:
            write_json(tiles / f"{nuts3_id}.json", tile)
    seed_web_metadata(month, base)


def seed_web_metadata(month, base: Path) -> None:
    """Add website, e-mail and domains (from Wikidata) to every municipality tile entry."""
    rows = month.web_email
    data_dir = base.parent.parent
    for geo_path in sorted((data_dir / "munis_nuts3").glob("*.geojson")):
        features = json.loads(geo_path.read_text(encoding="utf-8"))["features"]
        path = base / "munis_nuts3" / f"{geo_path.stem}.json"
        tile = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        for feature in features:
            gisco_id = feature["properties"]["GISCO_ID"]
            source = rows.get(gisco_id)
            if source is None:
                continue
            record = tile.setdefault(gisco_id, {})
            record.update({
                "website": first(source.get("websites")),
                "email": first(source.get("emails")),
                "domain": first(source.get("web_domains")),
                "web_domains": ", ".join(source.get("web_domains", "").split(";")) or None,
                "email_domains": ", ".join(source.get("email_domains", "").split(";")) or None,
            })
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(path, tile)
