"""Avisa cuando hay una version nueva publicada en GitHub Releases. Solo avisa: no descarga ni cambia nada."""
import asyncio
import logging
import time

import httpx

from .config_store import BASE
from .hub import hub

log = logging.getLogger("updater")

REPO = "tobbo37/OmniDeck"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
PRIMERA_ESPERA_S = 20      # espera tras arrancar el servidor antes de la primera consulta
INTERVALO_S = 6 * 3600     # cada cuanto vuelve a consultar GitHub

state = {"current": "0.0.0", "latest": None, "available": False, "url": None, "checked": None, "ok": None}


def _read_version() -> str:
    try:
        return (BASE / "VERSION").read_text(encoding="utf-8").strip().lstrip("vV") or "0.0.0"
    except OSError:
        return "0.0.0"


def _key(v: str) -> tuple:
    out = []
    for part in v.lstrip("vV").split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        out.append(int(digits) if digits else 0)
    return tuple(out)


async def check() -> dict:
    """Consulta la ultima release de GitHub y actualiza `state`. Si falla (sin internet, etc.) no hace ruido."""
    state["current"] = _read_version()
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get(API, headers={"Accept": "application/vnd.github+json", "User-Agent": "OmniDeck-updater"})
        if r.status_code == 200:
            d = r.json()
            latest = str(d.get("tag_name", "")).lstrip("vV")
            state.update(
                latest=latest or None,
                url=d.get("html_url"),
                available=bool(latest) and _key(latest) > _key(state["current"]),
                checked=time.time(),
                ok=True,
            )
        elif r.status_code == 404:
            # El repositorio todavia no publico ninguna release: no hay nada que actualizar (no es un error)
            state.update(latest=None, url=None, available=False, checked=time.time(), ok=True)
        else:
            state["ok"] = False
            log.info("GitHub respondio %s al buscar actualizaciones", r.status_code)
    except Exception as e:
        state["ok"] = False      # sin internet, DNS, limite de GitHub, etc.
        log.info("No se pudo buscar actualizaciones: %s", e)
    return state


async def refresh() -> dict:
    """Consulta y avisa a los celulares conectados (el ultimo estado queda en cache del hub)."""
    await check()
    await hub.broadcast("update", {k: state[k] for k in ("available", "latest", "current")})
    return state


async def loop():
    await asyncio.sleep(PRIMERA_ESPERA_S)
    while True:
        try:
            await refresh()
        except Exception:
            log.exception("Error en updater.loop")
        await asyncio.sleep(INTERVALO_S)
