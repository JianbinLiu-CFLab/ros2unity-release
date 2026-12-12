#!/usr/bin/env python3
# Copyright (c) 2026 Jianbin Liu.
# SPDX-License-Identifier: Apache-2.0
#
# Purpose: Publish release-gated R2FU standalone artifacts.
#
# Modifications by Jianbin Liu:
# - Validates ZIP, checksum, manifest, source provenance, and packaged metadata before upload.
# - Verifies release-critical DLL bytes inside the ZIP against the manifest.
# - Requires the licence, notice and third-party notices inside each ZIP.

"""Publish a provenance-verified Ros2ForUnity GitHub release."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
import pathlib
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from r2fu_zip import (
    MAX_ARCHIVE_BYTES, checked_zip, file_blocks, member_blocks, read_metadata, require_streaming_asset_indexes,
)


DEFAULT_REPOSITORY = "JianbinLiu-CFLab/ros2-for-unity"
DEFAULT_PLATFORM = "windows_x86_64"
REQUIRED_ROS_DISTROS = ("humble", "jazzy", "lyrical")
WSL2_PLATFORM = "ubuntu_wsl2_x86_64"
WINDOWS_LANES = tuple((distro, DEFAULT_PLATFORM) for distro in REQUIRED_ROS_DISTROS)
WSL2_LANE = ("jazzy", WSL2_PLATFORM)
RELEASE_TAG_RE = re.compile(r"^v\d+\.\d+\.\d+(?:-[A-Za-z0-9_.-]+)?$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SOURCE_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
REPOSITORY_RE = re.compile(r"[\w.-]+/[\w.-]+", re.ASCII)
ATTESTATION_NAMESPACE = "ros2unity-release"
ATTESTATION_SIGNER = "r2fu-release-builder"
MAX_SIDECAR_BYTES = 256 * 1024
ARCHIVE_ROOT = "Ros2ForUnity"
R2FU_METADATA_PATH = "metadata_ros2_for_unity.xml"
ROS2CS_METADATA_PATHS = (
    "metadata_ros2cs.xml",
    "Plugins/metadata_ros2cs.xml",
    "Plugins/Windows/x86_64/metadata_ros2cs.xml",
)
RUNTIME_BINARY_HASHES_KEY = "runtimeBinaryHashes"
REQUIRED_RUNTIME_BINARY_HASHES = (
    "Plugins/ros2cs_common.dll",
)
REQUIRED_LEGAL_FILES = (
    f"{ARCHIVE_ROOT}/LICENSE.AL2",
    f"{ARCHIVE_ROOT}/NOTICE",
    f"{ARCHIVE_ROOT}/THIRD_PARTY_NOTICES.md",
)


@dataclass(frozen=True)
class ReleaseArtifact:
    """One verified distro-specific ZIP and the source commits it embeds."""

    ros_distro: str
    zip_path: pathlib.Path
    sha256_path: pathlib.Path
    manifest_path: pathlib.Path
    ros2cs_sha: str
    ros2_for_unity_sha: str


def artifact_paths(
    artifact_root: pathlib.Path, ros_distro: str, platform: str = DEFAULT_PLATFORM
) -> tuple[pathlib.Path, ...]:
    directory = artifact_root / ros_distro / platform
    basename = artifact_basename(ros_distro, platform)
    return tuple(directory / f"{basename}.{extension}" for extension in ("zip", "sha256.txt", "manifest.json"))


def workspace_root() -> pathlib.Path:
    """Return the root of the release workspace containing this script."""
    return pathlib.Path(__file__).resolve().parents[2]


def default_artifact_root() -> pathlib.Path:
    """Return the common parent directory of release ZIPs."""
    return workspace_root() / "artifacts" / "ros2-for-unity"


def artifact_basename(ros_distro: str, platform: str = DEFAULT_PLATFORM) -> str:
    """Return the stable filename stem for one standalone release ZIP."""
    return f"Ros2ForUnity_{ros_distro}_standalone_{platform}"


def ros2cs_metadata_paths(platform: str) -> tuple[str, ...]:
    if platform == WSL2_PLATFORM:
        return (*ROS2CS_METADATA_PATHS[:-1], "Plugins/Linux/x86_64/metadata_ros2cs.xml")
    return ROS2CS_METADATA_PATHS


def sha256_file(path: pathlib.Path) -> str:
    """Calculate the lowercase SHA-256 digest of a packaged ZIP."""
    digest = hashlib.sha256()
    limit = MAX_ARCHIVE_BYTES if path.suffix == ".zip" else MAX_SIDECAR_BYTES
    for chunk in file_blocks(path, limit):
        digest.update(chunk)
    return digest.hexdigest()


def require_text(mapping: dict[str, object], key: str, label: str) -> str:
    """Read one required non-empty string from JSON-derived metadata."""
    value = mapping.get(key)
    if not isinstance(value, str) or not value:
        raise RuntimeError(f"{label} is missing '{key}'.")
    return value


def require_mapping(mapping: dict[str, object], key: str, label: str) -> dict[str, object]:
    """Read one required object from JSON-derived metadata."""
    value = mapping.get(key)
    if not isinstance(value, dict):
        raise RuntimeError(f"{label} is missing {key}.")
    return value


def read_small_file(path: pathlib.Path) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(MAX_SIDECAR_BYTES + 1)
    if len(data) > MAX_SIDECAR_BYTES:
        raise RuntimeError(f"File exceeds the release size limit: {path}")
    return data


def read_sha256_sidecar(path: pathlib.Path) -> str:
    """Read the digest from a standard '<hash>  <filename>' sidecar file."""
    try:
        first_field = read_small_file(path).decode("utf-8").split(maxsplit=1)[0].lower()
    except (OSError, IndexError) as error:
        raise RuntimeError(f"Cannot read SHA256 sidecar '{path}': {error}") from error
    if not SHA256_RE.fullmatch(first_field):
        raise RuntimeError(f"SHA256 sidecar '{path}' does not begin with a valid SHA-256 digest.")
    return first_field


def read_manifest(path: pathlib.Path) -> dict[str, object]:
    """Load an artifact manifest with a clear release-facing error message."""
    try:
        manifest = json.loads(read_small_file(path))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(f"Cannot read manifest '{path}': {error}") from error
    if not isinstance(manifest, dict):
        raise RuntimeError(f"Manifest '{path}' must contain a JSON object.")
    return manifest


def require_runtime_binary_hashes(manifest: dict[str, object], label: str) -> dict[str, str]:
    """Read release-critical staged DLL hashes that must match the packaged ZIP entries."""
    hashes = require_mapping(manifest, RUNTIME_BINARY_HASHES_KEY, label)
    result: dict[str, str] = {}
    for relative_path in REQUIRED_RUNTIME_BINARY_HASHES:
        digest = require_text(hashes, relative_path, label).lower()
        if not SHA256_RE.fullmatch(digest):
            raise RuntimeError(f"{label} has an invalid runtime binary SHA256 for '{relative_path}'.")
        result[relative_path] = digest
    return result


def read_archive_metadata(
    archive: zipfile.ZipFile, members: dict[str, zipfile.ZipInfo], relative_path: str
) -> dict[str, str]:
    """Read one metadata identity from the packaged Unity asset, not its staging tree."""
    archive_path = f"{ARCHIVE_ROOT}/{relative_path}"
    try:
        root = read_metadata(archive, members[archive_path])
    except (KeyError, ET.ParseError) as error:
        raise RuntimeError(f"Release ZIP is missing or has invalid metadata '{archive_path}': {error}") from error
    values = {
        "root": root.tag,
        "rosDistro": (root.findtext("ros2") or "").strip(),
        "sha": (root.findtext("version/sha") or "").strip(),
        "releaseTag": (root.findtext("version/desc") or "").strip(),
    }
    missing = [key for key, value in values.items() if not value]
    if missing:
        raise RuntimeError(
            f"Release ZIP metadata '{archive_path}' is missing required field(s): {', '.join(missing)}."
        )
    return values


def validate_archive_metadata(
    archive: zipfile.ZipFile,
    members: dict[str, zipfile.ZipInfo],
    *,
    ros_distro: str,
    release_tag: str,
    ros2cs_sha: str,
    ros2_for_unity_sha: str,
    platform: str = DEFAULT_PLATFORM,
) -> None:
    """Require all archived metadata copies to match their declared release provenance."""
    checks = [
        ("ros2-for-unity", R2FU_METADATA_PATH, "ros2_for_unity", ros2_for_unity_sha),
        *[("ros2cs", path, "ros2cs", ros2cs_sha) for path in ros2cs_metadata_paths(platform)],
    ]
    errors = []
    for component, relative_path, expected_root, expected_sha in checks:
        try:
            identity = read_archive_metadata(archive, members, relative_path)
        except RuntimeError as error:
            errors.append(str(error))
            continue
        archive_path = f"{ARCHIVE_ROOT}/{relative_path}"
        if identity["root"] != expected_root:
            errors.append(f"{archive_path}: expected root '{expected_root}', found '{identity['root']}'.")
        if identity["rosDistro"] != ros_distro:
            errors.append(f"{archive_path}: expected ROS distro '{ros_distro}', found '{identity['rosDistro']}'.")
        if identity["sha"] != expected_sha:
            errors.append(f"{archive_path}: expected {component} SHA '{expected_sha}', found '{identity['sha']}'.")
        if identity["releaseTag"] != release_tag:
            errors.append(f"{archive_path}: expected release tag '{release_tag}', found '{identity['releaseTag']}'.")

    if errors:
        detail = "\n".join(f"  - {error}" for error in errors)
        raise RuntimeError(f"Release ZIP metadata validation failed:\n{detail}")


def validate_archive_binary_hashes(
    archive: zipfile.ZipFile, members: dict[str, zipfile.ZipInfo], expected_hashes: dict[str, str]
) -> None:
    """Require each release-critical ZIP entry to match the staged DLL hash in its manifest."""
    errors = []
    for relative_path, expected_digest in expected_hashes.items():
        archive_path = f"{ARCHIVE_ROOT}/{relative_path}"
        entry = members.get(archive_path)
        if entry is None:
            errors.append(f"Release ZIP is missing runtime binary '{archive_path}'.")
            continue
        digest = hashlib.sha256()
        for block in member_blocks(archive, entry):
            digest.update(block)
        actual_digest = digest.hexdigest()
        if actual_digest != expected_digest:
            errors.append(f"{archive_path}: expected SHA256 '{expected_digest}', found '{actual_digest}'.")

    if errors:
        detail = "\n".join(f"  - {error}" for error in errors)
        raise RuntimeError(f"Release ZIP runtime binary validation failed:\n{detail}")


def validate_archive_legal_files(members: dict[str, zipfile.ZipInfo]) -> None:
    """Require exactly one non-empty entry for each licence and notice file."""
    errors = []
    for archive_path in REQUIRED_LEGAL_FILES:
        entry = members.get(archive_path)
        if entry is None:
            errors.append(f"Release ZIP is missing '{archive_path}'.")
        elif entry.file_size == 0:
            errors.append(f"Release ZIP entry '{archive_path}' is empty.")

    if errors:
        detail = "\n".join(f"  - {error}" for error in errors)
        raise RuntimeError(f"Release ZIP licence validation failed:\n{detail}")


def validate_release_artifact(
    artifact_root: pathlib.Path,
    ros_distro: str,
    release_tag: str,
    *,
    platform: str = DEFAULT_PLATFORM,
) -> ReleaseArtifact:
    """Validate one ZIP, sidecar, manifest, and embedded metadata before upload."""
    zip_path, sha256_path, manifest_path = artifact_paths(artifact_root, ros_distro, platform)
    missing = [str(path) for path in (zip_path, sha256_path, manifest_path) if not path.is_file()]
    if missing:
        raise RuntimeError("Release artifact is missing required file(s):\n" + "\n".join(f"  - {path}" for path in missing))

    digest = sha256_file(zip_path)
    sidecar_digest = read_sha256_sidecar(sha256_path)
    if sidecar_digest != digest:
        raise RuntimeError(f"SHA256 sidecar mismatch for '{zip_path}': expected '{digest}', found '{sidecar_digest}'.")

    manifest = read_manifest(manifest_path)
    if require_text(manifest, "artifactName", str(manifest_path)) != zip_path.name:
        raise RuntimeError(f"Manifest '{manifest_path}' does not identify '{zip_path.name}'.")
    if require_text(manifest, "rosDistro", str(manifest_path)) != ros_distro:
        raise RuntimeError(f"Manifest '{manifest_path}' does not identify ROS distro '{ros_distro}'.")
    if require_text(manifest, "sha256", str(manifest_path)) != digest:
        raise RuntimeError(f"Manifest '{manifest_path}' SHA256 does not match '{zip_path}'.")
    if platform == WSL2_PLATFORM and require_text(manifest, "platform", str(manifest_path)) != platform:
        raise RuntimeError(f"Manifest '{manifest_path}' does not identify platform '{platform}'.")
    runtime_binary_hashes = require_runtime_binary_hashes(manifest, str(manifest_path))

    release_value = manifest.get("release")
    if not isinstance(release_value, dict):
        raise RuntimeError(f"Manifest '{manifest_path}' is missing release provenance.")
    release = release_value
    if require_text(release, "releaseTag", str(manifest_path)) != release_tag:
        raise RuntimeError(f"Manifest '{manifest_path}' does not identify release tag '{release_tag}'.")
    ros2cs_sha = require_text(release, "ros2csSha", str(manifest_path))
    ros2_for_unity_sha = require_text(release, "ros2ForUnitySha", str(manifest_path))
    if not SOURCE_SHA_RE.fullmatch(ros2cs_sha) or not SOURCE_SHA_RE.fullmatch(ros2_for_unity_sha):
        raise RuntimeError(f"Manifest '{manifest_path}' contains an invalid release source SHA.")
    if require_text(release, "ros2csReposPin", str(manifest_path)) != ros2cs_sha:
        raise RuntimeError(f"Manifest '{manifest_path}' ros2cs pin does not match its ros2cs source SHA.")

    metadata = require_mapping(release, "metadata", str(manifest_path))
    # The rebuild gate stores the per-artifact distro inside metadata provenance.
    if require_text(metadata, "releaseTag", str(manifest_path)) != release_tag:
        raise RuntimeError(f"Manifest '{manifest_path}' metadata provenance has the wrong release tag.")
    if require_text(metadata, "rosDistro", str(manifest_path)) != ros_distro:
        raise RuntimeError(f"Manifest '{manifest_path}' metadata provenance has the wrong ROS distro.")

    try:
        with checked_zip(zip_path) as (archive, members):
            if platform == WSL2_PLATFORM:
                require_streaming_asset_indexes(members)
            validate_archive_metadata(
                archive, members,
                ros_distro=ros_distro,
                release_tag=release_tag,
                ros2cs_sha=ros2cs_sha,
                ros2_for_unity_sha=ros2_for_unity_sha,
                platform=platform,
            )
            validate_archive_binary_hashes(archive, members, runtime_binary_hashes)
            validate_archive_legal_files(members)
    except (OSError, zipfile.BadZipFile) as error:
        raise RuntimeError(f"Cannot read release ZIP '{zip_path}': {error}") from error
    return ReleaseArtifact(ros_distro, zip_path, sha256_path, manifest_path, ros2cs_sha, ros2_for_unity_sha)


def validate_release_artifacts(
    artifact_root: pathlib.Path, release_tag: str, lanes: tuple[tuple[str, str], ...] = WINDOWS_LANES
) -> list[ReleaseArtifact]:
    """Validate the required release set and require one common source pair across it."""
    artifacts = [
        validate_release_artifact(artifact_root, ros_distro, release_tag, platform=platform)
        for ros_distro, platform in lanes
    ]
    ros2cs_shas = {artifact.ros2cs_sha for artifact in artifacts}
    if len(ros2cs_shas) != 1:
        raise RuntimeError("Release artifacts use different ros2cs source SHAs.")
    r2fu_shas = {artifact.ros2_for_unity_sha for artifact in artifacts}
    if len(r2fu_shas) != 1:
        raise RuntimeError("Release artifacts use different ros2-for-unity source SHAs.")
    return artifacts


def snapshot_artifacts(
    source: pathlib.Path, snapshot: pathlib.Path, lanes: tuple[tuple[str, str], ...] = WINDOWS_LANES
) -> dict[str, str]:
    digests = {}
    for distro, platform in lanes:
        for path in artifact_paths(source, distro, platform):
            destination = snapshot / path.relative_to(source)
            destination.parent.mkdir(parents=True, exist_ok=True)
            limit = MAX_ARCHIVE_BYTES if path.suffix == ".zip" else MAX_SIDECAR_BYTES
            digest = hashlib.sha256()
            with destination.open("xb") as output:
                for chunk in file_blocks(path, limit):
                    digest.update(chunk)
                    output.write(chunk)
            digests[path.name] = digest.hexdigest()
    return digests


def verify_attestation(args: argparse.Namespace, snapshot: pathlib.Path) -> dict[str, object]:
    artifact_root = args.artifact_root.resolve()
    allowed_signers = args.allowed_signers.resolve(strict=True)
    if args.allowed_signers.absolute().is_relative_to(artifact_root) or allowed_signers.is_relative_to(artifact_root):
        raise RuntimeError("The trusted allowed-signers file must be outside the artifact root.")
    payload = read_small_file(args.attestation)
    trusted_signers = snapshot / "allowed_signers"
    trusted_signers.write_bytes(read_small_file(allowed_signers))
    signature = snapshot / "attestation.sig"
    signature.write_bytes(read_small_file(args.attestation.with_name(args.attestation.name + ".sig")))
    result = subprocess.run(
        [
            "ssh-keygen", "-Y", "verify", "-f", str(trusted_signers),
            "-I", ATTESTATION_SIGNER, "-n", ATTESTATION_NAMESPACE, "-s", str(signature),
        ],
        input=payload, capture_output=True,
    )
    if result.returncode != 0:
        raise RuntimeError("Release attestation signature verification failed.")
    attestation = json.loads(payload)
    if not isinstance(attestation, dict):
        raise RuntimeError("Release attestation must contain a JSON object.")
    if attestation.get("repository") != args.repo or attestation.get("releaseTag") != args.release_tag:
        raise RuntimeError("Signed attestation does not identify this repository and release tag.")
    return attestation


def release_command(*, repo: str, release_tag: str, artifacts: list[ReleaseArtifact]) -> list[str]:
    """Build the explicit gh command that uploads every verified release asset."""
    notes = "Windows standalone release for ROS 2 Humble, Jazzy, and Lyrical.\n"
    if any(artifact.zip_path.parent.name == WSL2_PLATFORM for artifact in artifacts):
        notes += "Ubuntu x86_64 standalone for Jazzy, built and validated in WSL2.\n"
    notes += "\nThe release assets were verified against a signed build attestation."
    command = [
        "gh",
        "release",
        "create",
        release_tag,
        # Fail instead of creating a new tag if the checked tag disappeared before upload.
        "--verify-tag",
        "--draft",
        "--repo",
        repo,
        "--title",
        f"Ros2ForUnity {release_tag}",
        "--notes",
        notes,
    ]
    if is_prerelease_tag(release_tag):
        command.append("--prerelease")
    for artifact in artifacts:
        command.extend([str(artifact.zip_path), str(artifact.sha256_path), str(artifact.manifest_path)])
    return command


def is_prerelease_tag(release_tag: str) -> bool:
    """Treat suffixed tags such as v1.0.0-rc.1 as prereleases so they never become the latest release."""
    return "-" in release_tag


def ensure_tag_matches_source(repo: str, release_tag: str, ros2_for_unity_sha: str) -> None:
    """Refuse publication when the remote tag does not point at the commit the artifacts were built from."""
    result = subprocess.run(
        ["gh", "api", f"repos/{repo}/commits/refs/tags/{release_tag}", "--jq", ".sha"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        check=False,
    )
    tag_sha = result.stdout.strip()
    if result.returncode != 0 or not SOURCE_SHA_RE.fullmatch(tag_sha):
        raise RuntimeError(f"Cannot resolve remote tag '{release_tag}' in '{repo}'.")
    if tag_sha != ros2_for_unity_sha:
        raise RuntimeError(
            f"Remote tag '{release_tag}' points at {tag_sha}, but the artifacts were built from {ros2_for_unity_sha}."
        )


def ensure_remote_tag_exists(repo: str, release_tag: str) -> None:
    """Refuse publication when GitHub does not already expose the requested release tag."""
    result = subprocess.run(
        ["gh", "api", f"repos/{repo}/git/ref/tags/{release_tag}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"Remote tag '{release_tag}' does not exist in '{repo}'.")


def matching_releases(repo: str, release_tag: str) -> list[dict]:
    result = subprocess.run(
        ["gh", "api", f"repos/{repo}/releases", "--paginate", "--slurp"],
        capture_output=True, check=True,
    )
    return [
        release for page in json.loads(result.stdout) for release in page
        if release["tag_name"] == release_tag
    ]


def ensure_release_absent(repo: str, release_tag: str) -> None:
    """Prevent an accidental overwrite or duplicate release upload."""
    if matching_releases(repo, release_tag):
        raise RuntimeError(f"Release '{release_tag}' already exists in '{repo}'.")


def verify_draft_assets(repo: str, release_tag: str, digests: dict[str, str]) -> int:
    releases = matching_releases(repo, release_tag)
    if len(releases) != 1 or releases[0]["draft"] is not True:
        raise RuntimeError(f"Expected one draft release for '{release_tag}' in '{repo}'.")
    release = releases[0]
    assets = release["assets"]
    uploaded = {asset["name"]: asset.get("digest") for asset in assets if asset["state"] == "uploaded"}
    expected = {name: f"sha256:{digest}" for name, digest in digests.items()}
    if len(assets) != len(expected) or uploaded != expected:
        raise RuntimeError(f"GitHub draft assets do not match the signed attestation for '{release_tag}'.")
    return release["id"]


def parse_args(argv: list[str]) -> argparse.Namespace:
    """Parse publisher arguments without accepting an implicit release version."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-tag", required=True, help="Existing R2FU tag to publish, for example v0.8.0.")
    parser.add_argument("--artifact-root", type=pathlib.Path, default=default_artifact_root())
    parser.add_argument("--repo", default=DEFAULT_REPOSITORY)
    parser.add_argument("--include-jazzy-wsl2", action="store_true", help="Include the gated Jazzy Ubuntu ZIP and sidecars.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Verify the signed release locally without upload.")
    mode.add_argument("--write-attestation", type=pathlib.Path, help="Write an unsigned build attestation on the trusted builder.")
    parser.add_argument("--attestation", type=pathlib.Path, help="Build attestation with a detached .sig file.")
    parser.add_argument("--allowed-signers", type=pathlib.Path, help="Trusted OpenSSH allowed-signers file.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Validate artifacts first, then create one GitHub release with all selected assets."""
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if not RELEASE_TAG_RE.fullmatch(args.release_tag):
        raise SystemExit(f"Invalid --release-tag: {args.release_tag}")
    if not REPOSITORY_RE.fullmatch(args.repo):
        raise SystemExit("--repo must have the form owner/repository.")
    if args.write_attestation:
        if args.attestation or args.allowed_signers:
            raise SystemExit("--write-attestation is a separate build-side operation.")
    elif not args.attestation or not args.allowed_signers:
        raise SystemExit("Publication requires --attestation and --allowed-signers.")

    private_root = pathlib.Path.home().resolve()
    if private_root.is_relative_to(args.artifact_root.resolve()):
        raise RuntimeError("The publisher's private home directory must be outside the artifact root.")
    lanes = (*WINDOWS_LANES, WSL2_LANE) if args.include_jazzy_wsl2 else WINDOWS_LANES
    with tempfile.TemporaryDirectory(dir=private_root, prefix=".r2fu-release-") as directory:
        snapshot = pathlib.Path(directory)
        signed = None if args.write_attestation else verify_attestation(args, snapshot)
        digests = snapshot_artifacts(args.artifact_root, snapshot, lanes)
        if signed is not None and signed.get("assets") != digests:
            raise RuntimeError("Snapshot asset digests do not match the signed attestation.")
        artifacts = validate_release_artifacts(snapshot, args.release_tag, lanes)
        attestation = {
            "repository": args.repo,
            "releaseTag": args.release_tag,
            "ros2csSha": artifacts[0].ros2cs_sha,
            "ros2ForUnitySha": artifacts[0].ros2_for_unity_sha,
            "assets": digests,
        }
        if args.write_attestation:
            with args.write_attestation.open("x", encoding="utf-8", newline="\n") as output:
                json.dump(attestation, output, indent=2)
                output.write("\n")
            return 0
        if signed != attestation:
            raise RuntimeError("Snapshot source provenance does not match the signed attestation.")
        print(f"Signed release artifact gate passed for {args.release_tag}.")
        if args.dry_run:
            return 0

        ensure_remote_tag_exists(args.repo, args.release_tag)
        ensure_tag_matches_source(args.repo, args.release_tag, artifacts[0].ros2_for_unity_sha)
        ensure_release_absent(args.repo, args.release_tag)
        subprocess.run(release_command(repo=args.repo, release_tag=args.release_tag, artifacts=artifacts), check=True)
        draft_id = verify_draft_assets(args.repo, args.release_tag, digests)
        ensure_remote_tag_exists(args.repo, args.release_tag)
        ensure_tag_matches_source(args.repo, args.release_tag, artifacts[0].ros2_for_unity_sha)
        subprocess.run(
            ["gh", "api", f"repos/{args.repo}/releases/{draft_id}", "--method", "PATCH", "-F", "draft=false",
             "--jq", ".html_url"],
            check=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
