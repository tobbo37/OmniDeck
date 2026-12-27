# Arranca el servidor en segundo plano y deja el icono de OmniDeck junto al reloj de Windows (clic derecho = menu).
# Tambien avisa cuando hay una version nueva (via /api/update del servidor, o GitHub directo si el servidor no contesta).
$ErrorActionPreference = 'Continue'
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

# Una sola copia a la vez
$created = $false
$mutex = New-Object System.Threading.Mutex($true, 'OmniDeckBandeja', [ref]$created)
if (-not $created) { exit }

$py = Join-Path $root '.venv\Scripts\python.exe'
$logDir = Join-Path $root 'logs'
$logFile = Join-Path $logDir 'servidor.log'
$Repo = 'tobbo37/OmniDeck'      # usuario/repositorio de GitHub (el mismo que en lanzador.ps1)
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

if (-not (Test-Path $py)) {
    [System.Windows.Forms.MessageBox]::Show("Falta instalar. Ejecuta instalar.bat primero.", "OmniDeck") | Out-Null
    exit
}

function Test-Server {
    try { Invoke-WebRequest 'http://127.0.0.1:8000/api/config' -UseBasicParsing -TimeoutSec 2 | Out-Null; return $true } catch { return $false }
}

function Stop-Server {
    Get-CimInstance Win32_Process |
        Where-Object { $_.CommandLine -like '*uvicorn app.main:app*' -or $_.CommandLine -like '*comworker.py*' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

# Versiones anteriores arrancaban con una ventana de PowerShell: si la tarea de inicio todavia lo hace, se corrige
# (si Windows no deja modificarla, no pasa nada: se arregla al volver a ejecutar instalar.bat)
try {
    $tk = Get-ScheduledTask -TaskName 'OmniDeck - Servidor' -ErrorAction Stop
    if ($tk.Actions[0].Execute -like '*powershell*') {
        $na = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument ('//B //Nologo "' + (Join-Path $root 'bandeja.vbs') + '"') -WorkingDirectory $root
        Set-ScheduledTask -TaskName 'OmniDeck - Servidor' -Action $na -ErrorAction Stop | Out-Null
    }
} catch { }

# Arranca un programa SIN ninguna ventana (ni siquiera una consola en blanco, como pasa con Windows Terminal)
function Start-Hidden([string]$exe, [string]$exeArgs, [string]$dir) {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $exe
    $psi.Arguments = $exeArgs
    $psi.WorkingDirectory = $dir
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    [System.Diagnostics.Process]::Start($psi) | Out-Null
}

function Start-Server {
    if (-not (Test-Path $logDir)) { New-Item -ItemType Directory $logDir | Out-Null }
    if ((Test-Path $logFile) -and ((Get-Item $logFile).Length -gt 5MB)) { Remove-Item $logFile -Force -ErrorAction SilentlyContinue }
    $cmdArgs = '/c ""' + $py + '" -m uvicorn app.main:app --host 0.0.0.0 --port 8000 >> "' + $logFile + '" 2>&1"'
    Start-Hidden 'cmd.exe' $cmdArgs $root
}

if (-not (Test-Server)) { Start-Server }

# Direccion para el celular
$ip = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' -and $_.PrefixOrigin -ne 'WellKnown' } |
    Select-Object -First 1 -ExpandProperty IPAddress
$url = "http://${ip}:8000"

# Icono de la bandeja: omnideck.ico (si falta, uno generado con "OD")
$icon = $null
$icoPath = Join-Path $root 'omnideck.ico'
if (Test-Path $icoPath) {
    try { $icon = New-Object System.Drawing.Icon($icoPath, [System.Windows.Forms.SystemInformation]::SmallIconSize) } catch { $icon = $null }
}
if (-not $icon) {
    $bmp = New-Object System.Drawing.Bitmap 32, 32
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = 'AntiAlias'
    $g.TextRenderingHint = 'AntiAlias'
    $g.Clear([System.Drawing.Color]::Transparent)
    $g.FillEllipse((New-Object System.Drawing.SolidBrush ([System.Drawing.Color]::FromArgb(255, 62, 174, 107))), 1, 1, 30, 30)
    $font = New-Object System.Drawing.Font('Segoe UI', 13, [System.Drawing.FontStyle]::Bold, [System.Drawing.GraphicsUnit]::Pixel)
    $g.DrawString('OD', $font, [System.Drawing.Brushes]::White, 3, 8)
    $g.Dispose()
    $icon = [System.Drawing.Icon]::FromHandle($bmp.GetHicon())
}

$ni = New-Object System.Windows.Forms.NotifyIcon
$ni.Icon = $icon
$tip = "OmniDeck - $url"
if ($tip.Length -gt 63) { $tip = $tip.Substring(0, 63) }
$ni.Text = $tip
$ni.Visible = $true

$menu = New-Object System.Windows.Forms.ContextMenuStrip
$mDash = $menu.Items.Add("Abrir dashboard")
$mEdit = $menu.Items.Add("Abrir editor de botones")
$mAddr = $menu.Items.Add("Copiar direccion para el celular")
$mQr = $menu.Items.Add("Ver direccion y codigo QR")
$mLog = $menu.Items.Add("Ver registro")
$mUpd = $menu.Items.Add("Hay una version nueva")
$mUpd.Visible = $false
$mCheck = $menu.Items.Add("Buscar actualizaciones")
$menu.Items.Add("-") | Out-Null
$mRestart = $menu.Items.Add("Reiniciar servidor")
$mExit = $menu.Items.Add("Salir (detiene el servidor)")
$ni.ContextMenuStrip = $menu

$mDash.Add_Click({ Start-Process 'http://localhost:8000' })
$ni.Add_DoubleClick({ Start-Process 'http://localhost:8000' })
$mEdit.Add_Click({
    $editorBat = Join-Path $root 'editor.bat'
    if (Test-Path $editorBat) {
        Start-Process -FilePath $editorBat -WorkingDirectory $root
    } else {
        [System.Windows.Forms.MessageBox]::Show("No se encontro $editorBat", "OmniDeck") | Out-Null
    }
})
function Get-PhoneUrl {
    try {
        $n = Invoke-RestMethod 'http://127.0.0.1:8000/api/network' -TimeoutSec 4
        if ($n.recommended) { return [string]$n.recommended }
    } catch { }
    return $null
}
$mAddr.Add_Click({
    $u = Get-PhoneUrl
    if ($u) {
        Set-Clipboard -Value $u
        $ni.ShowBalloonTip(3500, 'OmniDeck', "Copiado: $u", [System.Windows.Forms.ToolTipIcon]::Info)
    } else {
        $ni.ShowBalloonTip(3500, 'OmniDeck', 'No pude averiguar la direccion (el servidor todavia esta iniciando?)', [System.Windows.Forms.ToolTipIcon]::Warning)
    }
})
$mQr.Add_Click({
    $pyw = Join-Path $root '.venv\Scripts\pythonw.exe'
    if (Test-Path $pyw) {
        Start-Process -FilePath $pyw -ArgumentList ('"' + (Join-Path $root 'editor_window.py') + '"'), 'http://127.0.0.1:8000/editor#conexion' -WorkingDirectory $root
    } else {
        Start-Process 'http://localhost:8000/editor#conexion'
    }
})
$mLog.Add_Click({ if (Test-Path $logFile) { Start-Process notepad.exe $logFile } })
$mRestart.Add_Click({
    Stop-Server
    Start-Sleep -Seconds 1
    Start-Server
    $ni.ShowBalloonTip(2000, 'OmniDeck', 'Servidor reiniciado', [System.Windows.Forms.ToolTipIcon]::Info)
})
$mExit.Add_Click({
    $ni.Visible = $false
    $ni.Dispose()
    Stop-Server
    [System.Windows.Forms.Application]::Exit()
})

# --- Aviso de version nueva ---
$script:updUrl = $null
$script:updNotified = $null
$script:balloonUpd = $false

function Start-Launcher { Start-Process wscript.exe -ArgumentList ('"' + (Join-Path $root 'lanzador.vbs') + '"') }

# Devuelve: objeto {available, latest, url}  |  $null si no se pudo consultar (sin internet, limite de GitHub, etc.)
# Primero le pregunta al servidor (/api/update: usa su cache y avisa tambien a los celulares);
# si el servidor no contesta, consulta GitHub directamente.
function Get-UpdateInfo($force) {
    $u = 'http://127.0.0.1:8000/api/update'
    if ($force) { $u += '?refresh=1' }
    try {
        $r = Invoke-RestMethod $u -TimeoutSec 15
        if ($r -and $r.ok -ne $false) { return $r }
    } catch { }

    try {
        $local = [version]((Get-Content (Join-Path $root 'VERSION') -Raw).Trim().TrimStart('v'))
    } catch { $local = [version]'0.0.0' }
    try {
        $r = Invoke-RestMethod "https://api.github.com/repos/$Repo/releases/latest" -Headers @{ 'User-Agent' = 'omnideck-tray' } -TimeoutSec 6
        $latest = [version]($r.tag_name.Trim().TrimStart('v'))
        return [pscustomobject]@{ available = ($latest -gt $local); latest = [string]$latest; url = [string]$r.html_url }
    } catch {
        # 404 = el repositorio todavia no publico ninguna release: no hay nada que actualizar (no es un error de red)
        if ($_.Exception.Response -and [int]$_.Exception.Response.StatusCode -eq 404) {
            return [pscustomobject]@{ available = $false; latest = [string]$local; url = '' }
        }
        return $null
    }
}

function Show-Update($r, $manual) {
    if ($r -and $r.available) {
        $script:updUrl = $r.url
        $mUpd.Text = "Hay una version nueva: $($r.latest)"
        $mUpd.Visible = $true
        if ($script:updNotified -ne $r.latest -or $manual) {
            $script:updNotified = $r.latest
            $script:balloonUpd = $true
            $ni.ShowBalloonTip(6000, 'OmniDeck', "Hay una version nueva: $($r.latest). Clic aqui para actualizar.", [System.Windows.Forms.ToolTipIcon]::Info)
        }
    }
    elseif ($manual) {
        $script:balloonUpd = $false
        if ($r) { $msg = 'Ya tenes la ultima version' } else { $msg = 'No se pudo buscar ahora (sin internet?)' }
        $ni.ShowBalloonTip(3000, 'OmniDeck', $msg, [System.Windows.Forms.ToolTipIcon]::Info)
    }
}

$mUpd.Add_Click({ if ($script:updUrl) { Start-Launcher } })
$mCheck.Add_Click({ Show-Update (Get-UpdateInfo $true) $true })
$ni.Add_BalloonTipClicked({ if ($script:balloonUpd -and $script:updUrl) { Start-Launcher } })
$ni.Add_BalloonTipClosed({ $script:balloonUpd = $false })

$tFirst = New-Object System.Windows.Forms.Timer
$tFirst.Interval = 10000   # primer chequeo a los 10 s de abrir el programa
$tFirst.Add_Tick({ $tFirst.Stop(); Show-Update (Get-UpdateInfo $false) $false })
$tFirst.Start()
$tLoop = New-Object System.Windows.Forms.Timer
$tLoop.Interval = 30 * 60 * 1000
$tLoop.Add_Tick({ Show-Update (Get-UpdateInfo $false) $false })
$tLoop.Start()

$ni.ShowBalloonTip(3000, 'OmniDeck', "Servidor activo. En el celular: $url", [System.Windows.Forms.ToolTipIcon]::Info)
[System.Windows.Forms.Application]::Run()