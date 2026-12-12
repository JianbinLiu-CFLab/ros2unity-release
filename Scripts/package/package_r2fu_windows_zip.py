#!/usr/bin/env python3
# Copyright (c) 2026 Jianbin Liu.
# SPDX-License-Identifier: Apache-2.0
#
# Modifications by Jianbin Liu:
# - Added opt-in release metadata provenance validation.
# - Records release-critical staged DLL hashes in the artifact manifest.
# - Records isolated worktree source roots when a parallel release matrix supplies them.
# - Adds the ROS2 For Unity licence, notice and third-party notices to the zip.
# - --r2fu-root selects the checkout that supplies them for standalone CLI runs.

"""Package the staged Ros2ForUnity Windows asset as a release zip."""

from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager
import datetime as dt
import hashlib
import json
import os
import pathlib
import shutil
import stat
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from r2fu_zip import ASSET_ROOT, checked_zip

if os.name == "nt":
    import ctypes
    from ctypes import wintypes
    import msvcrt

    final_path_by_handle = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
    final_path_by_handle.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
    final_path_by_handle.restype = wintypes.DWORD


DEFAULT_ARTIFACT_BASENAME = "Ros2ForUnity_jazzy_standalone_windows_x86_64"
DEFAULT_ROS_DISTRO = "jazzy"
DEFAULT_PLATFORM = "windows_x86_64"
PACKAGE_KIND = "standalone_unity_asset_zip"
# Taken from the ROS2 For Unity checkout root, as create_unity_package does for unitypackages.
LEGAL_FILES = ("LICENSE.AL2", "NOTICE", "THIRD_PARTY_NOTICES.md")
# A release zip carries one R2FU identity file and three deployed ros2cs copies.
ROS2_FOR_UNITY_METADATA_PATH = pathlib.PurePosixPath("metadata_ros2_for_unity.xml")
ROS2CS_METADATA_PATHS = [
    pathlib.PurePosixPath("metadata_ros2cs.xml"),
    pathlib.PurePosixPath("Plugins/metadata_ros2cs.xml"),
    pathlib.PurePosixPath("Plugins/Windows/x86_64/metadata_ros2cs.xml"),
]

COMMON_REQUIRED_FILES = [
    "Plugins/ros2cs_common.dll",
    "Plugins/ros2cs_core.dll",
    "Plugins/composition_interfaces_assembly.dll",
    "Plugins/lifecycle_msgs_assembly.dll",
    "Plugins/statistics_msgs_assembly.dll",
    "Plugins/stereo_msgs_assembly.dll",
    "Plugins/Windows/x86_64/static_transform_broadcaster_node.dll",
    "Plugins/Windows/x86_64/tf2.dll",
    "Plugins/Windows/x86_64/tf2_ros.dll",
    "Plugins/Windows/x86_64/metadata_ros2cs.xml",
    "Plugins/Windows/x86_64/class_loader.dll",
    "Plugins/Windows/x86_64/rcl.dll",
    "Plugins/Windows/x86_64/rcutils.dll",
    "Plugins/Windows/x86_64/rmw_implementation.dll",
    "Plugins/Windows/x86_64/yaml.dll",
    "Plugins/Windows/x86_64/yaml-cpp.dll",
    "Plugins/Windows/x86_64/spdlog.dll",
    "Plugins/Windows/x86_64/share/ament_index/resource_index/packages/rmw_implementation",
    "Plugins/Windows/x86_64/share/ament_index/resource_index/rmw_typesupport/rmw_fastrtps_cpp",
    "StreamingAssets/Ros2ForUnity/share/ament_index/resource_index/packages/rmw_implementation",
    "StreamingAssets/Ros2ForUnity/share/ament_index/resource_index/rmw_typesupport/rmw_fastrtps_cpp",
]

