#!/usr/bin/env python3
from __future__ import annotations

import argparse
import fcntl
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE
ENV_FILE = HERE / ".env"


def load_env_file(path: Path) -> None:
    """Load KEY=VALUE lines from a local, git-ignored .env without overriding the environment."""
    if not path.is_file():
        return
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not sep or not key.isidentifier():
            raise SystemExit(f"{path}:{number}: expected KEY=VALUE")
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        os.environ.setdefault(key, value)


def command_text(command: list[str | Path]) -> str:
    return " ".join(str(part) for part in command)


class Runner:
    def __init__(self, dry_run: bool) -> None:
        self.dry_run = dry_run

    def run(self, command: list[str | Path], *, cwd: Path = ROOT) -> None:
        print(f"$ (cd {cwd} && {command_text(command)})", flush=True)
        if not self.dry_run:
            subprocess.run([str(part) for part in command], cwd=cwd, check=True)


def require(path: Path) -> None:
    if not path.exists():
        raise SystemExit(f"Missing required path: {path}")


def validate_month(value: str) -> str:
    try:
        parsed = datetime.strptime(value, "%Y-%m")
    except ValueError as error:
        raise argparse.ArgumentTypeError("month must have format YYYY-MM") from error
    return parsed.strftime("%Y-%m")


def archive_external_data(files: list[Path], target: Path, dry_run: bool) -> None:
    """Keep a local copy of the third-party databases used for this month (never committed)."""
    print(f"Archiving external data to {target}", flush=True)
    if dry_run:
        return
    target.mkdir(parents=True, exist_ok=True)
    for path in files:
        if path.is_file():
            shutil.copy2(path, target / path.name)
        else:
            print(f"  not found, not archived: {path.name}", flush=True)


def main() -> int:
    load_env_file(ENV_FILE)
    now = datetime.now(timezone.utc)
    parser = argparse.ArgumentParser(description="Build the Municipalytics dataset for one month (data/municipalytics-YYYY-MM.psv.gz).")
    parser.add_argument("--month", type=validate_month, default=now.strftime("%Y-%m"))
    parser.add_argument("--python", default=os.environ.get("MUNICIPALYTICS_PYTHON", sys.executable))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--keep-intermediates", action="store_true", help="Keep the large DNS working directory")
    args = parser.parse_args()

    snapshot_date = f"{args.month}-15"
    run_id = now.strftime(f"{snapshot_date}T%H%M%SZ")
    resolver_dir = HERE / "dns"
    zdns_bin = Path(os.environ.get("MUNICIPALYTICS_ZDNS_BIN", resolver_dir / "zdns")).resolve()
    caida_cache = resolver_dir / "latest.as-org2info.txt.gz"
    base = ROOT / "outputs/eurostat/latest/wikidata_step2_gdpr.psv"
    web_email = ROOT / "outputs/wikidata/latest/wikidata_web_email.psv"
    dns_out = ROOT / "outputs/dns" / run_id
    export = ROOT / "data" / f"municipalytics-{args.month}.psv.gz"
    archive = Path(os.environ.get("MUNICIPALYTICS_ARCHIVE_DIR", ROOT / "archive")) / args.month
    runner = Runner(args.dry_run)

    for path in (
        base, zdns_bin, resolver_dir / "run_all.sh",
        HERE / "wikidata/run_wikidata.py", HERE / "dns/run_dns.py",
        HERE / "dns/filter_spf_include_hosts.py",
        HERE / "export/build_export.py",
    ):
        require(path)

    lock_path = ROOT / "outputs/.monthly_pipeline.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Another monthly pipeline run is active")

        if export.exists():
            print(f"Dataset already exists, nothing to build: {export}", flush=True)
        else:
            runner.run([
                args.python, HERE / "wikidata/run_wikidata.py",
                "--base", base, "--timestamp", run_id, "--post",
            ])
            runner.run([
                args.python, HERE / "dns/run_dns.py",
                "--web-email", web_email, "--timestamp", run_id,
            ])
            runner.run([
                "bash", resolver_dir / "run_all.sh",
                "--psv", web_email, "--out-dir", dns_out,
                "--python", args.python, "--zdns-bin", zdns_bin,
            ])
            runner.run([
                args.python, HERE / "dns/filter_spf_include_hosts.py",
                "--dns-dir", dns_out, "--apply",
            ])
            archive_external_data([resolver_dir / "ipinfo_lite.mmdb", caida_cache], archive, args.dry_run)
            runner.run([
                args.python, HERE / "export/build_export.py",
                "--date", snapshot_date, "--base", base,
                "--web-email", web_email, "--dns-dir", dns_out,
                "--caida", caida_cache, "--format", "psv", "--output", export,
            ])

        if not args.dry_run and not args.keep_intermediates and dns_out.is_dir():
            shutil.rmtree(dns_out)
            print(f"Removed DNS intermediate {dns_out}", flush=True)

    print(f"Municipalytics dataset complete: {export}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
