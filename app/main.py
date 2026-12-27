"""Servidor principal: FastAPI + WebSocket. Se abre con abrir.bat (o, para ver errores: depurar.bat / python -m uvicorn app.main:app --host 0.0.0.0 --port 8000)."""
import asyncio
import faulthandler
import io
import importlib.util
import logging
import ntpath
import os
import re
import socket
import subprocess
import sys
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, Request, Response, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import actions, appinfo, audio, comexec, eqtools, media, memtools, obs, procwatch, spectrum, telemetry, updater, weather  # noqa: F401  (comexec arranca el proceso de audio aparte)
from .config_store import BASE, ICONS_DIR, SCRIPTS_DIR, public_config, sanitize_layout, store
from .hub import hub

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("main")
faulthandler.enable()  # si el proceso muere por un error nativo, imprime en qué parte del código

LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}
ALLOWED_ICON_EXT = {".png", ".svg", ".jpg", ".jpeg", ".webp", ".gif"}
MAX_ICON_BYTES = 512 * 1024
MAX_GIF_BYTES = 2 * 1024 * 1024        # los GIF animados pesan mas; tope para no cansar al celular


# ---------------- Bucles de fondo ----------------

def _idle(kind: str) -> bool:
    """Sin ningún celular conectado no hace falta leer nada. Se lee igual una vez para tener datos en caché."""
    return not hub.clients and kind in hub.last


async def telemetry_loop():
    while True:
        s = store.data["settings"]
        try:
            if _idle("telemetry"):
                await asyncio.sleep(2.0)
                continue
            await hub.broadcast("telemetry", await telemetry.snapshot(s.get("lhm_url", "")))
            await hub.broadcast("hb", {}, cache=False)
        except Exception:
            log.exception("Error en telemetry_loop")
        await asyncio.sleep(float(s.get("telemetry_interval", 1.5)))


async def media_loop():
    last = None
    last_sp = None
    while True:
        # try/except: si una lectura falla una vez, el bucle NO debe morirse en silencio
        try:
            if _idle("media"):
                await asyncio.sleep(2.0)
                continue
            st, sp = await media.get_all()
            if st != last:
                await hub.broadcast("media", st)
                last = st
            if sp != last_sp:
                await hub.broadcast("spotify", sp)
                last_sp = sp
        except Exception:
            log.exception("Error en media_loop")
        await asyncio.sleep(1.0)


async def audio_loop():
    last = None
    while True:
        try:
            if _idle("audio"):
                await asyncio.sleep(2.0)
                continue
            st = await audio.get_state()
            if st is not None and st != last:
                await hub.broadcast("audio", st)
                last = st
        except Exception:
            log.exception("Error en audio_loop")
        await asyncio.sleep(1.5)


async def running_loop():
    """Avisa a los celulares qué botones tienen su programa abierto (el botón se ilumina)."""
    last = None
    tick = 0
    while True:
        try:
            if _idle("running"):
                await asyncio.sleep(2.0)
                continue
            ids = await asyncio.to_thread(procwatch.running_ids, store.all_buttons())
            tick += 1
            # Se reenvía cada ~10 s aunque no cambie: un celular que se reconecta o recarga la página
            # queda al día sin esperar a que algún programa se abra o se cierre.
            if ids != last or tick % 5 == 0:
                await hub.broadcast("running", {"on": ids})
                last = ids
        except Exception:
            log.exception("Error en running_loop")
        await asyncio.sleep(2.0)


async def spectrum_loop():
    """Manda el espectro de audio a los celulares que tienen el mixer abierto (~40 cuadros por segundo)."""
    last, last_t = None, 0.0
    while True:
        try:
            if not hub.clients or not spectrum.active():
                last = None
                await asyncio.sleep(0.4)
                continue
            data = spectrum.read()
            now = time.monotonic()
            if data != last or now - last_t > 0.3:      # sin cambios (silencio) alcanza con avisar cada tanto
                await hub.broadcast("spectrum", data, cache=False)
                last, last_t = data, now
            await asyncio.sleep(0.025 if data["live"] else 1.0)
            continue
        except Exception:
            log.exception("Error en spectrum_loop")
        await asyncio.sleep(1.0)


# --- luz ambiente: inicio ---
_amb: dict = {"ids": [], "ping": 0.0}      # apps con la luz ambiente prendida (las avisa el celular) y cuando avisó


