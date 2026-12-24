<#
.SYNOPSIS
    Installs the Neon Computer Use Antigravity plugin for the current Windows user.
#>
$ErrorActionPreference = 'Stop'

$sourceDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$targetDir = Join-Path $env:USERPROFILE '.gemini\config\plugins\neon-computer-use'

Write-Host "Installing Neon Computer Use plugin to: $targetDir"
New-Item -ItemType Directory -Force -Path $targetDir | Out-Null

# Copy plugin assets (excluding .git and local caches)
Copy-Item -Force (Join-Path $sourceDir 'plugin.json') $targetDir
Copy-Item -Force (Join-Path $sourceDir 'mcp_config.json') $targetDir
Copy-Item -Force (Join-Path $sourceDir 'README.md') $targetDir
Copy-Item -Force (Join-Path $sourceDir 'SECURITY.md') $targetDir
Copy-Item -Force (Join-Path $sourceDir 'LICENSE') $targetDir

$targetAssets = Join-Path $targetDir 'assets'
$targetServer = Join-Path $targetDir 'server'
$targetSkills = Join-Path $targetDir 'skills'
New-Item -ItemType Directory -Force -Path $targetAssets, $targetServer, $targetSkills | Out-Null

Copy-Item -Recurse -Force (Join-Path $sourceDir 'assets\*') $targetAssets
Get-ChildItem (Join-Path $sourceDir 'server') -Filter '*.py' | ForEach-Object {
    Copy-Item -Force $_.FullName $targetServer
}
Copy-Item -Recurse -Force (Join-Path $sourceDir 'skills\*') $targetSkills

Write-Host ""
Write-Host "Done! Verify Pillow is installed (`pip install -r requirements.txt`) and refresh/restart Antigravity."
