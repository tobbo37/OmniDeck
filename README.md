# Stream Deck / Dashboard casero (PC Windows 10 + Samsung Galaxy A12)

## Arquitectura

```
┌────────────── PC (Windows 10) ──────────────┐            Wi-Fi             ┌──── Galaxy A12 (kiosco) ────┐
│ FastAPI + Uvicorn :8000                      │   WebSocket /ws  (JSON)      │ Fully Kiosk Browser         │
│  ├─ telemetry.py  psutil + LibreHardwareMon. │ ───────────────────────────► │  http://IP-PC:8000          │
│  ├─ media.py      winsdk (SMTC de Windows)   │   push: telemetry/media/     │  Dashboard (HTML/CSS/JS)    │
│  ├─ audio.py      pycaw + IPolicyConfig      │   audio/weather/config/hb    │   reconecta solo            │
│  ├─ weather.py    Open-Meteo                 │ ◄─────────────────────────── │                             │
│  ├─ actions.py    keyboard / subprocess      │   cmds: action/media/volume/ │                             │
│  ├─ config_store.py  config.json (atómico)   │   mute/set_device/cycle/ping └─────────────────────────────┘
│  └─ hub.py        clientes + caché último    │
│ /editor (solo localhost) ── PUT /api/config ─┼─► broadcast "config" ─► el A12 se redibuja en vivo
└──────────────────────────────────────────────┘
```

Decisiones clave:
- **La PC empuja los datos** (el teléfono no consulta): cada ciclo manda un JSON chico; la carátula va aparte por HTTP (`/api/cover?v=hash`) con caché.
- **Un cliente nuevo recibe el último estado de cada tipo** al conectarse (hub.py), así que reconectar es instantáneo.
- **Seguridad:** el editor y todo método HTTP que no sea GET solo funcionan desde `localhost`. El celular solo puede pedir "ejecutar el botón X"; qué hace cada botón lo define `config.json`. Scripts limitados a `scripts/`. Opcional: `settings.lan_token` en config.json.

## Estructura

```
streamdeck/
├─ run.bat                 # crea el venv, instala y arranca
├─ requirements.txt
├─ config.json             # se autogenera en el primer arranque
├─ scripts/                # tus .bat/.ps1/.py para botones tipo "script"
├─ adb/  packages.txt  debloat.ps1  restore.ps1
├─ app/  main.py hub.py config_store.py telemetry.py media.py audio.py weather.py actions.py
└─ static/ dashboard/ (frontend, próxima entrega)  editor/ (próxima entrega)  icons/
```

## Puesta en marcha en la PC

1. Python **3.11** (winsdk no tiene ruedas para 3.13+). Doble clic en `run.bat`.
2. **LibreHardwareMonitor** (necesario para la temperatura del Ryzen): ejecutarlo **como administrador** → Options → *Remote Web Server* → Run (puerto 8085) y marcar *Start Minimized* y *Run On Windows Startup*. Si no está corriendo, el widget de temperatura muestra `--` y el resto funciona igual. Usá una versión reciente (el 5600GT es nuevo).
3. Firewall (PowerShell como admin) y IP fija:
   ```powershell
   netsh advfirewall firewall add rule name="StreamDeck" dir=in action=allow protocol=TCP localport=8000 profile=private
   ```
   Poné la red Wi-Fi como **Privada** y reservá una IP para la PC en el router (DHCP reservation).
4. Probá desde la PC: `http://localhost:8000/api/config` y `http://localhost:8000/api/devices`.

## ADB en el Galaxy A12

Preparación: Ajustes → Acerca del teléfono → Info de software → tocar 7 veces *Número de compilación* → Opciones de desarrollador → *Depuración USB*. En la PC instalá *Android platform-tools* y conectá por USB (aceptá la huella RSA).

```powershell
adb devices                                   # debe aparecer "device"
adb shell getprop ro.build.version.release    # versión de Android
adb shell pm list packages --user 0           # todo lo instalado
```

