# Descarga la fuente Sometype Mono (gratis, de Google Fonts) para que el dashboard no dependa de internet.
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$dir = Join-Path $root 'static\dashboard\fonts'
$cssFile = Join-Path $dir 'sometype.css'
try {
    if (Test-Path $cssFile) { Write-Host "La fuente ya esta instalada."; return }
    New-Item -ItemType Directory $dir -Force | Out-Null
    $ua = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    $css = (Invoke-WebRequest 'https://fonts.googleapis.com/css2?family=Sometype+Mono:wght@400..700&display=swap' -UseBasicParsing -Headers @{ 'User-Agent' = $ua }).Content
    $urls = [regex]::Matches($css, 'url\((https://[^)]+\.woff2)\)') | ForEach-Object { $_.Groups[1].Value } | Select-Object -Unique
    if (-not $urls) { throw 'Google Fonts no devolvio archivos de fuente' }
    $n = 0
    foreach ($u in $urls) {
        $n++
        $name = "sometype-$n.woff2"
        Invoke-WebRequest $u -OutFile (Join-Path $dir $name) -UseBasicParsing
        $css = $css.Replace($u, $name)
    }
    Set-Content -Path $cssFile -Value $css -Encoding UTF8
    Write-Host "Fuente Sometype Mono instalada ($n archivos)."
}
catch {
    Write-Host "No se pudo bajar la fuente: $($_.Exception.Message)" -ForegroundColor Yellow
    Write-Host "El dashboard usara una fuente monoespaciada del sistema (o Google Fonts si el celular tiene internet)."
}
