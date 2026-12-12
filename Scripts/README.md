# Workspace Scripts

Run commands from the workspace root. The common path is:

```powershell
python .\Scripts\rebuild\rebuild_r2fu_jazzy_windows_zip.py --parallel-workers 8
```

## Directory Map

```text
Scripts\
  rebuild\   user-facing rebuild commands (Windows ZIPs, release matrix, WSL2 ZIP)
  validate\  Windows validation ladder, asset validators, native inventory baseline
  package\   zip packaging implementation
  smoke\     Unity Player and WSL2 smoke validation helpers
  env\       ROS 2 Humble/Jazzy/Lyrical environment launchers
  firewall\  Unity firewall rule helper
  release\   GitHub release publishing and version bump helper
  benchmark\ ros2cs spin benchmark A/B helper
  tests\     unit tests, one subfolder per script folder
```

Run all script unit tests:

```powershell
python -m unittest discover -s .\Scripts\tests -t .\Scripts
```

### Python and ZIP Compatibility

The shared ZIP validator supports CPython 3.10 through 3.14. The central
directory preflight uses the private `zipfile._EndRecData()` API to check the
index size and declared member count before `ZipFile` loads the entries.
Run the ZIP32, ZIP64 and index-limit checks with each CPython version when
changing the preflight or expanding the supported range.

```powershell
python -B -m unittest Scripts.tests.validate.test_validate_r2fu_native_plugin_inventory.R2FUZipCompatibilityTests
```

## Rebuild Entry Points

Use the distro-specific wrappers for normal work:

```powershell
python .\Scripts\rebuild\rebuild_r2fu_humble_windows_zip.py --parallel-workers 8
python .\Scripts\rebuild\rebuild_r2fu_jazzy_windows_zip.py --parallel-workers 8
python .\Scripts\rebuild\rebuild_r2fu_lyrical_windows_zip.py --parallel-workers 8
```

These wrappers call the shared implementation:

```text
Scripts\rebuild\rebuild_r2fu_windows_zip.py
```

`rebuild_r2fu_windows_zip.py` is the generic rebuild-and-package orchestrator.
It parses common options such as `--clean`, `--dry-run`, `--parallel-workers`,
and `--ros-distro`; then it runs the validation ladder and packages the staged
asset into a zip, `.sha256.txt`, and `.manifest.json`.

You can call the generic implementation directly when scripting:

```powershell
python .\Scripts\rebuild\rebuild_r2fu_windows_zip.py --ros-distro humble --parallel-workers 8
python .\Scripts\rebuild\rebuild_r2fu_windows_zip.py --ros-distro lyrical --parallel-workers 8
```

## Release Gate

Pass `--release-tag` only for a publishable artifact, after both source
repositories have been merged and tagged. The gate fails before a build unless
both checked-out `HEAD`s are exactly that tag, both worktrees are clean, and
`ros2-for-unity\ros2cs.repos` pins the same `ros2cs` commit. After the normal
validation ladder, it also requires all four packaged metadata files to agree
on the selected ROS distro, their source SHA, and the release tag. The passed
identity is recorded in the output manifest.

