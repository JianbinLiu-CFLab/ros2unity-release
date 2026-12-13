# ros2unity-release

Reproducible release workspace for the JianbinLiu-CFLab `ros2cs` and
`ros2-for-unity` forks.

This repository owns the release orchestration layer: workspace scripts, ROS 2
environment launchers, artifact packaging, smoke validation, and evidence notes.
The source repositories remain independent nested checkouts and are intentionally
ignored by this repository.

## Workspace Layout

```text
<workspace>
  Scripts\          release/build/validation orchestration
    rebuild\        one-command rebuild entrypoints
    validate\       Windows validation ladder and asset validators
    env\            ROS 2 environment launchers
    package\        zip packaging implementation
    smoke\          Unity Player and WSL2 smoke helpers
    release\        GitHub release publishing and version bump helpers
    benchmark\      ros2cs spin benchmark A/B helper
    firewall\       Unity firewall rule helper
    tests\          unit tests for the script folders
  docs\releases\    dated release evidence records
  third-party\      local checkouts, listed with versions in third-party\README.md
    ros2cs\         independent git checkout (ignored)
    ros2-for-unity\ independent git checkout (ignored)
    zenoh-c\        licence and crate inventory reference (ignored)
    rclnet\         research reference (ignored)
  artifacts\        generated ZIPs and evidence, see artifacts\README.md (ignored)
  .build\           build/test scratch data (ignored)
  ros2-windows\     local ROS 2 root links (ignored)
```

## Current Policy

- Do not track generated artifacts, build outputs, or nested repository contents.
- Keep `ros2cs` and `ros2-for-unity` commits, PRs, and releases in their own repos.
- Use this repo to make the release process reproducible. It produces three kinds of output:
  - Release artifacts: the Humble, Jazzy and Lyrical Windows ZIPs and the
    Jazzy Ubuntu x86_64 ZIP built in WSL2. Each ZIP is published with its
    checksum and manifest.
  - Runtime evidence: Unity Player smoke on Windows and Linux (WSL2).
- Suffixed tags (`-rc.N`) are published as prereleases.

## Release Workflow

Use placeholders consistently throughout a release:

- `<release-tag>`: target annotated tag (for example `vX.Y.Z`; suffixed tags such as `-rc.N` publish as prereleases)
- `<ros2cs-sha>`, `<r2fu-sha>`, `<orchestration-sha>`: exact commits for `ros2cs`, `ros2-for-unity`, and `ros2unity-release`
- `<artifact-root>`: versioned output directory, `.\artifacts\ros2-for-unity\<release-tag>`

Locate previous-release references dynamically rather than relying on hardcoded history:

- Previous baseline tag, local path, and expected Windows ZIP digests: `Scripts\validate\native_inventory_baseline.json`
- Previous evidence layout and command records: `<prev-artifact-root>\evidence\INDEX.md`
- Release-note structure: `gh release view --repo <owner>/<repo>` against each repository's current Latest release
- Detailed CLI flags, recovery steps, and signing setup: [Scripts/README.md](Scripts/README.md) and [OpenSSH/README.md](OpenSSH/README.md)

### 1. Preflight

Before tagging or building, verify the starting state and stop if anything disagrees:

- `ros2cs`, `ros2-for-unity`, and `ros2unity-release` are clean on local `main` and aligned with `origin/main` (fast-forward only if behind).
- `<release-tag>` does not already have a GitHub Release (including drafts) in any of the three repositories.
- If an upstream source repository is already tagged at `<release-tag>`, record its exact commit SHA and never move or re-tag it.
- No other build, test run, or Unity session is using the workspace. Do not clean existing worktrees or `.build` directories indiscriminately.

### 2. Tag Source Repositories

`Scripts\release\bump_ros2unity_versions.py` updates version references in **both** `ros2cs` and `ros2-for-unity` and requires `--ros2cs-version` and `--r2fu-version`. Run version updates in two stages so the tagged `ros2cs` commit already carries its own updated version references:

