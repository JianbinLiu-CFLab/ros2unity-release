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

## Release Checklist

1. Merge all release changes and version-reference updates into `ros2cs`
   `main`.
2. Tag the merged `ros2cs` commit selected for the release and record its exact SHA.
3. Run `Scripts\release\bump_ros2unity_versions.py` with the release versions
   and an explicit `--ros2cs-sha <tagged ros2cs SHA>`, first with `--dry-run`.
   Merge the resulting `ros2-for-unity` version references and `ros2cs.repos`
   pin through a PR. A `ros2cs` commit that another repository already pins
   must keep its SHA, so merge such PRs with a merge commit, never a squash.
4. Tag the final merged `ros2-for-unity` commit with the same release tag.
   Check that both remote tags resolve to the expected commits and that
   `ros2cs.repos` pins the tagged `ros2cs` commit.
5. Build the Humble, Jazzy and Lyrical Windows release ZIPs with clean
   `--release-tag` rebuilds or the Windows release matrix.
6. Build the Jazzy Ubuntu WSL2 ZIP with `--release-tag` from the same
   tagged source commits. Put each ZIP, checksum and manifest under the same
   versioned artifact root used by the publisher.
7. Verify the Windows native inventory and inspect the packaged Ubuntu shared
   libraries for RPATH and RUNPATH entries. Neither search path may contain a
   standalone dot component.
8. Collect Unity evidence on the rebuilt ZIPs with R2FU `tests\UnityTestHost`
   EditMode and PlayMode, Mono/IL2CPP host Players, and F-12 domain reload with
   an external observer. Run Windows Player smoke for all three distros,
   including Lyrical with Zenoh, and Jazzy Linux Player smoke under WSL2.
9. Create and sign the build attestation on the trusted builder, then run the
   publisher in dry-run mode with that attestation. Publish after validation
   passes.

See [Scripts/README.md](Scripts/README.md) for the commands.
