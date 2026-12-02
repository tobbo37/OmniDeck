# Revierte debloat.ps1: vuelve a habilitar todo lo listado en packages.txt.
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Get-Content (Join-Path $here "packages.txt") | Where-Object { $_ -and $_ -notmatch "^\s*#" } | ForEach-Object {
    $pkg = $_.Trim()
    $r = adb shell pm enable --user 0 $pkg 2>&1
    Write-Host "[ON] $pkg  ->  $r"
}
