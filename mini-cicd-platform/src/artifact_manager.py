import hashlib
import json
import tarfile
from pathlib import Path

EXCLUDED_DIRS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    "node_modules",
    ".mypy_cache",
    ".tox",
}
EXCLUDED_FILES = {".env", ".env.local", ".env.production"}
EXCLUDED_SUFFIXES = {".pyc", ".pyo", ".pem", ".key", ".p12", ".pfx"}


def _included(path: Path) -> bool:
    if path.is_symlink():
        return False
    if any(part in EXCLUDED_DIRS for part in path.parts):
        return False
    return (
        path.name not in EXCLUDED_FILES
        and not path.name.startswith(".env.")
        and path.suffix.lower() not in EXCLUDED_SUFFIXES
    )


def create_artifact(
    repo_dir: Path, artifact_dir: Path, run_id: str, manifest_dir: Path | None = None
) -> dict[str, object]:
    artifact_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{run_id}-source.tar.gz"
    archive_path = artifact_dir / filename
    included = sorted(
        (path for path in repo_dir.rglob("*") if path.is_file() and _included(path)),
        key=lambda item: item.as_posix(),
    )
    with tarfile.open(archive_path, "w:gz") as archive:
        for path in included:
            archive.add(path, arcname=Path(repo_dir.name) / path.relative_to(repo_dir))

    digest = hashlib.sha256()
    with archive_path.open("rb") as artifact_file:
        for chunk in iter(lambda: artifact_file.read(1024 * 1024), b""):
            digest.update(chunk)
    checksum = digest.hexdigest()
    manifest = {
        "run_id": run_id,
        "artifact": filename,
        "size_bytes": archive_path.stat().st_size,
        "sha256": checksum,
        "files": [path.relative_to(repo_dir).as_posix() for path in included],
    }
    target_manifest_dir = manifest_dir or artifact_dir
    target_manifest_dir.mkdir(parents=True, exist_ok=True)
    (target_manifest_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )
    return {
        "filename": filename,
        "path": str(archive_path),
        "size_bytes": archive_path.stat().st_size,
        "sha256": checksum,
        "manifest": manifest,
    }
