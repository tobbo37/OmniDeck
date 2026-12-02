# Uso:  .\debloat.ps1            (deshabilita todo lo de packages.txt)
# Antes: instalá Fully Kiosk Browser y dejalo como launcher predeterminado (ver README).
$ErrorActionPreference = "Continue"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$log  = Join-Path $here ("backup_" + (Get-Date -Format "yyyyMMdd_HHmmss"))
New-Item -ItemType Directory -Path $log | Out-Null

adb get-state | Out-Null
if ($LASTEXITCODE -ne 0) { Write-Host "No hay dispositivo ADB. Revisá cable y depuración USB." -ForegroundColor Red; exit 1 }

# Respaldo del estado ANTES de tocar nada (informativo; el reset de fábrica siempre alcanza)
adb shell pm list packages -a      | Out-File (Join-Path $log "todos.txt")
adb shell pm list packages -d      | Out-File (Join-Path $log "ya_deshabilitados.txt")
adb shell getprop ro.build.version.release | Out-File (Join-Path $log "android.txt")

$installed = (adb shell pm list packages --user 0) -replace "package:", "" | ForEach-Object { $_.Trim() }
Get-Content (Join-Path $here "packages.txt") | Where-Object { $_ -and $_ -notmatch "^\s*#" } | ForEach-Object {
    $pkg = $_.Trim()
    if ($installed -contains $pkg) {
        $r = adb shell pm disable-user --user 0 $pkg 2>&1
        Write-Host "[OFF] $pkg  ->  $r"
    } else {
        Write-Host "[--]  $pkg (no existe en este equipo)" -ForegroundColor DarkGray
    }
}
Write-Host "`nListo. Respaldo en $log. Para revertir: .\restore.ps1" -ForegroundColor Green
