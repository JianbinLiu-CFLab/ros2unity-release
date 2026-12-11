import argparse
import pathlib
import subprocess
import sys
import tempfile


OPENSSL_ABI = {"humble": "1_1", "jazzy": "3", "lyrical": "3"}
OPENSSL_KEYS = ("openssl_ssl_PATH", "openssl_crypto_PATH")
CMAKE_PROBE = """\
cmake_minimum_required(VERSION 3.16)
project(R2FUOpenSSLPreflight LANGUAGES NONE)
find_file(openssl_ssl_PATH NAMES libssl-3-x64.dll libssl-1_1-x64.dll openssl_ssl)
find_file(openssl_crypto_PATH NAMES libcrypto-3-x64.dll libcrypto-1_1-x64.dll openssl_crypto)
"""


def read_openssl_cache(cache: pathlib.Path) -> dict[str, str]:
    values = {}
    for line in cache.read_text(encoding="utf-8").splitlines():
        entry, separator, value = line.partition("=")
        name = entry.partition(":")[0]
        if separator and name in OPENSSL_KEYS and value and not value.endswith("-NOTFOUND"):
            values[name] = value
    return values


def resolve_openssl() -> dict[str, str]:
    with tempfile.TemporaryDirectory(prefix="r2fu-openssl-") as directory:
        source = pathlib.Path(directory)
        build = source / "build"
        (source / "CMakeLists.txt").write_text(CMAKE_PROBE, encoding="utf-8")
        subprocess.run(["cmake", "-S", str(source), "-B", str(build), "-G", "Ninja"], check=True)
        return read_openssl_cache(build / "CMakeCache.txt")


def validate_openssl(distro: str, ros_root: pathlib.Path, build_base: pathlib.Path) -> None:
    selected = resolve_openssl()
    ssl, crypto = (pathlib.Path(selected.get(key, "")) for key in OPENSSL_KEYS)
    expected_ssl = f"libssl-{OPENSSL_ABI[distro]}-x64.dll"
    expected_crypto = f"libcrypto-{OPENSSL_ABI[distro]}-x64.dll"
    print(f"CMake OpenSSL SSL: {selected.get(OPENSSL_KEYS[0], '(not found)')}")
    print(f"CMake OpenSSL Crypto: {selected.get(OPENSSL_KEYS[1], '(not found)')}")

    ros_root = ros_root.resolve()
    ssl_dir = ssl.resolve().parent
    if (
        ssl.name.lower() != expected_ssl
        or crypto.name.lower() != expected_crypto
        or not ssl.is_file()
        or not crypto.is_file()
        or ssl_dir != crypto.resolve().parent
        or not ssl_dir.is_relative_to(ros_root)
    ):
        raise RuntimeError(
            f"{distro} requires {expected_ssl} and {expected_crypto} from the same "
            f"directory inside {ros_root}. Restore the ROS OpenSSL pair or remove the "
            "unexpected provider from the build PATH or CMAKE_PREFIX_PATH."
        )

    cache = build_base / "ros2cs_core" / "CMakeCache.txt"
    if cache.is_file():
        for key, path in read_openssl_cache(cache).items():
            if pathlib.Path(path).resolve() != pathlib.Path(selected[key]).resolve():
                raise RuntimeError(
                    f"{cache} contains a stale {key}={path}. "
                    f"Expected {selected[key]}. Run the rebuild with --clean."
                )

    print(f"Windows OpenSSL preflight passed for {distro}.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Check OpenSSL before building the Windows Unity asset.")
    parser.add_argument("--ros-distro", choices=OPENSSL_ABI, required=True)
    parser.add_argument("--ros2-root", type=pathlib.Path, required=True)
    parser.add_argument("--build-base", type=pathlib.Path, required=True)
    args = parser.parse_args()
    try:
        validate_openssl(args.ros_distro, args.ros2_root, args.build_base)
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"Windows OpenSSL preflight failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
