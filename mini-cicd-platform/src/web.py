from pathlib import Path
from typing import Any

from flask import Flask, abort, jsonify, render_template, request, send_file

from . import config, orchestrator, stages


def create_app() -> Flask:
    config.ensure_directories()
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config["MAX_CONTENT_LENGTH"] = 16 * 1024

    @app.get("/")
    def index() -> str:
        return render_template(
            "index.html",
            runs=orchestrator.list_runs(),
            docker_free_mode=config.DOCKER_FREE_MODE,
        )

    @app.get("/history")
    def history() -> str:
        return render_template("history.html", runs=orchestrator.list_runs())

    @app.get("/runs/<run_id>")
    def run_details(run_id: str) -> str:
        report = orchestrator.get_run(run_id)
        if report is None:
            abort(404)
        return render_template("run_details.html", report=report)

    @app.post("/api/pipelines/run")
    def start_pipeline():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error="Request body must be a JSON object."), 400
        repository_url = payload.get("repository_url")
        revision = payload.get("revision", "main")
        allow_host_execution = payload.get("allow_host_execution", False)
        if not isinstance(repository_url, str) or not isinstance(revision, str):
            return jsonify(error="repository_url and revision must be strings."), 400
        if not isinstance(allow_host_execution, bool):
            return jsonify(error="allow_host_execution must be a boolean."), 400
        if config.DOCKER_FREE_MODE and not allow_host_execution:
            return (
                jsonify(
                    error="Confirm that you trust this repository before running its tests on this computer."
                ),
                400,
            )
        try:
            repository_url = stages.validate_repository_url(repository_url)
            revision = stages.validate_revision(revision)
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        run_id = orchestrator.submit_pipeline(
            repository_url, revision, allow_host_execution
        )
        return jsonify(run_id=run_id, status="queued", url=f"/runs/{run_id}"), 202

    @app.get("/api/runs")
    def get_runs():
        return jsonify(runs=orchestrator.list_runs())

    @app.get("/api/runs/<run_id>")
    def get_run(run_id: str):
        report = orchestrator.get_run(run_id)
        if report is None:
            return jsonify(error="Run not found."), 404
        return jsonify(report)

    @app.get("/api/runs/<run_id>/logs")
    def get_logs(run_id: str):
        report = orchestrator.get_run(run_id)
        if report is None:
            return jsonify(error="Run not found."), 404
        logs = [
            {
                "name": stage["name"],
                "status": stage["status"],
                "stdout": stage.get("stdout", ""),
                "stderr": stage.get("stderr", ""),
            }
            for stage in report.get("stages", [])
        ]
        return jsonify(run_id=run_id, stages=logs)

    @app.get("/api/runs/<run_id>/report")
    def get_report(run_id: str):
        report = orchestrator.get_run(run_id)
        if report is None:
            return jsonify(error="Run not found."), 404
        path = config.RUNS_ROOT / run_id / "report.json"
        if not path.is_file():
            return jsonify(report)
        return send_file(path, mimetype="application/json", as_attachment=True, download_name=f"{run_id}-report.json")

    @app.get("/api/runs/<run_id>/artifact")
    def get_artifact(run_id: str):
        report = orchestrator.get_run(run_id)
        if report is None:
            return jsonify(error="Run not found."), 404
        artifact: Any = report.get("artifact")
        if not isinstance(artifact, dict) or not artifact.get("path"):
            return jsonify(error="This run has no downloadable artifact."), 404
        path = Path(artifact["path"]).resolve()
        try:
            path.relative_to(config.ARTIFACTS_ROOT.resolve())
        except ValueError:
            return jsonify(error="Artifact path is outside the configured artifacts directory."), 400
        if not path.is_file():
            return jsonify(error="Artifact file is not available."), 404
        return send_file(path, as_attachment=True, download_name=path.name)

    @app.get("/api/health")
    def health():
        return jsonify(status="ok")

    @app.errorhandler(413)
    def request_too_large(_error):
        return jsonify(error="Request body is too large."), 413

    return app


app = create_app()
