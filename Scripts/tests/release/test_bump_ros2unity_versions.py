#!/usr/bin/env python3
# Copyright (c) 2026 Jianbin Liu.
# SPDX-License-Identifier: Apache-2.0
#
# Tests for stable and preview release-reference synchronization.

"""Regression tests for the release-reference synchronization script."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT_PATH = Path(__file__).resolve().parents[2] / "release" / "bump_ros2unity_versions.py"
MODULE_SPEC = importlib.util.spec_from_file_location("bump_ros2unity_versions", SCRIPT_PATH)
if MODULE_SPEC is None or MODULE_SPEC.loader is None:
    raise RuntimeError(f"Cannot load {SCRIPT_PATH}")
MODULE = importlib.util.module_from_spec(MODULE_SPEC)
sys.modules[MODULE_SPEC.name] = MODULE
MODULE_SPEC.loader.exec_module(MODULE)


class VersionSyncStableTagTests(unittest.TestCase):
    """Verify a stable tag can advance without a duplicate replacement failure."""

    old_sha = "0" * 40
    new_sha = "1" * 40

    def create_workspace(self, root: Path) -> None:
        """Create the smallest workspace fixture accepted by VersionSync."""
        ros2cs = root / "third-party" / "ros2cs"
        r2fu = root / "third-party" / "ros2-for-unity"
        ros2cs.mkdir(parents=True)
        r2fu.mkdir(parents=True)

        (ros2cs / "README.md").write_text(
            "https://github.com/JianbinLiu-CFLab/ros2cs.git\n"
            "version: v0.7.0\n"
            "https://github.com/JianbinLiu-CFLab/ros2cs/releases/tag/v0.7.0\n",
            encoding="utf-8",
        )
        (ros2cs / "README-WINDOWS.md").write_text(
            "Latest public maintenance release: v0.7.0\n",
            encoding="utf-8",
        )
        (r2fu / "ros2cs.repos").write_text(
            "repositories:\n"
            "  src/ros2cs:\n"
            "    type: git\n"
            "    version: " + self.old_sha + "\n",
            encoding="utf-8",
        )
        (r2fu / "README.md").write_text(
            "https://github.com/JianbinLiu-CFLab/ros2cs.git\n"
            "version: " + self.old_sha + "\n\n"
            "- Latest source release: [`v0.7.0`]"
            "(https://github.com/JianbinLiu-CFLab/ros2-for-unity/releases/tag/v0.7.0).\n"
            "- Latest packaged Windows artifact: [`v0.7.0`]"
            "(https://github.com/JianbinLiu-CFLab/ros2-for-unity/releases/tag/v0.7.0).\n"
            "- previous: [`v0.6.0-jazzy-win64-preview.1`]"
            "(https://github.com/JianbinLiu-CFLab/ros2-for-unity/releases/tag/"
            "v0.6.0-jazzy-win64-preview.1)\n",
            encoding="utf-8",
        )
        (r2fu / "README-WINDOWS.md").write_text(
            "R2FU: v0.7.0\nros2cs: v0.7.0\nRelease: v0.7.0\n",
            encoding="utf-8",
        )

    def new_sync(self, root: Path, dry_run: bool) -> object:
        """Create the stable-tag synchronization under test."""
        return MODULE.VersionSync(
            workspace_root=root,
            ros2cs_version="v0.8.0",
            r2fu_version="v0.8.0",
            ros2cs_sha=self.new_sha,
            dry_run=dry_run,
        )

    def test_stable_tag_dry_run_plans_changes_without_writing(self) -> None:
        """A stable current tag should not be replaced twice during dry-run."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.create_workspace(root)
            readme = root / "third-party" / "ros2-for-unity" / "README.md"
            original = readme.read_text(encoding="utf-8")

            sync = self.new_sync(root, dry_run=True)

            self.assertEqual(MODULE.EXIT_SUCCESS, sync.run())
            self.assertEqual(original, readme.read_text(encoding="utf-8"))
            self.assertEqual(5, len(sync.changes))

    def test_stable_tag_write_updates_release_references_and_pin(self) -> None:
        """The non-dry-run path should write v0.8.0 and the supplied SHA pin."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.create_workspace(root)

            sync = self.new_sync(root, dry_run=False)

            self.assertEqual(MODULE.EXIT_SUCCESS, sync.run())
            r2fu = root / "third-party" / "ros2-for-unity"
            self.assertIn("v0.8.0", (r2fu / "README.md").read_text(encoding="utf-8"))
            self.assertIn("v0.8.0", (r2fu / "README-WINDOWS.md").read_text(encoding="utf-8"))
            self.assertIn(self.new_sha, (r2fu / "ros2cs.repos").read_text(encoding="utf-8"))
            self.assertEqual(5, len(sync.changes))


class VersionSyncLinkTests(unittest.TestCase):
    """Verify edits never leave a checkout through links that Git can materialize."""

    old_sha = VersionSyncStableTagTests.old_sha
    new_sha = VersionSyncStableTagTests.new_sha
    create_workspace = VersionSyncStableTagTests.create_workspace
    new_sync = VersionSyncStableTagTests.new_sync
    outside_text = '{ "releaseTag": "v0.7.0" }\n'

    def replace_with_link(self, root: Path, create_link) -> Path:
        """Replace ros2cs README-WINDOWS.md with a link to a file outside the checkout."""
        outside = root / "outside.json"
        outside.write_text(self.outside_text, encoding="utf-8")
        readme = root / "third-party" / "ros2cs" / "README-WINDOWS.md"
        readme.unlink()
        create_link(outside, readme)
        return outside

    def assert_rejected(self, root: Path, outside: Path) -> None:
        """The run must fail before writing anything: the outside file and every checkout file stay unchanged."""
        checkouts = root / "third-party"
        before = {path: path.read_bytes() for path in checkouts.rglob("*") if path.is_file()}
        sync = self.new_sync(root, dry_run=False)
        with self.assertRaises(ValueError):
            sync.run()
        self.assertEqual(self.outside_text, outside.read_text(encoding="utf-8"))
        self.assertEqual(before, {path: path.read_bytes() for path in checkouts.rglob("*") if path.is_file()})

    def test_symbolic_link_is_not_followed(self) -> None:
        """A symbolic link at an edited path is rejected."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.create_workspace(root)

            def symlink(target: Path, link: Path) -> None:
                try:
                    link.symlink_to(target)
                except OSError as error:
                    self.skipTest(f"Symbolic links are not available: {error}")

            self.assert_rejected(root, self.replace_with_link(root, symlink))

    def test_hard_link_is_rejected(self) -> None:
        """A hard link at an edited path is rejected."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.create_workspace(root)
            self.assert_rejected(root, self.replace_with_link(root, lambda target, link: link.hardlink_to(target)))

    def test_link_swapped_in_after_the_check_is_not_followed(self) -> None:
        """A file replaced by a link between the check and the open is rejected."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.create_workspace(root)
            outside = root / "outside.json"
            outside.write_text(self.outside_text, encoding="utf-8")
            readme = root / "third-party" / "ros2cs" / "README-WINDOWS.md"
            sync = self.new_sync(root, dry_run=False)
            checked = sync.require_file

            def check_then_swap(path: Path):
                info = checked(path)
                readme.unlink()
                try:
                    readme.symlink_to(outside)
                except OSError as error:
                    self.skipTest(f"Symbolic links are not available: {error}")
                return info

            # Swap between the path check and os.open, so only the handle identity check can catch it.
            sync.require_file = check_then_swap
            with self.assertRaisesRegex(ValueError, "changed while it was opened"):
                sync.open_checked(readme, os.O_RDWR)
            self.assertEqual(self.outside_text, outside.read_text(encoding="utf-8"))

    @unittest.skipUnless(sys.platform == "win32", "Junctions are Windows-only")
    def test_junction_at_the_checkout_root_is_rejected(self) -> None:
        """A checkout root that is itself a junction is rejected."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.create_workspace(root)
            ros2cs = root / "third-party" / "ros2cs"
            elsewhere = root / "elsewhere"
            ros2cs.rename(elsewhere)
            subprocess.run(["cmd", "/c", "mklink", "/J", str(ros2cs), str(elsewhere)], check=True, capture_output=True)
            before = (elsewhere / "README-WINDOWS.md").read_text(encoding="utf-8")

            sync = self.new_sync(root, dry_run=False)

            with self.assertRaises(ValueError):
                sync.run()
            self.assertEqual(before, (elsewhere / "README-WINDOWS.md").read_text(encoding="utf-8"))

    @unittest.skipUnless(sys.platform == "win32", "Junctions are Windows-only")
    def test_junction_above_the_checkouts_is_allowed(self) -> None:
        """Release snapshots reach the checkouts through a third-party junction."""
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source"
            self.create_workspace(source)
            root = Path(directory) / "snapshot"
            root.mkdir()
            subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(root / "third-party"), str(source / "third-party")],
                check=True,
                capture_output=True,
            )

            sync = self.new_sync(root, dry_run=True)

            self.assertEqual(MODULE.EXIT_SUCCESS, sync.run())
            self.assertEqual(5, len(sync.changes))


class VersionSyncWriteTests(unittest.TestCase):
    """Verify a failed write phase leaves every target unchanged."""

    old_sha = VersionSyncStableTagTests.old_sha
    new_sha = VersionSyncStableTagTests.new_sha
    create_workspace = VersionSyncStableTagTests.create_workspace
    new_sync = VersionSyncStableTagTests.new_sync

    def snapshot(self, root: Path) -> dict:
        """Return the bytes of every checkout file."""
        return {path: path.read_bytes() for path in (root / "third-party").rglob("*") if path.is_file()}

    def test_unwritable_last_target_changes_no_file(self) -> None:
        """A target that cannot be opened for writing aborts before the first write."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.create_workspace(root)
            last = root / "third-party" / "ros2-for-unity" / "README-WINDOWS.md"
            before = self.snapshot(root)
            sync = self.new_sync(root, dry_run=False)
            open_checked = sync.open_checked

            # Injected rather than chmod, which does not stop a privileged user from opening the file.
            def deny_writing_last(path: Path, flags: int) -> int:
                if path == last and flags & os.O_RDWR:
                    raise PermissionError("simulated unwritable target")
                return open_checked(path, flags)

            sync.open_checked = deny_writing_last
            with self.assertRaisesRegex(PermissionError, "simulated unwritable target"):
                sync.run()
            self.assertEqual(before, self.snapshot(root))

    def test_failed_write_restores_the_files_already_written(self) -> None:
        """A write that fails partway restores the earlier targets."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.create_workspace(root)
            before = self.snapshot(root)
            replace = MODULE.VersionSync.replace_contents
            calls = []

            def fail_third_write(file, data: bytes) -> None:
                calls.append(data)
                if len(calls) == 3:
                    raise OSError("simulated write failure")
                replace(file, data)

            sync = self.new_sync(root, dry_run=False)
            sync.replace_contents = fail_third_write
            with self.assertRaisesRegex(OSError, "simulated write failure"):
                sync.run()
            self.assertEqual(before, self.snapshot(root))


if __name__ == "__main__":
    unittest.main()
