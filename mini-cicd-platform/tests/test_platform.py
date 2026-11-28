import hashlib
import json
import re
import tarfile
from pathlib import Path

import pytest

from src import config, orchestrator, pipeline, stages
from src.artifact_manager import create_artifact
from src.reporting import load_report, save_report
from src.utils import make_run_id
from src.web import create_app


def test_python_project_detection_finds_nested_manifests(tmp_path: Path):
    source = tmp_path / "source"
    (source / "src").mkdir(parents=True)
    (source / "src" / "requirements.txt").write_text("Flask\n", encoding="utf-8")
    assert stages.is_python_project(source)


def test_python_project_detection_ignores_vendor_manifests(tmp_path: Path):
    source = tmp_path / "source"
    vendor = source / "node_modules" / "package"
    vendor.mkdir(parents=True)
    (vendor / "requirements.txt").write_text("not-python-project\n", encoding="utf-8")
    assert not stages.is_python_project(source)


def test_host_tests_require_explicit_trust_consent(tmp_path: Path):
    repository = tmp_path / "source"
    repository.mkdir()
    (repository / "requirements.txt").write_text("Flask\n", encoding="utf-8")
    (repository / "test_app.py").write_text("def test_example(): pass\n", encoding="utf-8")

    result = stages.test_repository(repository)

    assert result["status"] == "failed"
    assert "not approved" in result["stderr"]


def test_host_tests_run_only_after_explicit_trust_consent(tmp_path: Path):
    repository = tmp_path / "source"
    repository.mkdir()
    (repository / "requirements.txt").write_text("Flask\n", encoding="utf-8")
    (repository / "test_app.py").write_text(
        "def test_example():\n    assert 2 + 2 == 4\n", encoding="utf-8"
    )

    result = stages.test_repository(repository, host_execution_allowed=True)

    assert result["status"] == "success"
    assert result["execution_mode"] == "host"


def test_run_id_is_unique_and_timestamped():
    first = make_run_id()
    second = make_run_id()
    assert re.fullmatch(r"run-\d{8}-\d{6}-[a-f0-9]{8}", first)
    assert first != second


def test_report_round_trip(tmp_path: Path):
    report = {"run_id": "run-test", "status": "failed", "stages": []}
    save_report(report, tmp_path)
    assert load_report(tmp_path) == report


def test_artifact_has_checksum_manifest_and_omits_secrets(tmp_path: Path):
    repository = tmp_path / "source"
    repository.mkdir()
    (repository / "app.py").write_text("print('hello')\n", encoding="utf-8")
    (repository / ".env").write_text("TOKEN=do-not-package\n", encoding="utf-8")
    (repository / "private.pem").write_text("private-key\n", encoding="utf-8")
    (repository / ".git").mkdir()
    (repository / ".git" / "config").write_text("metadata\n", encoding="utf-8")
    run_dir = tmp_path / "runs" / "run-test"

    artifact = create_artifact(repository, tmp_path / "artifacts", "run-test", run_dir)

    archive_path = Path(str(artifact["path"]))
    expected_checksum = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    assert artifact["sha256"] == expected_checksum
    with tarfile.open(archive_path, "r:gz") as archive:
        names = archive.getnames()
    assert any(name.endswith("app.py") for name in names)
    assert not any(".env" in name or ".git" in name or name.endswith(".pem") for name in names)
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["sha256"] == expected_checksum
    assert manifest["size_bytes"] == artifact["size_bytes"]


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/owner/repository",
        "https://git.example.com/team/project.git",
    ],
)
def test_repository_url_accepts_public_https_urls(url: str):
    assert stages.validate_repository_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "file:///C:/private/repo",
        "https://user:password@github.com/owner/repository",
        "https://github.com/owner/repository?token=secret",
        "https://github.com/owner",
    ],
)
def test_repository_url_rejects_unsafe_or_incomplete_values(url: str):
    with pytest.raises(ValueError):
        stages.validate_repository_url(url)


@pytest.mark.parametrize("revision", ["", "-option", "../main", "main//branch"])
def test_revision_rejects_invalid_values(revision: str):
    with pytest.raises(ValueError):
        stages.validate_revision(revision)


