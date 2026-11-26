#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import ROOT, require  # noqa: E402

from build_municipality_export import build  # noqa: E402
from lau_metadata import DISPLAY_COUNTRIES, load_lau_xlsx  # noqa: E402


def snapshot_date(value: str) -> str:
    try:
        return datetime.strptime(value, "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError as error:
        raise argparse.ArgumentTypeError("date must have format YYYY-MM-DD") from error


def main() -> int:
    parser = argparse.ArgumentParser(description="Create a monthly municipality export in PSV (default) or JSON Lines.")
    parser.add_argument("--date", required=True, type=snapshot_date)
    parser.add_argument("--base", type=Path, default=ROOT / "outputs/eurostat/latest/wikidata_step2_gdpr.psv")
    parser.add_argument("--web-email", type=Path, default=ROOT / "outputs/wikidata/latest/wikidata_web_email.psv")
    parser.add_argument("--dns-dir", type=Path, required=True)
    parser.add_argument("--lau-xlsx", type=Path, default=ROOT / "input/eurostat/EU-27-LAU-2024-NUTS-2024.xlsx")
    parser.add_argument("--caida", type=Path, required=True, help="CAIDA as-org2info.txt.gz used by DNS analysis")
    parser.add_argument(
        "--format", choices=("psv", "json"), default="psv",
        help="Output serialization (default: psv; json means JSON Lines)",
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    for path in (args.base, args.web_email, args.dns_dir, args.lau_xlsx, args.caida):
        require(path.resolve())
    countries = set(DISPLAY_COUNTRIES)
    metadata = load_lau_xlsx(args.lau_xlsx.resolve(), countries)
    summary = build(
        snapshot_date=args.date,
        base_path=args.base.resolve(),
        web_email_path=args.web_email.resolve(),
        dns_dir=args.dns_dir.resolve(),
        lau_metadata=metadata,
        caida_path=args.caida.resolve(),
        output=args.output.resolve(),
        output_format=args.format,
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
