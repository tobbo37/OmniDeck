"""Control multimedia en Windows: detección rápida de media y Spotify sin mezclarse con Edge/YouTube."""
import asyncio
import ctypes
import functools
import hashlib
import logging
import os
import re
import time
from ctypes import wintypes
from urllib.parse import quote

_IS_WORKER = os.environ.get("SD_COM_WORKER") == "1"
try:
    if not _IS_WORKER:
        raise ImportError("pycaw/comtypes solo se cargan en el proceso de audio (comworker.py)")
    import comtypes
    from pycaw.pycaw import AudioUtilities, ISimpleAudioVolume
    PYCAW_OK = True
except Exception:
    PYCAW_OK = False

# Sesiones multimedia de Windows (SMTC): se prueba "winrt" y, si no está instalado, "winsdk".
WINRT_BACKEND = None
WINRT_ERRORS: list[str] = []
try:
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as MediaManager,
    )
    from winrt.windows.storage.streams import Buffer, DataReader, InputStreamOptions
    WINRT_BACKEND = "winrt"
except Exception as _e1:
    WINRT_ERRORS.append(f"winrt: {type(_e1).__name__}: {_e1}")
    try:
        from winsdk.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as MediaManager,
        )
        from winsdk.windows.storage.streams import Buffer, DataReader, InputStreamOptions
        WINRT_BACKEND = "winsdk"
    except Exception as _e2:
        WINRT_ERRORS.append(f"winsdk: {type(_e2).__name__}: {_e2}")
        WINRT_BACKEND = None
WINRT_OK = WINRT_BACKEND is not None

try:
    import psutil
except Exception:
    psutil = None

log = logging.getLogger("media")

try:
    from .comexec import run as _run
except ImportError:  # pruebas fuera del paquete
    from comexec import run as _run

cover: dict = {"data": b"", "hash": "", "key": ""}
spotify_cover: dict = {"data": b"", "hash": "", "key": ""}
app_covers: dict[str, dict] = {}  # portadas por app (msedge, chrome, etc.), clave = nombre de exe en minúsculas

VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_MEDIA_PLAY_PAUSE = 0xB3
KEYEVENTF_KEYUP = 0x0002

# Títulos de ventana de Spotify.exe que NO son una canción
_IGNORED_TITLES = {
    "", "spotify", "spotify free", "spotify premium", "advertisement",
    "default ime", "msctfime ui", "gdi+ window", "windows input experience",
}

_warned: set[str] = set()


def _looks_like_image(raw: bytes) -> bool:
    return (raw.startswith((b"\x89PNG", b"\xff\xd8", b"BM", b"GIF"))
            or (raw[:4] == b"RIFF" and b"WEBP" in raw[:16]))


def _buffer_to_bytes(buf) -> bytes:
    """winrt expone el IBuffer como buffer de Python; winsdk necesita DataReader."""
    try:
        return memoryview(buf).tobytes()
    except Exception:
        reader = DataReader.from_buffer(buf)
        arr = bytearray(buf.length)
        reader.read_bytes(arr)
        return bytes(arr)

_mgr = None


async def _manager():
    """Administrador de sesiones multimedia de Windows (se crea una vez y se reutiliza)."""
    global _mgr
    if _mgr is None:
        _mgr = await MediaManager.request_async()
    return _mgr


def _reset_manager() -> None:
    global _mgr
    _mgr = None


def _cover_url(store: dict) -> str:
    """URL de la portada. La de Spotify va con src=spotify para no mezclarse con la de otras apps."""
    if not (store.get("hash") and store.get("data")):
        return ""
    if store is spotify_cover:
        src = "src=spotify&"
    elif store.get("app"):
        src = f"src=app&app={quote(store['app'])}&"
    else:
        src = ""
    return f"/api/cover?{src}v={store['hash']}"


def _warn_once(key: str, exc: BaseException | None = None) -> None:
    """Loguea un error una sola vez (los bucles corren cada segundo y no queremos spam)."""
    if key not in _warned:
        _warned.add(key)
        log.warning("%s", key, exc_info=exc)


def _com(default=None):
    """Solo verifica que pycaw esté disponible; COM lo inicializa el hilo del pool (_init_com)."""
    def deco(fn):
        @functools.wraps(fn)  # conserva el nombre: comexec pide la función al worker por su nombre
        def wrapped(*args, **kwargs):
            if not PYCAW_OK or os.name != "nt":
                return default
            return fn(*args, **kwargs)
        return wrapped
    return deco