async def ambient_loop():
    """Nivel de sonido de cada programa con la luz ambiente prendida (~15 veces por segundo, solo si un celular la usa)."""
    last, last_t = None, 0.0
    while True:
        try:
            ids = _amb["ids"]
            if not hub.clients or not ids or time.monotonic() - _amb["ping"] > 6.0:
                last = None
                await asyncio.sleep(0.4)
                continue
            lv = await audio.get_levels(ids)
            if not lv:
                await asyncio.sleep(0.5)
                continue
            now = time.monotonic()
            if lv != last or now - last_t > 0.3:
                await hub.broadcast("levels", lv, cache=False)
                last, last_t = lv, now
            await asyncio.sleep(0.03)
            continue
        except Exception:
            log.exception("Error en ambient_loop")
        await asyncio.sleep(1.0)
# --- luz ambiente: fin ---


async def weather_loop():
    while True:
        w = store.data["settings"].get("weather", {})
        data = await weather.fetch(w.get("lat", -34.92), w.get("lon", -57.95), w.get("city", "La Plata"))
        if data:
            await hub.broadcast("weather", data)
            await asyncio.sleep(600)
        else:
            await asyncio.sleep(60)


async def on_config_changed(cfg: dict):
    await hub.broadcast("config", public_config(cfg))


@asynccontextmanager
async def lifespan(app: FastAPI):
    loop = asyncio.get_running_loop()
    # Cuando un icono nuevo termina de sacarse (en otro hilo), se vuelve a mandar el Mixer a los celulares
    appinfo.on_ready = lambda: loop.call_soon_threadsafe(lambda: asyncio.ensure_future(_push_mixer()))
    tasks = [asyncio.create_task(c) for c in (
        telemetry_loop(),
        obs.loop(),
        telemetry.probe_loop(lambda: store.data.get("settings", {}), lambda: bool(hub.clients)),
        media_loop(),
        audio_loop(),
        running_loop(),
        spectrum_loop(),
        ambient_loop(),
        weather_loop(),
        updater.loop(),
        store.watch(on_config_changed),
    )]
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(title="OmniDeck", lifespan=lifespan)


# ---------------- Seguridad y control de caché ----------------

