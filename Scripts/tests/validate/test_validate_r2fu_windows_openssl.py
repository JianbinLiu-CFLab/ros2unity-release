import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest


SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "validate" / "validate_r2fu_windows_openssl.py"


@unittest.skipUnless(shutil.which("cmake") and shutil.which("ninja"), "CMake and Ninja are required")
class WindowsOpenSSLPreflightTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.ros_root = self.root / "ROS 2"
        self.build_base = self.root / "workspace" / "build"
        self.selection = self.root / "openssl selection.json"

    def make_libraries(self, directory, *names):
        directory.mkdir(parents=True, exist_ok=True)
        for name in names:
            (directory / name).touch()
        return directory

    def run_preflight(self, distro, *search_paths, arguments=()):
        tool_paths = [pathlib.Path(shutil.which(tool)).parent for tool in ("cmake", "ninja")]
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("CMAKE_")}
        env["CMAKE_PREFIX_PATH"] = str(self.ros_root)
        env["PATH"] = os.pathsep.join(map(str, [*search_paths, *tool_paths]))
        return subprocess.run(
            [
                sys.executable, "-B", str(SCRIPT), "--ros-distro", distro,
                "--ros2-root", str(self.ros_root), "--build-base", str(self.build_base),
                *arguments,
            ],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def test_accepts_supported_ros_openssl_pairs(self):
        for distro, abi in (("humble", "1_1"), ("jazzy", "3"), ("lyrical", "3")):
            with self.subTest(distro=distro):
                self.ros_root = self.root / distro
                folder = self.ros_root / (".pixi/envs/default/Library/bin" if abi == "3" else "bin")
                libraries = self.make_libraries(folder, f"libssl-{abi}-x64.dll", f"libcrypto-{abi}-x64.dll")
                completed = self.run_preflight(distro, libraries)
                self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
                self.assertIn(f"Windows OpenSSL preflight passed for {distro}.", completed.stdout)

    def test_rejects_humble_crypto_3_even_after_the_ros_bin_on_path(self):
        ros_bin = self.make_libraries(self.ros_root / "bin", "libssl-1_1-x64.dll", "libcrypto-1_1-x64.dll")
        poppler = self.make_libraries(self.root / "poppler", "libcrypto-3-x64.dll")
        completed = self.run_preflight("humble", ros_bin, poppler)
        self.assertEqual(completed.returncode, 1, completed.stdout + completed.stderr)
        self.assertIn((poppler / "libcrypto-3-x64.dll").as_posix(), completed.stdout)
        self.assertIn("humble requires libssl-1_1-x64.dll and libcrypto-1_1-x64.dll", completed.stderr)

    def test_rejects_expected_dll_names_from_different_providers(self):
        ros_bin = self.make_libraries(self.ros_root / "bin", "libssl-3-x64.dll")
        foreign_bin = self.make_libraries(self.root / "foreign", "libcrypto-3-x64.dll")
        completed = self.run_preflight("jazzy", ros_bin, foreign_bin)
        self.assertEqual(completed.returncode, 1, completed.stdout + completed.stderr)
        self.assertIn("same directory", completed.stderr)

    def test_rejects_missing_openssl(self):
        ros_bin = self.make_libraries(self.ros_root / "bin", "libssl-3-x64.dll")
        completed = self.run_preflight("lyrical", ros_bin)
        self.assertEqual(completed.returncode, 1, completed.stdout + completed.stderr)
        self.assertIn("Crypto: (not found)", completed.stdout)

    def test_rejects_openssl_cached_from_a_previous_environment(self):
        ros_bin = self.make_libraries(self.ros_root / "bin", "libssl-1_1-x64.dll", "libcrypto-1_1-x64.dll")
        cache = self.build_base / "ros2cs_core" / "CMakeCache.txt"
        cache.parent.mkdir(parents=True)
        cache.write_text("openssl_crypto_PATH:FILEPATH=C:/poppler/libcrypto-3-x64.dll\n", encoding="utf-8")
        completed = self.run_preflight("humble", ros_bin)
        self.assertEqual(completed.returncode, 1, completed.stdout + completed.stderr)
        self.assertIn("stale openssl_crypto_PATH", completed.stderr)
        self.assertIn("--clean", completed.stderr)

    def record_jazzy_selection(self):
        ros_bin = self.make_libraries(self.ros_root / "bin", "libssl-3-x64.dll", "libcrypto-3-x64.dll")
        completed = self.run_preflight("jazzy", ros_bin, arguments=("--record-selection", str(self.selection)))
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        return ros_bin

    def write_build_cache(self, **paths):
        cache = self.build_base / "ros2cs_core" / "CMakeCache.txt"
        cache.parent.mkdir(parents=True)
        cache.write_text(
            "".join(f"openssl_{kind}_PATH:FILEPATH={path.as_posix()}\n" for kind, path in paths.items()),
            encoding="utf-8",
        )

    def verify_jazzy_selection(self):
        return self.run_preflight("jazzy", arguments=("--verify-selection", str(self.selection)))

    def test_accepts_build_cache_matching_preflight(self):
        ros_bin = self.record_jazzy_selection()
        self.write_build_cache(ssl=ros_bin / "libssl-3-x64.dll", crypto=ros_bin / "libcrypto-3-x64.dll")
        completed = self.verify_jazzy_selection()
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertIn("build cache matches the jazzy preflight selection", completed.stdout)

    def test_rejects_build_cache_selecting_another_distro_owned_pair(self):
        ros_bin = self.record_jazzy_selection()
        other_bin = self.make_libraries(
            self.ros_root / ".pixi/envs/default/Library/bin", "libssl-3-x64.dll", "libcrypto-3-x64.dll"
        )
        self.write_build_cache(ssl=other_bin / "libssl-3-x64.dll", crypto=other_bin / "libcrypto-3-x64.dll")
        completed = self.verify_jazzy_selection()
        self.assertEqual(completed.returncode, 1, completed.stdout + completed.stderr)
        self.assertIn((other_bin / "libssl-3-x64.dll").as_posix(), completed.stderr)
        self.assertIn(f"Preflight selected {ros_bin.resolve() / 'libssl-3-x64.dll'}", completed.stderr)

    def test_rejects_build_cache_missing_a_selection(self):
        ros_bin = self.record_jazzy_selection()
        self.write_build_cache(ssl=ros_bin / "libssl-3-x64.dll")
        completed = self.verify_jazzy_selection()
        self.assertEqual(completed.returncode, 1, completed.stdout + completed.stderr)
        self.assertIn("openssl_crypto_PATH=(not found)", completed.stderr)


if __name__ == "__main__":
    unittest.main()
