[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$ProjectDir
)

$ErrorActionPreference = "Stop"
$sourceDir = $PSScriptRoot
$projectPath = (Resolve-Path -LiteralPath $ProjectDir).Path

$pythonPath = $null
$pythonPrefix = @()
foreach ($relativePath in @(".venv\Scripts\python.exe", "venv\Scripts\python.exe")) {
    $candidate = Join-Path $projectPath $relativePath
    if (Test-Path -LiteralPath $candidate -PathType Leaf) {
        $pythonPath = $candidate
        break
    }
}
if (-not $pythonPath) {
    $pythonCommand = Get-Command "py" -ErrorAction SilentlyContinue
    $pythonPrefix = @("-3")
    if ($pythonCommand) {
        $pythonPath = $pythonCommand.Source
    }
}
if (-not $pythonPath) {
    $pythonCommand = Get-Command "python" -ErrorAction SilentlyContinue
    if ($pythonCommand) {
        $pythonPath = $pythonCommand.Source
    }
}
if (-not $pythonPath) {
    throw "Python was not found. Install Python 3 and ensure 'py' or 'python' is on PATH."
}

$modules = @("phi_password_reset.py", "phi_dhis2_sync.py")
foreach ($module in $modules) {
    $source = Join-Path $sourceDir $module
    if (-not (Test-Path -LiteralPath $source -PathType Leaf)) {
        throw "Updated source module is missing: $source"
    }
    & $pythonPath @pythonPrefix -m py_compile $source
    if ($LASTEXITCODE -ne 0) {
        throw "Python syntax validation failed for $module."
    }
}

$entrypoint = @("start_ephim_prod.py", "phi_app.py") |
    ForEach-Object { Join-Path $projectPath $_ } |
    Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } |
    Select-Object -First 1
if (-not $entrypoint) {
    throw "The full E-PHIM host app is missing. Expected start_ephim_prod.py or phi_app.py in $projectPath. This repository upload is only a partial source bundle."
}

$backupDir = Join-Path $projectPath (Join-Path ".ephim-upgrade-backup" (Get-Date -Format "yyyyMMdd-HHmmss"))
New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
foreach ($module in $modules) {
    $target = Join-Path $projectPath $module
    if (Test-Path -LiteralPath $target -PathType Leaf) {
        Copy-Item -LiteralPath $target -Destination (Join-Path $backupDir $module)
    }
    Copy-Item -LiteralPath (Join-Path $sourceDir $module) -Destination $target -Force
}

Write-Host "Updated Python modules installed. Previous versions are backed up at: $backupDir" -ForegroundColor Green
Write-Host "Starting $entrypoint" -ForegroundColor Cyan
Set-Location -LiteralPath $projectPath
& $pythonPath @pythonPrefix $entrypoint
exit $LASTEXITCODE
