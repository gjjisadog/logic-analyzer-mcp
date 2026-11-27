$ErrorActionPreference = "Stop"
foreach ($client in @('codex', 'claude', 'cursor', 'dsh')) {
    $extension = switch ($client) { 'codex' { 'toml' }; 'dsh' { 'cordis.yml' }; default { 'json' } }
    & (Join-Path $PSScriptRoot 'slogic-mcp.exe') config --client $client --output (Join-Path $PSScriptRoot "configs\$client.$extension")
    if ($LASTEXITCODE -ne 0) { throw "Failed to generate $client configuration" }
}
