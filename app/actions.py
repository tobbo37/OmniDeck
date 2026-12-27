"""Ejecución de acciones de los botones.

Seguridad: el teléfono SOLO puede pedir "ejecutar el botón X". Qué hace cada botón lo define
config.json, que únicamente se puede editar desde la propia PC (localhost). Aun así, los scripts
se limitan a la carpeta scripts/ y las URLs a http(s)."""
import asyncio
import logging
import os
import re
import subprocess
import sys

from . import audio, media, memtools, obs
from .config_store import SCRIPTS_DIR, store
from .hub import hub

try:
    import keyboard
except Exception:
    keyboard = None

try:
    import psutil
except Exception:
    psutil = None

log = logging.getLogger("actions")
DETACHED = 0x00000008 | 0x00000200 if os.name == "nt" else 0  # DETACHED_PROCESS | NEW_PROCESS_GROUP


async def open_spotify_if_needed() -> None:
    """Abre Spotify en Windows solo si no está ya en ejecución."""
    if psutil is not None:
        running = any(
            "spotify" in (p.info.get("name") or "").lower()
            for p in psutil.process_iter(["name"])
        )
        if running:
            log.info("Spotify ya está abierto")
            return

    log.info("Abriendo Spotify...")
    await asyncio.to_thread(os.startfile, "spotify:")


async def free_ram() -> None:
    """Libera RAM en la PC y avisa el resultado a los celulares (aparece como aviso en pantalla)."""
    res = await asyncio.to_thread(memtools.free_ram)
    if res.get("ok"):
        mb = res["freed_mb"]
        txt = ("RAM liberada: %.1f GB" % (mb / 1024) if mb >= 1024 else "RAM liberada: %d MB" % mb)
        txt += " · en uso %d%%" % res["used_pct"]
    else:
        txt = res.get("err") or "No se pudo liberar la RAM"
    log.info("free_ram: %s", res)
    await hub.broadcast("toast", {"msg": txt}, cache=False)


# ---- Atajos de teclado: apretar y soltar / mantener apretado / alternar ----
# Nombres de teclas que se aceptan (en cualquier mayuscula/minuscula, en español o ingles)
_KEY_ALIASES = {
    "control": "ctrl", "ctl": "ctrl", "alternativa": "alt", "mayus": "shift", "mayusculas": "shift", "mayúsculas": "shift",
    "win": "windows", "super": "windows", "cmd": "windows", "meta": "windows", "windows": "windows",
    "supr": "delete", "del": "delete", "suprimir": "delete", "escape": "esc", "intro": "enter", "return": "enter",
    "espacio": "space", "retroceso": "backspace", "borrar": "backspace", "tabulador": "tab",
    "inicio": "home", "fin": "end", "repag": "page up", "avpag": "page down", "pageup": "page up", "pagedown": "page down",
    "ins": "insert", "insertar": "insert", "arriba": "up", "abajo": "down", "izquierda": "left", "derecha": "right",
    "bloq mayus": "caps lock", "capslock": "caps lock", "imprimir pantalla": "print screen", "printscreen": "print screen",
    "prtsc": "print screen", "bloq num": "num lock", "numlock": "num lock",
}


def normalize_keys(text) -> str:
    """"Alt + Tab", "ALT+TAB" y "alt+tab" son lo mismo. Los pasos de una secuencia se separan con ", "."""
    steps = []
    for step in re.split(r",\s+", str(text or "").strip()):
        keys = [k.strip().lower() for k in step.split("+")]
        keys = [_KEY_ALIASES.get(k, k) for k in keys if k]
        if keys:
            steps.append("+".join(keys))
    return ", ".join(steps)


HOLD_MAX_S = 120                 # por seguridad, una tecla "mantenida" se suelta sola despues de este tiempo
_held: dict = {}                 # quien la mantiene (cada celular) -> {id del boton: teclas}
_toggled: set = set()            # teclas que estan apretadas por un boton "alternar"


async def button_down(button_id: str, owner) -> None:
    """El dedo bajo sobre un boton de atajo en modo "mantener": se aprieta y queda apretada."""
    b = store.find_button(button_id)
    a = b.get("action", {}) if b else {}
    if a.get("type") != "hotkey" or a.get("mode") != "hold" or not keyboard or not a.get("keys"):
        return
    held = _held.setdefault(owner, {})
    if button_id in held:
        return
    keys = normalize_keys(a["keys"])
    held[button_id] = keys
    try:
        await asyncio.to_thread(keyboard.press, keys)
    except Exception as e:
        held.pop(button_id, None)
        log.exception("No se pudo mantener %s", keys)
        await hub.broadcast("toast", {"msg": "No se pudo usar el atajo «%s»: %s" % (a["keys"], str(e)[:80])}, cache=False)
        return
    asyncio.get_running_loop().call_later(HOLD_MAX_S, lambda: asyncio.ensure_future(button_up(button_id, owner)))


async def button_up(button_id: str, owner) -> None:
    keys = _held.get(owner, {}).pop(button_id, None)
    if keys and keyboard:
        try:
            await asyncio.to_thread(keyboard.release, keys)
        except Exception:
            log.exception("No se pudo soltar %s", keys)


