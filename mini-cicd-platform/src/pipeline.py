import platform
import sys
import threading
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import config, stages
from .reporting import save_report
from .utils import make_run_id, run_command, utc_now, write_log

DOCKER_TAG_LOCK = threading.Lock()


def _skip(report: dict[str, Any], name: str, reason: str) -> None:
    now = utc_now()
    report["stages"].append(
        {
            "name": name,
            "status": "skipped",
            "start_time": now,
            "end_time": now,
            "duration_seconds": 0,
            "exit_code": None,
            "stdout": "",
            "stderr": reason,
        }
    )


def _stage(
    report: dict[str, Any],
    run_dir: Path,
    name: str,
    action: Callable[[], dict[str, Any]],
) -> dict[str, Any]:
    started_at = utc_now()
    started = time.monotonic()
    try:
        result = action()
    except Exception as exc:  # noqa: BLE001 - record unexpected stage errors in the run report.
        result = {
            "status": "failed",
            "exit_code": 1,
            "stdout": "",
            "stderr": f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}",
        }
    stdout = str(result.get("stdout", ""))
    stderr = str(result.get("stderr", ""))
    write_log(run_dir / "logs", name, stdout, stderr)
    entry = {
        **result,
        "name": name,
        "start_time": started_at,
        "end_time": utc_now(),
        "duration_seconds": round(time.monotonic() - started, 3),
    }
    report["stages"].append(entry)
    return entry


def _tool_version(command: list[str], cwd: Path) -> str | None:
    result = run_command(command, cwd, 10)
    return result["stdout"].strip() if result["exit_code"] == 0 else None


