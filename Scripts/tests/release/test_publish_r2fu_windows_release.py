#!/usr/bin/env python3
# Copyright (c) 2026 Jianbin Liu.
# SPDX-License-Identifier: Apache-2.0
#
# Tests for release artifact provenance validation before GitHub publication.
#
# Modifications by Jianbin Liu:
# - Rejects ZIPs whose release-critical DLL bytes differ from the manifest.
# - Rejects ZIPs without exactly one non-empty licence, notice and third-party notices entry.

"""Regression tests for the R2FU Windows release publisher."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
import warnings
from unittest import mock
import zipfile


SCRIPT_PATH = pathlib.Path(__file__).resolve().parents[2] / "release" / "publish_r2fu_windows_release.py"


def load_module():
    spec = importlib.util.spec_from_file_location("publish_r2fu_windows_release", SCRIPT_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load {SCRIPT_PATH}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def write_metadata(root: str, ros_distro: str, sha: str, release_tag: str) -> str:
    return (
        f"<{root}><ros2>{ros_distro}</ros2><version>"
        f"<sha>{sha}</sha><desc>{release_tag}</desc>"
        f"</version></{root}>"
    )


def write_release_artifact(
    module,
    artifact_root: pathlib.Path,
    *,
    ros_distro: str,
    release_tag: str,
    ros2cs_sha: str,
    ros2_for_unity_sha: str,
    platform: str = "windows_x86_64",
) -> None:
    native_dir = "Linux" if platform == "ubuntu_wsl2_x86_64" else "Windows"
    artifact_name = f"Ros2ForUnity_{ros_distro}_standalone_{platform}.zip"
    output_dir = artifact_root / ros_distro / platform
    output_dir.mkdir(parents=True, exist_ok=True)
    zip_path = output_dir / artifact_name
    r2fu_metadata = write_metadata("ros2_for_unity", ros_distro, ros2_for_unity_sha, release_tag)
    ros2cs_metadata = write_metadata("ros2cs", ros_distro, ros2cs_sha, release_tag)
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr("Ros2ForUnity/metadata_ros2_for_unity.xml", r2fu_metadata)
        archive.writestr("Ros2ForUnity/metadata_ros2cs.xml", ros2cs_metadata)
        archive.writestr("Ros2ForUnity/Plugins/metadata_ros2cs.xml", ros2cs_metadata)
        archive.writestr(f"Ros2ForUnity/Plugins/{native_dir}/x86_64/metadata_ros2cs.xml", ros2cs_metadata)
        archive.writestr("Ros2ForUnity/Plugins/ros2cs_common.dll", b"ros2cs-common-assembly")
        for legal_path in module.REQUIRED_LEGAL_FILES:
            archive.writestr(legal_path, "text of " + legal_path)
        if native_dir == "Linux":
            indexes = "StreamingAssets/Ros2ForUnity/share/ament_index/resource_index"
            archive.writestr(f"{indexes}/packages/rmw_implementation", b"")
            archive.writestr(f"{indexes}/rmw_typesupport/rmw_fastrtps_cpp", b"fastrtps")

    digest = module.sha256_file(zip_path)
    (output_dir / artifact_name.replace(".zip", ".sha256.txt")).write_text(
        f"{digest}  {artifact_name}\n",
        encoding="utf-8",
    )
    manifest = {
        "artifactName": artifact_name,
        "rosDistro": ros_distro,
        "platform": platform,
        "sha256": digest,
        "runtimeBinaryHashes": {
            "Plugins/ros2cs_common.dll": module.hashlib.sha256(b"ros2cs-common-assembly").hexdigest(),
        },
        "release": {
            "releaseTag": release_tag,
            "ros2csSha": ros2cs_sha,
            "ros2ForUnitySha": ros2_for_unity_sha,
            "ros2csReposPin": ros2cs_sha,
            "metadata": {
                "releaseTag": release_tag,
                "rosDistro": ros_distro,
                "ros2ForUnityMetadataPath": "metadata_ros2_for_unity.xml",
                "ros2csMetadataPaths": [
                    "metadata_ros2cs.xml",
                    "Plugins/metadata_ros2cs.xml",
                    f"Plugins/{native_dir}/x86_64/metadata_ros2cs.xml",
                ],
            },
        },
    }
    (output_dir / artifact_name.replace(".zip", ".manifest.json")).write_text(
        json.dumps(manifest),
        encoding="utf-8",
    )


def replace_archive_entry(zip_path: pathlib.Path, archive_path: str, contents: bytes) -> None:
    """Rewrite one ZIP entry without leaving duplicate names behind."""
    temporary_path = zip_path.with_suffix(".replacement.zip")
    with zipfile.ZipFile(zip_path) as source, zipfile.ZipFile(temporary_path, "w") as target:
        for entry in source.infolist():
            target.writestr(entry, contents if entry.filename == archive_path else source.read(entry.filename))
    os.replace(temporary_path, zip_path)


def rewrite_archive(zip_path: pathlib.Path, change) -> None:
    """Rewrite the ZIP through `change(entries)`, a list of (name, bytes) pairs, then refresh sidecar and manifest."""
    with zipfile.ZipFile(zip_path) as source:
        entries = [(entry.filename, source.read(entry.filename)) for entry in source.infolist()]
    entries = change(entries)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with zipfile.ZipFile(zip_path, "w") as target:
            for name, contents in entries:
                target.writestr(name, contents)
    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    zip_path.with_name(zip_path.name.replace(".zip", ".sha256.txt")).write_text(
        f"{digest}  {zip_path.name}\n", encoding="utf-8")
    manifest_path = zip_path.with_name(zip_path.name.replace(".zip", ".manifest.json"))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["sha256"] = digest
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")


class PublishR2FUWindowsReleaseTests(unittest.TestCase):
    """Verify that publication only accepts gated Humble/Jazzy/Lyrical artifacts."""

    release_tag = "v0.8.0"
    ros2cs_sha = "a" * 40
    ros2_for_unity_sha = "b" * 40

    def write_all_artifacts(self, module, artifact_root: pathlib.Path) -> None:
        for ros_distro in module.REQUIRED_ROS_DISTROS:
            write_release_artifact(
                module,
                artifact_root,
                ros_distro=ros_distro,
                release_tag=self.release_tag,
                ros2cs_sha=self.ros2cs_sha,
                ros2_for_unity_sha=self.ros2_for_unity_sha,
            )

    def test_accepts_three_consistent_gated_artifacts(self):
        module = load_module()

        with tempfile.TemporaryDirectory() as directory:
            artifact_root = pathlib.Path(directory)
            self.write_all_artifacts(module, artifact_root)

            artifacts = module.validate_release_artifacts(artifact_root, self.release_tag)

            self.assertEqual([artifact.ros_distro for artifact in artifacts], list(module.REQUIRED_ROS_DISTROS))
            self.assertEqual({artifact.ros2cs_sha for artifact in artifacts}, {self.ros2cs_sha})
            self.assertEqual({artifact.ros2_for_unity_sha for artifact in artifacts}, {self.ros2_for_unity_sha})

    def test_rejects_artifacts_without_release_provenance(self):
        module = load_module()

        with tempfile.TemporaryDirectory() as directory:
            artifact_root = pathlib.Path(directory)
            self.write_all_artifacts(module, artifact_root)
            manifest_path = (
                artifact_root
                / "jazzy"
                / "windows_x86_64"
                / "Ros2ForUnity_jazzy_standalone_windows_x86_64.manifest.json"
            )
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            del manifest["release"]
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            with self.assertRaisesRegex(RuntimeError, "missing release provenance"):
                module.validate_release_artifacts(artifact_root, self.release_tag)

    def test_rejects_cross_distro_source_mix(self):
        module = load_module()

        with tempfile.TemporaryDirectory() as directory:
            artifact_root = pathlib.Path(directory)
            self.write_all_artifacts(module, artifact_root)
            write_release_artifact(
                module,
                artifact_root,
                ros_distro="lyrical",
                release_tag=self.release_tag,
                ros2cs_sha="c" * 40,
                ros2_for_unity_sha=self.ros2_for_unity_sha,
            )

            with self.assertRaisesRegex(RuntimeError, "different ros2cs source SHAs"):
                module.validate_release_artifacts(artifact_root, self.release_tag)

    def test_rejects_archive_with_stale_metadata_tag(self):
        module = load_module()

        with tempfile.TemporaryDirectory() as directory:
            artifact_root = pathlib.Path(directory)
            self.write_all_artifacts(module, artifact_root)
            write_release_artifact(
                module,
                artifact_root,
                ros_distro="jazzy",
                release_tag="v0.6.0-jazzy-preview.1-59-gbe0cfe4",
                ros2cs_sha=self.ros2cs_sha,
                ros2_for_unity_sha=self.ros2_for_unity_sha,
            )
            manifest_path = (
                artifact_root
                / "jazzy"
                / "windows_x86_64"
                / "Ros2ForUnity_jazzy_standalone_windows_x86_64.manifest.json"
            )
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["release"]["releaseTag"] = self.release_tag
            manifest["release"]["metadata"]["releaseTag"] = self.release_tag
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            with self.assertRaisesRegex(RuntimeError, "expected release tag 'v0.8.0'"):
                module.validate_release_artifacts(artifact_root, self.release_tag)

    def test_rejects_archive_with_stale_ros2cs_common_dll(self):
        module = load_module()

        with tempfile.TemporaryDirectory() as directory:
            artifact_root = pathlib.Path(directory)
            self.write_all_artifacts(module, artifact_root)
            output_dir = artifact_root / "jazzy" / "windows_x86_64"
            zip_path = output_dir / "Ros2ForUnity_jazzy_standalone_windows_x86_64.zip"
            replace_archive_entry(
                zip_path,
                "Ros2ForUnity/Plugins/ros2cs_common.dll",
                b"stale-ros2cs-common-assembly",
            )
            digest = module.sha256_file(zip_path)
            (output_dir / "Ros2ForUnity_jazzy_standalone_windows_x86_64.sha256.txt").write_text(
                f"{digest}  {zip_path.name}\n",
                encoding="utf-8",
            )
            manifest_path = output_dir / "Ros2ForUnity_jazzy_standalone_windows_x86_64.manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["sha256"] = digest
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            with self.assertRaisesRegex(RuntimeError, "runtime binary validation failed"):
                module.validate_release_artifacts(artifact_root, self.release_tag)

    def jazzy_zip(self, artifact_root: pathlib.Path) -> pathlib.Path:
        return artifact_root / "jazzy" / "windows_x86_64" / "Ros2ForUnity_jazzy_standalone_windows_x86_64.zip"

    def test_rejects_archive_without_each_licence_file(self):
        module = load_module()

        for legal_path in module.REQUIRED_LEGAL_FILES:
            with self.subTest(legal_path), tempfile.TemporaryDirectory() as directory:
                artifact_root = pathlib.Path(directory)
                self.write_all_artifacts(module, artifact_root)
                rewrite_archive(self.jazzy_zip(artifact_root),
                                lambda entries: [entry for entry in entries if entry[0] != legal_path])

                with self.assertRaisesRegex(RuntimeError, f"licence validation failed(.|\n)*missing '{legal_path}'"):
                    module.validate_release_artifacts(artifact_root, self.release_tag)

    def test_rejects_archive_with_empty_notice(self):
        module = load_module()

        with tempfile.TemporaryDirectory() as directory:
            artifact_root = pathlib.Path(directory)
            self.write_all_artifacts(module, artifact_root)
            rewrite_archive(self.jazzy_zip(artifact_root), lambda entries: [
                (name, b"" if name == "Ros2ForUnity/NOTICE" else contents) for name, contents in entries])

            with self.assertRaisesRegex(RuntimeError, "'Ros2ForUnity/NOTICE' is empty"):
                module.validate_release_artifacts(artifact_root, self.release_tag)

    def test_rejects_archive_with_duplicate_notice(self):
        module = load_module()

        with tempfile.TemporaryDirectory() as directory:
            artifact_root = pathlib.Path(directory)
            self.write_all_artifacts(module, artifact_root)
            rewrite_archive(self.jazzy_zip(artifact_root),
                            lambda entries: entries + [("Ros2ForUnity/NOTICE", b"stale asset notice")])

            with self.assertRaisesRegex(RuntimeError, "ZIP path collision.*Ros2ForUnity/NOTICE"):
                module.validate_release_artifacts(artifact_root, self.release_tag)

    def test_rejects_inconsistent_directory_spelling(self):
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            artifact_root = pathlib.Path(directory)
            self.write_all_artifacts(module, artifact_root)
            rewrite_archive(self.jazzy_zip(artifact_root), lambda entries: entries + [
                ("Ros2ForUnity/Docs/Readme.txt", b"readme"),
                ("Ros2ForUnity/docs/Notes.txt", b"notes"),
            ])
            with self.assertRaisesRegex(RuntimeError, "ZIP path collision"):
                module.validate_release_artifacts(artifact_root, self.release_tag)

    def test_publication_requires_signed_attestation(self):
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            artifact_root = pathlib.Path(directory)
            self.write_all_artifacts(module, artifact_root)
            with mock.patch.object(module, "ensure_remote_tag_exists", autospec=True) as remote_tag, \
                    mock.patch.object(module.subprocess, "run", autospec=True):
                with self.assertRaisesRegex(SystemExit, "requires --attestation"):
                    module.main(["--artifact-root", directory, "--release-tag", self.release_tag])
                remote_tag.assert_not_called()

    def write_signed_release(self, module, root: pathlib.Path):
        artifacts = root / "artifacts"
        self.write_all_artifacts(module, artifacts)
        attestation = root / "release.json"
        args = ["--artifact-root", str(artifacts), "--release-tag", self.release_tag, "--repo", "owner/repo"]
        with mock.patch.object(module.subprocess, "run", side_effect=AssertionError("Expected local attestation")):
            self.assertEqual(module.main([*args, "--write-attestation", str(attestation)]), 0)

        key = root / "builder"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
        subprocess.run([
            "ssh-keygen", "-Y", "sign", "-f", str(key), "-n", "ros2unity-release", str(attestation)
        ], check=True, capture_output=True)
        signers = root / "allowed_signers"
        signers.write_text("r2fu-release-builder " + key.with_suffix(".pub").read_text(encoding="utf-8"),
                           encoding="utf-8")
        return artifacts, attestation, [*args, "--attestation", str(attestation), "--allowed-signers", str(signers)]

    @unittest.skipUnless(
        os.name == "nt" and all(shutil.which(tool) for tool in ("pwsh", "ssh-keygen", "git")),
        "Windows, PowerShell, OpenSSH and Git are required to test signer setup",
    )
    def test_signer_initializes_in_legacy_argument_mode(self):
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            workspace = root / "release builder"
            subprocess.run(["git", "init", "-q", str(workspace)], check=True, capture_output=True)

            artifacts = root / "artifacts"
            self.write_all_artifacts(module, artifacts)
            write_release_artifact(
                module, artifacts, ros_distro="jazzy", platform="ubuntu_wsl2_x86_64",
                release_tag=self.release_tag, ros2cs_sha=self.ros2cs_sha,
                ros2_for_unity_sha=self.ros2_for_unity_sha,
            )
            attestation = root / "release attestation.json"
            args = [
                "--artifact-root", str(artifacts), "--release-tag", self.release_tag,
                "--repo", "owner/repo", "--include-jazzy-wsl2",
            ]
            self.assertEqual(module.main([*args, "--write-attestation", str(attestation)]), 0)

            launcher = root / "run signer.ps1"
            launcher.write_text(
                "param($Signer, $Workspace, $Attestation)\n"
                "$PSNativeCommandArgumentPassing = 'Legacy'\n"
                "$PSNativeCommandUseErrorActionPreference = $false\n"
                "& $Signer -WorkspaceRoot $Workspace -Attestation $Attestation\n",
                encoding="utf-8",
            )
            launcher_args = [
                "pwsh", "-NoProfile", "-NonInteractive", "-File", str(launcher),
                str(SCRIPT_PATH.with_name("Initialize-R2fuReleaseSigner.ps1")),
            ]
            capture = dict(capture_output=True, encoding="utf-8", errors="replace", timeout=45)
            nested = workspace / "nested"
            nested.mkdir()
            rejected = subprocess.run([*launcher_args, str(nested), str(attestation)], **capture)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn("Use the release repository root as WorkspaceRoot", rejected.stderr)

            command = [*launcher_args, str(workspace), str(attestation)]
            rejected = subprocess.run(command, **capture)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn("OpenSSH/release-builder-key must be ignored by Git", rejected.stderr)
            self.assertFalse((workspace / "OpenSSH").exists())

            (workspace / ".gitignore").write_text("/OpenSSH/*\n", encoding="utf-8")
            completed = subprocess.run(command, **capture)
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            signers = workspace / "OpenSSH" / "allowed_signers"
            self.assertEqual(module.main([
                *args, "--attestation", str(attestation), "--allowed-signers", str(signers), "--dry-run",
            ]), 0)

    @unittest.skipUnless(shutil.which("ssh-keygen"), "OpenSSH is required to test signing")
    def test_attestation_covers_the_zip_and_its_sidecars(self):
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            artifacts, _, signed_args = self.write_signed_release(module, pathlib.Path(directory))
            dry_run = [*signed_args, "--dry-run"]
            self.assertEqual(module.main(dry_run), 0)

            manifest = self.jazzy_zip(artifacts).with_suffix(".manifest.json")
            with manifest.open("a", encoding="utf-8") as output:
                output.write("\n")
            with self.assertRaisesRegex(RuntimeError, "asset digests do not match"):
                module.main(dry_run)

    @unittest.skipUnless(shutil.which("ssh-keygen"), "OpenSSH is required to test signing")
    def test_publication_requires_success_at_each_remote_step(self):
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            artifacts, attestation, args = self.write_signed_release(module, pathlib.Path(directory))
            digests = json.loads(attestation.read_bytes())["assets"]
            assets = [
                {"name": name, "state": "uploaded", "digest": f"sha256:{digest}"} for name, digest in digests.items()
            ]
            draft = {"id": 71, "tag_name": self.release_tag, "draft": True, "assets": assets}
            bad_draft = {**draft, "assets": [{**assets[0], "digest": "sha256:" + "0" * 64}, *assets[1:]]}
            tag_ref = ["gh", "api", f"repos/owner/repo/git/ref/tags/{self.release_tag}"]
            tag_commit = ["gh", "api", f"repos/owner/repo/commits/refs/tags/{self.release_tag}", "--jq", ".sha"]
            list_releases = ["gh", "api", "repos/owner/repo/releases", "--paginate", "--slurp"]
            workflow = {
                "initial tag": (tag_ref, b""),
                "initial source": (tag_commit, self.ros2_for_unity_sha),
                "release absence": (list_releases, b"[[]]"),
                "draft upload": (["gh", "release", "create", self.release_tag], b""),
                "asset verification": (list_releases, json.dumps([[draft]]).encode("utf-8")),
                "final tag": (tag_ref, b""),
                "final source": (tag_commit, self.ros2_for_unity_sha),
                "publication": (["gh", "api", "repos/owner/repo/releases/71", "--method", "PATCH",
                                 "-F", "draft=false"], b""),
            }
            cases = [
                (None, 0, b"", None, ""),
                ("draft upload", 1, b"", subprocess.CalledProcessError, "non-zero exit status 1"),
                ("asset verification", 0, json.dumps([[bad_draft]]).encode("utf-8"),
                 RuntimeError, "GitHub draft assets do not match"),
                ("final source", 0, "c" * 40, RuntimeError, "points at"),
                ("publication", 1, b"", subprocess.CalledProcessError, "non-zero exit status 1"),
            ]
            steps = list(workflow)
            run_process = subprocess.run
            for failed_step, status, failure_output, exception, message in cases:
                with self.subTest(failed_step=failed_step):
                    calls = []

                    def run(command, **kwargs):
                        if command[:3] == ["ssh-keygen", "-Y", "verify"]:
                            return run_process(command, **kwargs)
                        self.assertLess(len(calls), len(steps), command)
                        step = steps[len(calls)]
                        prefix, stdout = workflow[step]
                        self.assertEqual(command[:len(prefix)], prefix)
                        calls.append(step)
                        if step == "draft upload":
                            self.assertIn("--draft", command)
                            self.assertIn("--verify-tag", command)
                            paths = [pathlib.Path(arg) for arg in command if pathlib.Path(arg).name in digests]
                            self.assertEqual(len(paths), len(digests))
                            self.assertTrue(all(not path.is_relative_to(artifacts) for path in paths))
                            self.assertEqual({path.name: module.sha256_file(path) for path in paths}, digests)
                        result = subprocess.CompletedProcess(
                            command,
                            status if step == failed_step else 0,
                            failure_output if step == failed_step else stdout,
                        )
                        if kwargs.get("check"):
                            result.check_returncode()
                        return result

                    with mock.patch.object(module.subprocess, "run", side_effect=run):
                        if exception is None:
                            self.assertEqual(module.main(args), 0)
                            self.assertEqual(calls, steps)
                        else:
                            with self.assertRaisesRegex(exception, message):
                                module.main(args)
                            self.assertEqual(calls, steps[:steps.index(failed_step) + 1])

    def test_draft_asset_gate_checks_github_digests(self):
        module = load_module()
        digest = "a" * 64
        expected = {"artifact.zip": digest}
        asset = {"name": "artifact.zip", "state": "uploaded", "digest": f"sha256:{digest}"}
        release = {"id": 31, "draft": True, "assets": [asset]}
        with mock.patch.object(module, "matching_releases", return_value=[release]):
            self.assertEqual(module.verify_draft_assets("owner/repo", self.release_tag, expected), 31)
            asset["digest"] = None
            with self.assertRaisesRegex(RuntimeError, "GitHub draft assets do not match"):
                module.verify_draft_assets("owner/repo", self.release_tag, expected)

    def test_archive_member_limit_is_checked_before_reading_metadata(self):
        module = load_module()
        import r2fu_zip
        with tempfile.TemporaryDirectory() as directory:
            artifact_root = pathlib.Path(directory)
            self.write_all_artifacts(module, artifact_root)
            with mock.patch.object(r2fu_zip, "MAX_MEMBER_BYTES", 16):
                with self.assertRaisesRegex(RuntimeError, "ZIP exceeds the decompression limits"):
                    module.validate_release_artifacts(artifact_root, self.release_tag)

    def test_release_command_uploads_zip_checksums_and_manifests(self):
        module = load_module()

        with tempfile.TemporaryDirectory() as directory:
            artifact_root = pathlib.Path(directory)
            self.write_all_artifacts(module, artifact_root)
            artifacts = module.validate_release_artifacts(artifact_root, self.release_tag)

            command = module.release_command(
                repo="JianbinLiu-CFLab/ros2-for-unity",
                release_tag=self.release_tag,
                artifacts=artifacts,
            )

            self.assertEqual(command[:3], ["gh", "release", "create"])
            self.assertIn("--verify-tag", command)
            self.assertIn("--draft", command)
            self.assertIn(self.release_tag, command)
            self.assertEqual(sum(path.endswith(".zip") for path in command), 3)
            self.assertEqual(sum(path.endswith(".sha256.txt") for path in command), 3)
            self.assertEqual(sum(path.endswith(".manifest.json") for path in command), 3)
            self.assertEqual("--prerelease" in command, module.is_prerelease_tag(self.release_tag))

    def test_wsl2_release_rejects_missing_streaming_assets_despite_matching_hashes(self):
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            artifact_root = pathlib.Path(directory)
            platform = "ubuntu_wsl2_x86_64"
            write_release_artifact(
                module, artifact_root, ros_distro="jazzy", platform=platform,
                release_tag=self.release_tag, ros2cs_sha=self.ros2cs_sha,
                ros2_for_unity_sha=self.ros2_for_unity_sha,
            )
            zip_path, _, _ = module.artifact_paths(artifact_root, "jazzy", platform)
            rewrite_archive(zip_path, lambda entries: [
                (name, data) for name, data in entries if not name.startswith("StreamingAssets/")
            ])

            with self.assertRaisesRegex(RuntimeError, "StreamingAssets resource index"):
                module.validate_release_artifact(artifact_root, "jazzy", self.release_tag, platform=platform)

    def test_wsl2_attestation_and_upload_include_twelve_assets(self):
        module = load_module()
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            artifact_root = root / "assets"
            source = {"ros2cs_sha": "a" * 40, "ros2_for_unity_sha": "b" * 40}
            for ros_distro in ("humble", "jazzy", "lyrical"):
                write_release_artifact(
                    module, artifact_root, ros_distro=ros_distro, release_tag=self.release_tag, **source
                )
            write_release_artifact(
                module, artifact_root, ros_distro="jazzy", platform="ubuntu_wsl2_x86_64",
                release_tag=self.release_tag, **source,
            )
            attestation_path = root / "attestation.json"
            self.assertEqual(module.main([
                "--include-jazzy-wsl2", "--release-tag", self.release_tag,
                "--artifact-root", str(artifact_root), "--write-attestation", str(attestation_path),
            ]), 0)
            digests = json.loads(attestation_path.read_text(encoding="utf-8"))["assets"]
            all_paths = [path for path in artifact_root.glob("*/*/*") if path.is_file()]
            self.assertEqual(len(digests), 12)
            self.assertEqual(digests, {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in all_paths})

            lanes = (*module.WINDOWS_LANES, module.WSL2_LANE)
            artifacts = module.validate_release_artifacts(artifact_root, self.release_tag, lanes)
            command = module.release_command(repo=module.DEFAULT_REPOSITORY, release_tag=self.release_tag, artifacts=artifacts)
            self.assertCountEqual(command[-12:], list(map(str, all_paths)))
            write_release_artifact(
                module, artifact_root, ros_distro="jazzy", platform="ubuntu_wsl2_x86_64",
                release_tag=self.release_tag, ros2cs_sha="c" * 40, ros2_for_unity_sha="b" * 40,
            )
            with self.assertRaisesRegex(RuntimeError, "different ros2cs source SHAs"):
                module.validate_release_artifacts(artifact_root, self.release_tag, lanes)

    def test_suffixed_tags_are_prereleases(self):
        module = load_module()

        self.assertTrue(module.is_prerelease_tag("v1.0.0-rc.1"))
        self.assertFalse(module.is_prerelease_tag("v1.0.0"))

    def test_rejects_tag_that_points_at_another_commit(self):
        module = load_module()
        built_sha = "a" * 40

        def fake_run(stdout_sha):
            return mock.Mock(returncode=0, stdout=stdout_sha + "\n")

        with mock.patch.object(module.subprocess, "run", return_value=fake_run(built_sha)) as run:
            module.ensure_tag_matches_source("owner/repo", "v1.0.0-rc.1", built_sha)
        self.assertEqual(run.call_args.args[0][:3], ["gh", "api", "repos/owner/repo/commits/refs/tags/v1.0.0-rc.1"])

        with mock.patch.object(module.subprocess, "run", return_value=fake_run("b" * 40)):
            with self.assertRaisesRegex(RuntimeError, "points at"):
                module.ensure_tag_matches_source("owner/repo", "v1.0.0-rc.1", built_sha)


if __name__ == "__main__":
    unittest.main()
