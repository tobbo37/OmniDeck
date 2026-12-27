"""Lectura/escritura de config.json con escritura atómica y detección de cambios manuales."""
import asyncio
import json
import logging
import os
import re
import uuid
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
CONFIG_PATH = BASE / "config.json"
ICONS_DIR = BASE / "static" / "icons"
SCRIPTS_DIR = BASE / "scripts"

log = logging.getLogger("config")

DEFAULT_CONFIG = {
    "version": 1,
    "settings": {
        "grid": {"cols": 4, "rows": 2},
        "telemetry_interval": 1.5,
        "lan_token": "",  # si lo completás, el teléfono debe abrir /?token=XXXX
        "lhm_url": "http://127.0.0.1:8085/data.json",
        "weather": {"city": "La Plata", "lat": -34.92, "lon": -57.95},
    },
    "audio": {
        # IDs de dispositivos entre los que alternan los botones "cycle_output/cycle_input".
        # Vacío = todos los dispositivos activos. Los IDs los ves en el editor.
        "favorites_output": [],
        "favorites_input": [],
    },
    "buttons": [
        {"id": "b1", "label": "Mute mic", "icon": "", "color": "#c0392b",
         "action": {"type": "system", "cmd": "mic_mute"}},
        {"id": "b2", "label": "Salida", "icon": "", "color": "#2980b9",
         "action": {"type": "system", "cmd": "cycle_output"}},
        {"id": "b3", "label": "Entrada", "icon": "", "color": "#8e44ad",
         "action": {"type": "system", "cmd": "cycle_input"}},
        {"id": "b4", "label": "Calc", "icon": "", "color": "#27ae60",
         "action": {"type": "launch", "path": "calc.exe", "args": []}},
        {"id": "b5", "label": "Escritorio", "icon": "", "color": "#16a085",
         "action": {"type": "hotkey", "keys": "windows+d"}},
    ],
}


# Botones predeterminados de OmniDeck: siempre existen (se pueden ocultar con "enabled": false, pero no borrar).
BUILTIN_SPECS = [
    {"id": "sys_mic_mute", "label": "Silenciar Micrófono", "cmd": "mic_mute", "color": "#c0392b"},
    {"id": "sys_deafen", "label": "Ensordecer", "cmd": "mute", "color": "#2980b9"},
    # "append": si falta, se agrega al final (no corre de lugar los botones que ya tenés)
    {"id": "sys_free_ram", "label": "Liberar RAM", "cmd": "free_ram", "color": "#e67e22", "append": True},
    # "locked": no se puede editar (nombre, acción ni ícono: el servidor los restaura), solo mover u ocultar
    {"id": "sys_eq", "label": "Ecualizador", "cmd": "open_eq", "color": "#8e44ad", "append": True, "locked": True},
    # "first": si falta, va al principio (así aparecía antes el Mixer fijo del deck). "atype": acción que no es "system"
    {"id": "sys_mixer", "label": "Mixer", "atype": "open_mixer", "color": "#3EAE6B", "first": True, "locked": True},
]
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _spec_action(spec: dict) -> dict:
    if spec.get("atype"):
        return {"type": spec["atype"]}
    return {"type": "system", "cmd": spec["cmd"]}


def _spec_matches(b: dict, spec: dict) -> bool:
    a = b["action"]
    if spec.get("atype"):
        return a.get("type") == spec["atype"]
    return a.get("type") == "system" and a.get("cmd") == spec["cmd"]


FONTS = {"sans", "serif", "mono", "condensed", "display"}
TEXT_POS = {"top", "center", "bottom"}
HOTKEY_MODES = {"tap", "hold", "toggle"}
MAX_FOLDER_DEPTH = 4
MAX_PROFILES = 20


def _num(v, lo, hi, default=None):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi else default


