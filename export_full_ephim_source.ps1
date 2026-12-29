<#
  export_full_ephim_source.ps1
  Safely exports the full E-PHIM source tree from your local PC into a clean ZIP
  EXCLUDING databases, backups, secrets/.env files, virtualenvs, and caches.
#>
param(
    [string]$ProjectDir = (Get-Location).Path,
    [string]$OutZip = (Join-Path ([Environment]::GetFolderPath("Desktop")) ("ephim_full_source_" + (Get-Date -Format "yyyyMMdd") + ".zip"))
)

$ErrorActionPreference = "Stop"
$includeExt = @(".py", ".html", ".htm", ".js", ".css", ".json", ".toml", ".yaml", ".yml", ".ini", ".cfg", ".txt", ".md", ".xml")
$excludeDirs = @("__pycache__", ".git", ".venv", "venv", "node_modules", ".pytest_cache", ".mypy_cache", ".ephim-upgrade-backup", "backups", "logs")
$excludeNameRegex = '(?i)(\.db(\.|$)|\.sqlite|\.bak_|\.bak$|\.env|secret|token|credential|password\.txt|\.pem$|\.key$|\.pfx$|\.p12$)'

$stage = Join-Path $env:TEMP ("ephim_src_stage_" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $stage | Out-Null
try {
    $copied = @()
    Get-ChildItem -Path $ProjectDir -Recurse -File | ForEach-Object {
        $rel = $_.FullName.Substring($ProjectDir.Length).TrimStart('\','/')
        $parts = $rel -split '[\\/]'
        if ($parts | Where-Object { $excludeDirs -contains $_ }) { return }
        if ($includeExt -notcontains $_.Extension.ToLower()) { return }
        if ($_.Name -match $excludeNameRegex) { return }
        if ($_.Length -gt 2MB) { return }
        $dest = Join-Path $stage $rel
        New-Item -ItemType Directory -Path (Split-Path $dest -Parent) -Force | Out-Null
        Copy-Item $_.FullName -Destination $dest -Force
        $copied += [pscustomobject]@{ File = $rel; Bytes = $_.Length }
    }
    if ($copied.Count -eq 0) { throw "No matching source files found under $ProjectDir" }
    if (Test-Path $OutZip) { Remove-Item $OutZip -Force }
    Compress-Archive -Path (Join-Path $stage '*') -DestinationPath $OutZip -CompressionLevel Optimal
    Write-Host "Exported $($copied.Count) source file(s) -> $OutZip" -ForegroundColor Green
    $copied | Sort-Object File | Format-Table -AutoSize
    Write-Host "Review the file list above before emailing to verify zero sensitive files were included." -ForegroundColor Yellow
} finally {
    Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue
}
