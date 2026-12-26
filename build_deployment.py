"""Reassemble the Render app from its model bundle and tracked source files.

The archive supplies the existing, unchanged trained model artifacts and
dataset. Tracked Flask/UI files are overlaid so source changes are deployed
without editing or retraining the model bundle.
"""

from __future__ import annotations

import argparse
import shutil
import zipfile
from pathlib import Path, PurePosixPath


ROOT = Path(__file__).resolve().parent
DEFAULT_ARCHIVE = ROOT / "CivicSense-Complaint-Classifier-ai-upgrade.zip"
OUTPUT_ROOT = ROOT / "app_bundle"
PACKAGE_NAME = "CivicSense-Complaint-Classifier"
OVERLAY_FILES = (
    "app.py", "database.py", "email_preview.py", "model.py", "monitoring.py",
    "routing.py", "requirements.txt", "README.md",
)
OVERLAY_DIRS = ("templates", "static", "migrations", "scope_gate")


def _safe_destination(root: Path, archive_name: str) -> Path:
    path = PurePosixPath(archive_name)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError(f"Unsafe path in model archive: {archive_name}")
    destination = (root / Path(*path.parts)).resolve()
    if not destination.is_relative_to(root.resolve()):
        raise ValueError(f"Archive path escapes output directory: {archive_name}")
    return destination


def assemble(archive_path: Path = DEFAULT_ARCHIVE, output_root: Path = OUTPUT_ROOT) -> Path:
    archive_path = archive_path.resolve()
    output_root = output_root.resolve()
    if not archive_path.is_file():
        raise FileNotFoundError(f"Model archive not found: {archive_path}")
    output_root.mkdir(parents=True, exist_ok=True)
    app_dir = output_root / PACKAGE_NAME
    app_dir.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(archive_path) as archive:
        members = [name for name in archive.namelist() if name.startswith(PACKAGE_NAME + "/")]
        if not members:
            raise ValueError(f"Expected {PACKAGE_NAME}/ at the archive root")
        prefix = PACKAGE_NAME + "/"
        for member in members:
            relative = member[len(prefix):]
            if not relative:
                continue
            destination = _safe_destination(app_dir, relative)
            if member.endswith("/"):
                destination.mkdir(parents=True, exist_ok=True)
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, destination.open("wb") as target:
                shutil.copyfileobj(source, target)

    for filename in OVERLAY_FILES:
        source = ROOT / filename
        if source.is_file():
            shutil.copy2(source, app_dir / filename)
    for dirname in OVERLAY_DIRS:
        source_dir = ROOT / dirname
        if source_dir.is_dir():
            shutil.copytree(source_dir, app_dir / dirname, dirs_exist_ok=True)
    scope_guard_overlay = ROOT / "scope_gate" / "scope_guard.joblib"
    if scope_guard_overlay.is_file():
        shutil.copy2(scope_guard_overlay, app_dir / "models" / "scope_guard.joblib")
    for required in ("app.py", "model.py", "models/model_metadata.json", "templates/index.html", "static/css/style.css"):
        if not (app_dir / required).is_file():
            raise FileNotFoundError(f"Reassembled app is missing {required}")
    print(f"Reassembled CivicSense app at {app_dir}")
    return app_dir


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=DEFAULT_ARCHIVE)
    parser.add_argument("--output", type=Path, default=OUTPUT_ROOT)
    args = parser.parse_args()
    assemble(args.archive, args.output)


if __name__ == "__main__":
    main()
