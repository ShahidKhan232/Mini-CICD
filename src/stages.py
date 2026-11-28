import json
import os
import re
import shutil
import sys
import textwrap
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import config
from .artifact_manager import create_artifact
from .utils import run_command, safe_slug


def validate_repository_url(url: str) -> str:
    value = url.strip()
    if (
        not value.startswith("https://")
        or any(char in value for char in "\r\n\t")
        or "@" in value.split("/", 3)[2]
        or "?" in value
        or "#" in value
    ):
        raise ValueError("Repository URL must be a public HTTPS Git URL without credentials or query parameters.")
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::\d+)?/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+/?(?:\\.git)?", value):
        raise ValueError("Use a repository URL in the form https://host/owner/repository.git.")
    return value.rstrip("/")


def validate_revision(revision: str) -> str:
    value = revision.strip()
    if not value or value.startswith("-") or not re.fullmatch(r"[A-Za-z0-9._/-]{1,200}", value):
        raise ValueError("Revision must be a branch, tag, or commit identifier using letters, numbers, '.', '_', '/', or '-'.")
    if ".." in value or value.endswith("/") or "//" in value:
        raise ValueError("Revision contains an invalid path-like sequence.")
    return value


def checkout(repository_url: str, revision: str, destination: Path) -> dict[str, Any]:
    destination.mkdir(parents=True, exist_ok=False)
    commands = [
        ["git", "init", "--quiet"],
        ["git", "remote", "add", "origin", repository_url],
        ["git", "fetch", "--depth=1", "origin", revision],
        ["git", "checkout", "--quiet", "--detach", "FETCH_HEAD"],
    ]
    logs: list[str] = []
    for command in commands:
        result = run_command(command, destination, config.COMMAND_TIMEOUT)
        logs.append(result["stdout"] + result["stderr"])
        if result["exit_code"] != 0:
            return {
                "ok": False,
                "status": "failed",
                "exit_code": result["exit_code"],
                "stdout": "".join(logs),
                "stderr": result["error"] or result["stderr"],
                "error": result["error"] or result["stderr"],
            }
    metadata = run_command(
        ["git", "show", "-s", "--format=%H%n%an%n%B", "HEAD"],
        destination,
        config.COMMAND_TIMEOUT,
    )
    if metadata["exit_code"] != 0:
        return {
            "ok": False,
            "status": "failed",
            "exit_code": metadata["exit_code"],
            "stdout": "".join(logs),
            "stderr": metadata["stderr"],
            "error": metadata["stderr"],
        }
    lines = metadata["stdout"].splitlines()
    return {
        "ok": True,
        "status": "success",
        "exit_code": 0,
        "stdout": "".join(logs),
        "commit_sha": lines[0] if lines else "",
        "commit_author": lines[1] if len(lines) > 1 else "",
        "commit_message": "\n".join(lines[2:]).strip(),
        "actual_revision": lines[0] if lines else "",
    }


def is_python_project(repo_dir: Path) -> bool:
    markers = ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "Pipfile", "tox.ini")
    ignored = {".git", ".venv", "venv", ".tox", "node_modules", "__pycache__"}
    return any(
        path.is_file()
        and path.name in markers + ("pytest.ini",)
        and not any(part in ignored for part in path.relative_to(repo_dir).parts)
        for path in repo_dir.rglob("*")
    )


def lint(repo_dir: Path) -> dict[str, Any]:
    if not config.ENABLE_LINT:
        return {"status": "skipped", "exit_code": None, "stdout": "", "stderr": "Linting is disabled by configuration."}
    if not is_python_project(repo_dir):
        return {"status": "skipped", "exit_code": None, "stdout": "", "stderr": "No Python project markers were found."}
    result = run_command([sys.executable, "-m", "ruff", "check", "."], repo_dir, config.COMMAND_TIMEOUT)
    return {
        "status": "success" if result["exit_code"] == 0 else "failed",
        "exit_code": result["exit_code"],
        "stdout": result["stdout"],
        "stderr": result["stderr"] or result["error"] or "",
    }


