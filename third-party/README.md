# third-party

Local checkouts used by this release workspace. This repository tracks only this README; the
checkouts under this directory are ignored so the release repository does not redistribute external
source trees by accident.

## Checkouts

State recorded on 2026-12-08. Refresh the commit column with the command below the table.

| Directory | Repository | Upstream | Version in use | Purpose |
|---|---|---|---|---|
| `ros2cs` | https://github.com/JianbinLiu-CFLab/ros2cs | https://github.com/RobotecAI/ros2cs (reference only) | `main`, `6dcfc1a`; release tags `v1.0.0-rc.*` | Canonical ros2cs checkout; `ros2-for-unity/src/ros2cs` is a junction to it |
| `ros2-for-unity` | https://github.com/JianbinLiu-CFLab/ros2-for-unity | https://github.com/RobotecAI/ros2-for-unity (reference only) | `main`, `c6af012`; release tags `v1.0.0-rc.*`; pins ros2cs in `ros2cs.repos` | Source of the release ZIPs |
| `zenoh-c` | https://github.com/eclipse-zenoh/zenoh-c | same | tag `1.8.0` (`7b84786`), the version `zenoh_cpp_vendor` 0.10.4 builds for Lyrical | Licence and crate inventory of `zenohc.dll` for `THIRD_PARTY_NOTICES.md` §4 in ros2-for-unity; not built here |
| `rclnet` | https://github.com/JianbinLiu-CFLab/rclnet | https://github.com/noelex/rclnet | `main`, `cb53033` | Research reference for rclnet-inspired ros2cs hardening; not part of any release |

```powershell
Get-ChildItem D:\ros2unity\third-party -Directory | ForEach-Object { "{0}: {1}" -f $_.Name, (git -C $_.FullName log -1 --format="%h %cs %D") }
```

## Restore

```powershell
git clone https://github.com/JianbinLiu-CFLab/ros2cs.git third-party\ros2cs
git clone https://github.com/JianbinLiu-CFLab/ros2-for-unity.git third-party\ros2-for-unity
git clone --branch 1.8.0 https://github.com/eclipse-zenoh/zenoh-c.git third-party\zenoh-c
git clone https://github.com/JianbinLiu-CFLab/rclnet.git third-party\rclnet
```

Then replace `third-party\ros2-for-unity\src\ros2cs` with a junction to `third-party\ros2cs` (do not keep
a second ros2cs copy):

```powershell
New-Item -ItemType Junction -Path third-party\ros2-for-unity\src\ros2cs -Target third-party\ros2cs
```

In the forks, `origin` is the JianbinLiu-CFLab repository. An `upstream` remote, where present
(RobotecAI for `ros2-for-unity`), is fetch-only: its push URL is set to `DISABLED`.

## zenoh-c crate inventory

The zenoh-c 1.8.0 `Cargo.lock` locks zenoh 1.7.2 from `main`, while its `Cargo.toml` asks for
`release/1.8.0`, so the crate list is resolved from a scratch copy (never in this checkout):

```powershell
cargo metadata --format-version 1 --features shared-memory,unstable --filter-platform x86_64-pc-windows-msvc
```

The features are those `zenoh_configure.h` of the shipped Lyrical build reports. The repository's
`rust-toolchain.toml` selects Rust 1.93.0, which rustup installs on first use.

## Attribution

When code or design is copied from a third-party project into `ros2cs`, `ros2-for-unity`, or release
scripts, preserve the upstream license and add source attribution in the receiving file or
documentation.
