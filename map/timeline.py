"""Sparse timeline: each value is stored as {date: value}, only when it changes."""
from __future__ import annotations

import json
import shutil
from pathlib import Path


AGG_LEVELS = ("country.json", "nuts2.json", "nuts3.json")


def load_json(path: Path, default=None):
    if not path.exists():
        return {} if default is None else default
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))


def value_at(series: dict, dates: list[str]):
    value = None
    for date in dates:
        if date in series:
            value = series[date]
    return value


def append_records(existing: dict, current: dict, dates: list[str], date: str) -> dict:
    first_date = dates[0] if dates else date
    merged: dict = {}
    top_keys = list(existing)
    top_keys.extend(key for key in current if key not in existing)
    for top in top_keys:
        old_record = existing.get(top) or {}
        new_record = current.get(top) or {}
        fields = list(old_record)
        fields.extend(field for field in new_record if field not in old_record)
        record: dict = {}
        for field in fields:
            series = dict(old_record.get(field) or {})
            if field not in old_record and dates:
                series[first_date] = None
            old_value = value_at(series, dates)
            new_value = new_record.get(field)
            if not dates or new_value != old_value:
                series[date] = new_value
            record[field] = series
        merged[top] = record
    return merged


def copy_geometry(snapshot: Path, out: Path) -> None:
    for name in ("countries.geojson", "nuts2.geojson", "nuts3.geojson"):
        source = snapshot / name
        if source.exists():
            shutil.copy2(source, out / name)
    source_tiles = snapshot / "munis_nuts3"
    target_tiles = out / "munis_nuts3"
    if source_tiles.is_dir():
        shutil.copytree(source_tiles, target_tiles)


def append_snapshot(existing: Path, snapshot: Path, date: str, out: Path) -> None:
    """Write the timeline in existing/ plus one month's map data to out/."""
    source_timeline = load_json(existing / "timeline.json", [])
    source_dates = [entry["date"] for entry in source_timeline]
    if date in source_dates:
        raise SystemExit(f"timeline date already exists: {date}")
    timeline = source_timeline
    dates = [entry["date"] for entry in timeline]
    if dates and date <= dates[-1]:
        raise SystemExit(f"new date {date} must be after {dates[-1]}")

    out.mkdir(parents=True)
    copy_geometry(snapshot, out)

    snapshot_index = load_json(snapshot / "evaluations" / "index.json", [])
    eval_ids = {
        entry["id"] for entry in snapshot_index
        if isinstance(entry, dict) and entry.get("id")
    }
    if not eval_ids:
        for root in (existing / "evaluations", snapshot / "evaluations"):
            if root.is_dir():
                eval_ids.update(path.name for path in root.iterdir() if path.is_dir())

    for eval_id in sorted(eval_ids):
        for level in AGG_LEVELS:
            old = load_json(existing / "evaluations" / eval_id / level)
            new = load_json(snapshot / "evaluations" / eval_id / level)
            if old or new:
                write_json(
                    out / "evaluations" / eval_id / level,
                    append_records(old, new, dates, date),
                )
        tile_ids: set[str] = set()
        for root in (
            existing / "evaluations" / eval_id / "munis_nuts3",
            snapshot / "evaluations" / eval_id / "munis_nuts3",
        ):
            if root.is_dir():
                tile_ids.update(path.stem for path in root.glob("*.json"))
        for tile_id in sorted(tile_ids):
            old = load_json(existing / "evaluations" / eval_id / "munis_nuts3" / f"{tile_id}.json")
            new = load_json(snapshot / "evaluations" / eval_id / "munis_nuts3" / f"{tile_id}.json")
            write_json(
                out / "evaluations" / eval_id / "munis_nuts3" / f"{tile_id}.json",
                append_records(old, new, dates, date),
            )
        print(f"  {eval_id}: {len(tile_ids)} municipality tiles")

    index = snapshot / "evaluations" / "index.json"
    if not index.exists():
        index = existing / "evaluations" / "index.json"
    if index.exists():
        (out / "evaluations").mkdir(parents=True, exist_ok=True)
        shutil.copy2(index, out / "evaluations" / "index.json")

    for name in ("dns_orgs_top10.json", "dns_orgs_full.json"):
        old = load_json(existing / name) or load_json(existing / "dns_orgs.json")
        new = load_json(snapshot / name) or load_json(snapshot / "dns_orgs.json")
        if old or new:
            write_json(out / name, append_records(old, new, dates, date))
    if (out / "dns_orgs_top10.json").exists():
        shutil.copy2(out / "dns_orgs_top10.json", out / "dns_orgs.json")

    timeline.append({"date": date, "label": date})
    write_json(out / "timeline.json", timeline)
    print(f"Wrote timeline dates: {[entry['date'] for entry in timeline]}")
