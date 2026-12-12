#!/usr/bin/env python3
# Copyright (c) 2026 Jianbin Liu.
# SPDX-License-Identifier: Apache-2.0
#
# Purpose: Check that the baseline restore accepts only ZIPs with the pinned SHA-256.

"""Tests for fetch_r2fu_inventory_baseline.py with gh replaced by a fake."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import pathlib
import subprocess
import tempfile
import unittest
from unittest import mock


SCRIPT_PATH = pathlib.Path(__file__).resolve().parents[2] / "validate" / "fetch_r2fu_inventory_baseline.py"
SPEC = importlib.util.spec_from_file_location("fetch_r2fu_inventory_baseline", SCRIPT_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

GOOD = b"baseline zip bytes"


def config(sha: str) -> dict:
    return {"releaseTag": "v9.9.9", "repository": "owner/repo", "localDir": "artifacts/baseline",
            "sha256": {"jazzy": sha}}


def fake_gh(payload: bytes | None, returncode: int = 0):
    def run(command, **_kwargs):
        if payload is not None:
            target = pathlib.Path(command[command.index("-D") + 1]) / command[command.index("-p") + 1]
            target.write_bytes(payload)
        return subprocess.CompletedProcess(command, returncode, stdout="", stderr="release not found")
    return run


class FetchBaselineTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.temp.name)
        self.config = config(hashlib.sha256(GOOD).hexdigest())
        self.target = (
            self.root / "artifacts/baseline/jazzy/windows_x86_64"
            / "Ros2ForUnity_jazzy_standalone_windows_x86_64.zip"
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_downloads_and_verifies(self):
        with mock.patch.object(MODULE.subprocess, "run", side_effect=fake_gh(GOOD)) as run:
            result = MODULE.fetch(self.config, self.root, "jazzy")
        self.assertTrue(result.startswith("downloaded"))
        self.assertEqual(self.target.read_bytes(), GOOD)
        self.assertEqual(run.call_args.args[0][:6], ["gh", "release", "download", "v9.9.9", "-R", "owner/repo"])

    def test_discards_download_with_wrong_sha(self):
        with mock.patch.object(MODULE.subprocess, "run", side_effect=fake_gh(b"rebuilt zip")):
            with self.assertRaisesRegex(RuntimeError, "discarded"):
                MODULE.fetch(self.config, self.root, "jazzy")
        self.assertFalse(self.target.exists())

    def test_keeps_present_baseline_without_download(self):
        self.target.parent.mkdir(parents=True)
        self.target.write_bytes(GOOD)
        with mock.patch.object(MODULE.subprocess, "run") as run:
            self.assertTrue(MODULE.fetch(self.config, self.root, "jazzy").startswith("present"))
        run.assert_not_called()

    def test_never_replaces_a_different_local_zip(self):
        self.target.parent.mkdir(parents=True)
        self.target.write_bytes(b"newer build")
        with mock.patch.object(MODULE.subprocess, "run") as run:
            with self.assertRaisesRegex(RuntimeError, "not replacing"):
                MODULE.fetch(self.config, self.root, "jazzy")
        run.assert_not_called()
        self.assertEqual(self.target.read_bytes(), b"newer build")

    def test_reports_missing_release_asset(self):
        with mock.patch.object(MODULE.subprocess, "run", side_effect=fake_gh(None, returncode=1)):
            with self.assertRaisesRegex(RuntimeError, "no downloadable asset"):
                MODULE.fetch(self.config, self.root, "jazzy")
        self.assertFalse(self.target.exists())

    def test_main_returns_one_on_failure(self):
        path = self.root / "baseline.json"
        path.write_text(json.dumps(self.config), encoding="utf-8")
        with mock.patch.object(MODULE.subprocess, "run", side_effect=fake_gh(None, returncode=1)):
            code = MODULE.main(["--ros-distro", "jazzy", "--config", str(path), "--workspace-root", str(self.root)])
        self.assertEqual(code, 1)

    def test_checked_in_config_pins_every_distro(self):
        pinned = json.loads(MODULE.DEFAULT_CONFIG.read_text(encoding="utf-8"))
        self.assertEqual(sorted(pinned["sha256"]), list(MODULE.DISTROS))
        for sha in pinned["sha256"].values():
            self.assertRegex(sha, "^[0-9a-f]{64}$")


if __name__ == "__main__":
    unittest.main()
