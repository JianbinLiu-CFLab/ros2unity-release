import argparse
import json
import pathlib
import subprocess
import sys
import tempfile


OPENSSL_DLL_SUFFIX = {"humble": "1_1", "jazzy": "3", "lyrical": "3"}
OPENSSL_KEYS = ("openssl_ssl_PATH", "openssl_crypto_PATH")
ROS2CS_RESOLVER = pathlib.Path("src/ros2cs/ros2cs_core/cmake/WindowsStandaloneOpenSSL.cmake")
CMAKE_PROBE = """\
cmake_minimum_required(VERSION 3.16)
project(R2FUOpenSSLPreflight LANGUAGES NONE)
find_file(openssl_ssl_PATH NAMES libssl-3-x64.dll libssl-1_1-x64.dll openssl_ssl)
find_file(openssl_crypto_PATH NAMES libcrypto-3-x64.dll libcrypto-1_1-x64.dll openssl_crypto)
"""


def read_openssl_values(lines: list[str]) -> dict[str, str]:
    values = {}
    for line in lines:
        entry, separator, value = line.removeprefix("-- ").partition("=")
        name = entry.partition(":")[0]
        if separator and name in OPENSSL_KEYS and value and not value.endswith("-NOTFOUND"):
            values[name] = value
    return values


def read_openssl_cache(cache: pathlib.Path) -> dict[str, str]:
    return read_openssl_values(cache.read_text(encoding="utf-8").splitlines())


def resolve_legacy_openssl() -> dict[str, str]:
    with tempfile.TemporaryDirectory(prefix="r2fu-openssl-") as directory:
        source = pathlib.Path(directory)
        build = source / "build"
        (source / "CMakeLists.txt").write_text(CMAKE_PROBE, encoding="utf-8")
        subprocess.run(["cmake", "-S", str(source), "-B", str(build), "-G", "Ninja"], check=True)
        return read_openssl_cache(build / "CMakeCache.txt")


def validate_legacy_pair(distro: str, ros_root: pathlib.Path, selected: dict[str, str]) -> dict[str, pathlib.Path]:
    ssl, crypto = (pathlib.Path(selected.get(key, "")) for key in OPENSSL_KEYS)
    suffix = OPENSSL_DLL_SUFFIX[distro]
    expected_ssl = f"libssl-{suffix}-x64.dll"
    expected_crypto = f"libcrypto-{suffix}-x64.dll"
    ros_root = ros_root.resolve()
    ssl_path, crypto_path = ssl.resolve(), crypto.resolve()
    if (
        ssl.name.lower() != expected_ssl
        or crypto.name.lower() != expected_crypto
        or not ssl.is_file()
        or not crypto.is_file()
        or ssl_path.parent != crypto_path.parent
        or not ssl_path.parent.is_relative_to(ros_root)
    ):
        raise RuntimeError(
            f"{distro} requires {expected_ssl} and {expected_crypto} from the same "
            f"directory inside {ros_root}. Restore the ROS OpenSSL pair or remove the "
            "unexpected provider from the build PATH or CMAKE_PREFIX_PATH."
        )
    return dict(zip(OPENSSL_KEYS, (ssl_path, crypto_path)))


def get_resolver(ros2cs_root: pathlib.Path | None) -> pathlib.Path | None:
    if ros2cs_root is None:
        return None
    path = ros2cs_root / ROS2CS_RESOLVER
    return path if path.is_file() else None


