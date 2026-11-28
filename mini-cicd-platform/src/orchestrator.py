import re
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from typing import Any

from . import config
from .pipeline import run_pipeline
from .reporting import load_report
from .utils import make_run_id, utc_now

_executor = ThreadPoolExecutor(max_workers=config.MAX_WORKERS, thread_name_prefix="mini-cicd")
_active: dict[str, dict[str, Any]] = {}
_active_lock = Lock()


def submit_pipeline(
    repository_url: str,
    revision: str = "main",
    allow_host_execution: bool = False,
) -> str:
    run_id = make_run_id()
    with _active_lock:
        _active[run_id] = {
            "run_id": run_id,
            "status": "queued",
            "repository_url": repository_url,
            "requested_revision": revision,
            "trigger_time": utc_now(),
            "stages": [],
        }
    _executor.submit(
        _execute, run_id, repository_url, revision, allow_host_execution
    )
    return run_id


def _execute(
    run_id: str,
    repository_url: str,
    revision: str,
    allow_host_execution: bool,
) -> None:
    with _active_lock:
        _active[run_id]["status"] = "running"
    try:
        report = run_pipeline(
            repository_url, revision, run_id, allow_host_execution
        )
        with _active_lock:
            _active[run_id] = report
    except Exception as exc:  # noqa: BLE001 - preserve failures from background workers.
        with _active_lock:
            _active[run_id]["status"] = "failed"
            _active[run_id]["errors"] = [f"{type(exc).__name__}: {exc}"]


def get_run(run_id: str) -> dict[str, Any] | None:
    if not re.fullmatch(r"run-\d{8}-\d{6}-[a-f0-9]{8}", run_id):
        return None
    with _active_lock:
        current = _active.get(run_id)
    if current is not None:
        return current
    try:
        return load_report(config.RUNS_ROOT / run_id)
    except (OSError, ValueError):
        return None


def list_runs() -> list[dict[str, Any]]:
    config.ensure_directories()
    runs: dict[str, dict[str, Any]] = {}
    for path in config.RUNS_ROOT.glob("*/report.json"):
        try:
            report = load_report(path.parent)
            runs[report["run_id"]] = report
        except (OSError, ValueError, KeyError):
            continue
    with _active_lock:
        runs.update(_active)
    return sorted(runs.values(), key=lambda item: item.get("trigger_time", ""), reverse=True)
