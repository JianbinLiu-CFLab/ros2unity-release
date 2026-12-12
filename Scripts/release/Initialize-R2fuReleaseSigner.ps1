# Copyright (c) 2026 Jianbin Liu.
# SPDX-License-Identifier: Apache-2.0
#Requires -Version 7.0

[CmdletBinding()]
param(
    [string]$WorkspaceRoot = (Join-Path $PSScriptRoot '..\..'),
    [string]$Attestation
)

$ErrorActionPreference = 'Stop'
$workspacePath = (Resolve-Path -LiteralPath $WorkspaceRoot).Path
$gitLocation = @(git -C $workspacePath rev-parse --is-inside-work-tree --show-prefix --show-toplevel)
if ($LASTEXITCODE -ne 0 -or $gitLocation.Count -ne 3 -or $gitLocation[0] -ne 'true' -or $gitLocation[1]) {
    throw "Use the release repository root as WorkspaceRoot."
}
$repoRoot = (Resolve-Path -LiteralPath $gitLocation[2]).Path
$directory = Join-Path $repoRoot 'OpenSSH'
$key = Join-Path $directory 'release-builder-key'
$public = "$key.pub"
$allowedSigners = Join-Path $directory 'allowed_signers'
$tracked = @(git -C $repoRoot ls-files -- OpenSSH)
if ($LASTEXITCODE -ne 0) {
    throw "Could not inspect signing paths in the Git index."
}
if ($tracked | Where-Object { $_ -cne 'OpenSSH/README.md' }) {
    throw "Only OpenSSH/README.md may be tracked."
}
foreach ($ignoredPath in @('OpenSSH/release-builder-key', 'OpenSSH/release-builder-key.pub', 'OpenSSH/allowed_signers')) {
    git -C $repoRoot check-ignore -q -- $ignoredPath
    if ($LASTEXITCODE -ne 0) {
        throw "$ignoredPath must be ignored by Git."
    }
}

$sshKeygen = Join-Path $env:SystemRoot 'System32\OpenSSH\ssh-keygen.exe'
if (-not (Test-Path -LiteralPath $sshKeygen -PathType Leaf)) {
    $sshKeygen = (Get-Command ssh-keygen.exe -CommandType Application).Source
}
$owner = [System.Security.Principal.WindowsIdentity]::GetCurrent().User
$system = [System.Security.Principal.SecurityIdentifier]::new('S-1-5-18')
New-Item -Path $directory -ItemType Directory -Force | Out-Null

function Protect-SigningPath([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
        throw "Signing storage must be a regular path: $Path"
    }
    $acl = if ($item.PSIsContainer) {
        [System.Security.AccessControl.DirectorySecurity]::new()
    } else {
        [System.Security.AccessControl.FileSecurity]::new()
    }
    $acl.SetAccessRuleProtection($true, $false)
    $inheritance = if ($item.PSIsContainer) { 'ContainerInherit,ObjectInherit' } else { 'None' }
    foreach ($identity in @($owner, $system)) {
        $rule = [System.Security.AccessControl.FileSystemAccessRule]::new(
            $identity, 'FullControl', $inheritance, 'None', 'Allow'
        )
        $acl.AddAccessRule($rule)
    }
    [System.IO.FileSystemAclExtensions]::SetAccessControl($item, $acl)
}

Protect-SigningPath $directory
if (-not (Test-Path -LiteralPath $key) -and -not (Test-Path -LiteralPath $public)) {
    if (Test-Path -LiteralPath $allowedSigners) {
        throw "A trust file already exists. Restore its enrolled signing key."
    }
    $startInfo = [System.Diagnostics.ProcessStartInfo]::new($sshKeygen)
    $startInfo.UseShellExecute = $false
    foreach ($argument in @('-q', '-t', 'ed25519', '-N', '', '-C', 'r2fu-release-builder', '-f', $key)) {
        $startInfo.ArgumentList.Add($argument)
    }
    $keygenProcess = [System.Diagnostics.Process]::Start($startInfo)
    try {
        $keygenProcess.WaitForExit()
        if ($keygenProcess.ExitCode -ne 0) {
            throw "OpenSSH key generation failed with exit code $($keygenProcess.ExitCode)."
        }
    } finally {
        $keygenProcess.Dispose()
    }
}
Protect-SigningPath $key
Protect-SigningPath $public
$derivedKey = (& $sshKeygen -y -f $key) -replace '^(\S+\s+\S+).*$', '$1'
if ($LASTEXITCODE -ne 0) {
    throw "Could not derive the signing public key."
}
$storedKey = (Get-Content -Raw -LiteralPath $public).Trim() -replace '^(\S+\s+\S+).*$', '$1'
if ($derivedKey -cne $storedKey) {
    throw "The signing public key does not correspond to the private key."
}
$trustEntry = "r2fu-release-builder namespaces=""ros2unity-release"" $storedKey"
if (Test-Path -LiteralPath $allowedSigners) {
    Protect-SigningPath $allowedSigners
    if ((Get-Content -Raw -LiteralPath $allowedSigners).Trim() -cne $trustEntry) {
        throw "The signing key differs from the enrolled allowed signer."
    }
} else {
    [System.IO.File]::WriteAllText($allowedSigners, "$trustEntry"+[Environment]::NewLine)
    Protect-SigningPath $allowedSigners
}

if ($Attestation) {
    $payload = (Resolve-Path -LiteralPath $Attestation).Path
    if (Test-Path -LiteralPath "$payload.sig") {
        throw "The detached signature already exists."
    }
    & $sshKeygen -Y sign -f $key -n ros2unity-release $payload
    if ($LASTEXITCODE -ne 0) {
        throw "OpenSSH attestation signing failed with exit code $LASTEXITCODE."
    }
}
Write-Output "Allowed signers: $allowedSigners"
