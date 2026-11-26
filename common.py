from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent

def timestamp() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H%M%SZ')

def require(path: Path) -> None:
    if not path.exists():
        raise SystemExit(f'missing required file: {path}')

def fresh_run_dir(stage: str, run_id: str | None) -> Path:
    rid = run_id or timestamp()
    out = ROOT / 'outputs' / stage / rid
    if out.exists():
        raise SystemExit(f'refusing to overwrite existing run directory: {out}')
    out.mkdir(parents=True)
    return out

def run(cmd: list[str], cwd: Path) -> None:
    print('$', ' '.join(str(x) for x in cmd))
    subprocess.run([str(x) for x in cmd], cwd=cwd, check=True)

def write_manifest(out: Path, data: dict) -> None:
    data = dict(data)
    data.setdefault('created_utc', datetime.now(timezone.utc).isoformat())
    with (out / 'manifest.json').open('w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
