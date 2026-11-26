#!/usr/bin/env python3
"""Download the GISCO boundaries and build input/map/ (© EuroGeographics for the administrative boundaries)."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
GISCO = "https://gisco-services.ec.europa.eu/distribution/v2"
DOWNLOADS = {
    "LAU_RG_01M_2024_4326.geojson": f"{GISCO}/lau/geojson/LAU_RG_01M_2024_4326.geojson",
    "NUTS_RG_03M_2024_4326.geojson": f"{GISCO}/nuts/geojson/NUTS_RG_03M_2024_4326.geojson",
}
LAU_XLSX_URL = "https://ec.europa.eu/eurostat/documents/345175/501971/EU-27-LAU-2025-NUTS-2024.xlsx"
NO_DATA_COUNTRIES = {"MK", "RS"}


def download(url: str, target: Path, refresh: bool) -> Path:
    if target.exists() and not refresh:
        print(f"Using existing {target}", flush=True)
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.tmp")
    print(f"Downloading {url}", flush=True)
    with urllib.request.urlopen(url, timeout=300) as response, temporary.open("wb") as handle:
        shutil.copyfileobj(response, handle)
    temporary.replace(target)
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description="Download GISCO geometry and build input/map/ for build_map.py.")
    parser.add_argument("--base", type=Path, default=ROOT / "outputs/eurostat/latest/wikidata_step2_gdpr.psv",
                        help="Municipality base used for the website/domain properties (default: %(default)s)")
    parser.add_argument("--lau-xlsx", type=Path, default=ROOT / "input/eurostat/EU-27-LAU-2025-NUTS-2024.xlsx",
                        help="Eurostat LAU table for population, area and DEGURBA (default: %(default)s)")
    parser.add_argument("--downloads", type=Path, default=ROOT / "input/gisco")
    parser.add_argument("--out", type=Path, default=ROOT / "input/map")
    parser.add_argument("--refresh", action="store_true", help="Download again even if the files exist")
    args = parser.parse_args()

    files = {name: download(url, args.downloads / name, args.refresh) for name, url in DOWNLOADS.items()}
    lau_xlsx = download(LAU_XLSX_URL, args.lau_xlsx, False)
    if not args.base.exists():
        raise SystemExit(f"missing municipality base: {args.base}")

    out = args.out.resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".map-inputs-", dir=out.parent) as temp:
        build = Path(temp) / "map"
        subprocess.run([
            sys.executable, HERE / "build_map_inputs.py",
            "--lau-4326", files["LAU_RG_01M_2024_4326.geojson"],
            "--nuts-4326", files["NUTS_RG_03M_2024_4326.geojson"],
            "--lau-xlsx", lau_xlsx, "--web-email", args.base, "--out", build,
        ], check=True)

        countries = build / "countries.geojson"
        document = json.loads(countries.read_text(encoding="utf-8"))
        for feature in document["features"]:
            feature["properties"]["has_data"] = feature["properties"]["CNTR_CODE"] not in NO_DATA_COUNTRIES
        countries.write_text(json.dumps(document, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

        if out.exists():
            shutil.rmtree(out)
        shutil.move(str(build), str(out))
    print(f"Map inputs written to {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
