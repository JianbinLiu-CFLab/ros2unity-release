#!/usr/bin/env python3
# Copyright (c) 2026 Jianbin Liu.
# SPDX-License-Identifier: Apache-2.0
#
# Purpose: Restore the native plugin inventory baseline ZIPs from their GitHub release.

"""Download the pinned baseline ZIPs into the workspace and verify their SHA-256.

The tag, repository, local directory and SHA-256 per distro come from native_inventory_baseline.json, the
same file run_r2fu_windows_validation.ps1 reads. A ZIP is accepted only when its SHA-256 equals the pin; a
newly built ZIP never replaces the baseline.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile


SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
DEFAULT_CONFIG = SCRIPT_DIR / "native_inventory_baseline.json"
DISTROS = ("humble", "jazzy", "lyrical")


def workspace_root() -> pathlib.Path:
    return SCRIPT_DIR.parents[1]


def zip_name(ros_distro: str) -> str:
    return f"Ros2ForUnity_{ros_distro}_standalone_windows_x86_64.zip"


def sha256_file(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def baseline_path(config: dict, root: pathlib.Path, ros_distro: str) -> pathlib.Path:
    return root / pathlib.PurePosixPath(config["localDir"]) / ros_distro / "windows_x86_64" / zip_name(ros_distro)


def fetch(config: dict, root: pathlib.Path, ros_distro: str) -> str:
    """Make the baseline ZIP for one distro present and verified; return what was done."""
    expected = config["sha256"][ros_distro].lower()
    target = baseline_path(config, root, ros_distro)
    if target.is_file():
        actual = sha256_file(target)
        if actual != expected:
            raise RuntimeError(f"{target} exists with SHA-256 {actual}, pinned {expected}; not replacing it.")
        return f"present {target}"

    with tempfile.TemporaryDirectory() as temp_dir:
        command = ["gh", "release", "download", config["releaseTag"], "-R", config["repository"],
                   "-p", zip_name(ros_distro), "-D", temp_dir]
        completed = subprocess.run(command, capture_output=True, text=True)
        downloaded = pathlib.Path(temp_dir) / zip_name(ros_distro)
        if completed.returncode != 0 or not downloaded.is_file():
            raise RuntimeError(
                f"Release {config['releaseTag']} of {config['repository']} has no downloadable asset "
                f"{zip_name(ros_distro)} ({(completed.stderr or completed.stdout).strip()}). Restore it from a "
                f"backup with SHA-256 {expected}, or move native_inventory_baseline.json to a published release."
            )
        actual = sha256_file(downloaded)
        if actual != expected:
            raise RuntimeError(f"Downloaded {zip_name(ros_distro)} has SHA-256 {actual}, pinned {expected}; discarded.")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(downloaded), target)
    return f"downloaded {target}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ros-distro", choices=DISTROS + ("all",), default="all")
    parser.add_argument("--config", type=pathlib.Path, default=DEFAULT_CONFIG)
    parser.add_argument("--workspace-root", type=pathlib.Path, default=workspace_root())
    args = parser.parse_args(argv)

    config = json.loads(args.config.read_text(encoding="utf-8"))
    failed = False
    for ros_distro in DISTROS if args.ros_distro == "all" else (args.ros_distro,):
        try:
            print(f"{ros_distro}: {fetch(config, args.workspace_root, ros_distro)}")
        except RuntimeError as error:
            print(f"{ros_distro}: {error}", file=sys.stderr)
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
