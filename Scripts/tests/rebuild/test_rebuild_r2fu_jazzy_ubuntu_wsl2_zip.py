#!/usr/bin/env python3
# Copyright (c) 2026 Jianbin Liu.
# SPDX-License-Identifier: Apache-2.0
#
# Purpose: Run the WSL2 packaging step on a fixture tree and check the ZIP it writes.

"""Behaviour tests for the Jazzy WSL2 packaging step."""

from __future__ import annotations

import importlib.util
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile


SCRIPT_PATH = pathlib.Path(__file__).resolve().parents[2] / "rebuild" / "rebuild_r2fu_jazzy_ubuntu_wsl2_zip.py"
WORKSPACE_BUILD_ROOT = SCRIPT_PATH.resolve().parents[2] / ".build"
LEGAL_FILES = ("LICENSE.AL2", "NOTICE", "THIRD_PARTY_NOTICES.md")
STREAMING_ASSET_FIXTURES = {
    "StreamingAssets/Ros2ForUnity/share/ament_index/resource_index/packages/rmw_implementation": b"",
    "StreamingAssets/Ros2ForUnity/share/ament_index/resource_index/rmw_typesupport/rmw_fastrtps_cpp": b"fastrtps",
}


def load_module():
    spec = importlib.util.spec_from_file_location("rebuild_r2fu_jazzy_ubuntu_wsl2_zip", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def find_bash() -> str | None:
    # On Windows, System32\bash.exe starts WSL and would not see the Windows fixture paths.
    if os.name == "nt":
        git_bash = pathlib.Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "bin" / "bash.exe"
        return str(git_bash) if git_bash.is_file() else None
    return shutil.which("bash")


def posix(path: pathlib.Path) -> str:
    return path.resolve().as_posix()


@unittest.skipIf(find_bash() is None, "bash is not available")
class WslPackagingStepTest(unittest.TestCase):
    def make_tree(self, root: pathlib.Path) -> pathlib.Path:
        r2fu_work = root / "ros2-for-unity"
        asset = r2fu_work / "install" / "asset" / "Ros2ForUnity"
        (asset / "Plugins" / "Linux" / "x86_64").mkdir(parents=True)
        (asset / "Plugins" / "Linux" / "x86_64" / "librcl.so").write_bytes(b"rcl")
        (asset / "NOTICE").write_text("stale asset notice", encoding="utf-8")
        for name, content in STREAMING_ASSET_FIXTURES.items():
            marker = asset.parent / name
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_bytes(content)
        for name in LEGAL_FILES:
            (r2fu_work / name).write_text("root " + name, encoding="utf-8")
        return r2fu_work

    def run_step(self, r2fu_work: pathlib.Path, zip_path: pathlib.Path) -> subprocess.CompletedProcess:
        env = dict(os.environ, R2FU_WORK=posix(r2fu_work), ZIP_PATH=posix(zip_path),
                   PYTHON3=pathlib.Path(sys.executable).as_posix())
        return subprocess.run([find_bash(), "-c", load_module().PACKAGE_ZIP_SHELL], env=env,
                              capture_output=True, text=True)

    def test_zip_contains_root_licences_and_streaming_assets(self):
        WORKSPACE_BUILD_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=WORKSPACE_BUILD_ROOT) as temp_dir:
            root = pathlib.Path(temp_dir)
            r2fu_work = self.make_tree(root)
            zip_path = root / "out.zip"

            completed = self.run_step(r2fu_work, zip_path)

            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            with zipfile.ZipFile(zip_path) as archive:
                names = [name for name in archive.namelist() if not name.endswith("/")]
                for name in LEGAL_FILES:
                    self.assertEqual(names.count(f"Ros2ForUnity/{name}"), 1, name)
                    self.assertEqual(archive.read(f"Ros2ForUnity/{name}"), ("root " + name).encode())
                self.assertIn("Ros2ForUnity/Plugins/Linux/x86_64/librcl.so", names)
                for name, content in STREAMING_ASSET_FIXTURES.items():
                    self.assertIn(name, names)
                    self.assertEqual(archive.read(name), content)

    def test_missing_streaming_assets_index_stops_before_zipping(self):
        WORKSPACE_BUILD_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=WORKSPACE_BUILD_ROOT) as temp_dir:
            root = pathlib.Path(temp_dir)
            r2fu_work = self.make_tree(root)
            asset = r2fu_work / "install" / "asset"
            for name in STREAMING_ASSET_FIXTURES:
                (asset / name).unlink()
            zip_path = root / "out.zip"

            completed = self.run_step(r2fu_work, zip_path)

            self.assertEqual(completed.returncode, 3, completed.stdout + completed.stderr)
            self.assertIn("StreamingAssets resource index", completed.stderr)
            self.assertFalse(zip_path.exists())

    def test_missing_third_party_notices_stops_before_zipping(self):
        WORKSPACE_BUILD_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=WORKSPACE_BUILD_ROOT) as temp_dir:
            root = pathlib.Path(temp_dir)
            r2fu_work = self.make_tree(root)
            (r2fu_work / "THIRD_PARTY_NOTICES.md").unlink()
            zip_path = root / "out.zip"

            completed = self.run_step(r2fu_work, zip_path)

            self.assertEqual(completed.returncode, 3, completed.stdout + completed.stderr)
            self.assertFalse(zip_path.exists())


if __name__ == "__main__":
    unittest.main()
