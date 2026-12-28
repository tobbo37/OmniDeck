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

## Notas

- El cambio de dispositivo de audio usa la interfaz COM no documentada `IPolicyConfig` (la misma técnica de NirCmd/SoundSwitch). Si falla, probá primero `GET /api/devices` y el botón `cycle_output`.
- `keyboard` no puede enviar teclas a ventanas ejecutadas como administrador salvo que el servidor también corra como administrador.
- LibreHardwareMonitor y Equalizer APO son proyectos de terceros: el instalador los descarga de sus sitios oficiales, no se distribuyen dentro de este repositorio.
