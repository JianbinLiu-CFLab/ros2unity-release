from __future__ import annotations

import importlib.util
import pathlib
import shutil
import tempfile
import unittest
import zipfile
from unittest import mock


SCRIPT_PATH = pathlib.Path(__file__).resolve().parents[2] / "smoke" / "smoke_r2fu_windows_player.py"
SPEC = importlib.util.spec_from_file_location("smoke_r2fu_windows_player", SCRIPT_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError(f"Cannot load {SCRIPT_PATH}")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class SmokeR2FUWindowsPlayerTests(unittest.TestCase):
    def test_parse_args_records_target_and_upm_mode_options(self) -> None:
        args = MODULE.parse_args(["--target", "linux", "--no-upm", "--scripting-backend", "il2cpp"])

        self.assertEqual(args.target, "linux")
        self.assertTrue(args.no_upm)
        self.assertEqual(args.scripting_backend, "il2cpp")
        self.assertEqual(args.wsl2_distro, "Ubuntu")
        self.assertEqual(args.ros_domain_id, 0)
        self.assertIn("ubuntu_wsl2_x86_64", str(args.artifact_zip))

    def test_generated_probe_contains_lifecycle_and_internal_pubsub_markers(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            MODULE.write_smoke_sources(root, "/probe", "payload")
            behaviour = (root / "Assets/R2FUPlayerSmoke/R2FUPlayerSmokeBehaviour.cs").read_text()
            builder = (root / "Assets/Editor/R2FUPlayerSmokeBuilder.cs").read_text()

            self.assertIn(MODULE.MARKER_SAME_PROCESS_LIFECYCLE, behaviour)
            self.assertIn("DestroyNow", behaviour)
            self.assertIn("NativeReleaseResult.TerminalFailure", behaviour)
            self.assertIn("RetryPendingContextShutdown", behaviour)
            self.assertIn(MODULE.MARKER_INTERNAL_PUBSUB, behaviour)
            self.assertNotIn("smoke.AddComponent<ROS2UnityComponent>()", builder)
            self.assertIn("BuildTarget.StandaloneLinux64", builder)
            self.assertIn("SetScriptingBackend", builder)

    def test_player_and_echo_nonzero_exit_codes_fail(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "External echo failed with exit code 7"):
            MODULE.require_success_exit_code(7, "External echo")
        with self.assertRaisesRegex(RuntimeError, "Player failed with exit code 3"):
            MODULE.require_success_exit_code(3, "Player")

    def test_exit_codes_distinguish_unverified_linux_from_failure(self) -> None:
        self.assertEqual(MODULE.EXIT_SUCCESS, 0)
        self.assertEqual(MODULE.EXIT_FAILURE, 1)
        self.assertEqual(MODULE.EXIT_UNVERIFIED, 2)

    def test_linux_player_uses_a_clean_environment_without_ros_profile_sourcing(self) -> None:
        command = MODULE.build_linux_player_command(
            player_linux_path="/tmp/player/R2FUPlayerSmoke.x86_64",
            log_linux_path="/tmp/player.log",
            done_linux_path="/tmp/done",
            rmw_implementation="rmw_fastrtps_cpp",
            ros_domain_id=134,
        )

        self.assertIn("env -i", command)
        self.assertIn("PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", command)
        self.assertIn("ROS_DOMAIN_ID=134", command)
        self.assertIn("RMW_IMPLEMENTATION=rmw_fastrtps_cpp", command)
        self.assertNotIn("/opt/ros/", command)

    def test_linux_player_launch_uses_clean_command_and_matches_echo_domain(self) -> None:
        with mock.patch.object(
            MODULE.subprocess, "check_output", side_effect=["/player", "/player.log", "/done"]
        ) as check_output, mock.patch.object(MODULE.subprocess, "Popen", return_value=mock.sentinel.player) as popen:
            result = MODULE.launch_linux_player(
                pathlib.Path("C:/player/R2FUPlayerSmoke.x86_64"),
                pathlib.Path("C:/player.log"),
                pathlib.Path("C:/done"),
                "Ubuntu",
                "jazzy",
                None,
                134,
            )

        self.assertIs(result, mock.sentinel.player)
        launch_command = popen.call_args.args[0]
        # "-e" passes argv unchanged; "--" re-parses it in the login shell and drops backslashes.
        self.assertEqual(launch_command[:8], ["wsl.exe", "-d", "Ubuntu", "-e", "bash", "--noprofile", "--norc", "-c"])
        for call in check_output.call_args_list:
            self.assertEqual(call.args[0][:5], ["wsl.exe", "-d", "Ubuntu", "-e", "wslpath"])
        self.assertIn("SDL_VIDEODRIVER=dummy", launch_command[-1])
        self.assertIn("ROS_DOMAIN_ID=134", launch_command[-1])
        echo_command = MODULE.build_linux_echo_command(
            ros_distro="jazzy", topic="/probe", rmw_implementation=None, ros_domain_id=134
        )
        self.assertIn("ROS_DOMAIN_ID=134", echo_command)
        for name in (
            "ROS_DISCOVERY_SERVER",
            "ROS_AUTOMATIC_DISCOVERY_RANGE",
            "ROS_STATIC_PEERS",
            "ROS_LOCALHOST_ONLY",
            "FASTRTPS_DEFAULT_PROFILES_FILE",
            "FASTDDS_DEFAULT_PROFILES_FILE",
            "CYCLONEDDS_URI",
            "RMW_IMPLEMENTATION",
        ):
            self.assertIn(f"unset {name};", echo_command)
        echo_with_rmw = MODULE.build_linux_echo_command(
            ros_distro="jazzy", topic="/probe", rmw_implementation="rmw_zenoh_cpp", ros_domain_id=134
        )
        self.assertLess(
            echo_with_rmw.index("unset RMW_IMPLEMENTATION;"),
            echo_with_rmw.index("export RMW_IMPLEMENTATION=rmw_zenoh_cpp;"),
        )
        self.assertNotIn("source /opt/ros", launch_command[-1])

    def test_artifact_provenance_reads_sha_from_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            zip_path = pathlib.Path(directory) / "artifact.zip"
            with zipfile.ZipFile(zip_path, "w") as archive:
                archive.writestr(
                    "Ros2ForUnity/metadata_ros2_for_unity.xml",
                    "<ros2_for_unity><version><sha>abc123</sha></version></ros2_for_unity>",
                )

            self.assertEqual(MODULE.artifact_r2fu_commit(zip_path), "abc123")

    def test_find_unity_editor_prefers_newest_unity6_with_target_support(self) -> None:
        # version -> installed (engine, backend) variations
        editors = {
            "2019.4.41f2": [("windowsstandalonesupport", "mono"), ("LinuxStandaloneSupport", "mono")],
            "6000.0.74f1": [("windowsstandalonesupport", "mono"), ("windowsstandalonesupport", "il2cpp")],
            "6000.3.14f1": [
                ("windowsstandalonesupport", "mono"),
                ("windowsstandalonesupport", "il2cpp"),
                ("LinuxStandaloneSupport", "mono"),
                ("LinuxStandaloneSupport", "il2cpp"),
            ],
            "6000.4.2f1": [("windowsstandalonesupport", "mono"), ("LinuxStandaloneSupport", "mono")],
            "6000.10.1f1": [
                ("windowsstandalonesupport", "mono"),
                ("LinuxStandaloneSupport", "mono"),
                ("LinuxStandaloneSupport", "il2cpp"),
            ],
        }
        with tempfile.TemporaryDirectory() as directory:
            hub = pathlib.Path(directory)
            for version, variations in editors.items():
                editor = hub / version / "Editor"
                editor.mkdir(parents=True)
                (editor / "Unity.exe").write_bytes(b"")
                for engine, backend in variations:
                    (editor / "Data" / "PlaybackEngines" / engine / "Variations" / backend).mkdir(parents=True)

            def pick(target: str, backend: str) -> str:
                return MODULE.find_unity_editor(target, backend, hub).parts[-3]

            self.assertEqual(pick("windows", "mono"), "6000.10.1f1")
            self.assertEqual(pick("windows", "il2cpp"), "6000.3.14f1")
            self.assertEqual(pick("linux", "mono"), "6000.10.1f1")
            # Linux IL2CPP stays on the Editor line its toolchain packages were verified with.
            self.assertEqual(pick("linux", "il2cpp"), "6000.3.14f1")

            shutil.rmtree(hub / "6000.3.14f1")
            with self.assertRaisesRegex(FileNotFoundError, "linux il2cpp build support from the verified 6000.3.x line"):
                pick("linux", "il2cpp")

    def test_linux_il2cpp_project_gets_toolchain_packages(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            (root / "UnityProject" / "Packages").mkdir(parents=True)
            MODULE.write_linux_il2cpp_manifest(root / "UnityProject")
            manifest = MODULE.json.loads((root / "UnityProject" / "Packages" / "manifest.json").read_text(encoding="utf-8"))

        dependencies = manifest["dependencies"]
        self.assertEqual(dependencies["com.unity.toolchain.win-x86_64-linux"], "1.1.1")
        self.assertEqual(dependencies["com.unity.sdk.linux-x86_64"], "1.1.1")
        self.assertEqual(dependencies["com.unity.modules.jsonserialize"], "1.0.0")


if __name__ == "__main__":
    unittest.main()