def test_repository(
    repo_dir: Path, host_execution_allowed: bool = False
) -> dict[str, Any]:
    if not is_python_project(repo_dir):
        return {"status": "skipped", "exit_code": None, "stdout": "", "stderr": "No Python project markers were found."}
    pytest_paths = [
        path.relative_to(repo_dir).as_posix()
        for path in repo_dir.rglob("*")
        if path.is_file() and (path.name.startswith("test_") or path.name.endswith("_test.py"))
        and not any(part in {".git", ".venv", "venv", "node_modules"} for part in path.parts)
    ]
    if not pytest_paths:
        return {"status": "skipped", "exit_code": None, "stdout": "", "stderr": "No pytest-style test files were found."}
    if config.DOCKER_FREE_MODE:
        if not host_execution_allowed:
            return {
                "status": "failed",
                "exit_code": 126,
                "stdout": "",
                "stderr": (
                    "Host test execution was not approved. Review the repository and "
                    "select the trust confirmation before running its code."
                ),
                "tests_detected": len(pytest_paths),
            }
        environment = os.environ.copy()
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        result = run_command(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
            ],
            repo_dir,
            config.COMMAND_TIMEOUT,
            env=environment,
        )
        return {
            "status": "success" if result["exit_code"] == 0 else "failed",
            "exit_code": result["exit_code"],
            "stdout": result["stdout"],
            "stderr": result["stderr"] or result["error"] or "",
            "tests_detected": len(pytest_paths),
            "execution_mode": "host",
        }

    docker = shutil.which("docker")
    if docker is None:
        return {
            "status": "failed",
            "exit_code": 127,
            "stdout": "",
            "stderr": "Docker CLI is required to run repository tests in an isolated container.",
            "tests_detected": len(pytest_paths),
        }
    test_script = textwrap.dedent(
        """
        import pathlib, subprocess, sys, venv
        root = pathlib.Path("/workspace")
        environment = pathlib.Path("/tmp/ci-venv")
        venv.EnvBuilder(with_pip=True).create(environment)
        python = environment / "bin" / "python"
        requirements = next(
            (root / candidate for candidate in
             ("requirements.txt", "src/requirements.txt", "requirements-dev.txt", "src/requirements-dev.txt")
             if (root / candidate).is_file()),
            None,
        )
        if requirements is not None:
            installed = subprocess.run(
                [str(python), "-m", "pip", "install", "--disable-pip-version-check", "-r", str(requirements)],
                check=False,
            )
            if installed.returncode:
                raise SystemExit(installed.returncode)
        installed = subprocess.run(
            [str(python), "-m", "pip", "install", "--disable-pip-version-check", "pytest"],
            check=False,
        )
        if installed.returncode:
            raise SystemExit(installed.returncode)
        raise SystemExit(subprocess.run(
            [str(python), "-m", "pytest", "-q", "-p", "no:cacheprovider"],
            cwd=root,
            env={**__import__("os").environ, "PYTHONDONTWRITEBYTECODE": "1"},
            check=False,
        ).returncode)
        """
    )
    result = run_command(
        [
            docker,
            "run",
            "--rm",
            "--network",
            "bridge",
            "--memory",
            "1g",
            "--cpus",
            "1",
            "--pids-limit",
            "128",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=256m",
            "--mount",
            f"type=bind,source={repo_dir.resolve()},target=/workspace,readonly",
            "--workdir",
            "/workspace",
            config.TEST_IMAGE,
            "python",
            "-c",
            test_script,
        ],
        repo_dir,
        config.COMMAND_TIMEOUT,
    )
    return {
        "status": "success" if result["exit_code"] == 0 else "failed",
        "exit_code": result["exit_code"],
        "stdout": result["stdout"],
        "stderr": result["stderr"] or result["error"] or "",
        "tests_detected": len(pytest_paths),
    }