@app.middleware("http")
async def local_only_guard(request: Request, call_next):
    path = request.url.path
    host = request.client.host if request.client else ""
    protected = path.startswith("/editor") or (path.startswith("/api/") and request.method != "GET")
    if protected and host not in LOCAL_HOSTS:
        return JSONResponse({"detail": "Solo disponible desde la PC (localhost)"}, status_code=403)
    response = await call_next(request)
    if path == "/" or path.endswith(".html"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return response


# ---------------- API HTTP ----------------

@app.get("/api/config")
async def get_config(request: Request):
    # Desde la PC (editor) se ve todo; desde la red, sin secretos (contraseña de OBS)
    if request.client and request.client.host in LOCAL_HOSTS:
        return store.data
    return public_config(store.data)


@app.get("/api/obs")
async def get_obs(refresh: int = 0):
    """Estado de OBS (escenas, fuentes, grabando...). El editor lo usa para elegir escenas de una lista."""
    if refresh:
        await obs.refresh()
    return obs.state


@app.get("/api/mixer_debug")
async def get_mixer_debug(request: Request):
    """Diagnostico de nombres/iconos del Mixer (solo desde la PC): de donde sale el nombre de cada programa."""
    if not (request.client and request.client.host in LOCAL_HOSTS):
        raise HTTPException(403, "Solo desde la PC")
    sessions = await audio.get_sessions()
    return await asyncio.to_thread(appinfo.debug, sessions or [])


def _lan_addresses() -> list:
    """Direcciones IPv4 de esta PC, la mas probable primero (Wi-Fi/Ethernet real antes que VPN, WSL, Hyper-V...)."""
    import psutil
    out, stats = [], psutil.net_if_stats()
    for name, addrs in psutil.net_if_addrs().items():
        st = stats.get(name)
        if st is not None and not st.isup:
            continue
        for a in addrs:
            ip = a.address
            if a.family != socket.AF_INET or ip.startswith(("127.", "169.254.")) or ip == "0.0.0.0":
                continue
            low = name.lower()
            virtual = any(w in low for w in ("vethernet", "vmware", "virtualbox", "wsl", "hyper-v", "loopback", "bluetooth",
                                             "docker", "vpn", "tailscale", "zerotier", "hamachi", "tap", "tun", "vbox"))
            private = ip.startswith(("192.168.", "10.")) or bool(re.match(r"172\.(1[6-9]|2\d|3[01])\.", ip))
            out.append({"ip": ip, "name": name, "virtual": virtual, "private": private})
    out.sort(key=lambda x: (x["virtual"], not x["private"], not x["ip"].startswith("192.168."), x["ip"]))
    return out


@app.get("/api/network")
async def get_network(request: Request):
    """Direcciones para abrir OmniDeck desde el celular (la primera es la recomendada)."""
    port = int((request.scope.get("server") or (None, 8000))[1] or 8000)
    addrs = await asyncio.to_thread(_lan_addresses)
    for a in addrs:
        a["url"] = f"http://{a['ip']}:{port}"
    return {"port": port, "host": socket.gethostname(), "addresses": addrs,
            "recommended": addrs[0]["url"] if addrs else ""}


@app.get("/api/qr")
async def get_qr(text: str = ""):
    """Codigo QR (SVG) de una direccion http(s) para abrirla desde el celular."""
    if not text.lower().startswith(("http://", "https://")) or len(text) > 200:
        raise HTTPException(400, "Solo direcciones http(s) cortas")
    try:
        import segno
    except Exception:  # noqa: BLE001
        raise HTTPException(501, "Falta instalar 'segno' (python -m pip install segno)")
    buf = io.BytesIO()
    segno.make(text, error="m").save(buf, kind="svg", scale=6, border=2, dark="#000000", light="#ffffff")
    return Response(buf.getvalue(), media_type="image/svg+xml")


@app.get("/api/update")
async def get_update(refresh: int = 0):
    """Estado de actualizaciones (lo consulta el icono de la bandeja). ?refresh=1 vuelve a preguntarle a GitHub."""
    if refresh:
        await updater.refresh()
    elif updater.state["checked"] is None:
        await updater.check()
    return updater.state


@app.put("/api/config")
async def put_config(request: Request):
    body = await request.json()
    if isinstance(body, dict):
        # El diseño del celular lo guarda el propio celular: si el editor no manda "layout", se conserva el actual.
        # Con "layout": null se restablece al diseño por defecto.
        if "layout" not in body and "layout" in store.data:
            body["layout"] = store.data["layout"]
        if "layout" in body and body["layout"] is None:
            body.pop("layout")
        # El perfil que se ve en el celular lo elige el celular: el editor no lo pisa al guardar
        body["active_profile"] = store.data.get("active_profile", "")
    try:
        cfg = await store.save(body)
    except ValueError as e:
        raise HTTPException(400, str(e))
    await hub.broadcast("config", public_config(cfg))
    return {"ok": True}


# ---------------- Ayudas del editor (solo desde la PC: el middleware bloquea todo POST que no sea localhost) ----------------

_pick_lock = asyncio.Lock()


def _pick_file_blocking() -> str:
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)
        path = filedialog.askopenfilename(
            parent=root, title="Elegí el programa o archivo que querés abrir",
            filetypes=[("Programas y accesos directos", "*.exe *.lnk *.bat *.cmd *.ps1 *.py *.url"),
                       ("Todos los archivos", "*.*")])
    finally:
        root.destroy()
    return os.path.normpath(path) if path else ""


@app.post("/api/pick_file")
async def pick_file():
    """Abre el selector de archivos de Windows en la PC y devuelve la ruta elegida."""
    if os.name != "nt":
        raise HTTPException(501, "El selector de archivos solo existe en Windows")
    async with _pick_lock:
        try:
            path = await asyncio.to_thread(_pick_file_blocking)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(501, f"No se pudo abrir el selector de archivos ({e}). Escribí la ruta a mano.")
    return {"path": path}


def _icon_filename(src: str) -> str:
    """Nombre del PNG según el programa: C:\\...\\Spotify.exe -> Spotify.png (si no hay nombre usable, uno al azar)."""
    base = ntpath.splitext(ntpath.basename(src))[0]
    base = re.sub(r"[^\w .\-]", "", base).strip(" .")[:60]
    return f"{base}.png" if base else f"{uuid.uuid4().hex[:10]}.png"


