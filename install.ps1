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
Copy-Item -Force (Join-Path $sourceDir 'README.md') $targetDir
Copy-Item -Force (Join-Path $sourceDir 'SECURITY.md') $targetDir
Copy-Item -Force (Join-Path $sourceDir 'LICENSE') $targetDir

$targetServer = Join-Path $targetDir 'server'
$targetSkills = Join-Path $targetDir 'skills'
New-Item -ItemType Directory -Force -Path $targetServer | Out-Null
New-Item -ItemType Directory -Force -Path $targetSkills | Out-Null

Get-ChildItem (Join-Path $sourceDir 'server') -Filter '*.py' | ForEach-Object {
    Copy-Item -Force $_.FullName $targetServer
}
Copy-Item -Recurse -Force (Join-Path $sourceDir 'skills\*') $targetSkills

# Generate local mcp_config.json with the current user's resolved path
$mainPy = (Join-Path $targetServer 'main.py') -replace '\\', '/'
$mcpConfig = @{
    mcpServers = @{
        'neon-computer-use' = @{
            command = 'python'
            args    = @($mainPy)
            env     = @{
                PYTHONUTF8 = '1'
            }
        }
    }
}
$mcpJson = $mcpConfig | ConvertTo-Json -Depth 5
Set-Content -Path (Join-Path $targetDir 'mcp_config.json') -Value $mcpJson -Encoding UTF8

Write-Host ""
Write-Host "Done! Verify Pillow is installed (`pip install -r requirements.txt`) and refresh/restart Antigravity."
