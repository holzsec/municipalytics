"""Domain: whether Wikidata lists a website for the municipality."""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from ..common import first


def percentage(row: dict[str, int | str]) -> None:
    total = int(row["total"])
    row["pct"] = round(int(row["positive"]) / total * 100, 1) if total else 0.0


def build(month, data_dir: Path) -> None:
    rows = month.web_email

    output = data_dir / "evaluations" / "domain"
    tile_output = output / "munis_nuts3"
    tile_output.mkdir(parents=True, exist_ok=True)
    country = defaultdict(lambda: {"total": 0, "positive": 0})
    nuts2 = defaultdict(lambda: {"total": 0, "positive": 0})
    nuts3 = defaultdict(lambda: {"total": 0, "positive": 0})

    for geo_path in sorted((data_dir / "munis_nuts3").glob("*.geojson")):
        features = json.loads(geo_path.read_text(encoding="utf-8"))["features"]
        tile: dict[str, dict] = {}
        for feature in features:
            properties = feature["properties"]
            gisco_id = properties["GISCO_ID"]
            row = rows.get(gisco_id)
            if row is None:
                continue
            cc = row["country_code"]
            website = first(row.get("websites"))
            domain = first(row.get("web_domains"))
            present = bool(domain)
            tile[gisco_id] = {"value": present, "domain": domain, "website": website}
            for aggregate in (country[cc], nuts2[geo_path.stem[:4]], nuts3[geo_path.stem]):
                aggregate["total"] += 1
                aggregate["positive"] += int(present)
            nuts2[geo_path.stem[:4]]["cntr_code"] = cc
            nuts3[geo_path.stem]["cntr_code"] = cc
        if tile:
            (tile_output / f"{geo_path.stem}.json").write_text(
                json.dumps(tile, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
            )

    for collection in (country, nuts2, nuts3):
        for aggregate in collection.values():
            percentage(aggregate)
    for name, data in (("country", country), ("nuts2", nuts2), ("nuts3", nuts3)):
        (output / f"{name}.json").write_text(
            json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
        )