def _configure_temp_roots(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(config, "RUNS_ROOT", tmp_path / "runs")
    monkeypatch.setattr(config, "WORKSPACE_ROOT", tmp_path / "workspace")
    monkeypatch.setattr(config, "ARTIFACTS_ROOT", tmp_path / "artifacts")


def _mock_checkout(_url: str, _revision: str, destination: Path) -> dict:
    destination.mkdir(parents=True)
    (destination / "app.py").write_text("pass\n", encoding="utf-8")
    return {
        "ok": True,
        "status": "success",
        "exit_code": 0,
        "stdout": "",
        "stderr": "",
        "commit_sha": "a" * 40,
        "commit_author": "Test Author",
        "commit_message": "test commit",
        "actual_revision": "a" * 40,
    }


def test_test_failure_skips_build_package_and_publish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _configure_temp_roots(monkeypatch, tmp_path)
    monkeypatch.setattr(pipeline.stages, "checkout", _mock_checkout)
    monkeypatch.setattr(
        pipeline.stages,
        "lint",
        lambda _repo: {"status": "failed", "exit_code": 1, "stdout": "lint issue", "stderr": ""},
    )
    monkeypatch.setattr(
        pipeline.stages,
        "test_repository",
        lambda _repo, **_kwargs: {"status": "failed", "exit_code": 1, "stdout": "assertion failed", "stderr": ""},
    )

    report = pipeline.run_pipeline("https://github.com/owner/repository", "main")

    statuses = {stage["name"]: stage["status"] for stage in report["stages"]}
    assert report["status"] == "failed"
    assert statuses["lint"] == "failed"
    assert statuses["test"] == "failed"
    assert statuses["build"] == "skipped"
    assert statuses["package"] == "skipped"
    assert statuses["publish"] == "skipped"
    assert report["skipped_stages"] == ["build", "package", "publish"]
    assert (config.RUNS_ROOT / report["run_id"] / "report.json").is_file()


def test_lint_failure_is_non_blocking_when_pipeline_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _configure_temp_roots(monkeypatch, tmp_path)
    monkeypatch.setattr(pipeline.stages, "checkout", _mock_checkout)
    monkeypatch.setattr(
        pipeline.stages,
        "lint",
        lambda _repo: {"status": "failed", "exit_code": 1, "stdout": "lint issue", "stderr": ""},
    )
    monkeypatch.setattr(
        pipeline.stages,
        "test_repository",
        lambda _repo, **_kwargs: {"status": "success", "exit_code": 0, "stdout": "passed", "stderr": ""},
    )
    monkeypatch.setattr(
        pipeline.stages,
        "build_image",
        lambda *_args: {"status": "success", "exit_code": 0, "stdout": "", "stderr": "", "tags": []},
    )
    monkeypatch.setattr(
        pipeline.stages,
        "package_source",
        lambda *_args: {"status": "success", "exit_code": 0, "stdout": "", "stderr": "", "artifact": None},
    )
    monkeypatch.setattr(
        pipeline.stages,
        "publish_image",
        lambda *_args: {"status": "success", "exit_code": 0, "stdout": "", "stderr": ""},
    )

    report = pipeline.run_pipeline("https://github.com/owner/repository", "main")

    assert report["status"] == "success"
    assert report["lint_summary"]["status"] == "failed"
    statuses = {stage["name"]: stage["status"] for stage in report["stages"]}
    assert statuses["build"] == "skipped"
    assert statuses["package"] == "success"
    assert statuses["publish"] == "skipped"
    assert [stage["name"] for stage in report["stages"]][-1] == "report"


def test_docker_free_pipeline_runs_trusted_tests_and_packages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _configure_temp_roots(monkeypatch, tmp_path)

    def checkout(_url: str, _revision: str, destination: Path) -> dict:
        destination.mkdir(parents=True)
        (destination / "requirements.txt").write_text("", encoding="utf-8")
        (destination / "test_app.py").write_text(
            "def test_success():\n    assert 2 + 2 == 4\n", encoding="utf-8"
        )
        return {
            "status": "success",
            "exit_code": 0,
            "stdout": "",
            "stderr": "",
            "commit_sha": "b" * 40,
            "commit_author": "Test Author",
            "commit_message": "test commit",
            "actual_revision": "b" * 40,
        }

    monkeypatch.setattr(pipeline.stages, "checkout", checkout)
    monkeypatch.setattr(
        pipeline.stages,
        "lint",
        lambda _repo: {"status": "success", "exit_code": 0, "stdout": "", "stderr": ""},
    )

    report = pipeline.run_pipeline(
        "https://github.com/owner/repository",
        "main",
        allow_host_execution=True,
    )

    statuses = {stage["name"]: stage["status"] for stage in report["stages"]}
    assert report["status"] == "success"
    assert report["execution_mode"] == "docker-free"
    assert report["host_execution_approved"] is True
    assert statuses["test"] == "success"
    assert statuses["build"] == "skipped"
    assert statuses["package"] == "success"
    assert statuses["publish"] == "skipped"
    assert Path(report["artifact"]["path"]).is_file()


def test_api_health_validation_and_not_found(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _configure_temp_roots(monkeypatch, tmp_path)
    app = create_app()
    app.config["TESTING"] = True
    client = app.test_client()

    assert client.get("/api/health").status_code == 200
    assert client.get("/api/runs/does-not-exist").status_code == 404
    invalid = client.post(
        "/api/pipelines/run",
        json={"repository_url": "file:///C:/private/repo", "revision": "main"},
    )
    assert invalid.status_code == 400
    untrusted = client.post(
        "/api/pipelines/run",
        json={
            "repository_url": "https://github.com/owner/repository",
            "revision": "main",
            "allow_host_execution": False,
        },
    )
    assert untrusted.status_code == 400
    monkeypatch.setattr(
        orchestrator,
        "submit_pipeline",
        lambda _url, _revision, _allow_host_execution: "run-test",
    )
    accepted = client.post(
        "/api/pipelines/run",
        json={
            "repository_url": "https://github.com/owner/repository",
            "revision": "main",
            "allow_host_execution": True,
        },
    )
    assert accepted.status_code == 202
    assert accepted.get_json()["run_id"] == "run-test"


def test_dashboard_pages_and_history_retrieval(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _configure_temp_roots(monkeypatch, tmp_path)
    run_id = make_run_id()
    run_dir = config.RUNS_ROOT / run_id
    save_report(
        {
            "run_id": run_id,
            "status": "success",
            "repository_url": "https://github.com/owner/repository",
            "requested_revision": "main",
            "trigger_time": "2026-01-01T00:00:00Z",
            "duration_seconds": 1.0,
            "stages": [],
            "artifact": {
                "filename": "source.tar.gz",
                "size_bytes": 100,
                "sha256": "abc123",
                "path": str(config.ARTIFACTS_ROOT / "source.tar.gz"),
            },
            "environment": {"python_version": "3.12", "platform": "test"},
        },
        run_dir,
    )
    app = create_app()
    app.config["TESTING"] = True
    client = app.test_client()

    home = client.get("/")
    assert home.status_code == 200
    assert b"source.tar.gz" in home.data
    assert b"I trust this repository" in home.data
    assert client.get("/history").status_code == 200
    assert client.get(f"/runs/{run_id}").status_code == 200
    runs = client.get("/api/runs").get_json()["runs"]
    assert any(run["run_id"] == run_id for run in runs)


def test_run_details_render_while_pipeline_is_queued(monkeypatch: pytest.MonkeyPatch):
    run_id = make_run_id()
    monkeypatch.setattr(
        orchestrator,
        "get_run",
        lambda _run_id: {
            "run_id": run_id,
            "status": "queued",
            "repository_url": "https://github.com/owner/repository",
            "requested_revision": "main",
            "trigger_time": "2026-01-01T00:00:00Z",
        },
    )
    app = create_app()
    app.config["TESTING"] = True

    response = app.test_client().get(f"/runs/{run_id}")

    assert response.status_code == 200
    assert b"queued" in response.data
    assert b"Waiting for run metadata" in response.data