def _clean_text_style(t) -> dict | None:
    """Estilo del texto del boton: posicion, tamano, color, tipografia. Solo se guardan valores validos."""
    if not isinstance(t, dict):
        return None
    out: dict = {}
    if t.get("show") is False:
        out["show"] = False
    if t.get("pos") in TEXT_POS and t["pos"] != "bottom":
        out["pos"] = t["pos"]
    size = _num(t.get("size"), 6, 40)
    if size is not None:
        out["size"] = round(size, 1)
    if isinstance(t.get("color"), str) and _HEX.match(t["color"]):
        out["color"] = t["color"]
    if t.get("font") in FONTS and t["font"] != "sans":
        out["font"] = t["font"]
    if t.get("bold") is True:
        out["bold"] = True
    if t.get("italic") is True:
        out["italic"] = True
    return out or None


def _clean_button(b: dict, depth: int = 0) -> None:
    """Limpia un boton (y, si es carpeta, sus botones de adentro). No agrega ni quita botones del nivel."""
    b.pop("builtin", None)
    b.pop("type", None)     # el tipo vive en b["action"]["type"]; un "type" suelto es basura de versiones viejas del editor
    b["enabled"] = b.get("enabled") is not False
    det = str(b.get("detect") or "").strip()[:120]
    if det:
        b["detect"] = det
    else:
        b.pop("detect", None)
    acc = b.get("accent")
    if not (isinstance(acc, str) and _HEX.match(acc)):
        b.pop("accent", None)
    # ajuste del icono: "fill" = el icono ocupa todo el boton
    if b.get("fit") != "fill":
        b.pop("fit", None)
    ts = _clean_text_style(b.get("text"))
    if ts:
        b["text"] = ts
    else:
        b.pop("text", None)
    act = b["action"]
    if act.get("type") == "hotkey":
        if act.get("mode") in HOTKEY_MODES and act["mode"] != "tap":
            pass                            # "hold" (mantener apretado) o "toggle" (un toque aprieta, otro suelta)
        else:
            act.pop("mode", None)           # "tap" (apretar y soltar) es lo normal y no se guarda
    else:
        act.pop("mode", None)
    if act.get("type") == "folder":
        items = b.get("items")
        b["items"] = items if isinstance(items, list) and depth < MAX_FOLDER_DEPTH else []
        for c in b["items"]:
            _clean_button(c, depth + 1)
    else:
        b.pop("items", None)


def _clean_icon(v) -> str:
    """Icono de un perfil: una imagen de static/icons ("/icons/...") o uno del deck ("builtin:mic"). Vacio = automatico."""
    v = str(v or "").strip()
    if v.startswith("/icons/") and len(v) <= 200 and ".." not in v:
        return v
    return v if re.match(r"^builtin:[a-z0-9_]{1,20}$", v) else ""


def _check_buttons(buttons, seen: set, depth: int = 0) -> None:
    """Cada boton necesita id y action; los ids no se repiten en todo el config (perfiles y carpetas incluidos)."""
    if not isinstance(buttons, list):
        raise ValueError("Config inválida: falta la lista 'buttons'")
    for b in buttons:
        if not isinstance(b, dict) or not b.get("id") or not isinstance(b.get("action"), dict):
            raise ValueError("Cada botón necesita 'id' y 'action'")
        b["id"] = str(b["id"])
        if b["id"] in seen:
            raise ValueError(f"ID de botón duplicado: {b['id']}")
        seen.add(b["id"])
        if b["action"].get("type") == "folder":
            if depth >= MAX_FOLDER_DEPTH:
                raise ValueError("Demasiadas carpetas anidadas")
            if not isinstance(b.get("items"), list):
                b["items"] = []
            _check_buttons(b["items"], seen, depth + 1)


def iter_buttons(data: dict):
    """Todos los botones del config: perfil principal, otros perfiles y el contenido de las carpetas."""
    def walk(lst):
        for b in lst or []:
            yield b
            if isinstance(b, dict) and isinstance(b.get("items"), list):
                yield from walk(b["items"])
    yield from walk(data.get("buttons"))
    for p in data.get("profiles") or []:
        yield from walk(p.get("buttons"))


