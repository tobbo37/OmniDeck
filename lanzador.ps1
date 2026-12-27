# Lanzador de OmniDeck: busca actualizaciones (con barra de progreso), las instala si el usuario acepta
# (descarga el zip de la release y reemplaza SOLO los archivos que cambiaron) y deja todo funcionando.
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()

# ================= CONFIGURACION =================
$Repo = 'tobbo37/OmniDeck'      # usuario/repositorio de GitHub (el mismo que en bandeja.ps1)
$AssetName = 'OmniDeck.zip'   # nombre del zip que sube el workflow a cada release
$AbrirDashboard = $false        # $true = abrir http://localhost:8000 en el navegador al terminar de arrancar
# Lo que NUNCA se toca al actualizar (datos y carpetas del usuario)
$Protegidos = @('config.json', 'config.bad', 'config.tmp', 'eq.json', '.venv', 'LibreHardwareMonitor',
                'logs', '.backup', 'static\icons', 'scripts')
# =================================================

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

# Una sola copia a la vez
$created = $false
$mutex = New-Object System.Threading.Mutex($true, 'OmniDeckLanzador', [ref]$created)
if (-not $created) { exit }

# ---------------- Ventana con barra de progreso ----------------
$form = New-Object System.Windows.Forms.Form
$form.Text = 'OmniDeck'
$form.ClientSize = New-Object System.Drawing.Size(420, 96)
$form.StartPosition = 'CenterScreen'
$form.FormBorderStyle = 'FixedDialog'
$form.ControlBox = $false
$form.TopMost = $true
$icoPath = Join-Path $root 'omnideck.ico'
if (Test-Path $icoPath) { try { $form.Icon = New-Object System.Drawing.Icon($icoPath) } catch { } }

$lbl = New-Object System.Windows.Forms.Label
$lbl.Location = New-Object System.Drawing.Point(16, 16)
$lbl.Size = New-Object System.Drawing.Size(388, 22)
$lbl.Text = 'Iniciando...'
$form.Controls.Add($lbl)

$bar = New-Object System.Windows.Forms.ProgressBar
$bar.Location = New-Object System.Drawing.Point(16, 48)
$bar.Size = New-Object System.Drawing.Size(388, 24)
$bar.Style = 'Marquee'
$bar.MarqueeAnimationSpeed = 30
$form.Controls.Add($bar)

function Set-Status([string]$text, [int]$pct = -1) {
    $lbl.Text = $text
    if ($pct -lt 0) { $bar.Style = 'Marquee'; $bar.MarqueeAnimationSpeed = 30 }
    else { $bar.Style = 'Continuous'; $bar.Value = [Math]::Max(0, [Math]::Min(100, $pct)) }
    [System.Windows.Forms.Application]::DoEvents()
}

function Wait-UI([int]$ms) {
    $end = [DateTime]::Now.AddMilliseconds($ms)
    while ([DateTime]::Now -lt $end) { [System.Windows.Forms.Application]::DoEvents(); Start-Sleep -Milliseconds 40 }
}

# ---------------- Estado del sistema ----------------
function Test-Server {
    try { Invoke-WebRequest 'http://127.0.0.1:8000/api/config' -UseBasicParsing -TimeoutSec 2 | Out-Null; return $true } catch { return $false }
}

function Test-Tray {
    $m = $null
    try { if ([System.Threading.Mutex]::TryOpenExisting('OmniDeckBandeja', [ref]$m)) { $m.Dispose(); return $true } } catch { }
    return $false
}

