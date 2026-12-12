#!/usr/bin/env python3
# Copyright (c) 2026 Jianbin Liu.
# SPDX-License-Identifier: Apache-2.0
#
# Modifications by Jianbin Liu:
# - The forbidden OpenSSL check also runs without a baseline ZIP.

"""Validate the per-distro native Windows plugin inventory for an R2FU asset."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import sys
import tempfile
import zipfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from r2fu_zip import checked_zip, file_blocks


NATIVE_ROOT = "Plugins/Windows/x86_64/"
FORBIDDEN_PREFIXES = {
    "humble": ("libcrypto-3", "libssl-3"),
    "jazzy": ("libcrypto-1_1", "libssl-1_1"),
    "lyrical": ("libcrypto-1_1", "libssl-1_1"),
}
class InventoryError(RuntimeError):
    """Raised when the staged native plugin inventory is invalid."""

    def __init__(self, message: str, report: dict[str, object] | None = None) -> None:
        super().__init__(message)
        self.report = report


def normalize_relative(path: str) -> str:
    return path.replace("\\", "/").lstrip("/")


def inventory_from_asset(asset_dir: pathlib.Path) -> dict[str, str]:
    root = asset_dir / pathlib.PurePosixPath(NATIVE_ROOT)
    if not root.is_dir():
        raise InventoryError(f"Native plugin directory not found: {root}")
    inventory = {}
    for path in root.rglob("*"):
        if path.is_file() and path.suffix.lower() == ".dll":
            relative = normalize_relative(path.relative_to(asset_dir).as_posix())
            inventory[relative.lower()] = relative
    return inventory


def inventory_from_zip(zip_path: pathlib.Path, *, source_path: pathlib.Path | None = None) -> dict[str, str]:
    prefix = "Ros2ForUnity/" + NATIVE_ROOT
    source = source_path or zip_path
    inventory = {}
    try:
        with checked_zip(zip_path) as (_, members):
            for name, entry in members.items():
                if entry.is_dir() or not name.startswith(prefix) or not name.lower().endswith(".dll"):
                    continue
                relative = name[len("Ros2ForUnity/") :]
                inventory[relative.lower()] = relative
    except (OSError, zipfile.BadZipFile) as error:
        raise InventoryError(f"Cannot read expected ZIP '{source}': {error}") from error
    if not inventory:
        raise InventoryError(f"Expected ZIP has no native Windows DLL inventory: {source}")
    return inventory


def forbidden_entries(inventory: dict[str, str], ros_distro: str) -> list[str]:
    prefixes = FORBIDDEN_PREFIXES[ros_distro]
    return sorted(
        relative
        for relative in inventory.values()
        if any(pathlib.PurePosixPath(relative).name.lower().startswith(prefix) for prefix in prefixes)
    )


def validate_forbidden_only(*, asset_dir: pathlib.Path, ros_distro: str) -> dict[str, object]:
    """Check the staged DLLs for the other distro's OpenSSL when no baseline ZIP is available."""
    if ros_distro not in FORBIDDEN_PREFIXES:
        raise InventoryError(f"Unsupported ROS distro: {ros_distro}")
    actual = inventory_from_asset(asset_dir)
    report = {
        "rosDistro": ros_distro,
        "assetDir": str(asset_dir),
        "baseline": None,
        "actualNativeDllCount": len(actual),
        "forbidden": forbidden_entries(actual, ros_distro),
        "effectivePath": os.environ.get("PATH", ""),
    }
    if report["forbidden"]:
        raise InventoryError(
            f"Staged native plugins contain forbidden {ros_distro} DLLs: {', '.join(report['forbidden'])}", report
        )
    return report


def validate_inventory(
    *, asset_dir: pathlib.Path, expected_zip: pathlib.Path, expected_sha256: str, ros_distro: str
) -> dict[str, object]:
    if ros_distro not in FORBIDDEN_PREFIXES:
        raise InventoryError(f"Unsupported ROS distro: {ros_distro}")
    expected_sha256 = expected_sha256.lower()
    report: dict[str, object] = {
        "rosDistro": ros_distro,
        "expectedZip": str(expected_zip),
        "assetDir": str(asset_dir),
        "expectedZipSha256": expected_sha256,
        "effectivePath": os.environ.get("PATH", ""),
    }
    try:
        with tempfile.TemporaryDirectory(dir=pathlib.Path.home(), prefix=".r2fu-inventory-") as directory:
            snapshot = pathlib.Path(directory) / "baseline.zip"
            digest = hashlib.sha256()
            with snapshot.open("xb") as output:
                for block in file_blocks(expected_zip):
                    digest.update(block)
                    output.write(block)
            actual_sha256 = digest.hexdigest()
            report["actualZipSha256"] = actual_sha256
            if actual_sha256 != expected_sha256:
                message = f"Expected ZIP SHA-256 mismatch: expected {expected_sha256}, got {actual_sha256}"
                raise InventoryError(message, {**report, "error": message})
            expected = inventory_from_zip(snapshot, source_path=expected_zip)
    except InventoryError:
        raise
    except (OSError, RuntimeError) as error:
        raise InventoryError(f"Cannot snapshot expected ZIP '{expected_zip}': {error}") from error

    actual = inventory_from_asset(asset_dir)
    missing = sorted(expected_key for expected_key in expected if expected_key not in actual)
    unexpected = sorted(actual_key for actual_key in actual if actual_key not in expected)
    forbidden = forbidden_entries(actual, ros_distro)
    baseline_forbidden = forbidden_entries(expected, ros_distro)
    report.update({
        "expectedNativeDllCount": len(expected),
        "actualNativeDllCount": len(actual),
        "missing": [expected[key] for key in missing],
        "unexpected": [actual[key] for key in unexpected],
        "forbidden": forbidden,
        "baselineForbidden": baseline_forbidden,
    })
    if baseline_forbidden:
        raise InventoryError(
            f"Expected ZIP contains forbidden {ros_distro} native DLLs: {', '.join(baseline_forbidden)}",
            report,
        )
    if missing or unexpected or forbidden:
        details = json.dumps(report, indent=2)
        raise InventoryError(f"Native plugin inventory validation failed:\n{details}", report)
    return report


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--asset-dir", type=pathlib.Path, required=True)
    parser.add_argument("--expected-zip", type=pathlib.Path, help="Baseline ZIP; without it only forbidden DLLs are checked.")
    parser.add_argument("--expected-sha256")
    parser.add_argument("--ros-distro", choices=tuple(FORBIDDEN_PREFIXES), required=True)
    parser.add_argument("--report", type=pathlib.Path, required=True)
    args = parser.parse_args(argv)
    if (args.expected_zip is None) != (args.expected_sha256 is None):
        parser.error("--expected-zip and --expected-sha256 go together")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.expected_zip is None:
            report = validate_forbidden_only(asset_dir=args.asset_dir.resolve(), ros_distro=args.ros_distro)
        else:
            report = validate_inventory(
                asset_dir=args.asset_dir.resolve(),
                expected_zip=args.expected_zip.resolve(),
                expected_sha256=args.expected_sha256,
                ros_distro=args.ros_distro,
            )
    except InventoryError as error:
        report = error.report or {
            "rosDistro": args.ros_distro,
            "expectedZip": str(args.expected_zip.resolve()) if args.expected_zip else None,
            "assetDir": str(args.asset_dir.resolve()),
            "expectedZipSha256": args.expected_sha256.lower() if args.expected_sha256 else None,
            "effectivePath": os.environ.get("PATH", ""),
            "error": str(error),
        }
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(str(error))
        return 1
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
