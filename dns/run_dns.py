#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import ROOT, fresh_run_dir, require, write_manifest

def split_values(value: str) -> list[str]:
    return [x.strip() for x in (value or '').split(';') if x.strip()]

def main() -> int:
    ap = argparse.ArgumentParser(description='Stage 3: prepare DNS-resolution handoff from wikidata_web_email.psv')
    ap.add_argument('--web-email', required=True, help='Path to wikidata_web_email.psv from Stage 2')
    ap.add_argument('--timestamp', help='Run directory name under outputs/dns/')
    args = ap.parse_args()

    web_email = (ROOT / args.web_email).resolve() if not args.web_email.startswith('/') else Path(args.web_email)
    require(web_email)
    out = fresh_run_dir('dns', args.timestamp)

    domains: set[str] = set()
    rows = 0
    rows_with_web = 0
    with web_email.open(newline='', encoding='utf-8') as f:
        reader = csv.DictReader(f, delimiter='|')
        for row in reader:
            rows += 1
            web_domains = split_values(row.get('web_domains', ''))
            email_domains = split_values(row.get('email_domains', ''))
            if web_domains:
                rows_with_web += 1
            domains.update(web_domains)
            domains.update(email_domains)

    domain_file = out / 'municipal_domains.txt'
    domain_file.write_text("\n".join(sorted(domains)) + ("\n" if domains else ""), encoding="utf-8")
    shutil.copy2(web_email, out / 'web_email_for_dns.psv')
    write_manifest(out, {
        'stage': 'dns',
        'web_email': str(web_email),
        'rows': rows,
        'rows_with_web': rows_with_web,
        'unique_domains': len(domains),
        'domain_file': str(domain_file),
        'handoff_psv': str(out / 'web_email_for_dns.psv'),
    })
    print(f'Wrote {domain_file} ({len(domains)} domains)')
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
