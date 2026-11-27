#!/usr/bin/env python3
"""Build the map website (outputs/map/: the frontend in map/site/ plus data/) from the monthly exports in data/."""
from __future__ import annotations

import argparse
import json
import re
import shutil
import tempfile
from pathlib import Path

from change_stats import build_change_stats
from evaluations import load_evaluations, write_registry
from municipalities import load_month, read_export
from timeline import append_snapshot


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SITE = HERE / "site"
DEFAULT_EXPORTS = ROOT / "data"
GEOMETRY = ("countries.geojson", "nuts2.geojson", "nuts3.geojson", "munis_nuts3")
EXPORT_NAME = re.compile(r"municipalytics-(\d{4}-\d{2})\.psv\.gz$")


def find_exports(sources: list[Path], months: set[str]) -> list[tuple[str, Path]]:
    found: dict[str, Path] = {}
    for source in sources:
        for path in sorted(source.glob("municipalytics-*.psv.gz")) if source.is_dir() else [source]:
            match = EXPORT_NAME.search(path.name)
            if match and (not months or match.group(1) in months):
                found[match.group(1)] = path.resolve()
    missing = sorted(months - set(found))
    if missing:
        raise SystemExit(f"no export found for: {', '.join(missing)}")
    if not found:
        raise SystemExit("no municipalytics-YYYY-MM.psv.gz exports found")
    return sorted(found.items())


def prepare_snapshot(geometry: Path, snapshot: Path) -> Path:
    data = snapshot / "data"
    (data / "evaluations").mkdir(parents=True)
    for name in GEOMETRY:
        source = geometry / name
        if not source.exists():
            raise SystemExit(f"missing geometry: {source}")
        (data / name).symlink_to(source.resolve(), target_is_directory=source.is_dir())
    shutil.copy2(geometry / "evaluations" / "index.json", data / "evaluations" / "index.json")
    return data


def apply_latin_names(data: Path, rows: dict[str, dict]) -> int:
    updated = 0
    for path in sorted((data / "munis_nuts3").glob("*.geojson")):
        document = json.loads(path.read_text(encoding="utf-8"))
        changed = False
        for feature in document.get("features", []):
            properties = feature.get("properties", {})
            latin = (rows.get(properties.get("GISCO_ID")) or {}).get("lau_name_latin")
            if latin and properties.get("LAU_NAME_EN") != latin:
                properties["LAU_NAME_EN"] = latin
                updated += 1
                changed = True
        if changed:
            path.write_text(json.dumps(document, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return updated


def replace_directory(source: Path, target: Path) -> None:
    previous = target.with_name(f".{target.name}.previous")
    if previous.exists():
        shutil.rmtree(previous)
    if target.exists():
        target.rename(previous)
    shutil.move(str(source), str(target))
    if previous.exists():
        shutil.rmtree(previous)


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the Municipalytics map website from the monthly exports.")
    parser.add_argument("--exports", type=Path, nargs="+", default=[DEFAULT_EXPORTS],
                        help="Export files or directories with municipalytics-YYYY-MM.psv.gz (default: %(default)s)")
    parser.add_argument("--month", action="append", default=[],
                        help="Only use this month (repeatable), e.g. --month 2026-03 --month 2026-08")
    parser.add_argument("--geometry", type=Path, default=ROOT / "input" / "map",
                        help="Directory with the map geometry from download_map_inputs.py (default: %(default)s)")
    parser.add_argument("--out", type=Path, default=ROOT / "outputs" / "map",
                        help="Output website directory; replaced when the build succeeds (default: %(default)s)")
    args = parser.parse_args()

    exports = find_exports(args.exports, set(args.month))
    evaluations = load_evaluations()
    geometry = args.geometry.resolve()
    out = args.out.resolve()
    out.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix=".build-map-", dir=out.parent) as temp:
        work = Path(temp)
        frozen_geometry = work / "geometry"
        frozen_geometry.mkdir()
        for name in GEOMETRY:
            source = geometry / name
            copy = shutil.copytree if source.is_dir() else shutil.copy2
            copy(source, frozen_geometry / name)
        write_registry(evaluations, frozen_geometry / "evaluations" / "index.json")

        timeline = work / "empty"
        timeline.mkdir()
        rows: dict[str, dict] = {}
        for month, path in exports:
            print(f"== {month}: {path.name}", flush=True)
            rows = read_export(path)
            snapshot = prepare_snapshot(frozen_geometry, work / f"snapshot-{month}")
            data = load_month(month, rows, snapshot)
            for _, evaluation in evaluations:
                evaluation.build(data, snapshot)
            appended = work / f"timeline-{month}"
            append_snapshot(timeline, snapshot, month, appended)
            timeline = appended

        print(f"Updated {apply_latin_names(timeline, rows)} Latin municipality names", flush=True)
        if len(exports) > 1:
            build_change_stats(timeline)
        site = work / "site"
        shutil.copytree(SITE, site)
        shutil.move(str(timeline), str(site / "data"))
        replace_directory(site, out)

    print(f"Map for {', '.join(month for month, _ in exports)} written to {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
