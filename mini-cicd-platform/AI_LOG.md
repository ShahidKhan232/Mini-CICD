# AI Development Log

## AI prompts used

- User supplied the pasted specification titled **“Build Your Own Mini CI/CD Platform”**, requesting implementation and verification inside a sibling project directory.
- User instruction: “Start with Phase 1. Inspect my current environment and directory before making changes.”
- The implementation followed the specification's request not to alter the source app and to document unverified behavior accurately.

## AI-generated work

The assistant generated the Python modules, Flask templates/static assets, Docker Compose configuration, requirements, tests, and this documentation. The implementation uses argument-list subprocess calls, generated per-run paths, timeouts, and a background thread pool. Docker-free mode runs tests on the host only after explicit per-run consent and skips image build/publish.

## Environment inspection

- The supplied application is in `simple-flask-api-container/`; its Git worktree was clean on `main` at inspection.
- An empty `mini-cicd-platform/` directory was present inside the source application. The requested sibling platform directory did not exist. Implementation files were created in the requested sibling directory, not inside the application.
- Python 3.14.10 and Git 2.56.1 were available.
- Docker CLI and Docker Desktop executable were not found during inspection.

## Verification record

Commands actually run from `mini-cicd-platform`:

- `.\.venv\Scripts\python.exe -m pytest -q` — **21 passed** after adding the queued-run regression case.
- `.\.venv\Scripts\ruff.exe check src tests` — **All checks passed**.
- After implementing Docker-free mode, `.\.venv\Scripts\python.exe -m pytest -q` — **23 passed**, including a complete trusted-fixture pipeline run (checkout mocked; host pytest and real artifact packaging exercised).
- After implementing Docker-free mode, `.\.venv\Scripts\ruff.exe check src tests` — **All checks passed**.
- Launched Flask locally; browser rendered the dashboard, and `GET /api/health` returned `{"status":"ok"}`.
- Ran the pipeline against `https://github.com/pamelafox/simple-flask-api-container` on `main`. The final run (`run-20261128-133810-cfbcae82`) checked out commit `aaa81eaf827371d68f09051ffbc4d243d6844590` by Pamela Fox; lint passed. The isolated test stage failed because Docker CLI/Desktop is unavailable, so build, package, and publish were skipped. The failure report is stored under `runs/run-20261128-133810-cfbcae82/`.
- An earlier run (`run-20261128-133601-a05b122d`) produced a source artifact while project detection was incorrect. Its SHA-256 was independently checked with PowerShell `Get-FileHash` and matched the run report. That run is retained as execution history; a later fix detects nested manifests.
- The source application Git worktree remained clean (`main...origin/main`).

No human verification is claimed. Docker image build/push and registry health remain unavailable/not applicable in the default Docker-free mode. A full remote-repository host-test run was not launched in this implementation turn; only the harmless fixture test was run. The `lint-issues`/`broken-tests` branch scenarios remain unverified and no fork branches were created.

## Bugs found and corrections

- The first real checkout showed the sample app stores `requirements.txt` and `pyproject.toml` under `src/`; detection was expanded to find nested Python manifests while ignoring vendor/cache directories.
- After checkout directories existed, a root pytest run also collected tests from the downloaded workspace. Added `pytest.ini` with `testpaths = tests` to keep platform tests isolated.
- Ruff was initially skipped when the venv was used without activation because PATH did not include `.venv\Scripts`; lint now runs `python -m ruff` with the platform interpreter.
- Opening a run detail page immediately after submission reproduced a Jinja `UndefinedError`: queued entries do not yet have `environment`, while the template dereferenced it. The template now renders pending metadata safely, and `test_run_details_render_while_pipeline_is_queued` verifies the queued page returns HTTP 200.
- The Docker-free option now runs pytest on the platform interpreter only when the UI trust checkbox/API consent is set, records consent and execution mode in the report, and skips Build/Publish while retaining Package.
- The platform tests cover nested-project detection, host-test consent enforcement and execution, the Docker-free pipeline/package flow, dashboard routes, API validation/history, report serialization, artifact checksum/exclusions, lint policy, and test-failure stage skipping.

## Security decisions and known limits

- Public HTTPS Git URLs and revision names are validated; user values are passed as process arguments rather than shell command strings.
- In Docker-free mode, repository tests execute on the host under the current Windows user account after explicit per-run consent. This is not a sandbox; process only trusted repositories, and do not install dependencies from untrusted manifests.
- Docker-backed mode, when explicitly enabled, runs repository tests in a restricted container; Docker builds execute repository-controlled Dockerfiles and are not a perfect security boundary.
- The local registry has no authentication/TLS and is bound to localhost by Compose.
- Image build/publish are skipped in Docker-free mode. Docker-backed mode still requires Docker Desktop.
