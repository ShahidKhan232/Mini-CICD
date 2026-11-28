import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = PROJECT_ROOT / "workspace"
RUNS_ROOT = PROJECT_ROOT / "runs"
ARTIFACTS_ROOT = PROJECT_ROOT / "artifacts"
REGISTRY_URL = os.environ.get("MINI_CICD_REGISTRY", "http://localhost:5000").rstrip("/")
IMAGE_NAME = os.environ.get("MINI_CICD_IMAGE", "mini-ci")
VERSION_TAG = os.environ.get("MINI_CICD_VERSION_TAG", "v1.0.0")
TEST_IMAGE = os.environ.get("MINI_CICD_TEST_IMAGE", "python:3.12-slim")
DOCKERFILE_SETTING = os.environ.get("MINI_CICD_DOCKERFILE")
BUILD_CONTEXT_SETTING = os.environ.get("MINI_CICD_BUILD_CONTEXT")
ENABLE_LINT = os.environ.get("MINI_CICD_LINT", "true").lower() not in {"0", "false", "no"}
DOCKER_FREE_MODE = os.environ.get("MINI_CICD_DOCKER_FREE", "true").lower() not in {
    "0",
    "false",
    "no",
}
COMMAND_TIMEOUT = int(os.environ.get("MINI_CICD_COMMAND_TIMEOUT", "900"))
MAX_WORKERS = max(1, int(os.environ.get("MINI_CICD_MAX_WORKERS", "2")))


def ensure_directories() -> None:
    for path in (WORKSPACE_ROOT, RUNS_ROOT, ARTIFACTS_ROOT):
        path.mkdir(parents=True, exist_ok=True)