def cover_mime(target_cover: dict | None = None) -> str:
    c = target_cover if target_cover is not None else cover
    data = c.get("data") or b""
    if data.startswith(b"\x89PNG"):
        return "image/png"
    if data.startswith(b"RIFF") and b"WEBP" in data[:16]:
        return "image/webp"
    return "image/jpeg"


def _send_media_vk(vk: int):
    if os.name != "nt":
        return
    try:
        ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
        ctypes.windll.user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
    except Exception:
        log.exception("Error enviando tecla multimedia vk=%s", vk)


# ---------------- Volumen de Spotify (pycaw) ----------------

def _spotify_simple_volumes():
    """Interfaces de volumen de las sesiones de Spotify.
    SOLO llamar desde funciones decoradas con @_com (COM debe seguir vivo al usarlas)."""
    vols = []
    try:
        for s in AudioUtilities.GetAllSessions():
            proc = getattr(s, "Process", None)
            if proc is None:
                continue
            try:
                name = (proc.name() or "").lower()
            except Exception:
                continue
            if "spotify" in name:
                try:
                    ctl = s._ctl
                    iface = ctl.QueryInterface(ISimpleAudioVolume) if hasattr(ctl, "QueryInterface") else getattr(s, "SimpleAudioVolume", None)
                    if iface is not None:
                        vols.append(iface)
                except Exception:
                    continue
    except Exception as e:
        _warn_once("Error buscando sesión de audio de Spotify", e)
    return vols


@_com((None, False))
def _get_spotify_audio_state() -> tuple[int | None, bool]:
    ifaces = _spotify_simple_volumes()
    if not ifaces:
        return None, False
    try:
        lvl = float(ifaces[0].GetMasterVolume())
        return round(max(0.0, min(1.0, lvl)) * 100), bool(ifaces[0].GetMute())
    except Exception as e:
        _warn_once("Error leyendo volumen de Spotify", e)
        return None, False


@_com((None, False))
def _set_spotify_volume(pct: int) -> tuple[int | None, bool]:
    clamped = max(0, min(100, int(pct)))
    for iface in _spotify_simple_volumes():
        try:
            iface.SetMasterVolume(clamped / 100.0, None)
            if clamped > 0 and iface.GetMute():
                iface.SetMute(0, None)
        except Exception:
            pass
    return _get_spotify_audio_state()


@_com((None, False))
def _step_spotify_volume(delta: int) -> tuple[int | None, bool]:
    cur, _ = _get_spotify_audio_state()
    return _set_spotify_volume((cur if cur is not None else 50) + int(delta))


@_com((None, False))
def _toggle_spotify_mute() -> tuple[int | None, bool]:
    ifaces = _spotify_simple_volumes()
    if not ifaces:
        return None, False
    try:
        next_mute = 0 if bool(ifaces[0].GetMute()) else 1
        for iface in ifaces:
            try:
                iface.SetMute(next_mute, None)
            except Exception:
                pass
    except Exception:
        pass
    return _get_spotify_audio_state()


# ---------------- Título de ventana de Spotify (respaldo) ----------------

_pid_cache: dict = {"t": 0.0, "pids": set()}


def _spotify_pids() -> set[int]:
    """PIDs de Spotify.exe (cacheado 3 s para no recorrer procesos cada segundo)."""
    now = time.monotonic()
    if now - _pid_cache["t"] < 3.0:
        return _pid_cache["pids"]
    pids: set[int] = set()
    if psutil is not None:
        for p in psutil.process_iter(["pid", "name"]):
            if (p.info.get("name") or "").lower() == "spotify.exe":
                pids.add(p.info["pid"])
    _pid_cache.update(t=now, pids=pids)
    return pids


