<#
.SYNOPSIS
    Uninstalls the Neon Computer Use Antigravity plugin for the current Windows user.
#>
$ErrorActionPreference = 'Stop'

$targetDir = Join-Path $env:USERPROFILE '.gemini\config\plugins\neon-computer-use'
if (Test-Path $targetDir) {
    Remove-Item -Recurse -Force $targetDir
    Write-Host "Removed: $targetDir"
} else {
    Write-Host "Plugin directory not found: $targetDir"
}
