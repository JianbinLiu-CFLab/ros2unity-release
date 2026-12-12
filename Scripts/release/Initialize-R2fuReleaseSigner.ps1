# Copyright (c) 2026 Jianbin Liu.
# SPDX-License-Identifier: Apache-2.0
#Requires -Version 7.0

[CmdletBinding()]
param(
    [string]$WorkspaceRoot = (Join-Path $PSScriptRoot '..\..'),
    [string]$Attestation
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$repoRoot = (Resolve-Path -LiteralPath $WorkspaceRoot).Path
if ((git -C $repoRoot rev-parse --show-toplevel).Replace('/', '\') -ne $repoRoot) {
    throw "Use the release repository root as WorkspaceRoot."
}
$directory = Join-Path $repoRoot 'OpenSSH'
$key = Join-Path $directory 'release-builder-key'
$public = "$key.pub"
$allowedSigners = Join-Path $directory 'allowed_signers'
$tracked = @(git -C $repoRoot ls-files -- OpenSSH)
if ($tracked | Where-Object { $_ -cne 'OpenSSH/README.md' }) {
    throw "Only OpenSSH/README.md may be tracked."
}
git -C $repoRoot check-ignore -q -- OpenSSH/release-builder-key
git -C $repoRoot check-ignore -q -- OpenSSH/release-builder-key.pub
git -C $repoRoot check-ignore -q -- OpenSSH/allowed_signers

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
    & $sshKeygen -q -t ed25519 -N '' -C 'r2fu-release-builder' -f $key
}
Protect-SigningPath $key
Protect-SigningPath $public
$derivedKey = (& $sshKeygen -y -f $key) -replace '^(\S+\s+\S+).*$', '$1'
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
}
Write-Output "Allowed signers: $allowedSigners"
