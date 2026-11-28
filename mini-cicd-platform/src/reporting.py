import json
from pathlib import Path
from typing import Any


def save_report(report: dict[str, Any], run_dir: Path) -> Path:
    path = run_dir / "report.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def load_report(run_dir: Path) -> dict[str, Any]:
    path = run_dir / "report.json"
    return json.loads(path.read_text(encoding="utf-8"))