def normalize_buttons(buttons: list, taken: set | None = None) -> list:
    """Limpia los campos nuevos y garantiza los botones predeterminados (en la lista de cada perfil).
    "builtin" lo decide el servidor. taken: ids ya usados en otras listas (los ids no se repiten)."""
    for b in buttons:
        _clean_button(b)
    used: set = set()
    for pos, spec in enumerate(BUILTIN_SPECS):
        found = next((b for b in buttons if id(b) not in used and _spec_matches(b, spec)), None)
        if found is None:
            ids = {b["id"] for b in buttons} | (taken or set())
            new_id = spec["id"]
            while new_id in ids:
                new_id += "_"
            found = {"id": new_id, "label": spec["label"], "icon": "", "color": spec["color"],
                     "action": _spec_action(spec), "enabled": True}
            if spec.get("first"):
                buttons.insert(0, found)
            elif spec.get("append"):
                buttons.append(found)
            else:
                buttons.insert(min(pos, len(buttons)), found)
        if spec.get("locked"):                      # lo único editable: posición y visibilidad
            found["label"] = spec["label"]
            found["action"] = _spec_action(spec)
            found["icon"] = ""
        found["builtin"] = True
        found.pop("detect", None)
        found.pop("accent", None)
        used.add(id(found))
    return buttons


LAYOUT_WIDGETS = {"clock", "weather", "audio", "media", "cpu", "gpu", "ram", "net", "ping", "deck"}


def sanitize_layout(node) -> dict | None:
    """Diseño de la pantalla del celular (árbol de grupos fila/columna con las secciones adentro).
    Devuelve una copia limpia o None si no es válido (se descarta y el celular usa el diseño por defecto)."""
    seen: set[str] = set()
    count = [0]

    def num(v, lo, hi, default):
        return v if isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi else default

    def walk(n, depth):
        if depth > 6 or not isinstance(n, dict):
            return None
        count[0] += 1
        if count[0] > 60:
            return None
        g = num(n.get("g"), 0, 8, 0)
        if n.get("t") == "w":
            wid = n.get("id")
            if wid not in LAYOUT_WIDGETS or wid in seen:
                return None
            seen.add(wid)
            w = {"t": "w", "id": wid, "g": g, "h": bool(n.get("h"))}
            wpx = num(n.get("px"), 40, 2000, None)
            if wpx is not None:
                w["px"] = wpx        # tamaño fijo en píxeles, elegido arrastrando en el modo edición
            return w
        if n.get("t") == "c":
            kids = n.get("kids")
            if n.get("dir") not in ("row", "col") or not isinstance(kids, list) or len(kids) > 20:
                return None
            out_kids = []
            for k in kids:
                ck = walk(k, depth + 1)
                if ck is None:
                    return None
                out_kids.append(ck)
            out = {"t": "c", "dir": n["dir"], "g": g, "kids": out_kids}
            px = num(n.get("px"), 40, 2000, None)
            if px is not None:
                out["px"] = px
            return out
        return None

    root = walk(node, 0)
    return root if root is not None and root["t"] == "c" else None