Use the tagged source checkouts for each rebuild and write the ZIPs and
sidecars under a versioned candidate directory. Reserve the published
version directory for the fixed inventory baseline. Restore that baseline
before a release rebuild using the command in the [validation ladder](#validation-ladder).

```powershell
$releaseCandidateRoot = ".\artifacts\ros2-for-unity\candidates\v1.1.0"
python .\Scripts\rebuild\rebuild_r2fu_humble_windows_zip.py --clean --release-tag v1.1.0 --parallel-workers 4 --output-dir "$releaseCandidateRoot\humble\windows_x86_64"
python .\Scripts\rebuild\rebuild_r2fu_jazzy_windows_zip.py --clean --release-tag v1.1.0 --parallel-workers 8 --output-dir "$releaseCandidateRoot\jazzy\windows_x86_64"
python .\Scripts\rebuild\rebuild_r2fu_lyrical_windows_zip.py --clean --release-tag v1.1.0 --parallel-workers 8 --output-dir "$releaseCandidateRoot\lyrical\windows_x86_64"
```

Without `--release-tag`, the same entry points remain available for ordinary
development snapshots and do not require a release tag.

## Parallel Windows Release Matrix

For one tagged Humble/Jazzy/Lyrical Windows release, use the matrix entry
point instead of starting the three distro wrappers against the same checkout:

```powershell
python .\Scripts\rebuild\rebuild_r2fu_windows_release_matrix.py --release-tag v1.0.0-rc.1 --parallel-workers 8
```

The matrix requires clean canonical `ros2cs` and `ros2-for-unity` checkouts
with the requested tag available locally. It creates one detached `ros2cs`
worktree and one detached R2FU worktree per distro below the compact layout
`.build\m\<run-id>\<h|j|l>\{c|u}`. Each R2FU worktree receives a private
`src\ros2cs` junction to its matching ros2cs worktree, so metadata generation,
`vcs import`, build/install/log/temp roots, Unity asset staging, and ZIP inputs
cannot overlap across distros. The short layout is intentional: the matrix
preflights a known ROSIDL/MSVC generated-object path and rejects a deep
`--run-root` before it creates worktrees or artifacts.

The three complete validation/package ladders run concurrently by default
(`--max-concurrency 3`). The matrix validates all three resulting ZIPs through
the same SHA256, manifest, metadata, and packaged `ros2cs_common.dll` gate used
before publication. It does not upload a GitHub release.

Preview the exact six-worktree/three-child plan without writing anything:

```powershell
python .\Scripts\rebuild\rebuild_r2fu_windows_release_matrix.py --release-tag v1.0.0-rc.1 --parallel-workers 8 --dry-run
```

Worktrees are unlinked and removed by default after a matrix run; per-distro
logs and validation reports remain under its compact `.build\m` run root. Use
`--keep-worktrees` only when a failed build needs source-tree inspection.

## Release Publishing

Run the publisher after validation passes and the R2FU tag exists on GitHub.
For a four-ZIP release, build the Jazzy Ubuntu WSL2 archive with the same
`--release-tag` passed to the three Windows rebuilds. Store each ZIP and its
sidecars in `<artifact-root>/<distro>/<platform>`. Use the same artifact root
and lane selection when writing, verifying, and publishing the attestation.

Follow the [OpenSSH guide](../OpenSSH/README.md) to configure the local signer.
On the trusted builder, generate and sign the attestation while the validated
outputs are in protected storage.

```powershell
$releaseArgs = @(
    "--release-tag", "v1.1.0",
    "--include-jazzy-wsl2",
    "--artifact-root", ".\artifacts\ros2-for-unity\candidates\v1.1.0"
)
python .\Scripts\release\publish_r2fu_windows_release.py @releaseArgs --write-attestation .\OpenSSH\release-attestation.json
pwsh -NoProfile -File .\Scripts\release\Initialize-R2fuReleaseSigner.ps1 -Attestation .\OpenSSH\release-attestation.json
$trustArgs = @(
    "--attestation", ".\OpenSSH\release-attestation.json",
    "--allowed-signers", ".\OpenSSH\allowed_signers"
)
python .\Scripts\release\publish_r2fu_windows_release.py @releaseArgs @trustArgs --dry-run
python .\Scripts\release\publish_r2fu_windows_release.py @releaseArgs @trustArgs
```

Provision the allowed-signers file separately when using a different publisher.
Keep it outside the staging tree in a location writable by release administrators.

The publisher copies the assets into a temporary directory in its private
home and verifies every digest, embedded metadata and source identity.
It checks that the remote tag points at the attested R2FU commit and
requires the tag to exist before uploading. It refuses existing releases,
including drafts. The publisher starts a new GitHub release as a draft and
makes it public only after the API reports the expected SHA-256 digest for
every uploaded asset. An upload or verification failure leaves any created
release in draft. Suffixed tags are published as prereleases.

`--artifact-root` contains `<distro>\windows_x86_64\` for Humble, Jazzy and
Lyrical. With `--include-jazzy-wsl2`, it also contains
`jazzy\ubuntu_wsl2_x86_64\`. The four-ZIP attestation covers all twelve files.

### Recover a Failed Draft

1. Open **Releases** in the destination repository and find the exact tag.
   Confirm the release is marked **Draft** before cleanup. If it is already
   public, leave it in place and investigate the published release.
2. Identify the failure before retrying. Compare the draft asset names and
   SHA-256 digests with the signed attestation and confirm that the tag still
   resolves to the attested R2FU commit. [GitHub release assets API](https://docs.github.com/en/rest/releases/assets#list-release-assets)
3. Delete only the verified draft from the **Releases** page and keep the Git
   tag. If the failed run left no draft, proceed directly to retry after
   resolving the failure. [GitHub release management](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository#deleting-a-release)
4. Repeat the signed dry run and publication commands above with the same
   artifact root and lane selection. If the approved build outputs changed,
   generate and sign a fresh attestation at a new path on the trusted builder.

## Validation Ladder

The rebuild orchestrator calls:

```text
Scripts\validate\run_r2fu_windows_validation.ps1
```

That PowerShell script does not create a zip. It only runs the Windows validation
ladder:

- checks the selected ROS 2 Windows environment
- records the OpenSSL DLL paths selected by CMake before dependency import
- rebuilds the Ros2ForUnity standalone asset
- checks the ros2cs build cache against the recorded OpenSSL paths
- checks the staged managed/native plugins and required `StreamingAssets` entries
- runs `ros2cs_tests` and collects `colcon test-result`
- writes a validation summary JSON under `.build\reports`

With ros2cs v1.1.0, the preflight invokes the same CMake resolver used by the
build. It requires an OpenSSL 1.1 pair for Humble and an OpenSSL 3 pair for Jazzy
and Lyrical. Both DLLs must resolve to the same directory inside the selected
ROS 2 installation.

Use `-SkipBuild -Redeploy` to stage an existing standalone ros2cs install through
the normal deployment script. Reuse the prior build's `-RunRoot`, source roots,
and ROS distro. Asset sanity checks run after redeployment, and the ZIP packager
checks the packaged `StreamingAssets` entries before replacing the output.

The native plugin inventory compares the staged DLLs with the release ZIP named in
`Scripts\validate\native_inventory_baseline.json` (tag, local path and SHA-256 per
distro). Restore a missing baseline with:

```powershell
python .\Scripts\validate\fetch_r2fu_inventory_baseline.py --ros-distro all
```

The fetch script accepts a ZIP only when its SHA-256 equals the pin and never
replaces a local ZIP with another hash. Inventory validation checks that pin
against a temporary snapshot and reads the DLL list from the verified snapshot.
Without the baseline the validation still rejects DLLs from the other OpenSSL
line and prints the restore command.

The zip step happens after validation, inside `rebuild_r2fu_windows_zip.py`, via:

```text
Scripts\package\package_r2fu_windows_zip.py
```

## Outputs

Windows outputs are written to:

```text
.\artifacts\ros2-for-unity\humble\windows_x86_64
.\artifacts\ros2-for-unity\jazzy\windows_x86_64
.\artifacts\ros2-for-unity\lyrical\windows_x86_64
```

Useful rebuild options:

```powershell
python .\Scripts\rebuild\rebuild_r2fu_jazzy_windows_zip.py --clean --parallel-workers 8
python .\Scripts\rebuild\rebuild_r2fu_jazzy_windows_zip.py --dry-run
```

`--clean` removes the script-owned short build/log/temp roots before rebuilding.
`--dry-run` verifies the command ladder without rebuilding or packaging.

## Jazzy Ubuntu WSL2 Zip

The WSL2 Linux asset builder is separate from the Windows rebuild ladder:

```powershell
python .\Scripts\rebuild\rebuild_r2fu_jazzy_ubuntu_wsl2_zip.py --parallel-workers 8
```

Outputs are written to:

```text
.\artifacts\ros2-for-unity\jazzy\ubuntu_wsl2_x86_64
```

For v1.1.0, use clean tagged source checkouts and place the Ubuntu ZIP in the
same versioned artifact root as the Windows ZIPs. This example uses tagged
source clones under `src` in the release snapshot.

```powershell
$releaseCandidateRoot = ".\artifacts\ros2-for-unity\candidates\v1.1.0"
python .\Scripts\rebuild\rebuild_r2fu_jazzy_ubuntu_wsl2_zip.py --distro Ubuntu --release-tag v1.1.0 --r2fu-root .\src\ros2-for-unity --ros2cs-root .\src\ros2cs --workspace-name r2fu-v1.1.0-jazzy --output-dir "$releaseCandidateRoot\jazzy\ubuntu_wsl2_x86_64"
```

The Ubuntu ZIP contains sibling `Ros2ForUnity` and `StreamingAssets` directories.
The build and release publisher check the required ament resource indexes
under `StreamingAssets`.

Keep `ubuntu_wsl2_x86_64` in the artifact path/name for this script. It means
the Linux asset was built and closure-checked in WSL2; it does not claim native
Ubuntu runtime networking, DDS discovery, Foxglove connectivity, or product
readiness.

R2FU `build.sh` builds ros2cs in `src/ros2cs` with `--merge-install`, so the
script runs `colcon test` there with the same flags. The required-plugin check
does not expect `libssl`/`libcrypto`: R2FU does not ship OpenSSL on Linux, and
those libraries come from the target system. The closure gate runs R2FU
`docker/check_native_closure.sh` on the plugin directory: `ldd` under `env -i`
with only that directory on the search path, failing on unresolved libraries
and on dependencies that resolve into `/opt` or the WSL work root. The build
shell has ROS sourced, so a plain `ldd` there would hide missing libraries. The
R2FU checkout must include that script (`ros2-for-unity` `main` from
`1809510`).

## Unity Player Smoke

After rebuilding a zip, run a Unity Player smoke:

```powershell
python .\Scripts\smoke\smoke_r2fu_windows_player.py --timeout-seconds 120
```

Useful options:

```powershell
python .\Scripts\smoke\smoke_r2fu_windows_player.py --ros-distro lyrical --timeout-seconds 180
python .\Scripts\smoke\smoke_r2fu_windows_player.py --artifact-zip .\artifacts\ros2-for-unity\jazzy\windows_x86_64\Ros2ForUnity_jazzy_standalone_windows_x86_64.zip
```

The Player is launched without `ROS_DISTRO`, `AMENT_PREFIX_PATH`,
`COLCON_PREFIX_PATH`, or `PYTHONPATH`. The external echo command is the only
part run through the selected ROS environment wrapper.

Without `--unity-editor`, the script picks the newest Unity 6 Editor under
`C:\Program Files\Unity\Hub\Editor` whose playback engine for the target has
the selected scripting backend (`Data\PlaybackEngines\<engine>\Variations\<backend>`).
Linux IL2CPP only picks a 6000.3.x Editor, the line its toolchain packages are
verified with; with `--unity-editor` set to another version it prints a warning
and continues. Pass `--unity-editor` to pin a version; the summary JSON records
the version used. `--scratch-root` must stay inside
this workspace (for example `.build\smoke\...`).

### Linux Player smoke

```powershell
python .\Scripts\smoke\smoke_r2fu_windows_player.py --ros-distro jazzy --target linux --wsl2-distro Ubuntu --artifact-zip <linux-zip> --scripting-backend mono
python .\Scripts\smoke\smoke_r2fu_windows_player.py --ros-distro jazzy --target linux --wsl2-distro Ubuntu --artifact-zip <linux-zip> --scripting-backend il2cpp
```

- Use the Linux asset ZIP; a Windows ZIP has no `Plugins/Linux/x86_64`.
- The Player is built by the Windows Editor and runs in WSL2 under `env -i`
  with `HOME`, `PATH`, `ROS_DOMAIN_ID` and `SDL_VIDEODRIVER=dummy`. Unity 6
  Linux Players crash at startup without a display or an SDL video driver.
- The external `ros2 topic echo` runs in WSL2 with `/opt/ros/<distro>` sourced.
  If that distro is not installed in WSL2, the run is recorded as unverified.
- WSL commands use `wsl.exe -d <distro> -e ...`. With `--` instead of `-e`, the
  arguments are re-parsed by the login shell and Windows paths lose their
  backslashes.
- IL2CPP adds `com.unity.toolchain.win-x86_64-linux` and
  `com.unity.sdk.linux-x86_64` (1.1.1, for Unity 6000.3) to the generated
  project. It opens the project once with `-buildTarget Linux64` to import
  them, then builds in a second launch with `-buildTarget Linux64`. The Editor
  registers the toolchain only when the packages are already imported and the
  active build target is Linux at startup; a single launch fails with "Unable
  to find an Linux Sysroot".
- The package import launch always uses UPM, even with `--no-upm`, which only
  applies to the build launch. The summary records both as `upmMode` (build)
  and `packageImportUpmMode`.

## Firewall Helper

For Unity Editor ROS 2 / DDS smoke tests:

```powershell
.\Set-UnityFirewallRules.ps1 -Mode Install
.\Set-UnityFirewallRules.ps1 -Mode Status
.\Set-UnityFirewallRules.ps1 -Mode Remove
```

Run `Install` and `Remove` in an administrator Windows PowerShell session
from a reviewed copy in a directory writable only by administrators.
The helper uses the system NetSecurity module. `Status` can run without elevation.

## Version Bump Helper

Preview release-reference edits:

```powershell
python .\Scripts\release\bump_ros2unity_versions.py --ros2cs-version v1.0.0-rc.1 --r2fu-version v1.0.0-rc.1 --dry-run
```

Apply them after the preview looks right:

```powershell
python .\Scripts\release\bump_ros2unity_versions.py --ros2cs-version v1.0.0-rc.1 --r2fu-version v1.0.0-rc.1
```

The script updates `ros2cs` release references, `ros2-for-unity` release
references, and the `ros2cs.repos` pin. It does not commit, tag, upload
artifacts, or create GitHub releases.