def resolve_ros2cs_openssl(distro: str, ros_root: pathlib.Path, resolver: pathlib.Path) -> dict[str, str]:
    completed = subprocess.run(
        ["cmake", f"-DROS2CS_OPENSSL_DISTRO={distro}", f"-DROS2CS_OPENSSL_ROOT={ros_root.resolve()}", "-P", str(resolver)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if completed.returncode:
        raise RuntimeError(completed.stderr.strip())
    selected = read_openssl_values(completed.stdout.splitlines())
    if selected.keys() != set(OPENSSL_KEYS):
        raise RuntimeError(f"ros2cs OpenSSL resolver did not return both DLL paths: {resolver}")
    return selected


def validate_openssl(
    distro: str, ros_root: pathlib.Path, build_base: pathlib.Path, ros2cs_root: pathlib.Path | None = None
) -> dict[str, pathlib.Path]:
    resolver = get_resolver(ros2cs_root)
    if resolver is None:
        selected = resolve_legacy_openssl()
    else:
        print(f"ros2cs OpenSSL resolver: {resolver}")
        selected = resolve_ros2cs_openssl(distro, ros_root, resolver)
    print(f"CMake OpenSSL SSL: {selected.get(OPENSSL_KEYS[0], '(not found)')}")
    print(f"CMake OpenSSL Crypto: {selected.get(OPENSSL_KEYS[1], '(not found)')}")
    if resolver is None:
        pair = validate_legacy_pair(distro, ros_root, selected)
    else:
        pair = {key: pathlib.Path(path).resolve(strict=True) for key, path in selected.items()}
    cache = build_base / "ros2cs_core" / "CMakeCache.txt"
    if cache.is_file():
        for key, path in read_openssl_cache(cache).items():
            if pathlib.Path(path).resolve() != pair[key]:
                raise RuntimeError(
                    f"{cache} contains a stale {key}={path}. "
                    f"Expected {selected[key]}. Run the rebuild with --clean."
                )

    print(f"Windows OpenSSL preflight passed for {distro}.")
    return pair


def verify_build_cache(
    distro: str,
    ros_root: pathlib.Path,
    build_base: pathlib.Path,
    selection_path: pathlib.Path,
    ros2cs_root: pathlib.Path | None = None,
) -> None:
    expected = json.loads(selection_path.read_text(encoding="utf-8"))
    if (
        not isinstance(expected, dict)
        or expected.keys() != set(OPENSSL_KEYS)
        or not all(isinstance(path, str) and pathlib.Path(path).is_absolute() for path in expected.values())
    ):
        raise RuntimeError(f"Invalid OpenSSL preflight selection in {selection_path}.")

    cache = build_base / "ros2cs_core" / "CMakeCache.txt"
    selected = read_openssl_cache(cache)
    for key in OPENSSL_KEYS:
        path = selected.get(key)
        if path is None or pathlib.Path(path).resolve() != pathlib.Path(expected[key]):
            raise RuntimeError(
                f"{cache} selected {key}={path or '(not found)'}. "
                f"Preflight selected {expected[key]}."
            )
    resolver = get_resolver(ros2cs_root)
    if resolver is None:
        validate_legacy_pair(distro, ros_root, selected)
    else:
        current = resolve_ros2cs_openssl(distro, ros_root, resolver)
        for key in OPENSSL_KEYS:
            if pathlib.Path(current[key]).resolve(strict=True) != pathlib.Path(expected[key]):
                raise RuntimeError(f"ros2cs OpenSSL selection changed during the build: {current[key]}.")
    print(f"Windows OpenSSL build cache matches the {distro} preflight selection.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Check Windows OpenSSL DLL selection before and after a build.")
    parser.add_argument("--ros-distro", choices=OPENSSL_DLL_SUFFIX, required=True)
    parser.add_argument("--ros2-root", type=pathlib.Path, required=True)
    parser.add_argument("--ros2cs-root", type=pathlib.Path)
    parser.add_argument("--build-base", type=pathlib.Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--record-selection", type=pathlib.Path)
    mode.add_argument("--verify-selection", type=pathlib.Path)
    args = parser.parse_args()
    stage = "build cache check" if args.verify_selection else "preflight"
    try:
        if args.verify_selection:
            verify_build_cache(args.ros_distro, args.ros2_root, args.build_base, args.verify_selection, args.ros2cs_root)
        else:
            pair = validate_openssl(args.ros_distro, args.ros2_root, args.build_base, args.ros2cs_root)
            if args.record_selection:
                payload = {key: str(path) for key, path in pair.items()}
                args.record_selection.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    except (OSError, RuntimeError, subprocess.CalledProcessError, json.JSONDecodeError) as error:
        print(f"Windows OpenSSL {stage} failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