function Stop-All {
    Get-CimInstance Win32_Process |
        Where-Object { $_.CommandLine -like '*bandeja.ps1*' -or $_.CommandLine -like '*uvicorn app.main:app*' -or $_.CommandLine -like '*comworker.py*' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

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

function Start-Tray {
    # bandeja.vbs la abre sin ninguna ventana
    Start-Process wscript.exe -ArgumentList ('//B //Nologo "' + (Join-Path $root 'bandeja.vbs') + '"') -WorkingDirectory $root
}

function Start-Server {
    $py = Join-Path $root '.venv\Scripts\python.exe'
    $logDir = Join-Path $root 'logs'
    $logFile = Join-Path $logDir 'servidor.log'
    if (-not (Test-Path $logDir)) { New-Item -ItemType Directory $logDir | Out-Null }
    $a = '/c ""' + $py + '" -m uvicorn app.main:app --host 0.0.0.0 --port 8000 >> "' + $logFile + '" 2>&1"'
    Start-Hidden 'cmd.exe' $a $root
}

# ---------------- Dependencias de Python ----------------
function Test-Deps {
    $py = Join-Path $root '.venv\Scripts\python.exe'
    if (-not (Test-Path $py)) { return $true }
    $code = "import importlib.util as u,sys; sys.exit(1 if [n for n in ('fastapi','uvicorn','psutil','httpx','pycaw','comtypes','winsdk','keyboard','numpy','pyaudiowpatch') if u.find_spec(n) is None] else 0)"
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { & $py -c $code 2>$null | Out-Null; return ($LASTEXITCODE -eq 0) } finally { $ErrorActionPreference = $old }
}

function Install-Deps {
    $py = Join-Path $root '.venv\Scripts\python.exe'
    if (-not (Test-Path $py)) { return }
    Set-Status 'Instalando componentes que faltan (puede tardar un poco)...'
    $p = Start-Process $py -ArgumentList '-m pip install -r requirements.txt -q' -WorkingDirectory $root -WindowStyle Hidden -PassThru
    while (-not $p.HasExited) { Start-Sleep -Milliseconds 150; [System.Windows.Forms.Application]::DoEvents() }
}

# ---------------- Versiones ----------------
function Get-LocalVersion {
    try { return [version]((Get-Content (Join-Path $root 'VERSION') -Raw).Trim().TrimStart('v')) } catch { return [version]'0.0.0' }
}

function Get-Latest {
    try {
        $r = Invoke-RestMethod "https://api.github.com/repos/$Repo/releases/latest" -Headers @{ 'User-Agent' = 'omnideck-launcher' } -TimeoutSec 8
        $v = [version]($r.tag_name.Trim().TrimStart('v'))
        $asset = $r.assets | Where-Object { $_.name -eq $AssetName } | Select-Object -First 1
        if (-not $asset) { return $null }
        return [pscustomobject]@{
            Version = $v
            Notes   = [string]$r.body
            Url     = $asset.browser_download_url
            Size    = [long]$asset.size
            Digest  = [string]$asset.digest      # "sha256:..." (GitHub lo agrega a los assets nuevos)
        }
    } catch { return $null }
}

# ---------------- Descarga con barra de progreso ----------------
function Save-WithProgress([string]$url, [string]$dest, [long]$total) {
    $req = [System.Net.HttpWebRequest]::Create($url)
    $req.UserAgent = 'omnideck-launcher'
    $req.AllowAutoRedirect = $true
    $req.Timeout = 20000
    $resp = $req.GetResponse()
    try {
        if ($resp.ContentLength -gt 0) { $total = $resp.ContentLength }
        $in = $resp.GetResponseStream()
        $out = [System.IO.File]::Create($dest)
        try {
            $buf = New-Object byte[] 65536
            $done = 0L
            while (($n = $in.Read($buf, 0, $buf.Length)) -gt 0) {
                $out.Write($buf, 0, $n)
                $done += $n
                if ($total -gt 0) {
                    Set-Status ('Descargando la actualizacion... {0:N1} de {1:N1} MB' -f ($done / 1MB), ($total / 1MB)) ([int](100 * $done / $total))
                } else {
                    Set-Status ('Descargando la actualizacion... {0:N1} MB' -f ($done / 1MB))
                }
            }
        } finally { $out.Dispose(); $in.Dispose() }
    } finally { $resp.Close() }
}

function Test-Protected([string]$rel) {
    foreach ($p in $Protegidos) {
        if ($rel -ieq $p -or $rel.StartsWith($p + '\', [StringComparison]::OrdinalIgnoreCase)) { return $true }
    }
    return $false
}

# ---------------- Instalar la actualizacion (solo archivos distintos) ----------------
function Install-Update($info, $localVer) {
    $tmp = Join-Path $env:TEMP ('omnideck-upd-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory $tmp | Out-Null
    try {
        $zip = Join-Path $tmp $AssetName
        Save-WithProgress $info.Url $zip $info.Size

        Set-Status 'Verificando la descarga...'
        if ($info.Digest -like 'sha256:*') {
            if ((Get-FileHash $zip -Algorithm SHA256).Hash -ne $info.Digest.Substring(7)) {
                throw 'La descarga llego danada (no coincide el hash). Intenta de nuevo.'
            }
        }

        Set-Status 'Descomprimiendo...'
        $ext = Join-Path $tmp 'x'
        Expand-Archive $zip -DestinationPath $ext -Force
        $src = Join-Path $ext 'OmniDeck'
        if (-not (Test-Path $src)) { $src = $ext }

        Set-Status 'Comparando con tus archivos...'
        $cambios = @()
        foreach ($f in Get-ChildItem $src -Recurse -File) {
            $rel = $f.FullName.Substring($src.Length).TrimStart('\')
            if (Test-Protected $rel) { continue }
            $dst = [System.IO.Path]::GetFullPath((Join-Path $root $rel))
            if (-not $dst.StartsWith($root + '\', [StringComparison]::OrdinalIgnoreCase)) { continue }   # nada fuera de la carpeta
            if (-not (Test-Path $dst) -or (Get-FileHash $f.FullName -Algorithm SHA256).Hash -ne (Get-FileHash $dst -Algorithm SHA256).Hash) {
                $cambios += $rel
            }
            [System.Windows.Forms.Application]::DoEvents()
        }
        if ($cambios.Count -eq 0) { return 0 }

        Set-Status 'Cerrando el servidor...'
        Stop-All
        Wait-UI 800

        # Respaldo de lo que se reemplaza (queda solo el ultimo): .backup\<version anterior>\
        $bkRoot = Join-Path $root '.backup'
        Remove-Item $bkRoot -Recurse -Force -ErrorAction SilentlyContinue
        $bk = Join-Path $bkRoot ([string]$localVer)
        $hechos = @()
        try {
            $i = 0
            foreach ($rel in $cambios) {
                $i++
                Set-Status ('Actualizando archivos ({0} de {1})...' -f $i, $cambios.Count) ([int](100 * $i / $cambios.Count))
                $dst = Join-Path $root $rel
                $existia = Test-Path $dst
                if ($existia) {
                    $b = Join-Path $bk $rel
                    New-Item -ItemType Directory (Split-Path -Parent $b) -Force | Out-Null
                    Copy-Item $dst $b -Force
                }
                $hechos += [pscustomobject]@{ Rel = $rel; Existia = $existia }
                New-Item -ItemType Directory (Split-Path -Parent $dst) -Force | Out-Null
                Copy-Item (Join-Path $src $rel) $dst -Force
            }
        } catch {
            foreach ($h in $hechos) {          # deshacer lo que se alcanzo a copiar
                $dst = Join-Path $root $h.Rel
                if ($h.Existia) { Copy-Item (Join-Path $bk $h.Rel) $dst -Force -ErrorAction SilentlyContinue }
                else { Remove-Item $dst -Force -ErrorAction SilentlyContinue }
            }
            throw
        }

        if ($cambios -contains 'requirements.txt') { Install-Deps }
        return $cambios.Count
    }
    finally { Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue }
}

# ---------------- Flujo principal ----------------
try {
    $form.Show()
    Set-Status 'Buscando actualizaciones...'

    $local = Get-LocalVersion
    $info = $null
    if ($Repo -ne 'USUARIO/REPO') { $info = Get-Latest }

    if ($info -and $info.Version -gt $local) {
        $msg = "Hay una version nueva de OmniDeck: $($info.Version)`r`nTenes la $local."
        $notes = $info.Notes.Trim()
        if ($notes) {
            if ($notes.Length -gt 500) { $notes = $notes.Substring(0, 500) + '...' }
            $msg += "`r`n`r`n$notes"
        }
        $msg += "`r`n`r`nQueres descargarla e instalarla ahora? (Tu configuracion y tus botones no se tocan.)"
        $form.TopMost = $false
        $ans = [System.Windows.Forms.MessageBox]::Show($form, $msg, 'OmniDeck - Actualizacion', 'YesNo', 'Question')
        $form.TopMost = $true
        if ($ans -eq 'Yes') {
            try {
                $n = Install-Update $info $local
                if ($n -gt 0) {
                    [System.Windows.Forms.MessageBox]::Show($form, "Actualizado a la version $($info.Version) ($n archivos).", 'OmniDeck', 'OK', 'Information') | Out-Null
                }
            } catch {
                [System.Windows.Forms.MessageBox]::Show($form, "No se pudo actualizar: $($_.Exception.Message)`r`nSe conserva tu version actual.", 'OmniDeck', 'OK', 'Warning') | Out-Null
            }
        }
    }

    Set-Status 'Comprobando componentes...'
    if (-not (Test-Deps)) { Install-Deps }

    Set-Status 'Iniciando OmniDeck...'
    if (Test-Tray) {
        # Ya esta la bandeja: le damos unos segundos por si el servidor recien esta arrancando
        for ($i = 0; $i -lt 12 -and -not (Test-Server); $i++) { Wait-UI 500 }
        if (-not (Test-Server)) { Start-Server }
    } else {
        Start-Tray
    }
    $ok = $false
    for ($i = 0; $i -lt 40 -and -not $ok; $i++) { Wait-UI 500; $ok = Test-Server }

    if ($ok) {
        if ($AbrirDashboard) { Start-Process 'http://localhost:8000' }
    } else {
        $form.TopMost = $false
        [System.Windows.Forms.MessageBox]::Show($form, "El servidor no respondio. Mira logs\servidor.log o ejecuta depurar.bat para ver el error.", 'OmniDeck', 'OK', 'Warning') | Out-Null
    }
}
catch {
    [System.Windows.Forms.MessageBox]::Show("Error: $($_.Exception.Message)", 'OmniDeck', 'OK', 'Error') | Out-Null
}
finally {
    try { $form.Close() } catch { }
    $mutex.ReleaseMutex()
}
