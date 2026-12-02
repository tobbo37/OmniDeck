"""Telemetría: CPU/RAM/red con psutil; temperaturas y carga de GPU leyendo el servidor web de LibreHardwareMonitor;
ping, jitter y pérdida con un sondeo TCP en segundo plano.

Por qué LibreHardwareMonitor: en Windows las temperaturas del Ryzen requieren un driver
de kernel (WinRing0/PawnIO). LHM ya lo trae y expone todo como JSON en http://127.0.0.1:8085/data.json
(Options -> Remote Web Server -> Run). Tiene que correr como administrador."""
import asyncio
import collections
import logging
import re
import time

import httpx
import psutil

log = logging.getLogger("telemetry")
_client = httpx.AsyncClient(timeout=0.8)
_num = re.compile(r"-?\d+(?:[.,]\d+)?")
psutil.cpu_percent(interval=None)  # primer llamado "calienta" el contador


def _parse(value: str) -> float | None:
    m = _num.search(value or "")
    return float(m.group().replace(",", ".")) if m else None


def _walk(node: dict, out: list) -> None:
    """Recorre el árbol de LHM y junta todos los sensores como (nombre, texto del valor)."""
    value = node.get("Value", "")
    if isinstance(value, str) and value and node.get("Text"):
        out.append((node["Text"], value))
    for child in node.get("Children", []) or []:
        _walk(child, out)


def _pick_cpu_temp(temps: list[tuple[str, float]]) -> float | None:
    # Orden de preferencia para Ryzen: Tctl/Tdie, Package, Core Max, cualquier "CPU"
    for key in ("tctl", "tdie", "package", "core max", "cpu"):
        for name, v in temps:
            if key in name.lower():
                return v
    return None


def _pick_gpu_load(loads: list[tuple[str, float]]) -> float | None:
    # "GPU Core" es la carga general (NVIDIA/AMD); en algunas iGPU AMD el dato útil es "D3D 3D"
    for key in ("gpu core", "d3d 3d", "gpu"):
        for name, v in loads:
            if key in name.lower():
                return v
    return None


async def read_lhm(url: str) -> dict:
    empty = {"cpu_temp": None, "gpu_temp": None, "gpu": None}
    if not url:
        return empty
    try:
        r = await _client.get(url)
        sensors: list[tuple[str, str]] = []
        _walk(r.json(), sensors)
        temps, loads = [], []
        for name, text in sensors:
            v = _parse(text)
            if v is None:
                continue
            if "°C" in text or "°C" in text:
                temps.append((name, v))
            elif "%" in text:
                loads.append((name, v))
        gpu_temp = next((v for n, v in temps if "gpu" in n.lower()), None)
        return {"cpu_temp": _pick_cpu_temp(temps), "gpu_temp": gpu_temp, "gpu": _pick_gpu_load(loads)}
    except Exception:
        return empty  # LHM apagado: el widget muestra "--"


# ---------------- Red: velocidad de subida/bajada y paquetes con error ----------------

_net_prev: tuple | None = None


def net_rates() -> dict:
    """Mbps de bajada/subida desde la última llamada y cantidad de paquetes con error o descartados."""
    global _net_prev
    try:
        c = psutil.net_io_counters()
    except Exception:
        return {"net_down": None, "net_up": None, "net_bad": None}
    now = time.monotonic()
    bad = int(c.errin + c.errout + c.dropin + c.dropout)
    prev, _net_prev = _net_prev, (now, c.bytes_recv, c.bytes_sent, bad)
    if prev is None:
        return {"net_down": 0.0, "net_up": 0.0, "net_bad": 0}
    dt = max(0.05, now - prev[0])
    return {
        "net_down": round(max(0, c.bytes_recv - prev[1]) * 8 / dt / 1e6, 2),
        "net_up": round(max(0, c.bytes_sent - prev[2]) * 8 / dt / 1e6, 2),
        "net_bad": max(0, bad - prev[3]),  # nuevos en este intervalo
    }


# ---------------- Ping / jitter / pérdida (sondeo TCP en segundo plano) ----------------
# No usa ICMP: mide cuánto tarda en abrirse una conexión TCP (el "handshake") a un servidor público.
# Es muy parecido a un ping, no necesita permisos y no lanza procesos. Un intento que no responde en
# 1 segundo cuenta como paquete perdido.

PING_WINDOW = 30
_samples: "collections.deque[float | None]" = collections.deque(maxlen=PING_WINDOW)


async def probe_once(host: str, port: int, timeout: float = 1.0) -> float | None:
    t0 = time.perf_counter()
    try:
        _, w = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except Exception:
        return None
    ms = (time.perf_counter() - t0) * 1000
    try:
        w.close()
        await asyncio.wait_for(w.wait_closed(), 0.5)
    except Exception:
        pass
    return ms


def ping_stats() -> dict:
    samples = list(_samples)
    ok = [s for s in samples if s is not None]
    if not samples:
        return {"ping": None, "ping_avg": None, "jitter": None, "loss": None}
    last = samples[-1]
    jitter = (sum(abs(a - b) for a, b in zip(ok, ok[1:])) / (len(ok) - 1)) if len(ok) > 1 else 0.0
    return {
        "ping": round(last, 1) if last is not None else None,   # None = el último intento se perdió
        "ping_avg": round(sum(ok) / len(ok), 1) if ok else None,
        "jitter": round(jitter, 1),
        "loss": round(100 * (len(samples) - len(ok)) / len(samples)),
    }


async def probe_loop(get_settings, has_clients=lambda: True) -> None:
    """Sondeo cada 2 s. Se pausa si no hay ningún teléfono mirando."""
    while True:
        try:
            if has_clients():
                s = get_settings() or {}
                host = str(s.get("ping_host") or "1.1.1.1")
                port = int(s.get("ping_port") or 443)
                _samples.append(await probe_once(host, port))
        except Exception:
            log.exception("Error en el sondeo de ping")
        await asyncio.sleep(2.0)


async def snapshot(lhm_url: str) -> dict:
    mem = psutil.virtual_memory()
    data = {
        "cpu": round(psutil.cpu_percent(interval=None)),
        "ram": round(mem.percent),
        "ram_used_gb": round(mem.used / 2**30, 1),
        "ram_total_gb": round(mem.total / 2**30, 1),
    }
    data.update(await read_lhm(lhm_url))
    data.update(net_rates())
    data.update(ping_stats())
    return data