def build_image(repo_dir: Path, run_id: str, commit_sha: str) -> dict[str, Any]:
    docker = shutil.which("docker")
    if docker is None:
        return {"status": "failed", "exit_code": 127, "stdout": "", "stderr": "Docker CLI is not installed or not on PATH."}
    dockerfile = Path(config.DOCKERFILE_SETTING) if config.DOCKERFILE_SETTING else None
    if dockerfile and not dockerfile.is_absolute():
        dockerfile = repo_dir / dockerfile
    if dockerfile is None:
        candidates = [repo_dir / "Dockerfile", repo_dir / "src" / "Dockerfile"]
        dockerfile = next((path for path in candidates if path.is_file()), None)
    if dockerfile is None or not dockerfile.is_file():
        return {"status": "failed", "exit_code": 1, "stdout": "", "stderr": "No Dockerfile found. Set MINI_CICD_DOCKERFILE to configure one."}
    context = Path(config.BUILD_CONTEXT_SETTING) if config.BUILD_CONTEXT_SETTING else dockerfile.parent
    if not context.is_absolute():
        context = repo_dir / context
    try:
        context.resolve().relative_to(repo_dir.resolve())
    except ValueError:
        return {"status": "failed", "exit_code": 1, "stdout": "", "stderr": "Docker build context must be inside the checked-out repository."}
    safe_image = f"localhost:5000/{safe_slug(config.IMAGE_NAME)}"
    tags = sorted({f"sha-{commit_sha[:12]}", f"run-{run_id[-8:]}", config.VERSION_TAG})
    build_tag = f"{safe_image}:build-{run_id[-8:]}"
    result = run_command(
        [docker, "build", "--file", str(dockerfile), "--tag", build_tag, str(context)],
        repo_dir,
        config.COMMAND_TIMEOUT,
    )
    if result["exit_code"] != 0:
        return {"status": "failed", "exit_code": result["exit_code"], "stdout": result["stdout"], "stderr": result["stderr"] or result["error"] or "", "image": safe_image, "tags": tags}
    for tag in tags:
        tagged = run_command([docker, "tag", build_tag, f"{safe_image}:{tag}"], repo_dir, config.COMMAND_TIMEOUT)
        if tagged["exit_code"] != 0:
            return {"status": "failed", "exit_code": tagged["exit_code"], "stdout": result["stdout"], "stderr": tagged["stderr"], "image": safe_image, "tags": tags}
    inspect = run_command([docker, "image", "inspect", build_tag, "--format", "{{.Size}}"], repo_dir, config.COMMAND_TIMEOUT)
    size = int(inspect["stdout"].strip()) if inspect["exit_code"] == 0 and inspect["stdout"].strip().isdigit() else None
    return {"status": "success", "exit_code": 0, "stdout": result["stdout"], "stderr": result["stderr"], "image": safe_image, "build_tag": build_tag, "tags": tags, "size_bytes": size}


def package_source(
    repo_dir: Path, artifact_dir: Path, run_id: str, run_dir: Path | None = None
) -> dict[str, Any]:
    artifact = create_artifact(repo_dir, artifact_dir, run_id, run_dir)
    return {
        "status": "success",
        "exit_code": 0,
        "stdout": f"Created {artifact['filename']} ({artifact['size_bytes']} bytes).",
        "stderr": "",
        "artifact": artifact,
    }


def publish_image(repo_dir: Path, build: dict[str, Any]) -> dict[str, Any]:
    docker = shutil.which("docker")
    if docker is None:
        return {"status": "failed", "exit_code": 127, "stdout": "", "stderr": "Docker CLI is not installed or not on PATH."}
    health = run_command([docker, "version", "--format", "{{.Server.Version}}"], repo_dir, 20)
    if health["exit_code"] != 0:
        return {"status": "failed", "exit_code": health["exit_code"], "stdout": health["stdout"], "stderr": health["stderr"] or "Docker daemon is unavailable."}
    stdout = ""
    for tag in build["tags"]:
        result = run_command([docker, "push", f"{build['image']}:{tag}"], repo_dir, config.COMMAND_TIMEOUT)
        stdout += result["stdout"]
        if result["exit_code"] != 0:
            return {"status": "failed", "exit_code": result["exit_code"], "stdout": stdout, "stderr": result["stderr"] or result["error"] or ""}
    digest = None
    manifest_url = f"{config.REGISTRY_URL}/v2/{build['image'].split('/', 1)[1]}/manifests/{build['tags'][0]}"
    request = urllib.request.Request(
        manifest_url,
        method="HEAD",
        headers={"Accept": "application/vnd.docker.distribution.manifest.v2+json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            digest = response.headers.get("Docker-Content-Digest")
    except (urllib.error.URLError, TimeoutError):
        digest = None
    return {
        "status": "success",
        "exit_code": 0,
        "stdout": stdout,
        "stderr": "" if digest else "Image was pushed, but the registry digest could not be queried.",
        "registry_url": config.REGISTRY_URL,
        "image": build["image"],
        "tags": build["tags"],
        "digest": digest,
        "size_bytes": build.get("size_bytes"),
        "registry_response": json.dumps({"digest": digest}),
    }