def run_pipeline(
    repository_url: str,
    requested_revision: str = "main",
    run_id: str | None = None,
    allow_host_execution: bool = False,
) -> dict[str, Any]:
    config.ensure_directories()
    run_id = run_id or make_run_id()
    run_dir = config.RUNS_ROOT / run_id
    workspace = config.WORKSPACE_ROOT / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    started_at = utc_now()
    started = time.monotonic()
    report: dict[str, Any] = {
        "run_id": run_id,
        "status": "running",
        "execution_mode": "docker-free" if config.DOCKER_FREE_MODE else "docker",
        "host_execution_approved": config.DOCKER_FREE_MODE and allow_host_execution,
        "repository_url": repository_url,
        "requested_revision": requested_revision,
        "commit_sha": None,
        "commit_author": None,
        "commit_message": None,
        "actual_revision": None,
        "trigger_time": started_at,
        "start_time": started_at,
        "end_time": None,
        "duration_seconds": None,
        "environment": {
            "platform": platform.platform(),
            "python_version": sys.version.split()[0],
            "git_version": _tool_version(["git", "--version"], config.PROJECT_ROOT),
            "docker_version": (
                None
                if config.DOCKER_FREE_MODE
                else _tool_version(
                    ["docker", "version", "--format", "{{.Server.Version}}"],
                    config.PROJECT_ROOT,
                )
            ),
        },
        "stages": [],
        "errors": [],
        "skipped_stages": [],
        "lint_summary": None,
        "test_summary": None,
        "build": None,
        "publish": None,
        "artifact": None,
    }

    try:
        try:
            repository_url = stages.validate_repository_url(repository_url)
            requested_revision = stages.validate_revision(requested_revision)
            report["repository_url"] = repository_url
            report["requested_revision"] = requested_revision
        except ValueError as exc:
            report["errors"].append(str(exc))
            validation_message = str(exc)
            _stage(
                report,
                run_dir,
                "checkout",
                lambda error=validation_message: {
                    "status": "failed",
                    "exit_code": 2,
                    "stdout": "",
                    "stderr": error,
                },
            )
            for name in ("lint", "test", "build", "package", "publish"):
                _skip(report, name, "Checkout could not start because input validation failed.")
        else:
            checkout = _stage(
                report,
                run_dir,
                "checkout",
                lambda: stages.checkout(repository_url, requested_revision, workspace),
            )
            if checkout["status"] != "success":
                report["errors"].append(str(checkout.get("error") or checkout.get("stderr") or "Checkout failed."))
                for name in ("lint", "test", "build", "package", "publish"):
                    _skip(report, name, "Checkout failed.")
            else:
                report["commit_sha"] = checkout.get("commit_sha")
                report["commit_author"] = checkout.get("commit_author")
                report["commit_message"] = checkout.get("commit_message")
                report["actual_revision"] = checkout.get("actual_revision")

                lint = _stage(report, run_dir, "lint", lambda: stages.lint(workspace))
                report["lint_summary"] = {
                    "status": lint["status"],
                    "exit_code": lint.get("exit_code"),
                    "issues": lint.get("stdout", "") + lint.get("stderr", ""),
                }

                test = _stage(
                    report,
                    run_dir,
                    "test",
                    lambda: stages.test_repository(
                        workspace, host_execution_allowed=allow_host_execution
                    ),
                )
                report["test_summary"] = {
                    "status": test["status"],
                    "exit_code": test.get("exit_code"),
                    "output": test.get("stdout", "") + test.get("stderr", ""),
                    "tests_detected": test.get("tests_detected"),
                }
                if test["status"] == "failed":
                    report["errors"].append("Tests failed; build, package, and publish were skipped.")
                    for name in ("build", "package", "publish"):
                        _skip(report, name, "Tests failed.")
                elif config.DOCKER_FREE_MODE:
                    _skip(report, "build", "Docker-free mode is enabled.")
                    package = _stage(
                        report,
                        run_dir,
                        "package",
                        lambda: stages.package_source(
                            workspace, config.ARTIFACTS_ROOT, run_id, run_dir
                        ),
                    )
                    report["artifact"] = package.get("artifact")
                    _skip(report, "publish", "Docker-free mode is enabled.")
                else:
                    with DOCKER_TAG_LOCK:
                        build = _stage(
                            report,
                            run_dir,
                            "build",
                            lambda: stages.build_image(workspace, run_id, report.get("commit_sha") or "unknown"),
                        )
                    report["build"] = {key: value for key, value in build.items() if key != "name"}
                    package = _stage(
                        report,
                        run_dir,
                        "package",
                        lambda: stages.package_source(
                            workspace, config.ARTIFACTS_ROOT, run_id, run_dir
                        ),
                    )
                    report["artifact"] = package.get("artifact")
                    if build["status"] == "success":
                        with DOCKER_TAG_LOCK:
                            publish = _stage(
                                report,
                                run_dir,
                                "publish",
                                lambda: stages.publish_image(workspace, build),
                            )
                        report["publish"] = {key: value for key, value in publish.items() if key != "name"}
                    else:
                        _skip(report, "publish", "Image build failed.")
                        report["errors"].append("Image build failed; publish was skipped.")

        blocking_failures = bool(report["errors"]) or any(
            item["status"] == "failed" and item["name"] != "lint" for item in report["stages"]
        )
        report["status"] = "failed" if blocking_failures else "success"
    except Exception as exc:  # noqa: BLE001 - finalize and persist an error report for unexpected failures.
        report["status"] = "failed"
        message = f"Pipeline error: {type(exc).__name__}: {exc}"
        report["errors"].append(message)
        if not any(item["name"] == "report" for item in report["stages"]):
            _skip(report, "report", "Report finalization recorded a pipeline error.")
    finally:
        report["end_time"] = utc_now()
        report["duration_seconds"] = round(time.monotonic() - started, 3)
        report["skipped_stages"] = [
            item["name"] for item in report["stages"] if item["status"] == "skipped"
        ]
        report_stage_start = time.monotonic()
        report_stage = {
            "name": "report",
            "status": "success",
            "start_time": utc_now(),
            "end_time": utc_now(),
            "duration_seconds": round(time.monotonic() - report_stage_start, 3),
            "exit_code": 0,
            "stdout": "JSON report generated.",
            "stderr": "",
        }
        report["stages"].append(report_stage)
        write_log(run_dir / "logs", "report", report_stage["stdout"], "")
        save_report(report, run_dir)
    return report
