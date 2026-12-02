from __future__ import annotations

import importlib.util
import pathlib
import tempfile
import unittest
import zipfile


SCRIPT_PATH = pathlib.Path(__file__).with_name("smoke_r2fu_windows_player.py")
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
        self.assertIn("ubuntu_wsl2_x86_64", str(args.artifact_zip))

    def test_generated_probe_contains_lifecycle_and_internal_pubsub_markers(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            MODULE.write_smoke_sources(root, "/probe", "payload")
            behaviour = (root / "Assets/R2FUPlayerSmoke/R2FUPlayerSmokeBehaviour.cs").read_text()
            builder = (root / "Assets/Editor/R2FUPlayerSmokeBuilder.cs").read_text()

            self.assertIn(MODULE.MARKER_SAME_PROCESS_LIFECYCLE, behaviour)
            self.assertIn("DestroyNow", behaviour)
            self.assertIn(MODULE.MARKER_INTERNAL_PUBSUB, behaviour)
            self.assertIn("BuildTarget.StandaloneLinux64", builder)
            self.assertIn("SetScriptingBackend", builder)

    def test_artifact_provenance_reads_sha_from_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            zip_path = pathlib.Path(directory) / "artifact.zip"
            with zipfile.ZipFile(zip_path, "w") as archive:
                archive.writestr(
                    "Ros2ForUnity/metadata_ros2_for_unity.xml",
                    "<ros2_for_unity><version><sha>abc123</sha></version></ros2_for_unity>",
                )

            self.assertEqual(MODULE.artifact_r2fu_commit(zip_path), "abc123")


if __name__ == "__main__":
    unittest.main()
