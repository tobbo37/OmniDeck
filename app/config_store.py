"""Lectura/escritura de config.json con escritura atómica y detección de cambios manuales."""
import asyncio
import json
import logging
import os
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
            out = {"t": "w", "id": wid, "g": g, "h": bool(n.get("h"))}
            for key in ("px", "cx"):          # tamaño propio en px: px = a lo largo del grupo, cx = a lo ancho
                v = num(n.get(key), 40, 2000, None)
                if v is not None:
                    out[key] = v
            z = num(n.get("z"), 0.5, 2.0, None)   # escala del contenido de la sección
            if z is not None:
                out["z"] = round(z, 2)
            return out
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
            for key in ("px", "cx"):
                v = num(n.get(key), 40, 2000, None)
                if v is not None:
                    out[key] = v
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
            self._write(DEFAULT_CONFIG)
            return json.loads(json.dumps(DEFAULT_CONFIG))
        try:
            return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            log.exception("config.json inválido; se conserva copia .bad y se usan valores por defecto")
            os.replace(CONFIG_PATH, CONFIG_PATH.with_suffix(".bad"))
            self._write(DEFAULT_CONFIG)
            return json.loads(json.dumps(DEFAULT_CONFIG))

    @staticmethod
    def _write(data: dict) -> None:
        tmp = CONFIG_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, CONFIG_PATH)  # atómico: nunca queda un JSON a medio escribir

    @staticmethod
    def validate(data: dict) -> dict:
        if not isinstance(data, dict) or not isinstance(data.get("buttons"), list):
            raise ValueError("Config inválida: falta la lista 'buttons'")
        ids = set()
        for b in data["buttons"]:
            if not isinstance(b, dict) or not b.get("id") or not isinstance(b.get("action"), dict):
                raise ValueError("Cada botón necesita 'id' y 'action'")
            if b["id"] in ids:
                raise ValueError(f"ID de botón duplicado: {b['id']}")
            ids.add(b["id"])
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
        return next((b for b in self.data["buttons"] if b["id"] == button_id), None)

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


store = ConfigStore()