@app.post("/api/icons/from_exe")
async def icon_from_exe(request: Request):
    """Saca el ícono de un .exe / acceso directo con PowerShell (sin instalar nada) y lo guarda como PNG."""
    body = await request.json()
    src = os.path.expandvars(str((body or {}).get("path", "")).strip().strip('"'))
    if os.name != "nt":
        raise HTTPException(501, "Solo disponible en Windows")
    if not os.path.isfile(src):
        raise HTTPException(400, "Esa ruta no existe o no es un archivo")
    name = _icon_filename(src)      # mismo programa = mismo archivo (se reemplaza, no se acumulan copias)
    out = ICONS_DIR / name
    script = ("Add-Type -AssemblyName System.Drawing; "
              "$i=[System.Drawing.Icon]::ExtractAssociatedIcon($env:SD_SRC); if($i -eq $null){exit 2}; "
              "$i.ToBitmap().Save($env:SD_OUT,[System.Drawing.Imaging.ImageFormat]::Png)")
    env = dict(os.environ, SD_SRC=src, SD_OUT=str(out))  # por variables de entorno: nada se pega dentro del comando
    try:
        r = await asyncio.to_thread(
            subprocess.run, ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            env=env, capture_output=True, timeout=20, creationflags=0x08000000)  # sin ventana
    except Exception:  # noqa: BLE001
        raise HTTPException(500, "No se pudo ejecutar PowerShell")
    if r.returncode != 0 or not out.exists():
        raise HTTPException(500, "No se pudo sacar el ícono de ese archivo")
    return {"path": f"/icons/{name}"}


@app.post("/api/process_name")
async def process_name(request: Request):
    """Editor: nombre del proceso (.exe) de una ruta o acceso directo, para detectar si está abierto."""
    body = await request.json()
    name = await asyncio.to_thread(procwatch.process_for_path, str((body or {}).get("path", "")))
    return {"name": name}


@app.get("/api/scripts")
async def list_scripts():
    return sorted(p.name for p in SCRIPTS_DIR.iterdir()
                  if p.is_file() and p.suffix.lower() in (".bat", ".cmd", ".ps1", ".py"))


@app.post("/api/test_action")
async def test_action(request: Request):
    """Botón "Probar" del editor: ejecuta la acción tal como está en pantalla (sin guardarla)."""
    action = await request.json()
    if not isinstance(action, dict):
        raise HTTPException(400, "Acción inválida")
    if action.get("type") == "launch":
        p = os.path.expandvars(str(action.get("path", "")).strip().strip('"'))
        import shutil
        if not p or not (os.path.exists(p) or shutil.which(p) or "://" in p or p.endswith(":")):
            return {"ok": False, "err": "No encuentro ese programa. Revisá la ruta."}
    await actions.run_action(action)
    return {"ok": True}


@app.get("/api/devices")
async def get_devices():
    return await audio.get_state() or {}


@app.get("/api/sessions")
async def get_sessions():
    return {"sessions": await audio.get_sessions()}


async def build_mixer() -> dict:
    """Programas con audio: volumen/mute (proceso de audio) + media de cada uno (sesiones de Windows)."""
    sessions = await audio.get_sessions()
    info = await asyncio.to_thread(appinfo.enrich, sessions or [])      # nombre e icono reales (no "javaw")
    media_list = await media.get_mixer_media()
    apps = media.merge_apps(sessions, media_list)
    for a in apps:
        i = info.get(str(a.get("id", "")).lower())
        if i:
            a["icon"] = i["icon"]
            if i["alias"]:
                a["name"] = i["name"]       # el nombre que elegiste vos gana incluso sobre los conocidos (Edge, Chrome...)
    # La captura del espectro abre un flujo de audio de este mismo servidor (python.exe): no es un programa del usuario
    apps = [a for a in apps if str(a.get("id", "")).lower() not in ("python.exe", "pythonw.exe")]
    return {"apps": apps}


@app.get("/api/mixer")
async def get_mixer():
    return await build_mixer()


@app.get("/api/eq")
async def get_eq():
    return eqtools.status()


@app.get("/api/media")
async def get_media_state():
    return await media.get_state()


@app.get("/api/spotify")
async def get_spotify_state():
    return await media.get_spotify_state()


@app.get("/api/app_output")
async def get_app_output(app: str = ""):
    return await audio.get_app_output(app[:100])


