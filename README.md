# OmniDeck

Panel de control casero para el celular: volumen y dispositivos de audio, multimedia, telemetría (CPU, RAM, temperatura), clima, ecualizador, mixer con espectro y botones configurables (atajos, programas, macros). Corre en una PC con **Windows 10/11** y se ve en cualquier celular o tablet de la misma red Wi-Fi.

## Instalación

1. Descargá **OmniDeck.zip** desde [Releases](https://github.com/tobbo37/OmniDeck/releases) y descomprimilo **completo** en una carpeta donde se pueda quedar (no la muevas después).
2. Doble clic en **`instalar.bat`** y aceptá el permiso de administrador. Instala Python 3.11, las dependencias, LibreHardwareMonitor y Equalizer APO, abre el puerto 8000 en redes privadas y crea los accesos directos.
3. Al final muestra la dirección para el celular: `http://IP-DE-LA-PC:8000`.

Recomendado: poné la red Wi-Fi como **Privada** y reservá una IP fija para la PC en el router.

## Uso diario

| Qué | Cómo |
|---|---|
| **Abrir OmniDeck** | Acceso directo **OmniDeck** del escritorio, o **`abrir.bat`**. Busca actualizaciones y arranca el servidor y el icono de la bandeja, todo en segundo plano y sin ventana de consola. |
| Arranque automático | Ya queda configurado: se inicia solo al entrar a Windows. |
| Editor de botones | Acceso directo **OmniDeck Editor**, `editor.bat`, o el icono de la bandeja → *Abrir editor de botones* (solo en la PC). |
| Cerrar | Icono de la bandeja → *Salir*, o `detener.bat`. |
| Actualizar | El icono de la bandeja avisa cuando hay versión nueva; un clic y se instala (tus botones y tu configuración no se tocan). También: bandeja → *Buscar actualizaciones*. |
| **Desinstalar** | **`desinstalar.bat`** (pide administrador). Cierra todo, quita el inicio automático, el firewall y los accesos directos, guarda una copia de tus botones en el Escritorio si querés y borra la carpeta. No desinstala Python ni Equalizer APO. |
| Si algo falla | `depurar.bat` arranca el servidor mostrando la consola; el registro está en `logs\servidor.log`. |

Archivos del usuario que **nunca** se pisan al actualizar: `config.json`, `eq.json`, `static/icons/`, `scripts/`, `.venv/`, `LibreHardwareMonitor/`, `logs/`.

## Qué podés hacer con los botones

Todo se arma en el **editor** (acceso directo *OmniDeck Editor*) y se ve en el celular al tocar *Guardar*.

- **Perfiles:** un desplegable con grupos de botones distintos (por ejemplo "Helldivers 2", "Stream", "Trabajo"). En el editor: barra *Perfil → + Perfil*. En el celular aparece una burbuja flotante (empieza arriba a la derecha) que abre un abanico de círculos, uno por perfil. Se arrastra con el dedo y se adhiere al borde más cercano, justo donde la sueltes; recuerda dónde la dejaste. Cada círculo muestra el ícono que le elijas en el editor (o la inicial del nombre). El perfil elegido lo recuerda el servidor. Cada perfil tiene su propio Mixer y Ecualizador.
- **Carpetas:** un botón que abre otra pantalla de botones (con botón *Atrás* y el nombre de la carpeta, para que se note que estás adentro). Se crean con *Carpeta* y se pueden mover botones entre carpetas y perfiles desde el detalle del botón.
- **Aspecto de cada botón:** el ícono puede ocupar todo el botón, y el nombre se puede ocultar, mover (arriba, centro, abajo) y cambiar de tamaño, color, tipografía, negrita y cursiva, con vista previa. Las tipografías salen de las que tenga el celular (Normal, con serifa, monoespaciada, condensada, gruesa).
- **Íconos:** PNG, SVG, JPG, WEBP o **GIF animado** (hasta 2 MB), ordenados en **subcarpetas** (`static/icons/Juegos/Helldivers/…`). También se pueden usar los íconos que ya trae el deck (micrófono silenciado, auriculares silenciados, Mixer, etc.), para botones y para perfiles.
- **Atajos de teclado** (da igual escribir `Alt`, `alt` o `ALT + TAB`; también se entienden nombres en español como `supr`, `mayus`, `intro`): *apretar y soltar*, *mantener apretado mientras tengas el dedo* (ideal para pulsar-para-hablar) o *alternar* (un toque aprieta, otro suelta). Si el celular se desconecta o se apaga la pantalla, la tecla se suelta sola.
- **OBS Studio (sin plugins):** cambiar de escena, iniciar/parar grabación o transmisión, silenciar una fuente, guardar la repetición. Los botones se iluminan según el estado real de OBS. Se activa en OBS (*Herramientas → Configuración del servidor WebSocket*, OBS 28 o más nuevo) y en el editor (*Integraciones*). Es la misma conexión que usa el plugin oficial, así que no hay que instalar nada.
- **Dirección para el celular:** en el editor (*Celular*), en el instalador y en el menú de la bandeja (*Copiar dirección para el celular* / *Ver dirección y código QR*). Si la PC tiene varias direcciones (VPN, WSL, máquinas virtuales), se muestran todas y la más probable va primera.

### Nombres e iconos del Mixer

El Mixer muestra el nombre real de cada programa, no el del `.exe`. Orden: el nombre que elijas vos → el nombre e icono que el propio programa declara en su sesión de audio (lo mismo que muestra el Mezclador de volumen de Windows) → (para `javaw`, `python`… que sirven para muchos juegos) el título de su ventana, por ejemplo "Minecraft 26.3" → el nombre que trae el propio `.exe` → el título de la ventana → el nombre del archivo. El icono sale de la ventana o del `.exe` y queda guardado en `cache/app_icons/` (la primera vez tarda un segundo en aparecer).

Si un nombre sale mal, abrí `http://localhost:8000/api/mixer_debug` en la PC con el programa sonando: muestra de dónde sale cada dato. Para forzar un nombre, agregalo en `config.json`, dentro de `settings`:

```json
"app_names": { "javaw.exe": "Minecraft", "DBZK.exe": "Dragon Ball Z: Kakarot" }
```

## Arquitectura

```
┌────────────── PC (Windows) ─────────────────┐            Wi-Fi             ┌──── Celular (kiosco) ───────┐
│ FastAPI + Uvicorn :8000                      │   WebSocket /ws  (JSON)      │ Navegador / Fully Kiosk     │
│  ├─ telemetry.py  psutil + LibreHardwareMon. │ ───────────────────────────► │  http://IP-PC:8000          │
│  ├─ media.py      winsdk (SMTC de Windows)   │   push: telemetry/media/     │  Dashboard (HTML/CSS/JS)    │
│  ├─ audio.py      pycaw + IPolicyConfig      │   audio/weather/config/hb    │   reconecta solo            │
│  ├─ weather.py    Open-Meteo                 │ ◄─────────────────────────── │                             │
│  ├─ actions.py    keyboard / subprocess      │   cmds: action/media/volume/ │                             │
│  ├─ config_store.py  config.json (atómico)   │   mute/set_device/cycle/ping └─────────────────────────────┘
│  └─ hub.py        clientes + caché último    │
│ /editor (solo localhost) ── PUT /api/config ─┼─► broadcast "config" ─► el celular se redibuja en vivo
└──────────────────────────────────────────────┘
```

- **La PC empuja los datos** (el teléfono no consulta): cada ciclo manda un JSON chico; la carátula va aparte por HTTP (`/api/cover?v=hash`) con caché.
- **Un cliente nuevo recibe el último estado de cada tipo** al conectarse (`hub.py`), así que reconectar es instantáneo.
- **Seguridad:** el editor y todo método HTTP que no sea GET solo funcionan desde `localhost`. El celular solo puede pedir "ejecutar el botón X"; qué hace cada botón lo define `config.json`. Los scripts quedan limitados a `scripts/`. Opcional: `settings.lan_token` en `config.json`.
- **Mixer con espectro:** captura el audio de salida con WASAPI loopback (`PyAudioWPatch`) y calcula la FFT con `numpy`.
- **Ecualizador:** escribe `eq.json` y la configuración de Equalizer APO (el instalador le da permiso de escritura solo a esa carpeta).

## Estructura

```
OmniDeck/
├─ abrir.bat               # <- el que se usa a diario (igual que el acceso directo del escritorio)
├─ instalar.bat / .ps1     # instalador de un clic
├─ detener.bat             # cierra servidor y bandeja
├─ desinstalar.bat / .ps1  # desinstalador (con copia opcional de tu configuración)
├─ depurar.bat             # servidor con consola, para ver errores
├─ editor.bat              # editor en ventana propia (editor_window.py, pywebview)
├─ lanzador.vbs / .ps1     # busca actualizaciones, instala si se acepta y arranca todo
├─ bandeja.vbs / .ps1      # arranque sin ventanas: icono junto al reloj + servidor + aviso de versión nueva
├─ CHANGELOG.md            # notas de cada versión (se copian a la Release de GitHub)
├─ fuente.bat / .ps1       # descarga la fuente del dashboard (Sometype Mono)
├─ omnideck.ico            # icono de accesos directos, bandeja y ventana del editor
├─ VERSION                 # versión instalada (se compara con la última Release)
├─ requirements.txt
├─ config.json, eq.json    # tuyos: se autogeneran, NO van en el repo ni en el zip
├─ scripts/                # tus .bat/.ps1/.py para botones tipo "script"
├─ app/
│  ├─ main.py              # FastAPI, WebSocket y bucles de fondo
│  ├─ hub.py  config_store.py  actions.py  updater.py  weather.py  telemetry.py
│  ├─ audio.py  media.py  comexec.py  comworker.py   # audio/media de Windows (COM) en un proceso aparte
│  ├─ appinfo.py           # nombre e icono reales de cada programa del Mixer
│  ├─ obs.py               # integración con OBS (WebSocket v5)
│  ├─ spectrum.py          # espectro del mixer (WASAPI loopback + FFT)
│  ├─ eqtools.py           # ecualizador (Equalizer APO)
│  └─ memtools.py  procwatch.py   # liberar RAM / saber qué programas están abiertos
└─ static/                 # dashboard/ editor/ icons/
```

## Para desarrolladores

Instalación manual (sin `instalar.bat`): Python **3.11** (`winsdk` no tiene ruedas para 3.13+), `python -m venv .venv`, `.venv\Scripts\pip install -r requirements.txt` y `depurar.bat`.

- **LibreHardwareMonitor** (temperatura del Ryzen): lo instala el instalador y arranca solo con *Remote Web Server* activo en el puerto 8085. Si no está corriendo, el widget de temperatura muestra `--` y el resto funciona igual.
- Probá desde la PC: `http://localhost:8000/api/config` y `http://localhost:8000/api/devices`.

### Publicar una versión

1. Subí el número en `VERSION` (ej. `1.5.3`) y agregá su sección `## [1.5.3]` en `CHANGELOG.md`.
2. `git commit -am "chore(release): v1.5.3" && git tag v1.5.3 && git push && git push --tags`
3. GitHub Actions (`.github/workflows/release.yml`) arma `OmniDeck.zip` y crea la Release, con las notas del `CHANGELOG.md`. Falla si el tag no coincide con `VERSION` o si `config.json` / `eq.json` terminaron en el repo.

Mensajes de commit: se usa el estilo `tipo: qué cambió` (`feat`, `fix`, `docs`, `chore`, `refactor`), en español y en presente.

Si el repositorio cambia de nombre, actualizá `$Repo` en `lanzador.ps1` y `bandeja.ps1`.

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

Servidor → cliente: `{"type": "telemetry|media|audio|weather|config|hb|pong", "data": ...}` (y los mensajes del mixer/ecualizador).

Cliente → servidor:
`{"type":"action","id":"b1"}` · `{"type":"media","cmd":"play_pause|next|prev"}` · `{"type":"volume","flow":"output|input","value":0-100}` · `{"type":"volume_step","flow":"output","delta":5}` · `{"type":"mute","flow":"input"}` · `{"type":"set_device","id":"<id>"}` · `{"type":"cycle","flow":"output"}` · `{"type":"ping"}`

Mixer, espectro y ecualizador:
`{"type":"get_mixer"}` · `{"type":"get_sessions"}` · `{"type":"app_volume","app":"<id>","value":0-100}` · `{"type":"app_mute","app":"<id>"}` · `{"type":"app_output","app":"<id>","device":"<id>"}` · `{"type":"app_media","app":"<id>","cmd":"play_pause|next|prev"}` · `{"type":"spectrum_on"}` (repetir cada pocos segundos mientras se mira el espectro; la captura se apaga sola) · `{"type":"ambient_on","apps":["<id>",...]}` (luz ambiente, mismo esquema de aviso periódico) · `{"type":"get_eq"}` · `{"type":"eq_set","enabled":true,"preset":"Graves+","gains":[10 valores en dB, de -12 a 12]}`

Spotify: `{"type":"open_spotify"}` · `{"type":"spotify_media","cmd":"..."}` · `{"type":"spotify_vol","value":0-100}` · `{"type":"spotify_vol_step","delta":5}` · `{"type":"spotify_mute"}`

Diseño de pantalla: `{"type":"layout","layout":{...}}` · `{"type":"layout_reset"}` · `{"type":"open_editor"}` (abre el editor en la PC).

Perfiles, carpetas y atajos: `{"type":"profile","id":"<id del perfil o vacío>"}` · `{"type":"action_down","id":"<boton>"}` / `{"type":"action_up","id":"<boton>"}` (atajos en modo "mantener").

Servidor → cliente, además de los anteriores: `obs` (estado de OBS), `spotify`, `sessions`, `mixer`, `spectrum`, `levels`, `eq`, `running`, `toast`, `update`, `app_output`.

API HTTP útil: `GET /api/network` (direcciones de la PC), `GET /api/qr?text=http://…` (QR en SVG), `GET /api/obs`, `GET/POST /api/icon_dirs`, `GET /api/update` (estado de actualizaciones; `?refresh=1` consulta GitHub de nuevo), `GET /api/config`, `GET /api/devices`, `GET /api/mixer`, `GET /api/eq`.

Acciones de botón (`action` en `config.json`): `system` (`cmd`: media_play_pause, media_next, media_prev, volume_up, volume_down, mute, mic_mute, cycle_output, cycle_input, open_spotify, free_ram, open_eq), `open_mixer`, `open_spotify`, `folder` (con `items`), `obs` (`cmd`: scene, record_toggle, stream_toggle, mute_toggle, replay_save, replay_toggle), `hotkey` (`keys`: "ctrl+shift+m"; `mode`: tap, hold o toggle), `text`, `launch` (`path`, `args`), `url`, `script` (`file` dentro de `scripts/`), `delay` (`ms`), `macro` (`steps`: lista de acciones).

## Notas

- El cambio de dispositivo de audio usa la interfaz COM no documentada `IPolicyConfig` (la misma técnica de NirCmd/SoundSwitch). Si falla, probá primero `GET /api/devices` y el botón `cycle_output`.
- `keyboard` no puede enviar teclas a ventanas ejecutadas como administrador salvo que el servidor también corra como administrador.
- LibreHardwareMonitor y Equalizer APO son proyectos de terceros: el instalador los descarga de sus sitios oficiales, no se distribuyen dentro de este repositorio.
