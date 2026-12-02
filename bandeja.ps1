# Arranca el servidor en segundo plano y deja un icono "SD" junto al reloj de Windows (clic derecho = menu).
$ErrorActionPreference = 'Continue'
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

# Una sola copia a la vez
$created = $false
$mutex = New-Object System.Threading.Mutex($true, 'StreamDeckBandeja', [ref]$created)
if (-not $created) { exit }

$py = Join-Path $root '.venv\Scripts\python.exe'
$logDir = Join-Path $root 'logs'
$logFile = Join-Path $logDir 'servidor.log'

if (-not (Test-Path $py)) {
    [System.Windows.Forms.MessageBox]::Show("Falta instalar. Ejecuta instalar.bat primero.", "StreamDeck") | Out-Null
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

function Start-Server {
    if (-not (Test-Path $logDir)) { New-Item -ItemType Directory $logDir | Out-Null }
    if ((Test-Path $logFile) -and ((Get-Item $logFile).Length -gt 5MB)) { Remove-Item $logFile -Force -ErrorAction SilentlyContinue }
    $cmdArgs = '/c ""' + $py + '" -m uvicorn app.main:app --host 0.0.0.0 --port 8000 >> "' + $logFile + '" 2>&1"'
    Start-Process cmd.exe -ArgumentList $cmdArgs -WorkingDirectory $root -WindowStyle Hidden
}

if (-not (Test-Server)) { Start-Server }

# Direccion para el celular
$ip = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' -and $_.PrefixOrigin -ne 'WellKnown' } |
    Select-Object -First 1 -ExpandProperty IPAddress
$url = "http://${ip}:8000"

# Icono redondo azul con "SD"
$bmp = New-Object System.Drawing.Bitmap 32, 32
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.SmoothingMode = 'AntiAlias'
$g.TextRenderingHint = 'AntiAlias'
$g.Clear([System.Drawing.Color]::Transparent)
$g.FillEllipse((New-Object System.Drawing.SolidBrush ([System.Drawing.Color]::FromArgb(255, 41, 128, 185))), 1, 1, 30, 30)
$font = New-Object System.Drawing.Font('Segoe UI', 13, [System.Drawing.FontStyle]::Bold, [System.Drawing.GraphicsUnit]::Pixel)
$g.DrawString('SD', $font, [System.Drawing.Brushes]::White, 4, 8)
$g.Dispose()
$icon = [System.Drawing.Icon]::FromHandle($bmp.GetHicon())

$ni = New-Object System.Windows.Forms.NotifyIcon
$ni.Icon = $icon
$tip = "StreamDeck - $url"
if ($tip.Length -gt 63) { $tip = $tip.Substring(0, 63) }
$ni.Text = $tip
$ni.Visible = $true

$menu = New-Object System.Windows.Forms.ContextMenuStrip
$mDash = $menu.Items.Add("Abrir dashboard")
$mEdit = $menu.Items.Add("Abrir editor de botones")
$mLog = $menu.Items.Add("Ver registro")
$menu.Items.Add("-") | Out-Null
$mRestart = $menu.Items.Add("Reiniciar servidor")
$mExit = $menu.Items.Add("Salir (detiene el servidor)")
$ni.ContextMenuStrip = $menu

$mDash.Add_Click({ Start-Process 'http://localhost:8000' })
$ni.Add_DoubleClick({ Start-Process 'http://localhost:8000' })
$mEdit.Add_Click({ Start-Process 'http://localhost:8000/editor' })
$mLog.Add_Click({ if (Test-Path $logFile) { Start-Process notepad.exe $logFile } })
$mRestart.Add_Click({
    Stop-Server
    Start-Sleep -Seconds 1
    Start-Server
    $ni.ShowBalloonTip(2000, 'StreamDeck', 'Servidor reiniciado', [System.Windows.Forms.ToolTipIcon]::Info)
})
$mExit.Add_Click({
    $ni.Visible = $false
    $ni.Dispose()
    Stop-Server
    [System.Windows.Forms.Application]::Exit()
})

$ni.ShowBalloonTip(3000, 'StreamDeck', "Servidor activo. En el celular: $url", [System.Windows.Forms.ToolTipIcon]::Info)
[System.Windows.Forms.Application]::Run()