# Managed ros2cs assemblies are copied into the Unity asset tree. Record the common
# assembly's bytes so release publication can prove the ZIP contains that exact staged DLL.
RUNTIME_BINARY_IDENTITY_PATHS = (
    "Plugins/ros2cs_common.dll",
)
JAZZY_REQUIRED_FILES = [
    "Plugins/Windows/x86_64/fmt.dll",
    "Plugins/Windows/x86_64/fastrtps-2.14.dll",
    "Plugins/Windows/x86_64/libssl-3-x64.dll",
    "Plugins/Windows/x86_64/libcrypto-3-x64.dll",
    "Plugins/Windows/x86_64/rcl_logging_spdlog.dll",
    "Plugins/type_description_interfaces_assembly.dll",
]
HUMBLE_REQUIRED_FILES = [
    "Plugins/actionlib_msgs_assembly.dll",
    "Plugins/Windows/x86_64/fastrtps-2.6.dll",
    "Plugins/Windows/x86_64/libssl-1_1-x64.dll",
    "Plugins/Windows/x86_64/libcrypto-1_1-x64.dll",
    "Plugins/Windows/x86_64/rcl_logging_spdlog.dll",
]
LYRICAL_REQUIRED_FILES = [
    "Plugins/Windows/x86_64/fmt.dll",
    "Plugins/Windows/x86_64/fastdds-3.6.dll",
    "Plugins/Windows/x86_64/libssl-3-x64.dll",
    "Plugins/Windows/x86_64/libcrypto-3-x64.dll",
    "Plugins/Windows/x86_64/rcl_logging_implementation.dll",
    "Plugins/Windows/x86_64/rosidl_buffer_backend_registry.dll",
    "Plugins/Windows/x86_64/rosidl_dynamic_typesupport_fastrtps.dll",
    "Plugins/type_description_interfaces_assembly.dll",
    "Plugins/Windows/x86_64/share/ament_index/resource_index/packages/rosidl_buffer_backend",
    "Plugins/Windows/x86_64/share/ament_index/resource_index/packages/rosidl_dynamic_typesupport_fastrtps",
    "StreamingAssets/Ros2ForUnity/share/ament_index/resource_index/packages/rosidl_buffer_backend",
    "StreamingAssets/Ros2ForUnity/share/ament_index/resource_index/packages/rosidl_dynamic_typesupport_fastrtps",
    # rmw_zenoh_cpp runtime (Lyrical only). FastRTPS stays the default RMW; zenoh is purely
    # additive and selectable at init via RMW_IMPLEMENTATION=rmw_zenoh_cpp. The two DLLs come
    # from the ros2cs standalone deploy; the rmw_typesupport ament entry must be present for the
    # rmw_implementation shim to discover zenoh at runtime. If the build fails on the ament
    # entries, the ros2-for-unity asset share-tree copy must be extended to include rmw_zenoh_cpp.
    "Plugins/Windows/x86_64/rmw_zenoh_cpp.dll",
    "Plugins/Windows/x86_64/zenohc.dll",
    "Plugins/Windows/x86_64/share/ament_index/resource_index/rmw_typesupport/rmw_zenoh_cpp",
    "StreamingAssets/Ros2ForUnity/share/ament_index/resource_index/rmw_typesupport/rmw_zenoh_cpp",
    "Plugins/Windows/x86_64/share/rmw_zenoh_cpp/config/DEFAULT_RMW_ZENOH_SESSION_CONFIG.json5",
    "Plugins/Windows/x86_64/share/rmw_zenoh_cpp/config/DEFAULT_RMW_ZENOH_ROUTER_CONFIG.json5",
    "StreamingAssets/Ros2ForUnity/share/rmw_zenoh_cpp/config/DEFAULT_RMW_ZENOH_SESSION_CONFIG.json5",
    "StreamingAssets/Ros2ForUnity/share/rmw_zenoh_cpp/config/DEFAULT_RMW_ZENOH_ROUTER_CONFIG.json5",
]


class PackageResult:
    def __init__(self, zip_path: pathlib.Path, sha256_path: pathlib.Path, manifest_path: pathlib.Path, sha256: str):
        self.zip_path = zip_path
        self.sha256_path = sha256_path
        self.manifest_path = manifest_path
        self.sha256 = sha256