def _spotify_window_title() -> str:
    """Título de una ventana de Spotify.exe (formato "Artista - Canción" mientras suena).
    Solo mira ventanas del proceso Spotify: antes agarraba títulos de cualquier programa."""
    if os.name != "nt":
        return ""
    pids = _spotify_pids()
    if not pids:
        return ""
    try:
        user32 = ctypes.windll.user32
        titles: list[str] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def enum_cb(hwnd, _lparam):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in pids:
                n = user32.GetWindowTextLengthW(hwnd)
                if n > 0:
                    buf = ctypes.create_unicode_buffer(n + 1)
                    user32.GetWindowTextW(hwnd, buf, n + 1)
                    t = (buf.value or "").strip()
                    if t.lower() not in _IGNORED_TITLES:
                        titles.append(t)
            return True

        user32.EnumWindows(enum_cb, 0)
        return titles[0] if titles else ""
    except Exception as e:
        _warn_once("Error leyendo ventanas de Spotify", e)
        return ""


# ---------------- SMTC (sesiones multimedia de Windows) ----------------

async def _read_session_props(session, cover_store: dict) -> dict:
    app_id = (getattr(session, "source_app_user_model_id", None) or "").strip()
    props = await session.try_get_media_properties_async()
    info = session.get_playback_info()

    title = (getattr(props, "title", None) or "").strip()
    artist = (getattr(props, "artist", None) or "").strip()
    album = (getattr(props, "album_title", None) or "").strip()
    status = getattr(info, "playback_status", None)
    playing = int(status) == 4 if status is not None else False  # 4 = PLAYING

    track_key = f"{title}|{artist}|{album}"
    cover_url = _cover_url(cover_store)

    thumb = getattr(props, "thumbnail", None)
    # Solo descarga la portada si cambió la pista (o si todavía no la tenemos)
    if thumb is not None and (cover_store.get("key") != track_key or not cover_store.get("data")):
        try:
            stream = await thumb.open_read_async()
            size = getattr(stream, "size", 0) or 0
            if 0 < size <= 3 * 1024 * 1024:
                buf = Buffer(size)
                await stream.read_async(buf, size, InputStreamOptions.NONE)
                raw = _buffer_to_bytes(buf)
                if raw and not _looks_like_image(raw):
                    _warn_once("La miniatura leída no parece una imagen (formato desconocido)")
                    raw = b""
                if raw:
                    h = hashlib.md5(raw).hexdigest()[:8]
                    cover_store.update(data=raw, hash=h, key=track_key)
                    cover_url = _cover_url(cover_store)
        except Exception as e:
            _warn_once("No se pudo leer la carátula", e)

    return {
        "app_id": app_id,
        "active": bool(title or artist or playing),
        "title": title,
        "artist": artist,
        "album": album,
        "playing": playing,
        "cover": cover_url,
    }


async def _get_spotify_session_and_data(mgr):
    """SOLO la sesión de Spotify (el AUMID contiene "spotify"). Sin plan B hacia otras apps."""
    for s in list(mgr.get_sessions() or []):
        app_id = (getattr(s, "source_app_user_model_id", None) or "").lower()
        if "spotify" in app_id:
            return s, await _read_session_props(s, spotify_cover)
    return None, None


async def _read_sp_audio() -> tuple:
    """(volumen, muteado) de Spotify. Si el proceso de audio falló: (None, False)."""
    r = await _run(_get_spotify_audio_state)
    return (r[0], bool(r[1])) if r else (None, False)


async def get_state(sp_audio=None) -> dict:
    sp_vol, sp_muted = sp_audio if sp_audio is not None else await _read_sp_audio()
    base = {"active": sp_vol is not None, "title": "", "artist": "", "album": "",
            "playing": False, "cover": "", "volume": sp_vol, "muted": sp_muted}
    if not WINRT_OK or os.name != "nt":
        return base
    try:
        mgr = await _manager()
        session = mgr.get_current_session()
        if session is not None:
            d = await _read_session_props(session, cover)
            d["volume"] = sp_vol
            d["muted"] = sp_muted
            return d
    except Exception as e:
        _warn_once("Error leyendo la sesión multimedia actual", e)
        _reset_manager()
    base["cover"] = _cover_url(cover)
    return base