@app.get("/api/audio_debug")
async def get_audio_debug():
    return await audio.debug_info()


@app.get("/api/app_media")
async def get_app_media(app: str = ""):
    return await media.get_app_state(app[:100])


@app.get("/api/debug")
async def get_debug():
    return await media.debug_info()


_ICON_SEG = re.compile(r"^[\w .\-]{1,40}$")


def _icon_dir(rel: str) -> Path:
    """Carpeta dentro de static/icons (hasta 3 niveles). Rechaza todo lo que intente salirse de ahi."""
    parts = [p for p in re.split(r"[\\/]+", str(rel or "")) if p]
    if len(parts) > 3 or any(not _ICON_SEG.match(p) or not p.strip(". ") for p in parts):
        raise HTTPException(400, "Nombre de carpeta inválido (letras, números, espacios; hasta 3 niveles)")
    d = ICONS_DIR.joinpath(*parts).resolve()
    if ICONS_DIR.resolve() not in (d, *d.parents):
        raise HTTPException(400, "Carpeta inválida")
    return d


@app.post("/api/icons")
async def upload_icon(file: UploadFile, dir: str = Form("")):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_ICON_EXT:
        raise HTTPException(400, "Formato no permitido (PNG, SVG, JPG, WEBP, GIF)")
    limit = MAX_GIF_BYTES if ext == ".gif" else MAX_ICON_BYTES
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(400, "Ícono demasiado grande (máx. %s)" % ("2 MB para GIF" if ext == ".gif" else "512 KB"))
    folder = _icon_dir(dir)
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex[:10]}{ext}"
    (folder / name).write_bytes(data)
    rel = folder.relative_to(ICONS_DIR.resolve()).as_posix()
    return {"path": "/icons/" + (rel + "/" if rel != "." else "") + name}


@app.get("/api/icons")
async def list_icons():
    """Todos los iconos, con su carpeta en la ruta: /icons/juegos/hades.png"""
    base = ICONS_DIR.resolve()
    return sorted("/icons/" + p.relative_to(base).as_posix()
                  for p in base.rglob("*") if p.is_file() and p.suffix.lower() in ALLOWED_ICON_EXT)


@app.get("/api/icon_dirs")
async def list_icon_dirs():
    base = ICONS_DIR.resolve()
    return sorted(p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_dir())


@app.post("/api/icon_dirs")
async def make_icon_dir(request: Request):
    body = await request.json()
    d = _icon_dir((body or {}).get("name", ""))
    d.mkdir(parents=True, exist_ok=True)
    return {"ok": True, "dir": d.relative_to(ICONS_DIR.resolve()).as_posix()}


@app.delete("/api/icons/{name:path}")
async def delete_icon(name: str):
    rel = [p for p in re.split(r"[\\/]+", name) if p]
    p = ICONS_DIR.resolve().joinpath(*rel).resolve() if rel else None
    if p and ICONS_DIR.resolve() in p.parents and p.is_file() and p.suffix.lower() in ALLOWED_ICON_EXT:
        p.unlink()
    return {"ok": True}


@app.get("/api/cover")
async def get_cover(src: str = "", app: str = ""):
    # src=spotify -> portada de Spotify; src=app&app=msedge.exe -> portada de esa app;
    # sin src -> portada de la media actual de Windows
    if src == "spotify":
        store = media.spotify_cover
    elif src == "app":
        store = media.app_covers.get(app.lower(), {})
    else:
        store = media.cover
    data = store.get("data") or b""
    if not data:
        raise HTTPException(404)
    return Response(data, media_type=media.cover_mime(store),
                    headers={"Cache-Control": "public, max-age=86400"})


# ---------------- WebSocket ----------------

_last_editor_open = 0.0
_editor_proc: subprocess.Popen | None = None


def _spawn_editor_window(url: str) -> bool:
    """Abre el editor en una ventana propia (editor_window.py, usa pywebview).
    Devuelve False si no se puede (falta pywebview o el script) y entonces se usa el navegador."""
    global _editor_proc
    if _editor_proc is not None and _editor_proc.poll() is None:
        return True                                  # ya hay una ventana del editor abierta
    script = BASE / "editor_window.py"
    if not script.exists() or importlib.util.find_spec("webview") is None:
        return False
    try:
        _editor_proc = subprocess.Popen(
            [sys.executable, str(script), url], cwd=str(BASE), stdin=subprocess.DEVNULL,
            creationflags=0x08000000 if os.name == "nt" else 0)      # CREATE_NO_WINDOW: sin consola extra
        return True
    except Exception:
        log.exception("No se pudo abrir la ventana del editor")
        return False


