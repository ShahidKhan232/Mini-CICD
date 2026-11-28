# Mini CI/CD Platform 

A locally hosted mini CI/CD platform for public Git repositories. In the default Docker-free mode it checks out a selected revision, runs linting, runs tests on the host after an explicit trust confirmation, packages the source with a SHA-256 checksum, and generates a JSON report. Container image build and publish are intentionally marked skipped in this mode.

This assessment project runs locally. It does not use GitHub Actions, Docker, Docker Compose, or a Docker Registry.

> **Security note:** The platform runs commands and tests from repositories you submit. Host-based test execution is not a security sandbox. Only run repositories you trust, preferably on a disposable development machine.

## Pipeline

`Checkout → Lint → Test → Build → Package → Publish → Report`

- **Checkout:** clones a public HTTPS Git repository and checks out a branch, tag, or commit.
- **Lint:** runs Ruff when available/configured. Lint failures are recorded but do not block later stages.
- **Test:** runs pytest with the platform's configured Python interpreter after the user confirms that the repository is trusted. Test failures block Build, Package, and Publish.
- **Build:** skipped in Docker-free mode.
- **Package:** creates a source archive (`.tar.gz`), manifest, and SHA-256 checksum.
- **Publish:** skipped in Docker-free mode.
- **Report:** saves pipeline status, metadata, stage results, timings, logs, artifact information, and errors in JSON.

## Architecture

- **Flask dashboard and REST API:** accepts validated repository URLs and revisions, and displays pipeline runs.
- **Background orchestrator:** executes jobs asynchronously. Each run gets a unique run ID and workspace.
- **Pipeline stages:** Git, Ruff, host-based pytest, archive creation, and JSON reporting.
- **Artifact storage:** generated source archives and manifests are stored locally.
- **Reporting:** per-run logs and JSON reports are saved for inspection.

Lint is non-blocking. Test failure is blocking and skips downstream Build, Package, and Publish stages. In a passing Docker-free run, Package still executes while Build and Publish remain explicitly skipped. A report should still be generated when a pipeline fails.

## Features

- Public HTTPS repository checkout.
- Branch, tag, or commit selection.
- Commit SHA and basic commit metadata in reports.
- Ruff linting, configurable or optional.
- pytest execution.
- Source `.tar.gz` package with exclusions for Git metadata, caches, and common secret files.
- SHA-256 checksum and manifest.
- Local artifact download; Docker image build and registry publishing are not performed in Docker-free mode.
- Background runs and history.
- Per-run JSON reports and stage logs.
- Artifact download and checksum verification.
- REST API for starting and inspecting pipeline runs.

## Technology

Python 3.12+, Flask, Git, Ruff, pytest, JSON, SHA-256, HTML/CSS/JavaScript.

## Project structure

```text
mini-cicd-platform/
├── README.md
├── AI_LOG.md
├── requirements.txt
├── pytest.ini
├── .gitignore
├── src/
│   ├── __init__.py
│   ├── orchestrator.py
│   ├── pipeline.py
│   ├── stages.py
│   ├── reporting.py
│   ├── artifact_manager.py
│   ├── web.py
│   ├── config.py
│   ├── utils.py
│   ├── templates/
│   └── static/
├── tests/
├── workspace/
├── runs/
├── artifacts/
├── sample-reports/
└── registry-data/
```

The implementation may add other files as needed. Run-specific workspaces, logs, reports, and artifacts use unique run IDs.

## Windows setup (PowerShell)

### Prerequisites

1. Install Python 3.12 or newer.
2. Install Git for Windows.
3. Open PowerShell in the project directory.

Check installations:

```powershell
python --version
git --version
```

Docker is not required.

### Create virtual environment and install dependencies

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

If PowerShell blocks activation, use the virtual environment interpreter directly:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### Start the dashboard

```powershell
.\.venv\Scripts\Activate.ps1
python -m flask --app src.web run --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000 in your browser. Stop the server with `Ctrl+C`.

## Trigger a pipeline

In the dashboard, enter a public HTTPS repository URL and a branch, tag, or commit.

Alternatively, from PowerShell:

```powershell
$body = @{
    repository_url = "https://github.com/pamelafox/simple-flask-api-container"
    revision = "main"
    allow_host_execution = $true
} | ConvertTo-Json

Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/pipelines/run `
    -ContentType "application/json" -Body $body
```

The API requires `allow_host_execution = $true` in Docker-free mode. This is the same explicit trust confirmation shown in the dashboard. It should respond with HTTP `202 Accepted` and a run ID while the pipeline runs in the background.

## Inspect runs

- Dashboard: http://127.0.0.1:8000/
- Run history: `/history`
- Run details: `/runs/<run_id>`
- JSON report and stage logs: under `runs/<run_id>/`

## API