async def get_spotify_state(sp_audio=None) -> dict:
    sp_vol, sp_muted = sp_audio if sp_audio is not None else await _read_sp_audio()

    title = artist = album = ""
    playing = False
    cover_url = _cover_url(spotify_cover)

    if WINRT_OK and os.name == "nt":
        try:
            mgr = await _manager()
            _, d = await _get_spotify_session_and_data(mgr)
            if d:
                title, artist, album = d.get("title", ""), d.get("artist", ""), d.get("album", "")
                playing = bool(d.get("playing"))
                if d.get("cover"):
                    cover_url = d["cover"]
        except Exception as e:
            _warn_once("Error leyendo la sesión de Spotify (SMTC)", e)
            _reset_manager()

    # Respaldo: título de la ventana de Spotify. Formato real: "Artista - Canción"
    # (antes estaba invertido). Si Spotify muestra una canción en el título, está sonando.
    if not title and not artist:
        win_title = await _run(_spotify_window_title)
        if win_title:
            if " - " in win_title:
                artist, title = (x.strip() for x in win_title.split(" - ", 1))
            else:
                title = win_title
            playing = True

    return {
        "active": bool(title or artist or playing or sp_vol is not None),
        "title": title,
        "artist": artist,
        "album": album,
        "playing": playing,
        "cover": cover_url,
        "volume": sp_vol,
        "muted": sp_muted,
    }


async def debug_info() -> dict:
    """Todo lo que ve el servidor sobre multimedia y Spotify (http://localhost:8000/api/debug)."""
    info: dict = {
        "smtc_api": WINRT_BACKEND, "import_errors": WINRT_ERRORS,
        "audio_process": "aparte (comworker.py)", "psutil_ok": psutil is not None,
        "spotify_pids": sorted(_spotify_pids()),
        "spotify_window_title": await _run(_spotify_window_title),
        "spotify_audio_volume_muted": list(await _read_sp_audio()),
        "spotify_cover_bytes": len(spotify_cover.get("data") or b""),
        "current_session": None, "sessions": [],
    }
    if WINRT_OK and os.name == "nt":
        try:
            mgr = await _manager()
            cur = mgr.get_current_session()
            info["current_session"] = cur.source_app_user_model_id if cur else None
            for s in list(mgr.get_sessions() or []):
                p = await s.try_get_media_properties_async()
                info["sessions"].append({
                    "app": s.source_app_user_model_id, "title": p.title, "artist": p.artist,
                    "status": int(s.get_playback_info().playback_status),
                    "has_thumbnail": p.thumbnail is not None,
                })
        except Exception as ex:
            info["error"] = f"{type(ex).__name__}: {ex}"
    return info


async def get_all() -> tuple[dict, dict]:
    """Estado de la media actual de Windows y de Spotify, leyendo el volumen una sola vez."""
    if "backend" not in _warned:
        _warned.add("backend")
        if WINRT_OK:
            log.info("Media de Windows (SMTC): usando %s", WINRT_BACKEND)
        else:
            log.warning("Media de Windows (SMTC) NO disponible: falta instalar winsdk "
                        "(pip install winsdk). Solo funciona el título de la ventana de Spotify "
                        "y las teclas multimedia; no habrá carátula ni estado de la media actual. Errores: %s",
                        " | ".join(WINRT_ERRORS))
    sp_audio = await _read_sp_audio()
    return await get_state(sp_audio), await get_spotify_state(sp_audio)


# ---------------- Comandos ----------------

async def spotify_command(cmd: str):
    c = (cmd or "").strip().lower()
    if WINRT_OK and os.name == "nt":
        try:
            mgr = await _manager()
            sp_session, _ = await _get_spotify_session_and_data(mgr)
            if sp_session is not None:
                if c == "play_pause":
                    await sp_session.try_toggle_play_pause_async()
                    return
                if c == "next":
                    await sp_session.try_skip_next_async()
                    return
                if c == "prev":
                    await sp_session.try_skip_previous_async()
                    return
        except Exception as e:
            _warn_once("Error enviando comando a Spotify (SMTC)", e)
    # Sin sesión SMTC de Spotify: tecla multimedia global, pero solo si Spotify está abierto
    # (si no, la tecla le llegaría a Edge/YouTube).
    if await _run(_spotify_pids):
        await _send_vk_cmd(c)


async def _send_vk_cmd(c: str):
    vk = {"play_pause": VK_MEDIA_PLAY_PAUSE, "next": VK_MEDIA_NEXT_TRACK, "prev": VK_MEDIA_PREV_TRACK}.get(c)
    if vk:
        await _run(_send_media_vk, vk)


