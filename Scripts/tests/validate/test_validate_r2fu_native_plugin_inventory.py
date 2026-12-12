from __future__ import annotations

import importlib.util
import hashlib
import json
import pathlib
import tempfile
import unittest
from unittest import mock
import zipfile


SCRIPT_PATH = pathlib.Path(__file__).resolve().parents[2] / "validate" / "validate_r2fu_native_plugin_inventory.py"
SPEC = importlib.util.spec_from_file_location("validate_r2fu_native_plugin_inventory", SCRIPT_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError(f"Cannot load {SCRIPT_PATH}")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

import r2fu_zip


class R2FUZipCompatibilityTests(unittest.TestCase):
    def test_reads_zip32_and_zip64_archives_with_comments(self) -> None:
        entries = {"Ros2ForUnity/readme.txt": b"readme", "StreamingAssets/settings.txt": b"settings"}
        with tempfile.TemporaryDirectory() as directory:
            for zip64 in (False, True):
                with self.subTest(zip64=zip64):
                    path = pathlib.Path(directory) / f"zip64-{zip64}.zip"
                    count_limit = 1 if zip64 else zipfile.ZIP_FILECOUNT_LIMIT
                    with mock.patch.object(zipfile, "ZIP_FILECOUNT_LIMIT", count_limit):
                        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                            archive.comment = b"R2FU package comment"
                            for name, content in entries.items():
                                archive.writestr(name, content)
                    self.assertEqual(b"PK\x06\x06" in path.read_bytes(), zip64)
                    with r2fu_zip.checked_zip(path) as (archive, members):
                        contents = {name: b"".join(r2fu_zip.member_blocks(archive, entry))
                                    for name, entry in members.items()}
                    self.assertEqual(contents, entries)

    def test_rejects_index_limits_before_loading_the_zip(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "package.zip"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("Ros2ForUnity/readme.txt", b"readme")
                archive.writestr("Ros2ForUnity/notes.txt", b"notes")

            for limit, value in (("MAX_MEMBERS", 1), ("MAX_CENTRAL_DIRECTORY_BYTES", 64)):
                with self.subTest(limit=limit):
                    with mock.patch.object(r2fu_zip, limit, value), \
                            mock.patch.object(zipfile, "ZipFile", side_effect=AssertionError("ZIP index loaded")):
                        with self.assertRaisesRegex(zipfile.BadZipFile, "ZIP exceeds the central directory limit"):
                            with r2fu_zip.checked_zip(path):
                                self.fail("Expected the ZIP index to be rejected")


class ValidateR2FUNativePluginInventoryTests(unittest.TestCase):
    def write_zip(self, path: pathlib.Path, entries: list[str]) -> None:
        with zipfile.ZipFile(path, "w") as archive:
            for entry in entries:
                archive.writestr("Ros2ForUnity/" + entry, b"dll")

    def test_accepts_distro_inventory_from_s0_zip(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            asset = root / "Ros2ForUnity"
            (asset / "Plugins/Windows/x86_64").mkdir(parents=True)
            entries = [
                "Plugins/Windows/x86_64/rcl.dll",
                "Plugins/Windows/x86_64/libssl-3-x64.dll",
                "Plugins/Windows/x86_64/libcrypto-3-x64.dll",
            ]
            for entry in entries:
                (asset / pathlib.PurePosixPath(entry)).write_bytes(b"dll")
            expected = root / "expected.zip"
            self.write_zip(expected, entries)

            report = MODULE.validate_inventory(
                asset_dir=asset,
                expected_zip=expected,
                expected_sha256=hashlib.sha256(expected.read_bytes()).hexdigest(),
                ros_distro="jazzy",
            )

            self.assertEqual(report["expectedNativeDllCount"], 3)
            self.assertEqual(report["actualNativeDllCount"], 3)
            self.assertEqual(report["unexpected"], [])

    def test_reads_the_baseline_once_for_digest_and_inventory(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            asset = self.make_asset(root, ["rcl.dll"])
            expected = root / "expected.zip"
            self.write_zip(expected, ["Plugins/Windows/x86_64/rcl.dll"])
            digest = hashlib.sha256(expected.read_bytes()).hexdigest()
            reads = []
            open_path = pathlib.Path.open

            def record_open(path, *args, **kwargs):
                if path == expected:
                    reads.append(path)
                return open_path(path, *args, **kwargs)

            with mock.patch.object(pathlib.Path, "open", new=record_open):
                report = MODULE.validate_inventory(
                    asset_dir=asset, expected_zip=expected, expected_sha256=digest, ros_distro="jazzy",
                )
            self.assertEqual(reads, [expected])
            self.assertEqual(report["expectedZip"], str(expected))
            self.assertEqual(report["actualZipSha256"], digest)
            self.assertEqual(report["expectedNativeDllCount"], 1)

    def test_rejects_digest_mismatch_before_reading_the_inventory(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            asset = self.make_asset(root, ["rcl.dll"])
            expected = root / "expected.zip"
            self.write_zip(expected, ["Plugins/Windows/x86_64/rcl.dll"])
            digest = hashlib.sha256(expected.read_bytes()).hexdigest()
            with mock.patch.object(MODULE, "checked_zip", wraps=MODULE.checked_zip) as read_archive:
                with self.assertRaisesRegex(MODULE.InventoryError, "Expected ZIP SHA-256 mismatch") as raised:
                    MODULE.validate_inventory(
                        asset_dir=asset, expected_zip=expected, expected_sha256="0" * 64, ros_distro="jazzy",
                    )
            read_archive.assert_not_called()
            self.assertEqual(raised.exception.report["expectedZip"], str(expected))
            self.assertEqual(raised.exception.report["actualZipSha256"], digest)

    def test_rejects_forbidden_dll_planted_in_humble_asset(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            asset = root / "Ros2ForUnity"
            (asset / "Plugins/Windows/x86_64").mkdir(parents=True)
            expected_entries = [
                "Plugins/Windows/x86_64/rcl.dll",
                "Plugins/Windows/x86_64/libssl-1_1-x64.dll",
                "Plugins/Windows/x86_64/libcrypto-1_1-x64.dll",
            ]
            for entry in expected_entries + ["Plugins/Windows/x86_64/libcrypto-3-x64.dll"]:
                (asset / pathlib.PurePosixPath(entry)).write_bytes(b"dll")
            expected = root / "expected.zip"
            self.write_zip(expected, expected_entries)

            with self.assertRaisesRegex(MODULE.InventoryError, "forbidden"):
                MODULE.validate_inventory(
                    asset_dir=asset,
                    expected_zip=expected,
                    expected_sha256=hashlib.sha256(expected.read_bytes()).hexdigest(),
                    ros_distro="humble",
                )

    def test_main_writes_report_when_inventory_fails(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            asset = root / "Ros2ForUnity"
            (asset / "Plugins/Windows/x86_64").mkdir(parents=True)
            (asset / "Plugins/Windows/x86_64/rcl.dll").write_bytes(b"dll")
            expected = root / "expected.zip"
            self.write_zip(
                expected,
                [
                    "Plugins/Windows/x86_64/rcl.dll",
                    "Plugins/Windows/x86_64/extra.dll",
                ],
            )
            report = root / "reports/inventory.json"

            result = MODULE.main(
                [
                    "--asset-dir",
                    str(asset),
                    "--expected-zip",
                    str(expected),
                    "--expected-sha256",
                    hashlib.sha256(expected.read_bytes()).hexdigest(),
                    "--ros-distro",
                    "jazzy",
                    "--report",
                    str(report),
                ]
            )

            self.assertEqual(result, 1)
            self.assertEqual(json.loads(report.read_text(encoding="utf-8"))["missing"], [
                "Plugins/Windows/x86_64/extra.dll"
            ])

    def test_main_writes_report_when_asset_root_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            expected = root / "expected.zip"
            self.write_zip(expected, ["Plugins/Windows/x86_64/rcl.dll"])
            report = root / "reports/inventory.json"

            result = MODULE.main(
                [
                    "--asset-dir",
                    str(root / "missing"),
                    "--expected-zip",
                    str(expected),
                    "--expected-sha256",
                    hashlib.sha256(expected.read_bytes()).hexdigest(),
                    "--ros-distro",
                    "jazzy",
                    "--report",
                    str(report),
                ]
            )

            self.assertEqual(result, 1)
            self.assertIn("Native plugin directory not found", json.loads(report.read_text(encoding="utf-8"))["error"])

    def make_asset(self, root: pathlib.Path, names: list[str]) -> pathlib.Path:
        asset = root / "Ros2ForUnity"
        (asset / "Plugins/Windows/x86_64").mkdir(parents=True)
        for name in names:
            (asset / "Plugins/Windows/x86_64" / name).write_bytes(b"dll")
        return asset

    def test_main_without_baseline_rejects_forbidden_dll(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            asset = self.make_asset(root, ["rcl.dll", "libssl-1_1-x64.dll", "libcrypto-3-x64.dll"])
            report = root / "inventory.json"

            result = MODULE.main(["--asset-dir", str(asset), "--ros-distro", "humble", "--report", str(report)])

            self.assertEqual(result, 1)
            written = json.loads(report.read_text(encoding="utf-8"))
            self.assertIsNone(written["baseline"])
            self.assertEqual(written["forbidden"], ["Plugins/Windows/x86_64/libcrypto-3-x64.dll"])

    def test_main_without_baseline_accepts_clean_asset(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            asset = self.make_asset(root, ["rcl.dll", "libssl-3-x64.dll", "libcrypto-3-x64.dll"])
            report = root / "inventory.json"

            result = MODULE.main(["--asset-dir", str(asset), "--ros-distro", "jazzy", "--report", str(report)])

            self.assertEqual(result, 0)
            written = json.loads(report.read_text(encoding="utf-8"))
            self.assertIsNone(written["baseline"])
            self.assertEqual(written["actualNativeDllCount"], 3)

    def test_expected_zip_needs_expected_sha256(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            asset = self.make_asset(root, ["rcl.dll"])
            with self.assertRaises(SystemExit):
                MODULE.main(["--asset-dir", str(asset), "--ros-distro", "jazzy",
                             "--expected-zip", str(root / "x.zip"), "--report", str(root / "r.json")])


if __name__ == "__main__":
    unittest.main()