async def release_owner(owner) -> None:
    """El celular se desconecto: se sueltan sus teclas (si no, quedarian trabadas)."""
    for bid in list(_held.get(owner, {})):
        await button_up(bid, owner)
    _held.pop(owner, None)


async def _hotkey(action: dict) -> None:
    keys = normalize_keys(action["keys"])
    mode = action.get("mode")
    if mode == "toggle":
        if keys in _toggled:
            _toggled.discard(keys)
            await asyncio.to_thread(keyboard.release, keys)
        else:
            _toggled.add(keys)
            await asyncio.to_thread(keyboard.press, keys)
    else:
        await asyncio.to_thread(keyboard.send, keys)      # "tap" (y "hold" sin dedo): apretar y soltar


async def _noop() -> None:
    return None


async def system_cmd(cmd: str, value=None) -> None:
    """Comandos de sistema: se usan tanto desde botones como desde los widgets del dashboard."""
    audio_cfg = store.data.get("audio", {})
    table = {
        "media_play_pause": lambda: media.command("play_pause"),
        "media_next": lambda: media.command("next"),
        "media_prev": lambda: media.command("prev"),
        "volume_up": lambda: audio.step_volume("output", 5),
        "volume_down": lambda: audio.step_volume("output", -5),
        "mute": lambda: audio.toggle_mute("output"),
        "mic_mute": lambda: audio.toggle_mute("input"),
        "cycle_output": lambda: audio.cycle("output", audio_cfg.get("favorites_output", [])),
        "cycle_input": lambda: audio.cycle("input", audio_cfg.get("favorites_input", [])),
        "open_spotify": open_spotify_if_needed,
        "free_ram": free_ram,
        "open_eq": _noop,      # lo resuelve el propio dashboard (abre el ecualizador)
    }
    fn = table.get(cmd)
    if fn:
        await fn()
    else:
        log.warning("Comando de sistema desconocido: %s", cmd)


def _spawn(argv: list[str], cwd: str | None = None) -> None:
    subprocess.Popen(argv, cwd=cwd, creationflags=DETACHED, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _launch(path: str, args: list[str]) -> None:
    path = os.path.expandvars(str(path or "").strip().strip('"'))   # admite %USERPROFILE%, etc.
    args = [str(a) for a in (args or [])]
    try:
        _spawn([path, *args])
    except OSError:
        os.startfile(path)  # archivos/accesos directos/URIs (steam://, ms-settings:)


def _script(name: str) -> None:
    p = (SCRIPTS_DIR / name).resolve()
    if SCRIPTS_DIR.resolve() not in p.parents or not p.exists():
        raise ValueError(f"Script fuera de scripts/ o inexistente: {name}")
    ext = p.suffix.lower()
    if ext in (".bat", ".cmd"):
        _spawn(["cmd", "/c", str(p)], cwd=str(p.parent))
    elif ext == ".ps1":
        _spawn(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(p)], cwd=str(p.parent))
    elif ext == ".py":
        _spawn([sys.executable, str(p)], cwd=str(p.parent))
    else:
        raise ValueError(f"Extensión no soportada: {ext}")


async def run_action(action: dict, depth: int = 0) -> None:
    t = action.get("type")
    try:
        if t == "system":
            await system_cmd(action["cmd"])
        elif t == "open_spotify":
            await open_spotify_if_needed()
        elif t == "open_mixer":
            pass  # lo resuelve el propio dashboard (abre el Mixer); no hay nada que hacer en la PC
        elif t == "hotkey" and keyboard:
            await _hotkey(action)                                       # ej. "ctrl+shift+m"; modo tap / hold / toggle
        elif t == "folder":
            pass  # lo resuelve el dashboard (abre la carpeta)
        elif t == "obs":
            await obs.run(action)
        elif t == "text" and keyboard:
            await asyncio.to_thread(keyboard.write, action["text"], 0.01)
        elif t == "launch":
            await asyncio.to_thread(_launch, action["path"], action.get("args", []))
        elif t == "url":
            if not action["url"].lower().startswith(("http://", "https://")):
                raise ValueError("Solo http(s)")
            await asyncio.to_thread(os.startfile, action["url"])
        elif t == "script":
            await asyncio.to_thread(_script, action["file"])
        elif t == "delay":
            await asyncio.sleep(min(int(action.get("ms", 100)), 5000) / 1000)
        elif t == "macro" and depth == 0:  # sin macros anidadas
            for step in action.get("steps", []):
                await run_action(step, depth + 1)
        else:
            log.warning("Acción no soportada: %s", action)
    except Exception as e:
        log.exception("Falló la acción %s", action)
        extra = " (%s)" % action.get("keys") if t == "hotkey" else ""
        await hub.broadcast("toast", {"msg": "No se pudo ejecutar el botón%s: %s" % (extra, (str(e) or type(e).__name__)[:90])}, cache=False)


async def run_button(button_id: str) -> None:
    b = store.find_button(button_id)
    if b:
        await run_action(b["action"])