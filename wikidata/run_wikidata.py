#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import ROOT, fresh_run_dir, require, run, write_manifest


FIELDS = [
    'country_code', 'gisco_id', 'lau_name', 'wd_qid',
    'websites', 'emails', 'web_domains', 'email_domains',
    'n_websites', 'n_emails',
]
LATEST = ROOT / 'outputs/wikidata/latest/wikidata_web_email.psv'


def load_rows(path: Path) -> dict[str, dict[str, str]]:
    with path.open(newline='', encoding='utf-8') as handle:
        reader = csv.DictReader(handle, delimiter='|')
        missing = set(FIELDS) - set(reader.fieldnames or [])
        if missing:
            raise SystemExit(f'{path} misses required columns: {", ".join(sorted(missing))}')
        return {row['gisco_id']: row for row in reader}


def write_rows(path: Path, rows: dict[str, dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', newline='', encoding='utf-8') as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, delimiter='|', lineterminator='\n')
        writer.writeheader()
        writer.writerows(sorted(rows.values(), key=lambda row: (row['country_code'], row['gisco_id'])))


def replace_countries(previous: Path, subset: Path, countries: list[str], result: Path) -> None:
    complete_rows = load_rows(previous)
    subset_rows = load_rows(subset)
    selected = set(countries)
    unexpected = sorted({row['country_code'] for row in subset_rows.values()} - selected)
    if unexpected:
        raise SystemExit(f'{subset} contains unexpected countries: {", ".join(unexpected)}')
    for country in countries:
        expected = {gid for gid, row in complete_rows.items() if row['country_code'] == country}
        replacements = {gid for gid, row in subset_rows.items() if row['country_code'] == country}
        if expected != replacements:
            raise SystemExit(
                f'{country} replacement key mismatch: '
                f'{len(expected - replacements)} missing, {len(replacements - expected)} extra'
            )
    complete_rows.update(subset_rows)
    write_rows(result, complete_rows)


def publish_latest(result: Path) -> None:
    LATEST.parent.mkdir(parents=True, exist_ok=True)
    temporary = LATEST.with_suffix('.tmp')
    shutil.copy2(result, temporary)
    temporary.replace(LATEST)

def main() -> int:
    ap = argparse.ArgumentParser(description='Stage 2: Wikidata P856/P968 web/email refresh')
    ap.add_argument('--base', required=True, help='Path to wikidata_step2_gdpr.psv from Stage 1')
    ap.add_argument('--timestamp', help='Run directory name under outputs/wikidata/')
    ap.add_argument('--resume', action='store_true', help='Resume an existing --timestamp run from its checkpoint')
    ap.add_argument('--country', nargs='+', help='Optional country subset')
    ap.add_argument(
        '--previous',
        help='Complete PSV to update during a country-only repair (default: outputs/wikidata/latest)',
    )
    ap.add_argument('--post', action='store_true', help='Use SPARQL POST')
    ap.add_argument('--batch-size', default='1000')
    ap.add_argument('--sleep-between', default='0.5')
    ap.add_argument('--max-retries', default='5')
    args = ap.parse_args()

    base = (ROOT / args.base).resolve() if not args.base.startswith('/') else __import__('pathlib').Path(args.base)
    require(base)
    if args.resume:
        if not args.timestamp:
            raise SystemExit('--resume requires --timestamp')
        out = ROOT / 'outputs' / 'wikidata' / args.timestamp
        require(out)
        output_dir = out / 'output'
        require(output_dir / 'wikidata_step2_gdpr.psv')
    else:
        out = fresh_run_dir('wikidata', args.timestamp)
        output_dir = out / 'output'
        output_dir.mkdir()
        shutil.copy2(base, output_dir / 'wikidata_step2_gdpr.psv')

    cmd = [
        'python3', Path(__file__).resolve().parent / 'crawl_web_email.py',
        '--output-dir', output_dir,
        '--err-log', output_dir / 'err.log',
        '--batch-size', args.batch_size,
        '--sleep-between', args.sleep_between,
        '--max-retries', args.max_retries,
    ]
    if args.post:
        cmd.append('--post')
    if args.resume:
        cmd.append('--resume')
    if args.country:
        cmd += ['--country', *args.country]
    run(cmd, cwd=out)

    error_log = output_dir / 'err.log'
    if error_log.exists() and error_log.stat().st_size:
        raise SystemExit(
            f'Wikidata crawl had failed requests; refusing to publish. See {error_log}'
        )

    crawled = output_dir / 'wikidata_web_email.psv'
    require(crawled)
    result = out / 'wikidata_web_email.psv'
    previous = None
    if args.country:
        previous = Path(args.previous).resolve() if args.previous else LATEST
        require(previous)
        replace_countries(previous, crawled, args.country, result)
        print(f'Replaced {", ".join(args.country)} in complete dataset {previous}')
    else:
        shutil.copy2(crawled, result)
    ckpt = output_dir / 'wikidata_web_email_checkpoint.json'
    if ckpt.exists():
        shutil.copy2(ckpt, out / 'wikidata_web_email_checkpoint.json')

    write_manifest(out, {
        'stage': 'wikidata',
        'base': str(base),
        'country': args.country,
        'previous_complete': str(previous) if previous else None,
        'complete_output': True,
        'resumed': args.resume,
        'post': args.post,
        'batch_size': args.batch_size,
        'sleep_between': args.sleep_between,
        'max_retries': args.max_retries,
        'output_web_email': str(out / 'wikidata_web_email.psv'),
    })
    publish_latest(result)
    print(f'Wrote complete dataset {result}')
    print(f'Published {LATEST}')
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