async def command(cmd: str):
    """Comando para la sesión multimedia 'actual' de Windows (lo que esté sonando)."""
    c = (cmd or "").strip().lower()
    if WINRT_OK and os.name == "nt":
        try:
            mgr = await _manager()
            s = mgr.get_current_session()
            if s is not None:
                if c == "play_pause":
                    await s.try_toggle_play_pause_async()
                    return
                if c == "next":
                    await s.try_skip_next_async()
                    return
                if c == "prev":
                    await s.try_skip_previous_async()
                    return
        except Exception as e:
            _warn_once("Error enviando comando multimedia (SMTC)", e)
    await _send_vk_cmd(c)


async def spotify_volume_set(val: int):
    return await _run(_set_spotify_volume, int(val))


async def spotify_volume_step(delta: int):
    return await _run(_step_spotify_volume, int(delta))


async def spotify_toggle_mute():
    return await _run(_toggle_spotify_mute)


# ---------------- Media por aplicación (mixer: msedge/YouTube, Chrome, etc.) ----------------

def _app_cover_store(app_id: str) -> dict:
    key = (app_id or "").lower()
    st = app_covers.get(key)
    if st is None:
        if len(app_covers) >= 16:  # tope: no acumular portadas de apps que ya no existen
            app_covers.pop(next(iter(app_covers)))
        st = {"data": b"", "hash": "", "key": "", "app": app_id}
        app_covers[key] = st
    return st


def _keys(name: str) -> list[str]:
    """Claves de comparación: sin mayúsculas, sin ".exe" y sin símbolos. "msedge" también prueba "edge"
    (Edge se registra en Windows como "Microsoft.MicrosoftEdge...", que no contiene "msedge")."""
    n = re.sub(r"[^a-z0-9]", "", (name or "").lower().replace(".exe", ""))
    ks = [n] if len(n) >= 3 else []
    if n.startswith("ms") and len(n) > 5:
        ks.append(n[2:])
    return ks


def _session_matches(aumid: str, app_id: str) -> bool:
    """Relaciona el AUMID de una sesión SMTC con el nombre de exe de la sesión de audio
    ("msedge.exe", "Spotify.exe", "chrome.exe"...). app_id también puede ser un AUMID completo."""
    return any(x in y or y in x for x in _keys(aumid) for y in _keys(app_id))


async def _find_app_session(app_id: str):
    """Sesión SMTC de ESA app. Prefiere coincidencia exacta y, después, la que está reproduciendo."""
    mgr = await _manager()
    matches = []
    for s in list(mgr.get_sessions() or []):
        aumid = getattr(s, "source_app_user_model_id", None) or ""
        if not _session_matches(aumid, app_id):
            continue
        try:
            playing = int(s.get_playback_info().playback_status) == 4  # PLAYING
        except Exception:
            playing = False
        matches.append((aumid.lower() == (app_id or "").lower(), playing, s))
    if not matches:
        return None
    matches.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return matches[0][2]


async def get_app_state(app_id: str) -> dict:
    """Título / canal / portada / estado de reproducción de una app concreta (nunca de otra)."""
    base = {"app": app_id, "found": False, "active": False, "title": "", "artist": "",
            "album": "", "playing": False, "cover": ""}
    if not WINRT_OK or os.name != "nt" or not app_id:
        return base
    try:
        s = await _find_app_session(app_id)
        if s is None:
            return base
        d = await _read_session_props(s, _app_cover_store(app_id))
        d.pop("app_id", None)
        d["app"] = app_id
        d["found"] = True
        return d
    except Exception as e:
        _warn_once(f"Error leyendo la sesión multimedia de {app_id}", e)
        _reset_manager()
        return base


async def app_command(app_id: str, cmd: str) -> bool:
    """play_pause / next / prev SOLO para la sesión de esa app. Sin plan B con teclas globales
    (la tecla le llegaría a cualquier otro programa)."""
    c = (cmd or "").strip().lower()
    if not WINRT_OK or os.name != "nt" or not app_id:
        return False
    try:
        s = await _find_app_session(app_id)
        if s is None:
            return False
        if c == "play_pause":
            await s.try_toggle_play_pause_async()
        elif c == "next":
            await s.try_skip_next_async()
        elif c == "prev":
            await s.try_skip_previous_async()
        else:
            return False
        return True
    except Exception as e:
        _warn_once(f"Error enviando comando a {app_id} (SMTC)", e)
        _reset_manager()
        return False

