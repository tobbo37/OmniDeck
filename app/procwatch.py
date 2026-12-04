"""¿Qué programas de los botones están abiertos ahora? Se compara por nombre de proceso (psutil).

Cada botón de tipo "abrir programa" se relaciona con su .exe (de la ruta o del campo "detect" que se completa en el editor).
Los navegadores (Edge, Chrome...) dejan procesos en segundo plano aunque se cierren todas las ventanas;
por eso para ellos se exige además una ventana visible."""
import ntpath
import os
import subprocess
import time

try:
    import psutil
except Exception:  # noqa: BLE001
    psutil = None

BROWSERS = {"msedge.exe", "chrome.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe"}


def _exe_of(path: str) -> str:
    p = os.path.expandvars(str(path or "")).strip().strip('"')
    name = ntpath.basename(p.replace("/", "\\")).lower()
    return name if name.endswith(".exe") else ""


_lnk_cache: dict = {}   # ruta de acceso directo -> (momento de la consulta, nombre del .exe)


def _exe_from_lnk(path: str) -> str:
    """Resuelve un .lnk con PowerShell, pero una sola vez (la lectura de estado corre cada 2 s)."""
    now = time.monotonic()
    hit = _lnk_cache.get(path)
    if hit and (hit[1] or now - hit[0] < 60):     # lo que se resolvió queda; un fallo se reintenta cada 60 s
        return hit[1]
    name = process_for_path(path)
    _lnk_cache[path] = (now, name)
    return name


def _is_spotify(b: dict, act: dict) -> bool:
    blob = " ".join(str(x or "") for x in (b.get("id"), b.get("label"), act.get("type"), act.get("cmd"),
                                           act.get("path"), act.get("url"))).lower()
    return "spotify" in blob


def detect_name(b: dict) -> str:
    """Nombre de proceso (minúsculas) que indica que el botón está "abierto"; "" si no se puede saber."""
    if not isinstance(b, dict) or b.get("enabled") is False:
        return ""
    det = str(b.get("detect") or "").strip().lower()
    if det:
        return det if det.endswith(".exe") else det + ".exe"
    act = b.get("action") if isinstance(b.get("action"), dict) else {}
    t = act.get("type")
    if t in ("open_spotify", "launch", "url", "system", "script") and _is_spotify(b, act):
        return "spotify.exe"    # sirve para "spotify:", accesos directos, la versión de la tienda, etc.
    if t == "launch":
        path = os.path.expandvars(str(act.get("path") or "")).strip().strip('"')
        name = _exe_of(path)
        if not name and path.lower().endswith(".lnk") and os.name == "nt" and os.path.isfile(path):
            name = _exe_from_lnk(path)
        return name
    return ""


def targets(buttons: list) -> dict:
    out = {}
    for b in buttons or []:
        n = detect_name(b)
        if n and b.get("id"):
            out[str(b["id"])] = n
    return out


def visible_window_pids() -> set:
    """PIDs con alguna ventana visible y con título (Windows)."""
    if os.name != "nt":
        return set()
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    pids: set = set()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _lp):
        try:
            if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0:
                cloaked = ctypes.c_int(0)
                try:
                    ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4)
                except Exception:  # noqa: BLE001
                    pass
                if not cloaked.value:
                    pid = wintypes.DWORD()
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    pids.add(pid.value)
        except Exception:  # noqa: BLE001
            pass
        return True

    user32.EnumWindows(cb, 0)
    return pids


def running_ids(buttons: list, windows_fn=visible_window_pids) -> list:
    """IDs de los botones cuyo programa está abierto."""
    tg = targets(buttons)
    if not tg or psutil is None:
        return []
    wanted = set(tg.values())
    pids_by_name: dict = {}
    for p in psutil.process_iter(["pid", "name"]):
        n = (p.info.get("name") or "").lower()
        if n in wanted:
            pids_by_name.setdefault(n, []).append(p.info["pid"])
    vis = None
    on = []
    for bid, exe in tg.items():
        pids = pids_by_name.get(exe)
        if not pids:
            continue
        if exe in BROWSERS:
            if vis is None:
                vis = windows_fn()
            if not any(pid in vis for pid in pids):
                continue
        on.append(bid)
    return sorted(on)


def process_for_path(path: str) -> str:
    """Para el editor: .exe -> su nombre; acceso directo (.lnk) -> el .exe al que apunta (PowerShell)."""
    p = os.path.expandvars(str(path or "")).strip().strip('"')
    if p.lower().endswith(".exe"):
        return _exe_of(p)
    if p.lower().endswith(".lnk") and os.name == "nt" and os.path.isfile(p):
        script = "(New-Object -ComObject WScript.Shell).CreateShortcut($env:SD_SRC).TargetPath"
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                               env=dict(os.environ, SD_SRC=p), capture_output=True, text=True, timeout=15,
                               creationflags=0x08000000)
            return _exe_of(r.stdout.strip())
        except Exception:  # noqa: BLE001
            return ""
    return ""
