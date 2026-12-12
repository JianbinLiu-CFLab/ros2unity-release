# artifacts

Local build outputs and validation evidence of the ros2unity workspace. Only this README is tracked
by the `ros2unity-release` repository; everything else here is ignored (`/artifacts/*` in
`.gitignore`). Published ZIPs live on the GitHub releases of
https://github.com/JianbinLiu-CFLab/ros2-for-unity.

## Layout

| Path | Content | Written by |
|---|---|---|
| `ros2-for-unity/<distro>/windows_x86_64/` | Current canonical Windows standalone ZIP per distro, with `.sha256.txt` and `.manifest.json` | `Scripts\rebuild\rebuild_r2fu_<distro>_windows_zip.py` (`--release-tag` for a release build) |
| `ros2-for-unity/jazzy/ubuntu_wsl2_x86_64/` | Current Jazzy Linux standalone ZIP built in WSL2 Ubuntu 24.04 | `Scripts\rebuild\rebuild_r2fu_jazzy_ubuntu_wsl2_zip.py` |
| `ros2-for-unity/v1.1.0/` | Published Windows ZIPs in `<distro>/windows_x86_64/`, Jazzy Ubuntu WSL2 ZIP in `jazzy/ubuntu_wsl2_x86_64/`, and `evidence/INDEX.md`. The three Windows ZIPs are the native plugin inventory baseline. | `Scripts\validate\fetch_r2fu_inventory_baseline.py` restores the Windows baseline ZIPs using the pinned SHA-256 values |
| `ros2-for-unity/v1.0.0/` | Historical release ZIPs and `evidence/INDEX.md` | Preserved from the v1.0.0 release builds |
| `ros2-for-unity/v1.0.0-rc.2/` | Published prerelease Windows ZIPs, the local Jazzy Ubuntu WSL2 ZIP, and `evidence/INDEX.md` | Copied after the rc.2 release builds |
| `ros2-for-unity/v1.0.0-rc.1/` | The `v1.0.0-rc.1` ZIPs and `evidence/`. Tagged but never published as a GitHub release, so only this local copy exists | Copied after the rc.1 release builds |
| `ros2-for-unity/b6-ae3026d/`, `ros2-for-unity/b6-4ddf076/` | Plan30 B6 evidence only (logs, reports); their ZIPs were removed | Plan30 |
| `ros2-for-unity/plan31/` | Plan31 (Windows long-path typesupport loading) evidence: `w0`-`w6`, `crt`, and `w5` (fresh-process harness, depth sweep, Unity rows, ZIP SHA check against rc.1) | Plan31 runs |
| `rclnet-unity2foxglove-package-draft/` | Offline Rcl.NET Unity runtime draft package for Unity2Foxglove; not a release artifact | rclnet spike |

## Rules

- A rebuild overwrites the canonical `<distro>/<platform>/` ZIP. Copy a ZIP into a tag or plan folder
  before rebuilding when it is still needed as evidence or as a baseline.
- Only the SHA-256 in the `.sha256.txt` next to a ZIP and in its manifest identifies it; folder names
  do not. The baseline hashes are pinned in `Scripts\validate\native_inventory_baseline.json`.
- The ZIPs on the GitHub release are authoritative for a published tag.