**Orden recomendado (importante):**
1. Descargá el APK de **Fully Kiosk Browser** desde fully-kiosk.com (sin Play Store) e instalalo:
   `adb install FullyKiosk.apk`
2. Abrilo, poné la URL de inicio `http://IP-DE-TU-PC:8000` y configurá (ver abajo). Dejalo como **launcher predeterminado** (botón Home → elegir Fully → *Siempre*).
3. Recién ahí corré el debloat:
   ```powershell
   cd adb
   .\debloat.ps1       # deshabilita lo de packages.txt (guarda respaldo del estado antes)
   .\restore.ps1       # revierte todo
   ```
   Comando individual equivalente:
   ```
   adb shell pm disable-user --user 0 com.samsung.android.bixby.agent
   adb shell pm enable --user 0 com.samsung.android.bixby.agent
   adb shell pm list packages -d          # ver qué está deshabilitado
   ```
**No deshabilites** (rompen el sistema): `com.android.systemui`, `com.sec.android.app.launcher` (el launcher de Samsung, dejalo deshabilitar solo a Fully al ser predeterminado), `com.google.android.webview`, `com.android.settings`, `com.android.providers.*`, `com.samsung.android.knox*`, `com.sec.android.app.SecSetupWizard`.

Ajustes útiles por ADB:
```
adb shell settings put global stay_on_while_plugged_in 3        # pantalla siempre encendida enchufado
adb shell settings put global wifi_sleep_policy 2               # Wi-Fi nunca duerme (puede ser ignorado en Android 11+)
adb shell settings put global window_animation_scale 0.5
adb shell settings put global transition_animation_scale 0.5
adb shell settings put global animator_duration_scale 0.5
```

## Kiosco: Fully Kiosk Browser (recomendado)

Es el estándar para esto: launcher propio, pantalla completa real, oculta barra de estado y navegación, mantiene la pantalla encendida y recarga si pierde la red. La versión gratuita sirve para probar; el modo kiosco completo (ocultar barras, bloqueo de botones) requiere la licencia **Plus** (pago único, aprox. USD 8 por dispositivo; verificá el precio actual).

Ajustes: *Web Content Settings* → Start URL; *Web Auto Reload* → *Reload on Network Reconnect*; *Device Management* → *Keep Screen On*, *Screen Orientation: Landscape*; *Kiosk Mode* → activar, *Hide Status Bar* y *Hide Navigation Bar*; *Advanced Web* → *Enable Fullscreen*. Alternativa gratuita y de código abierto: **WebView Kiosk** (F-Droid), más limitada.

Nota de batería: un teléfono viejo enchufado 24/7 puede inflar la batería. Usá un enchufe programable/temporizador o apagalo de noche.

## Protocolo WebSocket (para el frontend)

Servidor → cliente: `{"type": "telemetry|media|audio|weather|config|hb|pong", "data": ...}`
Cliente → servidor:
`{"type":"action","id":"b1"}` · `{"type":"media","cmd":"play_pause|next|prev"}` · `{"type":"volume","flow":"output|input","value":0-100}` · `{"type":"volume_step","flow":"output","delta":5}` · `{"type":"mute","flow":"input"}` · `{"type":"set_device","id":"<id>"}` · `{"type":"cycle","flow":"output"}` · `{"type":"ping"}`

Acciones de botón (`action` en config.json): `system` (`cmd`: media_play_pause, media_next, media_prev, volume_up, volume_down, mute, mic_mute, cycle_output, cycle_input), `hotkey` (`keys`: "ctrl+shift+m"), `text`, `launch` (`path`, `args`), `url`, `script` (`file` dentro de scripts/), `delay` (`ms`), `macro` (`steps`: lista de acciones).

## Notas

- El cambio de dispositivo usa la interfaz COM no documentada `IPolicyConfig` (misma técnica de NirCmd/SoundSwitch). Funciona en Windows 10, pero no pude ejecutarla acá (el entorno es Linux): probala primero con `GET /api/devices` y el botón `cycle_output`.
- `keyboard` no puede enviar teclas a ventanas ejecutadas como administrador salvo que el servidor también corra como administrador.