| Method | Endpoint | Purpose |
|---|---|---|
| `POST` | `/api/pipelines/run` | Queue a pipeline. JSON: `{"repository_url":"https://…/owner/repo","revision":"main","allow_host_execution":true}` |
| `GET` | `/api/runs` | List recent and active runs |
| `GET` | `/api/runs/<run_id>` | Get run state or report |
| `GET` | `/api/runs/<run_id>/logs` | Get stage logs |
| `GET` | `/api/runs/<run_id>/report` | Download JSON report |
| `GET` | `/api/runs/<run_id>/artifact` | Download source archive |
| `GET` | `/api/health` | Health check |

Malformed input should return HTTP `400`. Unknown runs or unavailable artifacts should return HTTP `404`. Repository URLs should be restricted to public HTTPS Git URLs without embedded credentials, query strings, or fragments.

## Artifacts and checksums

Each successful package stage creates a source archive and a manifest under `artifacts/`; download it from the run details page or API.

The report should include the artifact filename, size, SHA-256 checksum, stage statuses, timestamps, logs, commit metadata, errors, and skipped stages.

Verify an artifact checksum in PowerShell:

```powershell
Get-FileHash .\artifacts\<artifact-name>.tar.gz -Algorithm SHA256
```

Compare the `Hash` value with the checksum recorded in the run report and manifest.

## Configuration

The implementation supports these environment variables:

| Variable | Suggested default | Purpose |
|---|---|---|
| `MINI_CICD_LINT` | `true` | Enable or disable Ruff |
| `MINI_CICD_DOCKER_FREE` | `true` | Skip image build/publish and execute tests on host only with per-run user consent |
| `MINI_CICD_COMMAND_TIMEOUT` | `900` | Command timeout in seconds |
| `MINI_CICD_MAX_WORKERS` | `2` | Maximum concurrent pipeline jobs |

Set `$env:MINI_CICD_DOCKER_FREE = "false"` before launching Flask to restore Docker-backed test/build/publish stages. Restart Flask after changing environment variables.

## Demo branch scenarios

Use your own fork and clone. Do not push intentional failures to someone else's repository.

1. **main:** demonstrate a normal pipeline run.
2. **lint-issues:** add an unused import or another Ruff issue. The pipeline should record lint failure but continue.
3. **broken-tests:** add an intentionally failing test. The pipeline should fail at Test and mark Build, Package, and Publish as skipped.

Example commands for a fork (replace `<YOUR_USERNAME>`):

```powershell
git clone "https://github.com/<YOUR_USERNAME>/simple-flask-api-container.git" assessment-fork
Set-Location assessment-fork
git switch main
git pull --ff-only origin main

git switch -c lint-issues
Add-Content -Path .\src\app.py -Value "`nimport os"
git add .\src\app.py
git commit -m "Add intentional lint issue for CI assessment"
git push -u origin lint-issues

git switch main
git pull --ff-only origin main
git switch -c broken-tests

@'
def test_assessment_failure():
    assert False, "intentional CI assessment failure"
'@ | Set-Content -Encoding utf8 .\tests\ci_failure_test.py

git add .\tests\ci_failure_test.py
git commit -m "Add intentional failing test for CI assessment"
git push -u origin broken-tests
```

If either branch already exists, inspect it before attempting to create or overwrite it.

## Troubleshooting

- **Python not found:** install Python 3.12+ and ensure it is on PATH.
- **Git not found:** install Git for Windows and restart PowerShell.
- **Flask import error:** activate `.venv` and reinstall dependencies.
- **Ruff unavailable:** install it in the platform environment or disable/configure lint according to the implementation.
- **Test imports fail:** install the trusted project's required dependencies into `.venv` before running it. The platform does not install arbitrary repository dependencies on the host.
- **Artifact missing:** inspect the Package stage and run report.
- **Checksum mismatch:** compare the exact downloaded file against the recorded checksum; do not assume a mismatched artifact is valid.
- **Port 8000 in use:** stop the conflicting service or configure a different port.

## Security and limitations

- Only public HTTPS repository URLs should be accepted; validate input.
- Use subprocess argument lists, not `shell=True`.
- Apply command timeouts.
- Generate run IDs and artifact paths internally; do not accept arbitrary filesystem paths from API requests.
- Repository tests execute on the host in Docker-free mode, with the current platform Python interpreter and your Windows user permissions. The explicit checkbox is not a sandbox and does not make malicious code safe. Only run trusted repositories, preferably in a disposable environment. Dependencies are not installed from untrusted requirement files.
- The local artifact directory is not a remote, authenticated artifact repository.
- The Flask development server is for local assessment/demo use, not production.
- Unless implemented, the dashboard has no authentication or authorization.
- Lint failures are non-blocking; test failures are blocking.
- Concurrent runs should have unique workspace/report/artifact paths. Shared mutable operations should be guarded where necessary.
- Runs and artifacts may persist until manually deleted unless cleanup is implemented.


## Tests

Run platform tests and lint:

```powershell
python -m pytest -q
ruff check src tests
```

Document which tests and demonstrations were actually executed in `AI_LOG.md`. Do not claim unexecuted branch scenarios, builds, or integrations as verified.