def workspace_root() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parents[2]


def source_repo(name: str) -> pathlib.Path:
    root = workspace_root()
    third_party = root / "third-party" / name
    if third_party.exists():
        return third_party
    return root / name


def default_asset_dir() -> pathlib.Path:
    return source_repo("ros2-for-unity") / "install" / "asset" / "Ros2ForUnity"


def default_output_dir() -> pathlib.Path:
    return workspace_root() / "artifacts" / "ros2-for-unity" / DEFAULT_ROS_DISTRO / DEFAULT_PLATFORM


def run_git(repo: pathlib.Path, *args: str) -> str | None:
    if not repo.exists():
        return None
    try:
        completed = subprocess.run(
            ["git", "-C", str(repo), *args],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return completed.stdout.strip()


def git_info(repo: pathlib.Path) -> dict[str, str | None]:
    status_short = run_git(repo, "status", "--short")
    return {
        "branch": run_git(repo, "branch", "--show-current"),
        "commit": run_git(repo, "rev-parse", "HEAD"),
        "statusShort": status_short,
        "dirty": bool(status_short),
    }


def iter_package_files(asset_dir: pathlib.Path) -> list[pathlib.Path]:
    files = iter_asset_files(asset_dir)
    streaming_assets = asset_dir.parent / "StreamingAssets"
    try:
        streaming_assets.lstat()
    except FileNotFoundError:
        return files
    return files + iter_asset_files(streaming_assets)


def iter_asset_files(asset_dir: pathlib.Path) -> list[pathlib.Path]:
    files = []
    directories = [asset_dir]
    while directories:
        directory = directories.pop()
        if not stat.S_ISDIR(package_entry_status(directory).st_mode):
            raise RuntimeError(f"Expected a package directory: {directory}")
        for entry in directory.iterdir():
            mode = package_entry_status(entry).st_mode
            if stat.S_ISDIR(mode):
                directories.append(entry)
            else:
                files.append(entry)
    return sorted(files)


def package_entry_status(path: pathlib.Path) -> os.stat_result:
    status = path.lstat()
    attributes = getattr(status, "st_file_attributes", 0)
    if stat.S_ISLNK(status.st_mode) or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise RuntimeError(f"Linked package entry: {path}")
    if stat.S_ISREG(status.st_mode):
        if status.st_nlink > 1:
            raise RuntimeError(f"Hard-linked package entry: {path}")
    elif not stat.S_ISDIR(status.st_mode):
        raise RuntimeError(f"Unsupported package entry type: {path}")
    return status


def package_root(path: pathlib.Path) -> pathlib.Path:
    path = pathlib.Path(os.path.abspath(path))
    for directory in (*reversed(path.parents), path):
        if not stat.S_ISDIR(package_entry_status(directory).st_mode):
            raise RuntimeError(f"Expected a package directory: {directory}")
    return path


def windows_open_path(stream) -> pathlib.Path:
    buffer = ctypes.create_unicode_buffer(32768)
    length = final_path_by_handle(msvcrt.get_osfhandle(stream.fileno()), buffer, len(buffer), 0)
    if not 0 < length < len(buffer):
        raise ctypes.WinError(ctypes.get_last_error())
    name = buffer.value
    if name.startswith("\\\\?\\UNC\\"):
        name = "\\\\" + name[8:]
    return pathlib.Path(name.removeprefix("\\\\?\\"))


@contextmanager
def open_package_file(path: pathlib.Path):
    before = package_entry_status(path)
    if not stat.S_ISREG(before.st_mode):
        raise RuntimeError(f"Expected a regular package file: {path}")
    with ExitStack() as handles:
        if os.name == "nt":
            stream = handles.enter_context(path.open("rb"))
            if windows_open_path(stream) != path:
                raise RuntimeError(f"Package file resolves to another path: {path}")
        else:
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            directory_fd = os.open(path.anchor, flags)
            handles.callback(os.close, directory_fd)
            for part in path.parts[1:-1]:
                directory_fd = os.open(part, flags, dir_fd=directory_fd)
                handles.callback(os.close, directory_fd)
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
            stream = handles.enter_context(os.fdopen(fd, "rb"))
        opened = os.fstat(stream.fileno())
        if not os.path.samestat(before, opened) or not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1:
            raise RuntimeError(f"Package file changed while opening it: {path}")
        yield stream


def relative_zip_name(asset_dir: pathlib.Path, file_path: pathlib.Path) -> str:
    if file_path == asset_dir or asset_dir in file_path.parents:
        relative = file_path.relative_to(asset_dir).as_posix()
        return f"{ASSET_ROOT}/{relative}"

    streaming_assets = asset_dir.parent / "StreamingAssets"
    relative = file_path.relative_to(streaming_assets).as_posix()
    return f"StreamingAssets/{relative}"


def legal_files(ros2_for_unity_root: pathlib.Path) -> list[pathlib.Path]:
    paths = [ros2_for_unity_root / name for name in LEGAL_FILES]
    missing = [str(path) for path in paths if not path.is_file()]
    if missing:
        raise FileNotFoundError("ROS2 For Unity licence files not found: " + ", ".join(missing))
    return paths


def write_zip(asset_dir: pathlib.Path, zip_path: pathlib.Path, legal: list[pathlib.Path] | None = None) -> int:
    """Zip the asset; each legal file goes to the asset root and replaces an asset file of the same name."""
    legal_entries = {f"{ASSET_ROOT}/{path.name}": path for path in legal or []}
    entries = {relative_zip_name(asset_dir, path): path for path in iter_package_files(asset_dir)}
    entries.update(legal_entries)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in sorted(entries):
            with open_package_file(entries[name]) as source, archive.open(name, "w") as target:
                shutil.copyfileobj(source, target)
    return len(entries)


def sha256_file(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def runtime_binary_hashes(asset_dir: pathlib.Path) -> dict[str, str]:
    """Return SHA-256 identities for release-critical DLLs in the staged Unity asset."""
    hashes: dict[str, str] = {}
    for relative_path in RUNTIME_BINARY_IDENTITY_PATHS:
        file_path = asset_dir / pathlib.PurePosixPath(relative_path)
        if not file_path.is_file():
            raise RuntimeError(f"Cannot record runtime binary identity; missing '{file_path}'.")
        digest = hashlib.sha256()
        with open_package_file(file_path) as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        hashes[relative_path] = digest.hexdigest()
    return hashes


def count_managed_plugins(files: list[pathlib.Path], asset_dir: pathlib.Path) -> int:
    plugin_root = asset_dir / "Plugins"
    return sum(
        1
        for path in files
        if path.suffix.lower() == ".dll"
        and plugin_root in path.parents
        and "Windows" not in path.relative_to(plugin_root).parts
    )


def count_native_plugins(files: list[pathlib.Path], asset_dir: pathlib.Path) -> int:
    native_root = asset_dir / "Plugins" / "Windows" / "x86_64"
    return sum(1 for path in files if native_root in path.parents)


def count_resource_index_files(files: list[pathlib.Path], asset_dir: pathlib.Path) -> int:
    return sum(
        1
        for path in files
        if "share" in path.relative_to(asset_dir).parts
        and "ament_index" in path.relative_to(asset_dir).parts
        and "resource_index" in path.relative_to(asset_dir).parts
    )


def count_metadata_files(files: list[pathlib.Path]) -> int:
    return sum(1 for path in files if path.name.startswith("metadata_") and path.suffix.lower() == ".xml")


def required_files_for_distro(ros_distro: str) -> list[str]:
    if ros_distro == "lyrical":
        return COMMON_REQUIRED_FILES + LYRICAL_REQUIRED_FILES
    if ros_distro == "humble":
        return COMMON_REQUIRED_FILES + HUMBLE_REQUIRED_FILES
    return COMMON_REQUIRED_FILES + JAZZY_REQUIRED_FILES


def missing_required_files(asset_dir: pathlib.Path, ros_distro: str) -> list[str]:
    missing = []
    for item in required_files_for_distro(ros_distro):
        relative = pathlib.PurePosixPath(item)
        root = asset_dir.parent if relative.parts[0] == "StreamingAssets" else asset_dir
        if not (root / relative).is_file():
            missing.append(item)
    return missing


def validate_runtime_closure(asset_dir: pathlib.Path, ros_distro: str) -> None:
    missing = missing_required_files(asset_dir, ros_distro)
    files = iter_asset_files(asset_dir)
    resource_index_count = count_resource_index_files(files, asset_dir)
    metadata_count = count_metadata_files(files)
    if resource_index_count == 0 and metadata_count == 0:
        missing.append("share/ament_index/resource_index or metadata_*.xml")

    if missing:
        missing_list = "\n".join(f"  - {item}" for item in missing)
        raise RuntimeError(
            "Required artifact files are missing under "
            f"{asset_dir}:\n{missing_list}"
        )


def read_metadata_identity(path: pathlib.Path) -> dict[str, str]:
    """Read the ROS distro and source identity embedded in one metadata file."""
    try:
        with open_package_file(path) as stream:
            root = ET.parse(stream).getroot()
    except (OSError, ET.ParseError) as error:
        raise RuntimeError(f"Cannot parse release metadata '{path}': {error}") from error

    values = {
        "root": root.tag,
        "rosDistro": root.findtext("ros2", default="").strip(),
        "sha": root.findtext("version/sha", default="").strip(),
        "releaseTag": root.findtext("version/desc", default="").strip(),
    }
    missing = [name for name, value in values.items() if not value]
    if missing:
        raise RuntimeError(
            f"Release metadata '{path}' is missing required field(s): {', '.join(missing)}."
        )
    return values


def validate_release_metadata(
    asset_dir: pathlib.Path,
    *,
    ros_distro: str,
    release_tag: str,
    ros2cs_sha: str,
    ros2_for_unity_sha: str,
) -> dict[str, object]:
    """Fail closed unless every packaged metadata copy identifies this release."""
    asset_dir = package_root(asset_dir)
    checks = [
        ("ros2-for-unity", ROS2_FOR_UNITY_METADATA_PATH, "ros2_for_unity", ros2_for_unity_sha),
        *[("ros2cs", path, "ros2cs", ros2cs_sha) for path in ROS2CS_METADATA_PATHS],
    ]
    errors = []
    for component, relative_path, expected_root, expected_sha in checks:
        path = asset_dir / relative_path
        try:
            identity = read_metadata_identity(path)
        except RuntimeError as error:
            errors.append(str(error))
            continue

        if identity["root"] != expected_root:
            errors.append(
                f"{path}: expected root '{expected_root}', found '{identity['root']}'."
            )
        if identity["rosDistro"] != ros_distro:
            errors.append(
                f"{path}: expected ROS distro '{ros_distro}', found '{identity['rosDistro']}'."
            )
        if identity["sha"] != expected_sha:
            errors.append(
                f"{path}: expected {component} SHA '{expected_sha}', found '{identity['sha']}'."
            )
        if identity["releaseTag"] != release_tag:
            errors.append(
                f"{path}: expected release tag '{release_tag}', found '{identity['releaseTag']}'."
            )

    if errors:
        detail = "\n".join(f"  - {error}" for error in errors)
        raise RuntimeError(f"Release metadata validation failed:\n{detail}")

    return {
        "releaseTag": release_tag,
        "rosDistro": ros_distro,
        "ros2ForUnityMetadataPath": str(ROS2_FOR_UNITY_METADATA_PATH),
        "ros2csMetadataPaths": [str(path) for path in ROS2CS_METADATA_PATHS],
    }


def backup_existing_outputs(existing: list[pathlib.Path], backup_dir: pathlib.Path) -> None:
    backup_dir.mkdir(parents=True, exist_ok=False)
    for path in existing:
        shutil.move(str(path), str(backup_dir / path.name))


def write_manifest(
    manifest_path: pathlib.Path,
    *,
    asset_dir: pathlib.Path,
    output_dir: pathlib.Path,
    artifact_name: str,
    zip_path: pathlib.Path,
    sha256: str,
    size_bytes: int,
    zip_entry_count: int,
    ros_distro: str,
    platform: str,
    backup_dir: pathlib.Path | None,
    validation_summary_path: pathlib.Path | None,
    release_provenance: dict[str, object] | None,
    ros2_for_unity_root: pathlib.Path | None,
    ros2cs_root: pathlib.Path | None,
) -> None:
    files = iter_asset_files(asset_dir)
    # Matrix worktrees are the build inputs; report their identities rather than the idle canonical checkout.
    ros2_for_unity = git_info((ros2_for_unity_root or source_repo("ros2-for-unity")).resolve())
    ros2cs = git_info((ros2cs_root or source_repo("ros2cs")).resolve())
    resource_index_count = count_resource_index_files(files, asset_dir)
    metadata_count = count_metadata_files(files)
    binary_hashes = runtime_binary_hashes(asset_dir)
    manifest = {
        "artifactName": artifact_name,
        "artifactPath": str(zip_path),
        "createdAtLocal": dt.datetime.now().astimezone().isoformat(),
        "rosDistro": ros_distro,
        "platform": platform,
        "packageKind": PACKAGE_KIND,
        "sha256": sha256,
        "sizeBytes": size_bytes,
        "zipEntryCount": zip_entry_count,
        "assetFileCount": len(files),
        "managedPluginFileCount": count_managed_plugins(files, asset_dir),
        "nativePluginFileCount": count_native_plugins(files, asset_dir),
        "resourceIndexFileCount": resource_index_count,
        "metadataFileCount": metadata_count,
        "runtimeBinaryHashes": binary_hashes,
        "ros2_for_unity": ros2_for_unity,
        "ros2cs": ros2cs,
        "source": {
            "ros2ForUnity": ros2_for_unity,
            "ros2cs": ros2cs,
        },
        "validation": {
            "assetSanity": "required managed/native DLL closure spot checks passed",
            "runtimeBinaryHashes": binary_hashes,
            "requiredFiles": required_files_for_distro(ros_distro),
            "resourceIndexFileCount": resource_index_count,
            "metadataFileCount": metadata_count,
            "summaryPath": str(validation_summary_path) if validation_summary_path else None,
        },
        "boundaries": [
            "Zip was generated from ros2-for-unity/install/asset/Ros2ForUnity.",
            "LICENSE.AL2, NOTICE and THIRD_PARTY_NOTICES.md in Ros2ForUnity/ come from the ros2-for-unity source root.",
            "SHA256 identifies this packaging snapshot.",
            "Unity Editor Play/Stop runtime smoke is not run by this packaging script.",
        ],
    }
    # The validation run that built the asset records the Visual Studio toolchain it used.
    manifest["toolchain"] = (
        json.loads(validation_summary_path.read_text(encoding="utf-8-sig")).get("toolchain")
        if validation_summary_path is not None and validation_summary_path.exists()
        else None
    )
    if backup_dir is not None:
        manifest["previousArtifactBackup"] = str(backup_dir)
    if release_provenance is not None:
        manifest["release"] = release_provenance

    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def package_asset(
    *,
    asset_dir: pathlib.Path,
    output_dir: pathlib.Path,
    artifact_basename: str = DEFAULT_ARTIFACT_BASENAME,
    ros_distro: str = DEFAULT_ROS_DISTRO,
    platform: str = DEFAULT_PLATFORM,
    backup_existing: bool = True,
    check_required: bool = False,
    validation_summary_path: pathlib.Path | None = None,
    release_provenance: dict[str, object] | None = None,
    ros2_for_unity_root: pathlib.Path | None = None,
    ros2cs_root: pathlib.Path | None = None,
) -> PackageResult:
    asset_dir = package_root(asset_dir)
    output_dir = output_dir.resolve()

    if check_required:
        validate_runtime_closure(asset_dir, ros_distro)
    legal = legal_files((ros2_for_unity_root or source_repo("ros2-for-unity")).resolve())

    output_dir.mkdir(parents=True, exist_ok=True)
    zip_path = output_dir / f"{artifact_basename}.zip"
    sha256_path = output_dir / f"{artifact_basename}.sha256.txt"
    manifest_path = output_dir / f"{artifact_basename}.manifest.json"

    outputs = [zip_path, sha256_path, manifest_path]
    existing = [path for path in outputs if path.exists()] if backup_existing else []
    backup_dir = output_dir / f"backup_{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}" if existing else None
    with tempfile.TemporaryDirectory(dir=output_dir, prefix=".r2fu-package-") as directory:
        staging = pathlib.Path(directory)
        staged_zip = staging / zip_path.name
        write_zip(asset_dir, staged_zip, legal)
        with checked_zip(staged_zip) as (_, members):
            zip_entry_count = len(members)
            if check_required:
                required_entries = [
                    name if name.startswith("StreamingAssets/") else f"{ASSET_ROOT}/{name}"
                    for name in required_files_for_distro(ros_distro)
                ]
                missing = [name for name in required_entries if name not in members or members[name].is_dir()]
                if missing:
                    raise RuntimeError(f"Required files missing from the Windows ZIP: {', '.join(missing)}")
        digest = sha256_file(staged_zip)
        (staging / sha256_path.name).write_text(f"{digest}  {zip_path.name}\n", encoding="utf-8")
        write_manifest(
            staging / manifest_path.name,
            asset_dir=asset_dir,
            output_dir=output_dir,
            artifact_name=zip_path.name,
            zip_path=zip_path,
            sha256=digest,
            size_bytes=staged_zip.stat().st_size,
            zip_entry_count=zip_entry_count,
            ros_distro=ros_distro,
            platform=platform,
            backup_dir=backup_dir,
            validation_summary_path=validation_summary_path,
            release_provenance=release_provenance,
            ros2_for_unity_root=ros2_for_unity_root,
            ros2cs_root=ros2cs_root,
        )
        if backup_dir is not None:
            backup_existing_outputs(existing, backup_dir)
        for path in outputs:
            (staging / path.name).replace(path)
    return PackageResult(zip_path, sha256_path, manifest_path, digest)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--asset-dir", type=pathlib.Path, default=default_asset_dir())
    parser.add_argument("--output-dir", type=pathlib.Path, default=default_output_dir())
    parser.add_argument("--artifact-basename", default=DEFAULT_ARTIFACT_BASENAME)
    parser.add_argument("--ros-distro", default=DEFAULT_ROS_DISTRO)
    parser.add_argument("--platform", default=DEFAULT_PLATFORM)
    parser.add_argument("--no-backup", action="store_true", help="Overwrite current outputs instead of moving them to backup_<timestamp>.")
    parser.add_argument("--skip-required-check", action="store_true", help="Do not fail when the standard Windows DLL spot-check files are absent.")
    parser.add_argument("--validation-summary-path", type=pathlib.Path, default=None, help="Optional full validation summary JSON to record in the manifest.")
    parser.add_argument("--r2fu-root", type=pathlib.Path, default=None, help="ros2-for-unity checkout the asset was built from; its LICENSE.AL2, NOTICE and THIRD_PARTY_NOTICES.md go into the zip. Default: the workspace checkout.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    result = package_asset(
        asset_dir=args.asset_dir,
        output_dir=args.output_dir,
        artifact_basename=args.artifact_basename,
        ros_distro=args.ros_distro,
        platform=args.platform,
        backup_existing=not args.no_backup,
        check_required=not args.skip_required_check,
        validation_summary_path=args.validation_summary_path,
        ros2_for_unity_root=args.r2fu_root,
    )
    print(f"ZIP:      {result.zip_path}")
    print(f"SHA256:   {result.sha256}")
    print(f"SHA FILE: {result.sha256_path}")
    print(f"MANIFEST: {result.manifest_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
