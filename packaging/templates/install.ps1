param([string]$InstallDir = (Join-Path $env:LOCALAPPDATA "SLogic16U3MCP"))
$ErrorActionPreference = "Stop"
$source = [IO.Path]::GetFullPath($PSScriptRoot).TrimEnd('\')
$target = [IO.Path]::GetFullPath($InstallDir).TrimEnd('\')
if ($target -ne $source) {
    if ($target.StartsWith($source + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Choose an installation directory outside the extracted package.'
    }
    New-Item -ItemType Directory -Force -Path $target | Out-Null
    Get-ChildItem -LiteralPath $source -Force | Copy-Item -Destination $target -Recurse -Force
}
& (Join-Path $target 'generate-config.ps1')
Write-Host "Installed: $target"
Write-Host "Client configurations: $target\configs"