1. Before tagging `ros2cs`, update and merge `ros2cs` version references and all release changes into `ros2cs` `main` using merge commits (never squash a PR whose commit SHA will be pinned).
2. If `<release-tag>` does not yet exist on `ros2cs`, create and push annotated tag `<release-tag>` on the selected commit; if it already exists, skip tag creation and never move or re-tag it. Record `<ros2cs-sha>`.
3. If `ros2-for-unity` version references or `ros2cs.repos` still need updating, preview and apply with all required flags, then merge the resulting `ros2-for-unity` PR via merge commit:

   ```powershell
   python .\Scripts\release\bump_ros2unity_versions.py --ros2cs-version <release-tag> --r2fu-version <release-tag> --ros2cs-sha <ros2cs-sha> --dry-run
   python .\Scripts\release\bump_ros2unity_versions.py --ros2cs-version <release-tag> --r2fu-version <release-tag> --ros2cs-sha <ros2cs-sha>
   ```

4. Confirm `ros2-for-unity` `main` CI is green and `ros2cs.repos` pins `<ros2cs-sha>`.
5. If `<release-tag>` does not yet exist on `ros2-for-unity`, create and push annotated tag `<release-tag>` on `ros2-for-unity` `main`; if it already exists, skip creation and never move it. Record `<r2fu-sha>`.
6. Before starting builds, verify both remote tags resolve to the expected commits:
   - Remote `ros2cs` `<release-tag>` SHA == `<ros2cs-sha>` == `ros2-for-unity\ros2cs.repos` pin
   - Remote `ros2-for-unity` `<release-tag>` SHA == `<r2fu-sha>`

### 3. Build Release ZIPs in an Isolated Snapshot

Keep the canonical checkouts untouched during long builds:

