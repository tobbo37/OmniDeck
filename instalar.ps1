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
        $r = Invoke-RestMethod 'https://api.github.com/repos/LibreHardwareMonitor/LibreHardwareMonitor/releases/latest' -Headers @{ 'User-Agent' = 'omnideck-installer' }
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

    # 3b) Equalizer APO (ecualizador del sistema; lo usa el ecualizador del dashboard)
    Step "Equalizer APO (ecualizador)"
    $user = "$env:USERDOMAIN\$env:USERNAME"
    $apoCfg = Join-Path $env:ProgramFiles 'EqualizerAPO\config'
    $apoNuevo = $false
    if (-not (Test-Path $apoCfg)) {
        $apoExe = Join-Path $env:TEMP 'EqualizerAPO-x64-1.4.2.exe'
        $got = $false
        try {
            Invoke-WebRequest 'https://sourceforge.net/projects/equalizerapo/files/1.4.2/EqualizerAPO-x64-1.4.2.exe/download' -OutFile $apoExe -UseBasicParsing -UserAgent 'Wget/1.21'
            $head = [System.IO.File]::ReadAllBytes($apoExe)[0..1]
            $got = ((Get-Item $apoExe).Length -gt 1MB) -and ($head[0] -eq 0x4D) -and ($head[1] -eq 0x5A)   # que sea un .exe de verdad
        } catch { }
        if ($got) {
            Write-Host "Se abre el instalador de Equalizer APO: al final, en la lista de dispositivos, tilda tu salida de audio." -ForegroundColor Yellow
            Start-Process $apoExe -Wait
        } else {
            Write-Host "No pude descargarlo solo. Se abre la pagina oficial: instala la version x64 a mano." -ForegroundColor Yellow
            Start-Process 'https://sourceforge.net/projects/equalizerapo/'
            Read-Host "Cuando termines de instalarlo, apreta Enter"
        }
        $apoNuevo = $true
    }
    if (Test-Path $apoCfg) {
        # El servidor corre sin administrador: le damos permiso de escritura solo sobre esa carpeta
        icacls $apoCfg /grant "${user}:(OI)(CI)M" /T | Out-Null
    } else {
        Write-Host "Equalizer APO no quedo instalado: el ecualizador del dashboard no va a funcionar." -ForegroundColor Yellow
    }

    # 4) Firewall (para que el celular pueda entrar)
    Step "Abriendo el puerto 8000 en redes privadas"
    Remove-NetFirewallRule -DisplayName 'StreamDeck 8000' -ErrorAction SilentlyContinue   # nombre de versiones anteriores
    Remove-NetFirewallRule -DisplayName 'OmniDeck 8000' -ErrorAction SilentlyContinue
    New-NetFirewallRule -DisplayName 'OmniDeck 8000' -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow -Profile Private, Domain | Out-Null

    # 4b) Accesos directos (escritorio y menu Inicio)
    Step "Creando accesos directos (OmniDeck y OmniDeck Editor)"
    $ico = Join-Path $root 'omnideck.ico'
    $ws = New-Object -ComObject WScript.Shell
    foreach ($dir in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {
        # Accesos directos de versiones anteriores (cuando se llamaba StreamDeck)
        Remove-Item (Join-Path $dir 'StreamDeck.lnk'), (Join-Path $dir 'StreamDeck Editor.lnk') -Force -ErrorAction SilentlyContinue

        # OmniDeck: busca actualizaciones y arranca servidor + bandeja, sin ventana de consola
        $main = $ws.CreateShortcut((Join-Path $dir 'OmniDeck.lnk'))
        $main.TargetPath = Join-Path $env:SystemRoot 'System32\wscript.exe'
        $main.Arguments = '"' + (Join-Path $root 'lanzador.vbs') + '"'
        $main.WorkingDirectory = $root
        $main.IconLocation = $ico
        $main.WindowStyle = 7
        $main.Description = 'Iniciar OmniDeck (busca actualizaciones y arranca todo en segundo plano)'
        $main.Save()

        # Editor de botones
        $lnk = $ws.CreateShortcut((Join-Path $dir 'OmniDeck Editor.lnk'))
        $lnk.TargetPath = Join-Path $root '.venv\Scripts\pythonw.exe'
        $lnk.Arguments = '"' + (Join-Path $root 'editor_window.py') + '"'
        $lnk.WorkingDirectory = $root
        $lnk.IconLocation = $ico
        $lnk.Description = 'Editor de botones de OmniDeck'
        $lnk.Save()
    }

    # 4c) Fuente del dashboard (Sometype Mono)
    Step "Descargando la fuente del dashboard"
    & (Join-Path $root 'fuente.ps1')

    # 5) Inicio automatico al iniciar sesion en Windows
    Step "Configurando el inicio automatico"
    $user = "$env:USERDOMAIN\$env:USERNAME"
    $trig = New-ScheduledTaskTrigger -AtLogOn -User $user
    $set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
    # Tareas de versiones anteriores (cuando se llamaba StreamDeck)
    foreach ($old in 'StreamDeck - LibreHardwareMonitor', 'StreamDeck - Servidor') {
        Unregister-ScheduledTask -TaskName $old -Confirm:$false -ErrorAction SilentlyContinue
    }
    $a1 = New-ScheduledTaskAction -Execute $lhmExe -WorkingDirectory $lhmDir
    Register-ScheduledTask -TaskName 'OmniDeck - LibreHardwareMonitor' -Action $a1 -Trigger $trig -Settings $set -RunLevel Highest -User $user -Force | Out-Null
    # wscript + bandeja.vbs: arranca todo sin ninguna ventana (con powershell.exe directo podia quedar una consola en blanco)
    $a2 = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument ('//B //Nologo "' + (Join-Path $root 'bandeja.vbs') + '"') -WorkingDirectory $root
    Register-ScheduledTask -TaskName 'OmniDeck - Servidor' -Action $a2 -Trigger $trig -Settings $set -User $user -Force | Out-Null

    # 6) Arrancar ahora
    Step "Iniciando"
    # Si ya habia un servidor corriendo (reinstalacion), se cierra para no chocar en el puerto 8000
    Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*bandeja.ps1*' -or $_.CommandLine -like '*uvicorn app.main:app*' -or $_.CommandLine -like '*comworker.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-ScheduledTask -TaskName 'OmniDeck - LibreHardwareMonitor'
    Start-ScheduledTask -TaskName 'OmniDeck - Servidor'   # abre el icono de la bandeja y arranca el servidor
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
    else { Write-Host "Instalado, pero el servidor no respondio aun. Ejecuta depurar.bat para ver el error, o mira logs\servidor.log." -ForegroundColor Yellow }
    # Direcciones de esta PC (la primera es la mas probable; el servidor ordena Wi-Fi/Ethernet antes que VPN o maquinas virtuales)
    $urls = @()
    try { $urls = @((Invoke-RestMethod 'http://127.0.0.1:8000/api/network' -TimeoutSec 4).addresses) } catch { }
    Write-Host ""
    Write-Host "================================================================" -ForegroundColor Cyan
    Write-Host "  DIRECCION PARA ABRIR OMNIDECK EN EL CELULAR" -ForegroundColor Cyan
    if ($urls.Count -gt 0) {
        Write-Host ("      " + $urls[0].url) -ForegroundColor Green
        if ($urls.Count -gt 1) {
            Write-Host "  Si no abre, proba con alguna de estas (pueden ser de VPN o maquinas virtuales):"
            $urls | Select-Object -Skip 1 | ForEach-Object { Write-Host ("      " + $_.url + "   (" + $_.name + ")") }
        }
    } else {
        Write-Host "      http://${ip}:8000" -ForegroundColor Green
        Write-Host "  (Si no abre, mira tu IPv4 con el comando ipconfig: la direccion es http://ESA-IP:8000)"
    }
    Write-Host "  El celular y la PC tienen que estar en la misma red Wi-Fi."
    Write-Host "  Tambien hay un codigo QR: icono de la bandeja > Ver direccion y codigo QR."
    Write-Host "================================================================" -ForegroundColor Cyan
    Write-Host ""
    Write-Host "Para abrir OmniDeck: acceso directo OmniDeck en el escritorio (o abrir.bat en esta carpeta)." -ForegroundColor Cyan
    Write-Host "  Busca actualizaciones y arranca todo en segundo plano, con un icono junto al reloj."
    Write-Host "  Editor de botones (solo en esta PC): acceso directo OmniDeck Editor."
    Write-Host "Tambien arranca solo cada vez que inicies sesion en Windows."
    Write-Host "Para cerrarlo: clic derecho en el icono de la bandeja > Salir   |   Registro: logs\servidor.log"
    if ($apoNuevo) { Write-Host "IMPORTANTE: reinicia Windows para que Equalizer APO empiece a filtrar el audio." -ForegroundColor Yellow }
}
catch {
    Write-Host ""
    Write-Host "ERROR: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "Mandame este mensaje y lo arreglamos."
}