class ConfigStore:
    def __init__(self) -> None:
        ICONS_DIR.mkdir(parents=True, exist_ok=True)
        SCRIPTS_DIR.mkdir(parents=True, exist_ok=True)
        self.data: dict = self._load()
        self._mtime = self._stat()
        self._lock = asyncio.Lock()

    def _stat(self) -> float:
        try:
            return CONFIG_PATH.stat().st_mtime
        except FileNotFoundError:
            return 0.0

    def _load(self) -> dict:
        if not CONFIG_PATH.exists():
            data = self.validate(json.loads(json.dumps(DEFAULT_CONFIG)))
            self._write(data)
            return data
        try:
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            try:
                return self.validate(raw)       # agrega los botones predeterminados que falten
            except ValueError:
                return raw
        except Exception:
            log.exception("config.json inválido; se conserva copia .bad y se usan valores por defecto")
            os.replace(CONFIG_PATH, CONFIG_PATH.with_suffix(".bad"))
            data = self.validate(json.loads(json.dumps(DEFAULT_CONFIG)))
            self._write(data)
            return data

    @staticmethod
    def _write(data: dict) -> None:
        tmp = CONFIG_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, CONFIG_PATH)  # atómico: nunca queda un JSON a medio escribir

    @staticmethod
    def validate(data: dict) -> dict:
        if not isinstance(data, dict) or not isinstance(data.get("buttons"), list):
            raise ValueError("Config inválida: falta la lista 'buttons'")
        seen: set = set()
        _check_buttons(data["buttons"], seen)
        profiles = data.get("profiles")
        if not isinstance(profiles, list):
            profiles = []
        clean_profiles, pids = [], set()
        for p in profiles[:MAX_PROFILES]:
            if not isinstance(p, dict):
                continue
            pid = str(p.get("id") or "").strip() or "p_" + uuid.uuid4().hex[:8]
            if pid in pids:
                raise ValueError(f"ID de perfil duplicado: {pid}")
            pids.add(pid)
            lst = p.get("buttons")
            _check_buttons(lst if lst is not None else [], seen)
            clean_profiles.append({"id": pid, "name": (str(p.get("name") or "").strip() or "Perfil")[:40],
                                   "icon": _clean_icon(p.get("icon")),
                                   "buttons": lst if isinstance(lst, list) else []})
        data["profiles"] = clean_profiles
        if not isinstance(data.get("active_profile"), str) or data["active_profile"] not in pids:
            data["active_profile"] = ""
        data["main_name"] = (str(data.get("main_name") or "").strip() or "Principal")[:40]
        data["main_icon"] = _clean_icon(data.get("main_icon"))
        normalize_buttons(data["buttons"], seen)
        seen.update(x["id"] for x in data["buttons"])
        for p in clean_profiles:
            normalize_buttons(p["buttons"], seen)       # cada perfil tiene sus propios Mixer/Ecualizador (ids distintos)
            seen.update(x["id"] for x in p["buttons"])
        if "layout" in data:
            lay = sanitize_layout(data["layout"])
            if lay is None:
                data.pop("layout")      # inválido: el celular vuelve al diseño por defecto
            else:
                data["layout"] = lay
        data.setdefault("settings", DEFAULT_CONFIG["settings"])
        data.setdefault("audio", DEFAULT_CONFIG["audio"])
        data.setdefault("version", 1)
        return data

    async def save(self, data: dict) -> dict:
        async with self._lock:
            data = self.validate(data)
            self._write(data)
            self.data = data
            self._mtime = self._stat()
            return data

    def find_button(self, button_id: str) -> dict | None:
        return next((b for b in iter_buttons(self.data) if b.get("id") == button_id), None)

    def all_buttons(self) -> list:
        return list(iter_buttons(self.data))

    async def set_active_profile(self, pid: str) -> bool:
        """Cambia el perfil que muestran los celulares ("" = el principal) y lo recuerda."""
        pid = str(pid or "")
        if pid and not any(p.get("id") == pid for p in self.data.get("profiles", [])):
            return False
        async with self._lock:
            if self.data.get("active_profile", "") != pid:
                self.data["active_profile"] = pid
                self._write(self.data)
                self._mtime = self._stat()
        return True

    async def watch(self, on_change) -> None:
        """Si editás config.json a mano, recarga y avisa a los clientes."""
        while True:
            await asyncio.sleep(2)
            m = self._stat()
            if m and m != self._mtime:
                try:
                    data = self.validate(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
                    self.data, self._mtime = data, m
                    await on_change(data)
                except Exception as e:
                    log.warning("Cambio manual en config.json ignorado: %s", e)
                    self._mtime = m


def public_config(data: dict) -> dict:
    """Copia del config sin secretos, para mandarla a los celulares (GET /api/config desde la red, WebSocket)."""
    st = dict(data.get("settings") or {})
    obs = st.get("obs")
    if isinstance(obs, dict) and obs.get("password"):
        st["obs"] = dict(obs, password="", password_set=True)
    return dict(data, settings=st)


store = ConfigStore()
