"""Ecualizador del sistema (estilo FxSound) usando Equalizer APO.

Windows no trae un ecualizador al que se pueda controlar desde un programa, y FxSound no tiene API.
Equalizer APO (gratis, código abierto, https://sourceforge.net/projects/equalizerapo/) sí: aplica el filtro a todo
el audio de la PC y relee sus archivos de configuración solo, en cuanto cambian. Este módulo escribe
`streamdeck_eq.txt` en su carpeta `config` y se asegura de que `config.txt` lo incluya.

Instalación de Equalizer APO: en el instalador, elegir el dispositivo de salida; luego reiniciar Windows.
Escribir en "Program Files" puede requerir ejecutar el servidor como administrador."""
import json
import logging
import os
from pathlib import Path

from .config_store import BASE

log = logging.getLogger("eq")

BAND_HZ = [31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
MAX_DB = 12.0
EQ_FILE = "streamdeck_eq.txt"
INCLUDE_LINE = f"Include: {EQ_FILE}"
STATE_PATH = BASE / "eq.json"

DEFAULT = {"enabled": False, "preset": "Plano", "gains": [0.0] * len(BAND_HZ)}


def apo_config_dir() -> Path | None:
    if os.name != "nt":
        return None
    for var in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        base = os.environ.get(var)
        if base:
            d = Path(base) / "EqualizerAPO" / "config"
            if d.is_dir():
                return d
    return None


def _clean(data: dict) -> dict:
    gains = data.get("gains")
    if not isinstance(gains, list) or len(gains) != len(BAND_HZ):
        gains = [0.0] * len(BAND_HZ)
    out = []
    for g in gains:
        try:
            v = float(g)
        except (TypeError, ValueError):
            v = 0.0
        out.append(round(max(-MAX_DB, min(MAX_DB, v)), 1))
    return {"enabled": bool(data.get("enabled")), "preset": str(data.get("preset") or "")[:30], "gains": out}


def load() -> dict:
    try:
        return _clean(json.loads(STATE_PATH.read_text(encoding="utf-8")))
    except Exception:  # noqa: BLE001
        return dict(DEFAULT, gains=list(DEFAULT["gains"]))


def _save(state: dict) -> None:
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, STATE_PATH)


def render_apo(state: dict) -> str:
    """Contenido de streamdeck_eq.txt. Preamp automático: baja lo que suben las bandas para no distorsionar."""
    if not state["enabled"]:
        return "# Ecualizador del StreamDeck apagado\nPreamp: 0 dB\n"
    peak = max([0.0] + state["gains"])
    pts = "; ".join(f"{hz} {g:g}" for hz, g in zip(BAND_HZ, state["gains"]))
    return f"# Ecualizador del StreamDeck\nPreamp: {-peak:g} dB\nGraphicEQ: {pts}\n"


def _ensure_include(cfg_dir: Path) -> None:
    main = cfg_dir / "config.txt"
    text = main.read_text(encoding="utf-8", errors="replace") if main.exists() else ""
    if INCLUDE_LINE.lower() not in text.lower():
        with main.open("a", encoding="utf-8") as f:
            f.write(("" if text.endswith("\n") or not text else "\n") + INCLUDE_LINE + "\n")


def status(state: dict | None = None, err: str = "") -> dict:
    st = state or load()
    return dict(st, available=apo_config_dir() is not None, err=err)


def apply(data: dict) -> dict:
    """Bloqueante (usar con asyncio.to_thread). Guarda el estado y escribe la configuración de Equalizer APO."""
    state = _clean(data)
    _save(state)
    d = apo_config_dir()
    if d is None:
        return status(state, "Equalizer APO no está instalado en esta PC")
    try:
        (d / EQ_FILE).write_text(render_apo(state), encoding="utf-8")
        _ensure_include(d)
    except PermissionError:
        return status(state, "Sin permiso para escribir en Equalizer APO: ejecutá el servidor como administrador")
    except OSError as e:
        log.exception("No se pudo escribir la configuración de Equalizer APO")
        return status(state, f"No se pudo escribir la configuración: {e}")
    return status(state)