async def open_editor_on_pc(port: int) -> None:
    """Botón "Agregar Botón" del celular: abre el editor en una ventana de la PC (como mucho una vez cada 2 s).
    Si no está instalado pywebview, cae al navegador predeterminado."""
    global _last_editor_open
    now = time.monotonic()
    if now - _last_editor_open < 2.0:
        return
    _last_editor_open = now
    url = f"http://127.0.0.1:{port}/editor"
    if await asyncio.to_thread(_spawn_editor_window, url):
        return
    try:
        if os.name == "nt":
            await asyncio.to_thread(os.startfile, url)       # navegador predeterminado de Windows
        else:
            import webbrowser
            await asyncio.to_thread(webbrowser.open, url)
    except Exception:
        log.exception("No se pudo abrir el editor en la PC")


_pending: dict = {}
_runners: dict = {}


def _coalesce(key: str, value, apply, done=None) -> None:
    """Sliders: mientras se aplica un valor llegan muchos más; solo se aplica el último (el que importa).
    Antes cada mensaje se procesaba en fila, con lectura completa del estado entre uno y otro: el volumen
    quedaba atrasado y el slider "peleaba" con valores viejos."""
    _pending[key] = value
    task = _runners.get(key)
    if task is not None and not task.done():
        return

    async def runner():
        try:
            while True:
                while key in _pending:
                    v = _pending.pop(key)
                    try:
                        await apply(v)
                    except Exception:
                        log.exception("Error aplicando %s", key)
                if done is not None:
                    await done()
                if key not in _pending:
                    break
        except Exception:
            log.exception("Error en %s", key)

    _runners[key] = asyncio.create_task(runner())


async def _push_audio():
    st = await audio.get_state()
    if st:
        await hub.broadcast("audio", st)


async def _push_sessions():
    await hub.broadcast("sessions", {"sessions": await audio.get_sessions()})


async def _push_mixer():
    await hub.broadcast("mixer", await build_mixer(), cache=False)


async def _push_media():
    await hub.broadcast("media", await media.get_state())
    await hub.broadcast("spotify", await media.get_spotify_state())


async def _apply_eq(data: dict):
    res = await asyncio.to_thread(eqtools.apply, data)
    await hub.broadcast("eq", res)


