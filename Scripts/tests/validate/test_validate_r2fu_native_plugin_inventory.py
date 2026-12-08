from __future__ import annotations

import importlib.util
import hashlib
import json
import pathlib
import tempfile
import unittest
import zipfile


SCRIPT_PATH = pathlib.Path(__file__).resolve().parents[2] / "validate" / "validate_r2fu_native_plugin_inventory.py"
SPEC = importlib.util.spec_from_file_location("validate_r2fu_native_plugin_inventory", SCRIPT_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError(f"Cannot load {SCRIPT_PATH}")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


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
