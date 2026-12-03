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
    rebuild\        one-command rebuild entrypoints and validation ladder
    env\            ROS 2 environment launchers
    package\        zip packaging implementation and tests
    smoke\          Unity Player and WSL2 smoke helpers
  third-party\      optional local research/vendor checkouts
    ros2cs\         independent git checkout (ignored)
    ros2-for-unity\ independent git checkout (ignored)
  artifacts\        generated zip outputs (ignored)
  .build\           build/test scratch data (ignored)
  ros2-windows\     local ROS 2 root links (ignored)
```

## Current Policy

- Do not track generated artifacts, build outputs, or nested repository contents.
- Keep `ros2cs` and `ros2-for-unity` commits, PRs, and releases in their own repos.
- Use this repo to make the release process reproducible for the Humble, Jazzy
  and Lyrical Windows artifacts, the Jazzy Ubuntu WSL2 ZIP, and Unity Player
  smoke on Windows and Linux (WSL2).
- Release order: tag `ros2cs` first, pin it in `ros2-for-unity`, tag
  `ros2-for-unity`, rebuild every artifact with `--clean --release-tag`, then
  publish. Suffixed tags (`-rc.N`) are published as prereleases.

## Release Checklist

1. Both source repositories are merged to `main`; `ros2cs.repos` pins the
   `ros2cs` release commit (merge commits only; never squash a pinned PR).
2. `Scripts\release\bump_ros2unity_versions.py --dry-run`, then apply it on a
   branch in each source repository and merge through PRs.
3. Tags exist on GitHub for both repositories and point at the merged commits.
4. Clean `--release-tag` rebuilds for Humble, Jazzy and Lyrical pass the full
   validation ladder.
5. Unity evidence on the rebuilt ZIPs: R2FU `tests\UnityTestHost` EditMode and
   PlayMode, Mono/IL2CPP host Players, and `Scripts\smoke` Player smoke on
   Windows (all distros) and Linux (Jazzy).
6. `Scripts\release\publish_r2fu_windows_release.py --dry-run`, then publish.

See [Scripts/README.md](Scripts/README.md) for the commands.