1. Create a `git archive` snapshot of `ros2unity-release` at `<orchestration-sha>` under `.build\` and link `ros2-windows` and `artifacts` into it via directory junctions.
2. Place clean checkouts of `ros2cs` (`<ros2cs-sha>`) and `ros2-for-unity` (`<r2fu-sha>`) inside the snapshot (for example `src\ros2cs` and `src\ros2-for-unity`), and point `src\ros2-for-unity\src\ros2cs` to the snapshot's `ros2cs` checkout.
3. From the snapshot root, build the three Windows ZIPs **sequentially** (not in parallel) using the distro wrappers so outputs land in the versioned directory:

   ```powershell
   $releaseRoot = ".\artifacts\ros2-for-unity\<release-tag>"
   python .\Scripts\rebuild\rebuild_r2fu_<distro>_windows_zip.py --clean --release-tag <release-tag> --parallel-workers <N> --r2fu-root .\src\ros2-for-unity --ros2cs-root .\src\ros2cs --output-dir "$releaseRoot\<distro>\windows_x86_64"
   ```

   - Use `--parallel-workers 4` for Humble (higher concurrency has caused intermittent build failures) and `8` for Jazzy and Lyrical.
   - Prefer the distro wrappers over `rebuild_r2fu_windows_release_matrix.py` when targeting a versioned release directory, because the matrix script writes to the unversioned default artifact paths.
   - If Humble fails mid-build, keep the first failure log and try building the failing package in isolation (such as `geometry_msgs`) before retrying the full rebuild; if the isolated build also fails, stop and investigate.

4. Build the Jazzy Ubuntu WSL2 ZIP from the same tagged checkouts into the same versioned root:

   ```powershell
   python .\Scripts\rebuild\rebuild_r2fu_jazzy_ubuntu_wsl2_zip.py --distro Ubuntu --release-tag <release-tag> --r2fu-root .\src\ros2-for-unity --ros2cs-root .\src\ros2cs --workspace-name r2fu-<release-tag>-jazzy --output-dir "$releaseRoot\jazzy\ubuntu_wsl2_x86_64"
   ```

5. For every build, verify exit code `0`, `0` errors and `0` failures in `ros2cs_tests` and `colcon test-result`, and passing asset sanity checks.

### 4. Sequential Verification

Run Unity and ROS validations **sequentially** (never overlap host tests, domain reload checks, or Player smoke runs, as they share ROS discovery and the Unity licensing client). Always pass `--unity-editor` explicitly, record the exact Editor version in evidence, and keep `--scratch-root` inside the workspace/snapshot root (for example `.build\smoke\...`).

- **Digest, metadata, and packaging**: Verify each `.sha256.txt` sidecar matches its ZIP's SHA-256 digest. Verify `.manifest.json` and embedded ZIP metadata files agree on `<release-tag>`, `<ros2cs-sha>`, `<r2fu-sha>`, and `ros2cs.repos` (matching both remote tags). Confirm license files and `StreamingAssets` resource indexes are present and no `ros2cs_abi_test_interfaces` files are packaged.
- **Native inventory diff**: Compare the three Windows ZIPs against the baseline in `Scripts\validate\native_inventory_baseline.json`. For the Jazzy Ubuntu WSL2 ZIP (not tracked by the Windows baseline JSON), fetch the previous trusted Linux ZIP from the prior release, verify its SHA-256 digest, and compare its `.so` inventory separately. List any added or removed libraries and stop to review unexpected diffs.
- **Windows OpenSSL pairing**: Confirm Humble packages a matched OpenSSL 1.1 pair and Jazzy/Lyrical each package a matched OpenSSL 3 pair, with each pair coming from the same directory in the selected ROS 2 environment.
- **Linux closure and ELF paths**: Run `ros2-for-unity`'s `docker/check_native_closure.sh` against the extracted Linux plugin directory, and inspect with `readelf -d` to ensure neither `RPATH` nor `RUNPATH` contains a standalone `.` component.
- **Unity verification** (primarily verified on Unity 6000.3 with Linux Build Support):
  - **Explicit artifact binding**: Pass the versioned ZIP path explicitly to every Unity run (`-ReleaseZip` for `prepare_host.ps1`, `--artifact-zip` for `smoke_r2fu_windows_player.py`) rather than relying on unversioned default paths. For formal release verification, do not pass `-SourceCheckout` to `prepare_host.ps1` (it overwrites the ZIP's `Scripts` and `link.xml`). Bind Unity test evidence to the exact release artifact via the ZIP SHA-256 recorded in `test-input.json` and smoke summary JSONs, and take the `ros2cs` and `ros2-for-unity` commit SHAs from the verified `.manifest.json` and embedded ZIP metadata.
  - `tests\UnityTestHost` on a Unity 6 Editor with Linux Build Support (6000.3 line) for all three Windows distros: EditMode, PlayMode, Mono Player, and IL2CPP Player, invoked via `run_host.cmd` with PowerShell engine and archive module versions recorded from `test-input.json`.
  - Domain reload (F-12) with an external observer for all three Windows distros on Unity 6000.3.
  - Windows Player smoke across all three distros (Mono and IL2CPP), plus Lyrical with Zenoh (`rmw_zenoh_cpp`) and a Zenoh router for both scripting backends.
  - Jazzy Linux Player smoke built from Windows using the Unity 6 Editor with Linux Build Support (6000.3 line) and executed in WSL2 Ubuntu (Mono and IL2CPP); confirm logs contain no `UnsatisfiedLinkError` or `DllNotFoundException`.
- **Evidence archive**: Copy logs and summaries into `<artifact-root>\evidence\` and write `INDEX.md` following the previous release's format, including any failure-recovery notes and any skipped checks with reasons.

### 5. Sign and Publish

Proceed only after all builds and validations pass and both remote tags still resolve to `<ros2cs-sha>` and `<r2fu-sha>`. Run signing and publication from the `ros2unity-release` checkout at `<orchestration-sha>`:

1. Generate and sign the release attestation using the local OpenSSH signer (see [OpenSSH/README.md](OpenSSH/README.md)):

   ```powershell
   $releaseArgs = @("--release-tag", "<release-tag>", "--include-jazzy-wsl2", "--artifact-root", ".\artifacts\ros2-for-unity\<release-tag>")
   python .\Scripts\release\publish_r2fu_windows_release.py @releaseArgs --write-attestation .\OpenSSH\release-attestation-<release-tag>.json
   pwsh -NoProfile -File .\Scripts\release\Initialize-R2fuReleaseSigner.ps1 -Attestation .\OpenSSH\release-attestation-<release-tag>.json
   $trustArgs = @("--attestation", ".\OpenSSH\release-attestation-<release-tag>.json", "--allowed-signers", ".\OpenSSH\allowed_signers")
   python .\Scripts\release\publish_r2fu_windows_release.py @releaseArgs @trustArgs --dry-run
   ```

   - Never overwrite an existing attestation file; pick a new filename if needed. Regenerate and re-sign if any ZIP or sidecar changes.
   - Never print, copy, commit, or place private signing keys in evidence.
2. After `--dry-run` succeeds, run the same command without `--dry-run`. The publisher creates a draft release, verifies all 12 uploaded asset digests against the attestation, and publishes only after verification passes (suffixed tags such as `-rc.N` are published with `--prerelease` automatically). If it fails mid-way, follow *Recover a Failed Draft* in [Scripts/README.md](Scripts/README.md#recover-a-failed-draft) and confirm before deleting any draft.
3. Use `gh release edit` on `ros2-for-unity` to set the title (`ROS2 For Unity <release-tag>`) and structured body matching the previous Latest release: the 4 ZIPs and SHA-256 digests, actual changes since the previous release (explicitly noting if no new ROS runtime API was added), source commits, verification summary, and scope notes.
4. Create the `ros2cs` GitHub Release on its `<release-tag>` tag (no binary assets; pass `--prerelease` for suffixed tags), noting any post-tag commits on `main` that are intentionally outside the tag.
5. Verify release flags across `ros2cs` and `ros2-for-unity`, and confirm all 12 `ros2-for-unity` asset digests match local SHA-256 values:

   | Flag | Stable release (`vX.Y.Z`) | Prerelease (`-rc.N`) |
   |---|---|---|
   | Draft | `false` | `false` |
   | Prerelease | `false` | `true` |
   | Latest | `true` | `false` |

### 6. Update Inventory Baseline and Tag the Release Repo

For **prereleases (`-rc.N`)**, do not advance the stable `native_inventory_baseline.json` unless explicitly intended; tag `<release-tag>` on `ros2unity-release` and create a prerelease (`Draft=false`, `Prerelease=true`, `Latest=false`).

For **stable releases (`vX.Y.Z`)**:

1. On a new feature branch in `ros2unity-release`, update `Scripts\validate\native_inventory_baseline.json` (tag, `localDir`, and the three Windows ZIP SHA-256 digests) and `artifacts\README.md`.
2. Verify:
   - `python .\Scripts\validate\fetch_r2fu_inventory_baseline.py --ros-distro all` reports `present` locally.
   - Running the fetcher against an empty `--workspace-root` downloads all baseline ZIPs from GitHub with matching SHA-256 digests.
   - `python -m unittest discover -s .\Scripts\tests -t .\Scripts` passes.
3. Open a PR; once all required CI checks and PR reviews pass, merge with a **merge commit**.
4. Create and push annotated tag `<release-tag>` on the merge commit, create the `ros2unity-release` GitHub Release (recording `<orchestration-sha>` used to build the ZIPs), and confirm `Draft=false`, `Prerelease=false`, `Latest=true`.

### Release Hygiene Rules

- Never push directly to `main`, never push to upstream reference repositories, and never modify or re-point existing tags.
- Use merge commits when merging PRs whose commits are pinned or referenced across repositories; delete only temporary feature branches created for the release.
- Never claim build, test, packaging, or smoke success without running the command and checking its exit code and logs.
- At release completion, record a concise summary table covering: the three tag SHAs, the four ZIP paths/SHA-256 digests/entry counts, verification outcomes, links and `Latest` status for all three releases, native inventory diffs relative to the previous baseline, and any unrun checks with reasons.

See [Scripts/README.md](Scripts/README.md) and [OpenSSH/README.md](OpenSSH/README.md) for detailed command options.
