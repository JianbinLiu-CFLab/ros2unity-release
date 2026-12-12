#!/usr/bin/env python3
# Copyright (c) 2026 Jianbin Liu.
# SPDX-License-Identifier: Apache-2.0
#
# Modifications by Jianbin Liu:
# - Added manifest coverage for release-critical staged DLL hashes.
# - Keeps package-test fixtures below the workspace-owned .build directory.
# - Covers the licence, notice and third-party notices added to the zip, including --r2fu-root.

import importlib.util
import json
import os
import pathlib
import tempfile
import unittest
import zipfile
from unittest import mock


SCRIPT_PATH = pathlib.Path(__file__).resolve().parents[2] / "package" / "package_r2fu_windows_zip.py"
WORKSPACE_BUILD_ROOT = SCRIPT_PATH.resolve().parents[2] / ".build"


def workspace_tempdir() -> tempfile.TemporaryDirectory:
    """Create package fixtures inside the workspace-owned build directory."""
    WORKSPACE_BUILD_ROOT.mkdir(parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(dir=WORKSPACE_BUILD_ROOT)


def write_required_asset_files(asset_dir: pathlib.Path):
    plugin_dir = asset_dir / "Plugins"
    native_dir = plugin_dir / "Windows" / "x86_64"
    native_dir.mkdir(parents=True)
    (asset_dir / "Scripts").mkdir(parents=True)
    for relative in [
        "Plugins/ros2cs_common.dll",
        "Plugins/ros2cs_core.dll",
        "Plugins/Windows/x86_64/rcl.dll",
        "Plugins/Windows/x86_64/rcutils.dll",
        "Plugins/Windows/x86_64/rmw_implementation.dll",
        "Plugins/Windows/x86_64/yaml.dll",
        "Plugins/Windows/x86_64/yaml-cpp.dll",
        "Plugins/Windows/x86_64/spdlog.dll",
        "Plugins/Windows/x86_64/fmt.dll",
        "Plugins/Windows/x86_64/libssl-3-x64.dll",
        "Plugins/Windows/x86_64/libcrypto-3-x64.dll",
    ]:
        (asset_dir / pathlib.PurePosixPath(relative)).write_text(relative, encoding="utf-8")
    (asset_dir / "metadata_ros2cs.xml").write_text("<ros2cs />", encoding="utf-8")
    (asset_dir / "Scripts" / "ROS2ForUnity.cs").write_text("script", encoding="utf-8")


def write_legal_files(ros2_for_unity_root: pathlib.Path):
    ros2_for_unity_root.mkdir(parents=True, exist_ok=True)
    for name in ["LICENSE.AL2", "NOTICE", "THIRD_PARTY_NOTICES.md"]:
        (ros2_for_unity_root / name).write_text("root " + name, encoding="utf-8")


def write_release_metadata(
    asset_dir: pathlib.Path,
    *,
    ros_distro: str,
    ros2cs_sha: str,
    ros2_for_unity_sha: str,
    release_tag: str,
):
    ros2_for_unity = (
        "<ros2_for_unity>"
        f"<ros2>{ros_distro}</ros2>"
        f"<version><sha>{ros2_for_unity_sha}</sha><desc>{release_tag}</desc></version>"
        "</ros2_for_unity>"
    )
    ros2cs = (
        "<ros2cs>"
        f"<ros2>{ros_distro}</ros2>"
        f"<version><sha>{ros2cs_sha}</sha><desc>{release_tag}</desc></version>"
        "</ros2cs>"
    )
    (asset_dir / "metadata_ros2_for_unity.xml").write_text(ros2_for_unity, encoding="utf-8")
    for relative in [
        "metadata_ros2cs.xml",
        "Plugins/metadata_ros2cs.xml",
        "Plugins/Windows/x86_64/metadata_ros2cs.xml",
    ]:
        path = asset_dir / pathlib.PurePosixPath(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(ros2cs, encoding="utf-8")


def load_module():
    spec = importlib.util.spec_from_file_location("package_r2fu_windows_zip", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PackageR2FUWindowsArtifactZipTest(unittest.TestCase):
    def test_package_scan_rejects_a_linked_staging_directory(self):
        module = load_module()
        with workspace_tempdir() as directory:
            root = pathlib.Path(directory)
            asset_dir = root / "Ros2ForUnity"
            resource_dir = asset_dir / "resources"
            resource_dir.mkdir(parents=True)
            alias = asset_dir / "resource-copy"
            if os.name == "nt":
                import _winapi
                _winapi.CreateJunction(str(resource_dir), str(alias))
            else:
                alias.symlink_to(resource_dir, target_is_directory=True)
            with self.assertRaisesRegex(RuntimeError, "Linked package entry"):
                module.iter_package_files(asset_dir)

    def test_rejects_hard_links_before_replacing_existing_outputs(self):
        module = load_module()
        with workspace_tempdir() as directory:
            root = pathlib.Path(directory)
            asset_dir = root / "Ros2ForUnity"
            asset_dir.mkdir()
            original = asset_dir / "file.txt"
            original.write_text("normal staged file", encoding="utf-8")
            os.link(original, asset_dir / "file-copy.txt")
            r2fu_root = root / "r2fu"
            write_legal_files(r2fu_root)
            output = root / "out"
            output.mkdir()
            existing_zip = output / f"{module.DEFAULT_ARTIFACT_BASENAME}.zip"
            existing_zip.write_bytes(b"previous output")
            with self.assertRaisesRegex(RuntimeError, "Hard-linked package entry"):
                module.package_asset(asset_dir=asset_dir, output_dir=output, ros2_for_unity_root=r2fu_root)
            self.assertEqual(existing_zip.read_bytes(), b"previous output")
            self.assertEqual(list(output.iterdir()), [existing_zip])

    def test_rejects_zip_outside_contract_before_replacing_outputs(self):
        module = load_module()
        with workspace_tempdir() as directory:
            root = pathlib.Path(directory)
            asset_dir = root / "Ros2ForUnity"
            write_required_asset_files(asset_dir)
            r2fu_root = root / "r2fu"
            write_legal_files(r2fu_root)
            output = root / "out"
            args = {"asset_dir": asset_dir, "output_dir": output, "ros2_for_unity_root": r2fu_root}
            previous = module.package_asset(**args)
            previous_files = {
                path: path.read_bytes() for path in (previous.zip_path, previous.sha256_path, previous.manifest_path)
            }

            deep_directory = asset_dir.joinpath(*(["d"] * 24))
            deep_directory.mkdir(parents=True)
            (deep_directory / "readme.txt").write_text("staged documentation", encoding="utf-8")
            with self.assertRaisesRegex(zipfile.BadZipFile, "Invalid ZIP member name"):
                module.package_asset(**args)
            self.assertEqual(set(output.iterdir()), set(previous_files))
            for path, expected in previous_files.items():
                self.assertEqual(path.read_bytes(), expected)

    def test_rejects_a_zip_missing_streaming_assets_before_publishing_outputs(self):
        module = load_module()
        with workspace_tempdir() as directory:
            root = pathlib.Path(directory)
            asset_dir = root / "Ros2ForUnity"
            write_required_asset_files(asset_dir)
            for name in module.required_files_for_distro("jazzy"):
                path = (root if name.startswith("StreamingAssets/") else asset_dir) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            r2fu_root = root / "r2fu"
            write_legal_files(r2fu_root)
            output = root / "out"
            args = {
                "asset_dir": asset_dir,
                "output_dir": output,
                "ros2_for_unity_root": r2fu_root,
                "check_required": True,
            }
            previous = module.package_asset(**args)
            previous_files = {
                path: path.read_bytes() for path in (previous.zip_path, previous.sha256_path, previous.manifest_path)
            }

            with mock.patch.object(module, "iter_package_files", return_value=module.iter_asset_files(asset_dir)):
                with self.assertRaisesRegex(RuntimeError, "Required files missing from the Windows ZIP: StreamingAssets/"):
                    module.package_asset(**args)
            self.assertEqual(set(output.iterdir()), set(previous_files))
            for path, expected in previous_files.items():
                self.assertEqual(path.read_bytes(), expected)

    def test_default_paths_are_workspace_relative(self):
        module = load_module()
        workspace_root = SCRIPT_PATH.resolve().parents[2]

        self.assertEqual(
            module.default_asset_dir(),
            workspace_root / "third-party" / "ros2-for-unity" / "install" / "asset" / "Ros2ForUnity",
        )
        self.assertEqual(
            module.default_output_dir(),
            workspace_root / "artifacts" / "ros2-for-unity" / "jazzy" / "windows_x86_64",
        )

    def test_package_asset_writes_zip_sha256_and_manifest(self):
        module = load_module()

        with workspace_tempdir() as temp_dir:
            root = pathlib.Path(temp_dir)
            asset_dir = root / "Ros2ForUnity"
            write_required_asset_files(asset_dir)
            (asset_dir / "NOTICE").write_text("stale asset notice", encoding="utf-8")
            r2fu_root = root / "r2fu"
            write_legal_files(r2fu_root)
            validation_summary = root / "validation-summary.json"
            toolchain = {"vsVersion": "2022", "cl": "cl.exe", "clFileVersion": "14.44.35207.1"}
            validation_summary.write_text(json.dumps({"toolchain": toolchain}), encoding="utf-8-sig")

            output_dir = root / "out"
            result = module.package_asset(
                asset_dir=asset_dir,
                output_dir=output_dir,
                check_required=False,
                validation_summary_path=validation_summary,
                release_provenance={"releaseTag": "v0.8.0"},
                ros2_for_unity_root=r2fu_root,
            )

            self.assertTrue(result.zip_path.exists())
            self.assertTrue(result.sha256_path.exists())
            self.assertTrue(result.manifest_path.exists())

            with zipfile.ZipFile(result.zip_path) as archive:
                self.assertEqual(
                    sorted(archive.namelist()),
                    sorted([
                        "Ros2ForUnity/LICENSE.AL2",
                        "Ros2ForUnity/NOTICE",
                        "Ros2ForUnity/THIRD_PARTY_NOTICES.md",
                        "Ros2ForUnity/Plugins/Windows/x86_64/fmt.dll",
                        "Ros2ForUnity/Plugins/Windows/x86_64/libcrypto-3-x64.dll",
                        "Ros2ForUnity/Plugins/Windows/x86_64/libssl-3-x64.dll",
                        "Ros2ForUnity/Plugins/Windows/x86_64/rcl.dll",
                        "Ros2ForUnity/Plugins/Windows/x86_64/rcutils.dll",
                        "Ros2ForUnity/Plugins/Windows/x86_64/rmw_implementation.dll",
                        "Ros2ForUnity/Plugins/Windows/x86_64/spdlog.dll",
                        "Ros2ForUnity/Plugins/Windows/x86_64/yaml-cpp.dll",
                        "Ros2ForUnity/Plugins/Windows/x86_64/yaml.dll",
                        "Ros2ForUnity/Plugins/ros2cs_common.dll",
                        "Ros2ForUnity/Plugins/ros2cs_core.dll",
                        "Ros2ForUnity/Scripts/ROS2ForUnity.cs",
                        "Ros2ForUnity/metadata_ros2cs.xml",
                    ]),
                )
                self.assertEqual(archive.read("Ros2ForUnity/NOTICE"), b"root NOTICE")

            sha_text = result.sha256_path.read_text(encoding="utf-8").strip()
            self.assertIn(result.zip_path.name, sha_text)
            self.assertIn(result.sha256, sha_text)

            manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["artifactName"], result.zip_path.name)
            self.assertEqual(manifest["assetFileCount"], 14)
            self.assertEqual(manifest["zipEntryCount"], 16)
            self.assertEqual(manifest["managedPluginFileCount"], 2)
            self.assertEqual(manifest["nativePluginFileCount"], 9)
            self.assertEqual(manifest["resourceIndexFileCount"], 0)
            self.assertEqual(manifest["metadataFileCount"], 1)
            self.assertEqual(manifest["sha256"], result.sha256)
            self.assertEqual(
                manifest["runtimeBinaryHashes"]["Plugins/ros2cs_common.dll"],
                module.sha256_file(asset_dir / "Plugins" / "ros2cs_common.dll"),
            )
            self.assertEqual(
                manifest["validation"]["runtimeBinaryHashes"],
                manifest["runtimeBinaryHashes"],
            )
            self.assertEqual(manifest["release"], {"releaseTag": "v0.8.0"})
            self.assertIn("commit", manifest["ros2_for_unity"])
            self.assertIn("dirty", manifest["ros2_for_unity"])
            self.assertIn("commit", manifest["ros2cs"])
            self.assertIn("dirty", manifest["ros2cs"])
            self.assertEqual(manifest["validation"]["summaryPath"], str(validation_summary))
            self.assertEqual(manifest["toolchain"], toolchain)

    def test_required_check_reports_missing_closure_files(self):
        module = load_module()

        with workspace_tempdir() as temp_dir:
            root = pathlib.Path(temp_dir)
            asset_dir = root / "Ros2ForUnity"
            (asset_dir / "Plugins").mkdir(parents=True)

            with self.assertRaisesRegex(RuntimeError, "ros2cs_common.dll"):
                module.package_asset(
                    asset_dir=asset_dir,
                    output_dir=root / "out",
                    check_required=True,
                    backup_existing=False,
                )

    def test_package_asset_requires_the_licence_files(self):
        module = load_module()

        with workspace_tempdir() as temp_dir:
            root = pathlib.Path(temp_dir)
            asset_dir = root / "Ros2ForUnity"
            write_required_asset_files(asset_dir)
            r2fu_root = root / "r2fu"
            write_legal_files(r2fu_root)
            (r2fu_root / "THIRD_PARTY_NOTICES.md").unlink()

            with self.assertRaisesRegex(FileNotFoundError, "THIRD_PARTY_NOTICES.md"):
                module.package_asset(
                    asset_dir=asset_dir,
                    output_dir=root / "out",
                    backup_existing=False,
                    ros2_for_unity_root=r2fu_root,
                )
            self.assertFalse((root / "out" / f"{module.DEFAULT_ARTIFACT_BASENAME}.zip").exists())

    def test_cli_r2fu_root_supplies_the_licence_files(self):
        module = load_module()

        with workspace_tempdir() as temp_dir:
            root = pathlib.Path(temp_dir)
            asset_dir = root / "custom-staging-directory"
            write_required_asset_files(asset_dir)
            r2fu_root = root / "worktree-a"
            write_legal_files(r2fu_root)
            (r2fu_root / "NOTICE").write_text("worktree A notice", encoding="utf-8")

            self.assertEqual(module.main([
                "--asset-dir", str(asset_dir), "--output-dir", str(root / "out"), "--no-backup",
                "--skip-required-check", "--r2fu-root", str(r2fu_root),
            ]), 0)

            with zipfile.ZipFile(root / "out" / f"{module.DEFAULT_ARTIFACT_BASENAME}.zip") as archive:
                self.assertEqual(archive.read("Ros2ForUnity/NOTICE"), b"worktree A notice")

    def test_package_asset_records_explicit_source_roots(self):
        module = load_module()

        with tempfile.TemporaryDirectory(dir=SCRIPT_PATH.resolve().parents[2] / ".build") as temp_dir:
            root = pathlib.Path(temp_dir)
            asset_dir = root / "Ros2ForUnity"
            write_required_asset_files(asset_dir)
            r2fu_root = root / "r2fu-worktree"
            ros2cs_root = root / "ros2cs-worktree"
            write_legal_files(r2fu_root)
            ros2cs_root.mkdir()

            def fake_git_info(path: pathlib.Path):
                return {"root": str(path)}

            try:
                with mock.patch.object(module, "git_info", side_effect=fake_git_info):
                    result = module.package_asset(
                        asset_dir=asset_dir,
                        output_dir=root / "out",
                        check_required=False,
                        backup_existing=False,
                        ros2_for_unity_root=r2fu_root,
                        ros2cs_root=ros2cs_root,
                    )
            except TypeError as error:
                self.fail(f"explicit source roots must be accepted: {error}")

            manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["source"]["ros2ForUnity"]["root"], str(r2fu_root))
            self.assertEqual(manifest["source"]["ros2cs"]["root"], str(ros2cs_root))

    def test_release_metadata_accepts_matching_tag_and_runtime_distro(self):
        module = load_module()

        with workspace_tempdir() as temp_dir:
            asset_dir = pathlib.Path(temp_dir) / "Ros2ForUnity"
            asset_dir.mkdir()
            write_release_metadata(
                asset_dir,
                ros_distro="lyrical",
                ros2cs_sha="a" * 40,
                ros2_for_unity_sha="b" * 40,
                release_tag="v0.8.0",
            )

            provenance = module.validate_release_metadata(
                asset_dir,
                ros_distro="lyrical",
                release_tag="v0.8.0",
                ros2cs_sha="a" * 40,
                ros2_for_unity_sha="b" * 40,
            )

            self.assertEqual(provenance["releaseTag"], "v0.8.0")
            self.assertEqual(provenance["rosDistro"], "lyrical")
            self.assertEqual(len(provenance["ros2csMetadataPaths"]), 3)

    def test_release_metadata_rejects_cross_distro(self):
        module = load_module()

        with workspace_tempdir() as temp_dir:
            asset_dir = pathlib.Path(temp_dir) / "Ros2ForUnity"
            asset_dir.mkdir()
            write_release_metadata(
                asset_dir,
                ros_distro="jazzy",
                ros2cs_sha="a" * 40,
                ros2_for_unity_sha="b" * 40,
                release_tag="v0.8.0",
            )

            with self.assertRaisesRegex(RuntimeError, "expected ROS distro 'lyrical'"):
                module.validate_release_metadata(
                    asset_dir,
                    ros_distro="lyrical",
                    release_tag="v0.8.0",
                    ros2cs_sha="a" * 40,
                    ros2_for_unity_sha="b" * 40,
                )

    def test_release_metadata_rejects_stale_duplicate_copy(self):
        module = load_module()

        with workspace_tempdir() as temp_dir:
            asset_dir = pathlib.Path(temp_dir) / "Ros2ForUnity"
            asset_dir.mkdir()
            write_release_metadata(
                asset_dir,
                ros_distro="lyrical",
                ros2cs_sha="a" * 40,
                ros2_for_unity_sha="b" * 40,
                release_tag="v0.8.0",
            )
            stale_copy = asset_dir / "Plugins" / "metadata_ros2cs.xml"
            stale_copy.write_text(
                "<ros2cs><ros2>lyrical</ros2><version>"
                f"<sha>{'a' * 40}</sha><desc>v0.6.0-jazzy-preview.1-59-gbe0cfe4</desc>"
                "</version></ros2cs>",
                encoding="utf-8",
            )

            with self.assertRaisesRegex(RuntimeError, "expected release tag 'v0.8.0'"):
                module.validate_release_metadata(
                    asset_dir,
                    ros_distro="lyrical",
                    release_tag="v0.8.0",
                    ros2cs_sha="a" * 40,
                    ros2_for_unity_sha="b" * 40,
                )


if __name__ == "__main__":
    unittest.main()
