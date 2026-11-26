"""Evaluation modules: every subfolder with an __init__.py and an index.json is one evaluation."""
from __future__ import annotations

import importlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load_evaluations() -> list[tuple[dict, object]]:
    """Return (registry entry, module) for every evaluation, in map order."""
    found = []
    for folder in sorted(path for path in HERE.iterdir() if path.is_dir()):
        if (folder / "__init__.py").exists() and (folder / "index.json").exists():
            entry = json.loads((folder / "index.json").read_text(encoding="utf-8"))
            if entry.get("id") != folder.name:
                raise SystemExit(f"{folder}/index.json: id must be {folder.name!r}")
            found.append((entry, importlib.import_module(f"{__name__}.{folder.name}")))
    return sorted(found, key=lambda item: item[0].get("order", 1000))


def write_registry(evaluations: list[tuple[dict, object]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([entry for entry, _ in evaluations], ensure_ascii=False, separators=(",", ":")),
                    encoding="utf-8")
