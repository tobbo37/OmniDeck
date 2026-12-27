# Desinstalador de OmniDeck: cierra todo, quita el inicio automatico, la regla del firewall y los accesos
# directos, y borra la carpeta. Opcionalmente guarda una copia de tus botones en el Escritorio.
# NO desinstala Python ni Equalizer APO (pueden usarlos otros programas): ver el aviso final.
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$me = $PID

function Step($m) { Write-Host ""; Write-Host "==> $m" -ForegroundColor Cyan }

# --- Seguridad: solo borra si esta carpeta realmente es OmniDeck ---
$esOmni = (Test-Path (Join-Path $root 'lanzador.ps1')) -and (Test-Path (Join-Path $root 'requirements.txt')) -and (Test-Path (Join-Path $root 'app\main.py'))
$peligrosa = ($root.TrimEnd('\') -eq [System.IO.Path]::GetPathRoot($root).TrimEnd('\')) -or ($root -ieq $env:USERPROFILE) -or ($root -ieq $env:SystemRoot) -or ($root -ieq $env:ProgramFiles)
if (-not $esOmni -or $peligrosa) {
    Write-Host "Esta carpeta no parece una instalacion de OmniDeck, no borro nada:" -ForegroundColor Red
    Write-Host "  $root"
    Read-Host "Apreta Enter para cerrar"
    exit 1
}

Write-Host ""
Write-Host "Se va a desinstalar OmniDeck de:" -ForegroundColor Yellow
Write-Host "  $root"
Write-Host "Se borra la carpeta completa (incluye el entorno de Python y LibreHardwareMonitor)."
$r = Read-Host "Continuar? (S/N)"
if ($r -notmatch '^[sSyY]') { Write-Host "Cancelado. No se toco nada."; Read-Host "Apreta Enter para cerrar"; exit 0 }

$r = Read-Host "Guardar una copia de tus botones, ecualizador, iconos y scripts en el Escritorio? (S/N) [S]"
$respaldo = ($r -eq '' -or $r -match '^[sSyY]')

try {
    # 1) Respaldo
    if ($respaldo) {
        Step "Guardando tu configuracion en el Escritorio"
        $bk = Join-Path ([Environment]::GetFolderPath('Desktop')) ('OmniDeck-respaldo-' + (Get-Date -Format 'yyyyMMdd-HHmm'))
        New-Item -ItemType Directory $bk -Force | Out-Null
        foreach ($f in 'config.json', 'eq.json') {
            $p = Join-Path $root $f
            if (Test-Path $p) { Copy-Item $p $bk -Force }
        }
        foreach ($d in @(@('static\icons', 'icons'), @('scripts', 'scripts'))) {
            $p = Join-Path $root $d[0]
            if (Test-Path $p) { Copy-Item $p (Join-Path $bk $d[1]) -Recurse -Force }
        }
        Write-Host "Copia guardada en: $bk"
    }

    # 2) Cerrar todo lo que corre desde esta carpeta (servidor, bandeja, editor, LibreHardwareMonitor)
    Step "Cerrando OmniDeck"
    Get-CimInstance Win32_Process | Where-Object {
        $_.ProcessId -ne $me -and (
            ($_.ExecutablePath -and $_.ExecutablePath.StartsWith($root + '\', [StringComparison]::OrdinalIgnoreCase)) -or
            $_.CommandLine -like '*bandeja.ps1*' -or $_.CommandLine -like '*lanzador.ps1*' -or
            $_.CommandLine -like '*uvicorn app.main:app*' -or $_.CommandLine -like '*comworker.py*' -or
            $_.CommandLine -like '*editor_window.py*')
    } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 1

    # 3) Inicio automatico
    Step "Quitando el inicio automatico"
    foreach ($t in 'OmniDeck - LibreHardwareMonitor', 'OmniDeck - Servidor', 'StreamDeck - LibreHardwareMonitor', 'StreamDeck - Servidor') {
        Unregister-ScheduledTask -TaskName $t -Confirm:$false -ErrorAction SilentlyContinue
    }

    # 4) Firewall
    Step "Cerrando el puerto 8000"
    foreach ($n in 'OmniDeck 8000', 'StreamDeck 8000') { Remove-NetFirewallRule -DisplayName $n -ErrorAction SilentlyContinue }

    # 5) Accesos directos
    Step "Quitando los accesos directos"
    foreach ($dir in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {
        foreach ($n in 'OmniDeck.lnk', 'OmniDeck Editor.lnk', 'StreamDeck.lnk', 'StreamDeck Editor.lnk') {
            Remove-Item (Join-Path $dir $n) -Force -ErrorAction SilentlyContinue
        }
    }

    # 6) Restos en Equalizer APO (solo nuestras lineas y archivos; Equalizer APO queda instalado)
    $apo = Join-Path $env:ProgramFiles 'EqualizerAPO\config'
    if (Test-Path $apo) {
        Step "Limpiando el ecualizador de OmniDeck en Equalizer APO"
        $cfg = Join-Path $apo 'config.txt'
        if (Test-Path $cfg) {
            $lineas = Get-Content $cfg | Where-Object { $_.Trim() -notmatch '^(?i)include:\s*(omnideck|streamdeck)_eq\.txt$' }
            Set-Content -Path $cfg -Value $lineas -Encoding UTF8
        }
        Remove-Item (Join-Path $apo 'omnideck_eq.txt'), (Join-Path $apo 'streamdeck_eq.txt') -Force -ErrorAction SilentlyContinue
    }

    Write-Host ""
    Write-Host "LISTO. OmniDeck fue desinstalado." -ForegroundColor Green
    Write-Host "No se desinstalaron Python 3.11 ni Equalizer APO, por si los usas para otra cosa."
    Write-Host "Si ya no los queres: Configuracion > Aplicaciones > Aplicaciones instaladas."
    if ($respaldo) { Write-Host "Tu copia (botones, ecualizador, iconos, scripts) esta en el Escritorio: $bk" }
    Write-Host ""
    Read-Host "Apreta Enter para terminar (se borra la carpeta de OmniDeck)"

    # 7) Borrar la carpeta: no se puede desde adentro mientras este script corre, asi que lo hace
    #    un proceso aparte unos segundos despues de que este termine.
    Set-Location $env:TEMP
    $q = $root.Replace("'", "''")
    $cmd = "Start-Sleep -Seconds 4; for (`$i = 0; `$i -lt 15 -and (Test-Path -LiteralPath '$q'); `$i++) { Remove-Item -LiteralPath '$q' -Recurse -Force -ErrorAction SilentlyContinue; Start-Sleep -Seconds 1 }"
    Start-Process powershell.exe -ArgumentList '-NoProfile', '-WindowStyle', 'Hidden', '-Command', $cmd -WindowStyle Hidden
}
catch {
    Write-Host ""
    Write-Host "ERROR: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "No se borro la carpeta. Cerra todo y volve a ejecutar desinstalar.bat."
    Read-Host "Apreta Enter para cerrar"
}
