# Instalador de un solo clic: Python 3.11, dependencias, LibreHardwareMonitor, firewall e inicio automatico.
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root
function Step($m) { Write-Host ""; Write-Host "==> $m" -ForegroundColor Cyan }

try {
    # 1) Python 3.11
    Step "Buscando Python 3.11"
    $py = $null
    foreach ($c in @((Join-Path $env:ProgramFiles 'Python311\python.exe'),
                     (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python311\python.exe'))) {
        if (Test-Path $c) { $py = $c; break }
    }
    if (-not $py) {
        Step "Descargando e instalando Python 3.11 (unos 25 MB)"
        $f = Join-Path $env:TEMP 'python-3.11.9-amd64.exe'
        Invoke-WebRequest 'https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe' -OutFile $f -UseBasicParsing
        $p = Start-Process $f -ArgumentList '/quiet', 'InstallAllUsers=1', 'PrependPath=0', 'Include_tcltk=1', 'Include_launcher=0' -Wait -PassThru
        $py = Join-Path $env:ProgramFiles 'Python311\python.exe'
        if (-not (Test-Path $py)) { throw "No se pudo instalar Python (codigo $($p.ExitCode))." }
    }
    Write-Host "Python: $py"

    # 2) Entorno virtual y dependencias
    Step "Creando el entorno e instalando dependencias (puede tardar unos minutos)"
    if (-not (Test-Path '.venv\Scripts\python.exe')) {
        & $py -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw 'No se pudo crear el entorno virtual' }
    }
    & .\.venv\Scripts\python.exe -m pip install --upgrade pip -q
    & .\.venv\Scripts\python.exe -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Fallo la instalacion de dependencias' }

    # 3) LibreHardwareMonitor
    Step "Descargando LibreHardwareMonitor"
    $lhmDir = Join-Path $root 'LibreHardwareMonitor'
    $lhmExe = Join-Path $lhmDir 'LibreHardwareMonitor.exe'
    if (-not (Test-Path $lhmExe)) {
        $r = Invoke-RestMethod 'https://api.github.com/repos/LibreHardwareMonitor/LibreHardwareMonitor/releases/latest' -Headers @{ 'User-Agent' = 'streamdeck-installer' }
        $a = $r.assets | Where-Object { $_.name -eq 'LibreHardwareMonitor.zip' } | Select-Object -First 1
        if (-not $a) { $a = $r.assets | Where-Object { $_.name -like '*.zip' } | Select-Object -First 1 }
        if (-not $a) { throw 'No encontre el zip de LibreHardwareMonitor en GitHub' }
        $zip = Join-Path $env:TEMP 'lhm.zip'
        Invoke-WebRequest $a.browser_download_url -OutFile $zip -UseBasicParsing
        Expand-Archive $zip -DestinationPath $lhmDir -Force
        if (-not (Test-Path $lhmExe)) {
            $found = Get-ChildItem $lhmDir -Recurse -Filter 'LibreHardwareMonitor.exe' | Select-Object -First 1
            if (-not $found) { throw 'No encontre LibreHardwareMonitor.exe dentro del zip' }
            $lhmExe = $found.FullName
        }
    }
    $lhmDir = Split-Path -Parent $lhmExe
    # Configuracion previa: servidor web activo, arranca minimizado
    $cfg = Join-Path $lhmDir 'LibreHardwareMonitor.config'
    if (-not (Test-Path $cfg)) {
        @'
<?xml version="1.0" encoding="utf-8"?>
<configuration>
  <appSettings>
    <add key="runWebServerMenuItem" value="true" />
    <add key="listenerPort" value="8085" />
    <add key="startMinMenuItem" value="true" />
    <add key="minTrayMenuItem" value="true" />
    <add key="minCloseMenuItem" value="true" />
  </appSettings>
</configuration>
'@ | Set-Content -Path $cfg -Encoding UTF8
    }

    # 4) Firewall (para que el celular pueda entrar)
    Step "Abriendo el puerto 8000 en redes privadas"
    Remove-NetFirewallRule -DisplayName 'StreamDeck 8000' -ErrorAction SilentlyContinue
    New-NetFirewallRule -DisplayName 'StreamDeck 8000' -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow -Profile Private, Domain | Out-Null

    # 5) Inicio automatico al iniciar sesion en Windows
    Step "Configurando el inicio automatico"
    $user = "$env:USERDOMAIN\$env:USERNAME"
    $trig = New-ScheduledTaskTrigger -AtLogOn -User $user
    $set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
    $a1 = New-ScheduledTaskAction -Execute $lhmExe -WorkingDirectory $lhmDir
    Register-ScheduledTask -TaskName 'StreamDeck - LibreHardwareMonitor' -Action $a1 -Trigger $trig -Settings $set -RunLevel Highest -User $user -Force | Out-Null
    $a2 = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ('-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + (Join-Path $root 'bandeja.ps1') + '"') -WorkingDirectory $root
    Register-ScheduledTask -TaskName 'StreamDeck - Servidor' -Action $a2 -Trigger $trig -Settings $set -User $user -Force | Out-Null

    # 6) Arrancar ahora
    Step "Iniciando"
    # Si ya habia un servidor corriendo (reinstalacion), se cierra para no chocar en el puerto 8000
    Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*uvicorn app.main:app*' -or $_.CommandLine -like '*comworker.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-ScheduledTask -TaskName 'StreamDeck - LibreHardwareMonitor'
    Start-ScheduledTask -TaskName 'StreamDeck - Servidor'   # abre el icono de la bandeja y arranca el servidor
    $ok = $false
    for ($i = 0; $i -lt 30 -and -not $ok; $i++) {
        Start-Sleep -Seconds 1
        try { Invoke-WebRequest 'http://127.0.0.1:8000/api/config' -UseBasicParsing -TimeoutSec 2 | Out-Null; $ok = $true } catch { }
    }
    $ip = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' -and $_.PrefixOrigin -ne 'WellKnown' } |
        Select-Object -First 1 -ExpandProperty IPAddress

    Write-Host ""
    if ($ok) { Write-Host "LISTO. El servidor esta funcionando." -ForegroundColor Green }
    else { Write-Host "Instalado, pero el servidor no respondio aun. Ejecuta iniciar.bat para ver el error, o mira logs\servidor.log." -ForegroundColor Yellow }
    Write-Host "  En el celular abri:        http://${ip}:8000"
    Write-Host "  Editor (solo en esta PC):  http://localhost:8000/editor"
    Write-Host "Todo arrancara solo y con un icono SD junto al reloj cada vez que inicies sesion en Windows."
    Write-Host "Para cerrarlo: clic derecho en el icono SD > Salir   |   Registro: logs\servidor.log"
}
catch {
    Write-Host ""
    Write-Host "ERROR: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "Mandame este mensaje y lo arreglamos."
}