async def handle_message(msg: dict):
    t = msg.get("type")
    if t == "profile":
        if await store.set_active_profile(msg.get("id", "")):
            await hub.broadcast("config", public_config(store.data))
        return
    if t == "action_down":
        await actions.button_down(str(msg.get("id", "")), msg.get("_ws"))
        return
    if t == "action_up":
        await actions.button_up(str(msg.get("id", "")), msg.get("_ws"))
        return
    if t == "ambient_on":
        _amb["ids"] = [str(i)[:100] for i in (msg.get("apps") or []) if i][:8]
        _amb["ping"] = time.monotonic()
        return
    if t == "spectrum_on":
        spectrum.ping()
        return
    if t == "get_eq":
        await hub.broadcast("eq", eqtools.status())
        return
    if t == "eq_set":
        _coalesce("eq", {"enabled": msg.get("enabled"), "preset": msg.get("preset"), "gains": msg.get("gains")}, _apply_eq)
        return
    if t == "volume":
        flow = msg.get("flow", "output")
        _coalesce(f"vol:{flow}", msg.get("value", 0), lambda v: audio.set_volume(flow, v), _push_audio)
        return
    if t == "app_volume":
        app_id = msg.get("app", "")
        _coalesce(f"appvol:{app_id}", msg.get("value", 0), lambda v: audio.set_app_volume(app_id, v), _push_mixer)
        return
    if t == "spotify_vol":
        _coalesce("spvol", msg.get("value", 0), media.spotify_volume_set, _push_media)
        return
    if t == "app_output":
        res = await audio.set_app_output(msg.get("app", ""), msg.get("device", ""))
        await hub.broadcast("app_output", res, cache=False)
        return
    if t == "open_spotify":
        await actions.open_spotify_if_needed()
    elif t == "action":
        await actions.run_button(msg.get("id", ""))
    elif t == "media":
        await media.command(msg.get("cmd", ""))
    elif t == "app_media":
        await media.app_command(msg.get("app", ""), msg.get("cmd", ""))
        for delay in ((0.25, 0.85) if msg.get("cmd") in ("next", "prev") else (0.2,)):
            await asyncio.sleep(delay)
            await _push_mixer()
        return
    elif t == "spotify_media":
        await media.spotify_command(msg.get("cmd", ""))
    elif t == "spotify_vol_step":
        await media.spotify_volume_step(msg.get("delta", 0))
    elif t == "spotify_mute":
        await media.spotify_toggle_mute()
    elif t == "volume_step":
        await audio.step_volume(msg.get("flow", "output"), msg.get("delta", 0))
    elif t == "mute":
        await audio.toggle_mute(msg.get("flow", "output"))
    elif t == "set_device":
        await audio.set_default(msg["id"])
    elif t == "cycle":
        flow = msg.get("flow", "output")
        await audio.cycle(flow, store.data.get("audio", {}).get(f"favorites_{flow}", []))
    elif t == "layout":
        # Diseño elegido en el modo edición del celular: se valida y se guarda en config.json
        lay = sanitize_layout(msg.get("layout"))
        if lay is not None:
            await store.save(dict(store.data, layout=lay))
            await hub.broadcast("config", public_config(store.data))
        return
    elif t == "layout_reset":
        data = dict(store.data)
        data.pop("layout", None)
        await store.save(data)
        await hub.broadcast("config", public_config(store.data))
        return
    elif t == "get_sessions":
        await _push_sessions()
        return
    elif t == "get_mixer":
        await _push_mixer()
        return
    elif t == "app_mute":
        await audio.toggle_app_mute(msg.get("app", ""))
        await _push_mixer()
        return
    else:
        return

    if t in ("media", "spotify_media", "spotify_vol", "spotify_vol_step", "spotify_mute", "open_spotify"):
        delays = (0.25, 0.85) if t in ("media", "spotify_media") else (0.12,)
        for delay in delays:
            await asyncio.sleep(delay)
            await hub.broadcast("media", await media.get_state())
            await hub.broadcast("spotify", await media.get_spotify_state())

    if t in ("set_device", "cycle"):
        # Windows tarda un instante en aplicar el cambio: si se lee enseguida vuelve el valor viejo
        for delay in (0.25, 1.0):
            await asyncio.sleep(delay)
            await _push_audio()
        return

    if t in ("volume", "volume_step", "mute", "action"):
        st = await audio.get_state()
        if st:
            await hub.broadcast("audio", st)


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    token = store.data["settings"].get("lan_token", "")
    if token and ws.query_params.get("token") != token:
        await ws.close(code=4401)
        return
    await hub.connect(ws)
    try:
        while True:
            msg = await ws.receive_json()
            if msg.get("type") == "ping":
                await hub.send(ws, "pong", {})
                continue
            if msg.get("type") == "open_editor":
                port = (ws.scope.get("server") or (None, 8000))[1] or 8000
                await open_editor_on_pc(int(port))
                continue
            msg["_ws"] = id(ws)       # quien manda (para soltar sus teclas si se desconecta); el celular no puede falsearlo
            try:
                await handle_message(msg)
            except Exception:
                log.exception("Error manejando mensaje %s", msg)
    except WebSocketDisconnect:
        pass
    except Exception:
        log.exception("WebSocket cerrado por error")
    finally:
        hub.disconnect(ws)
        try:
            await actions.release_owner(id(ws))
        except Exception:
            log.exception("No se pudieron soltar las teclas")


# ---------------- Archivos estáticos ----------------

for d in ("static/icons", "static/editor", "static/dashboard"):
    (BASE / d).mkdir(parents=True, exist_ok=True)


@app.get("/editor")
@app.get("/editor/")
async def serve_editor():
    return FileResponse(BASE / "static" / "editor" / "index.html")


app.mount("/icons", StaticFiles(directory=BASE / "static" / "icons"), name="icons")
app.mount("/appicons", StaticFiles(directory=appinfo.CACHE_DIR), name="appicons")   # iconos del Mixer (cache)
app.mount("/", StaticFiles(directory=BASE / "static" / "dashboard", html=True), name="dashboard")