# Release signing with OpenSSH

Use the Windows OpenSSH client or another installed OpenSSH client that supports
`ssh-keygen -Y`. Run these commands from the release repository with PowerShell 7.

## Initialize the local signer

```powershell
pwsh -NoProfile -File .\Scripts\release\Initialize-R2fuReleaseSigner.ps1
```

The script creates a dedicated Ed25519 key and enrolls its public key in
`OpenSSH/allowed_signers` for the `ros2unity-release` namespace. It limits
access to the current Windows user and SYSTEM. Keep the local private key under
the release builder's control. Git tracks this guide. The key, public key
and allowed-signers file stay in the local ignored directory.

## Sign a build

After verifying the release artifacts, use the publisher's `--write-attestation`
mode to create the build attestation. Sign it with the configured local key.

```powershell
pwsh -NoProfile -File .\Scripts\release\Initialize-R2fuReleaseSigner.ps1 -Attestation .\OpenSSH\release-attestation.json
```

Run the signer from the release repository checkout. When invoking it from a
build snapshot, pass `-WorkspaceRoot` with the path to that Git checkout.

Pass the attestation, its detached signature, and the trusted allowed-signers
file to the publisher. See [Release Publishing](../Scripts/README.md#release-publishing)
for the dry-run and publication commands. Use a separately provisioned
allowed-signers file when publishing from another machine.

## Trust boundary

Building a release runs the scripts and build hooks of the selected ros2cs and
ros2-for-unity revisions (`get_repos.ps1`, `build.ps1`, `build.sh`, CMake and
colcon) as the current Windows user. That user can read the passphrase-free
signing key and use the authenticated `gh` session. The tag, clean-tree, pin,
attestation and digest checks prove which bytes were built and published. They
do not isolate the code that runs during the build.

Build only revisions whose changes the release owner has reviewed. If other
people can get changes into a release revision, build in a disposable account,
VM or container that holds neither the key nor GitHub credentials, and sign and
publish from a separate account that only receives the finished ZIPs and
manifests.