# ---------------- Mixer unificado: audio + media de cada programa en UNA sola lectura ----------------

_FRIENDLY_TOKENS = (
    ("edge", "Edge"), ("chrome", "Chrome"), ("firefox", "Firefox"), ("brave", "Brave"), ("opera", "Opera"),
    ("vivaldi", "Vivaldi"), ("spotify", "Spotify"), ("discord", "Discord"), ("vlc", "VLC"),
    ("steam", "Steam"), ("teams", "Teams"), ("zoom", "Zoom"), ("telegram", "Telegram"), ("whatsapp", "WhatsApp"),
)


def friendly_name(app_id: str, fallback: str = "") -> str:
    """"msedge.exe" -> "Edge"; un AUMID largo -> el nombre conocido o el último tramo legible."""
    k = re.sub(r"[^a-z0-9]", "", (app_id or "").lower().replace(".exe", ""))
    for token, name in _FRIENDLY_TOKENS:
        if token in k:
            return name
    if fallback:
        return fallback
    short = str(app_id or "").split("!")[-1].replace(".exe", "").replace(".EXE", "")
    return short[:1].upper() + short[1:] if short else "App"


async def get_mixer_media() -> list[dict]:
    """Datos multimedia de TODAS las sesiones de Windows salvo Spotify (Spotify tiene su propio camino).
    Una sola pasada: título, artista, estado y portada de cada programa."""
    if not WINRT_OK or os.name != "nt":
        return []
    out: list[dict] = []
    try:
        mgr = await _manager()
        for s in list(mgr.get_sessions() or []):
            aumid = (getattr(s, "source_app_user_model_id", None) or "").strip()
            if not aumid or "spotify" in aumid.lower():
                continue
            d = await _read_session_props(s, _app_cover_store(aumid))
            out.append({"aumid": aumid, "title": d["title"], "artist": d["artist"], "album": d["album"],
                        "playing": d["playing"], "cover": d["cover"]})
    except Exception as e:
        _warn_once("Error leyendo las sesiones multimedia del Mixer", e)
        _reset_manager()
    return out


def _media_view(m: dict | None) -> dict | None:
    if m is None:
        return None
    return {k: m[k] for k in ("title", "artist", "album", "playing", "cover")}


def merge_apps(sessions: list | None, media_list: list) -> list[dict]:
    """Lista final del Mixer. Aparece un programa si suena ahora, si tiene controles multimedia
    (aunque esté en pausa) o si es Spotify (siempre primero, aunque esté cerrado)."""
    apps: list[dict] = []
    used: set[int] = set()
    sp_entry = None
    for s in sessions or []:
        sid = str(s.get("id", ""))
        is_sp = "spotify" in sid.lower()
        m = None
        if not is_sp:
            for i, cand in enumerate(media_list):
                if i not in used and _session_matches(cand.get("aumid", ""), sid):
                    m = cand
                    used.add(i)
                    break
        if not (s.get("active") or m or is_sp):
            continue
        entry = {
            "id": sid, "name": friendly_name(sid, s.get("name") or ""),
            "volume": s.get("volume"), "muted": bool(s.get("muted")),
            "active": bool(s.get("active")), "sp": is_sp, "nosound": False, "media": _media_view(m),
        }
        if is_sp:
            if sp_entry is None:
                sp_entry = entry
            else:  # dos sesiones de Spotify: se queda la que suena
                sp_entry["active"] = sp_entry["active"] or entry["active"]
        else:
            apps.append(entry)
    # Programas con controles multimedia pero sin sesión de audio emparejada (no se puede regular su volumen)
    for i, cand in enumerate(media_list):
        if i not in used:
            apps.append({"id": cand["aumid"], "name": friendly_name(cand["aumid"]), "volume": None, "muted": False,
                         "active": bool(cand.get("playing")), "sp": False, "nosound": True,
                         "media": _media_view(cand)})
    apps.sort(key=lambda a: a["name"].lower())
    if sp_entry is None:
        sp_entry = {"id": "Spotify.exe", "name": "Spotify", "volume": None, "muted": False, "active": False,
                    "sp": True, "nosound": False, "media": None}
    return [sp_entry] + apps
