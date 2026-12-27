"""Nombre e icono "reales" de los programas del Mixer.

Antes el Mixer mostraba el nombre del .exe ("Javaw", "Dbzk"). Ahora cada programa se resuelve asi (el primero que sirva):
  1) Un nombre que elijas vos: config.json -> settings.app_names: {"javaw.exe": "Minecraft"}
  1b) El nombre y el icono que el propio programa declara en su sesion de audio (es lo que muestra el Mezclador de volumen
     de Windows; Spotify, Chrome, Discord y muchos juegos lo declaran)
  2) Programas "huesped" (javaw, python...: el mismo .exe sirve para muchos juegos): el titulo de su ventana
     ("Minecraft 26.3") y el icono de esa ventana.
  3) El nombre que trae el propio .exe (Producto / Descripcion), si es util (no "OpenJDK Platform binary").
  4) El titulo de la ventana, si el .exe no trae un nombre util.
  5) El nombre del archivo, prolijo.

Los iconos se sacan una vez con PowerShell (como el boton "icono del programa" del editor), se guardan en cache/app_icons/
y se sirven en /appicons/. La primera vez el icono tarda ~1 s: el Mixer se vuelve a mandar solo cuando esta listo."""
import hashlib
import logging
import os
import re
import shutil
import subprocess
import threading
import time

try:
    import psutil
except Exception:  # noqa: BLE001
    psutil = None

from .config_store import BASE, store

log = logging.getLogger("appinfo")

CACHE_DIR = BASE / "cache" / "app_icons"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

# Programas que sirven para muchos juegos/apps distintos: su nombre de archivo no dice nada.
GENERIC = {"javaw.exe", "java.exe", "python.exe", "pythonw.exe", "dotnet.exe", "node.exe"}
GENERIC_LABEL = {"javaw.exe": "Java", "java.exe": "Java", "python.exe": "Python", "pythonw.exe": "Python",
                 "dotnet.exe": ".NET", "node.exe": "Node"}
# Nombres internos que no sirven de nombre de programa (motores, runtimes, genericos de Windows)
BAD_WORDS = ("openjdk", "java(tm)", "java platform", "unreal engine", "unity", "electron", "chromium",
             "microsoft windows", "microsoft(r) windows", "host process", "application", "shipping",
             "win64", "launcher helper")
RETRY_FAIL_S = 300.0

_info: dict[str, dict] = {}        # exe (minusculas) -> {"key", "name", "icon_file", "src"}
_jobs: set[str] = set()            # archivos de icono que se estan sacando ahora
_failed: dict[str, float] = {}     # archivo -> momento del ultimo fallo
_lock = threading.Lock()
on_ready = None                    # main.py lo completa: se llama (desde otro hilo) cuando un icono nuevo quedo listo


# ---------------- Nombres (logica pura, se puede probar en cualquier sistema) ----------------

def clean_name(s: str) -> str:
    s = re.sub(r"\((?:r|tm|c)\)|[\u00ae\u2122\u00a9]", "", str(s or ""), flags=re.I)
    s = re.sub(r"\s+", " ", s).strip(" -_.\t")
    return s[:40].strip()


def clean_title(t: str) -> str:
    t = clean_name(t)
    if len(t) < 2 or t.lower().endswith(".exe") or "\\" in t or "/" in t:
        return ""
    return t


def pretty_exe(exe: str) -> str:
    base = exe[:-4] if exe.lower().endswith(".exe") else exe
    base = re.sub(r"[_\-.]+", " ", base).strip()
    if not base:
        return "App"
    if base.isupper():
        return base                      # siglas: DBZK
    if base.islower():
        return " ".join(w[:1].upper() + w[1:] for w in base.split())
    return base


def choose_name(exe: str, ver_names: list, title: str, alias: str = "", dname: str = "") -> tuple[str, bool]:
    """(nombre, es_alias). ver_names: [ProductName, FileDescription] del .exe; title: titulo de su ventana principal;
    dname: el nombre que el programa declara en su sesion de audio (lo que usa el Mezclador de Windows)."""
    alias = clean_name(alias)
    if alias:
        return alias, True
    low = exe.lower()
    base = (exe[:-4] if low.endswith(".exe") else exe).lower().replace(" ", "")
    dn = clean_name(dname)
    if dn and (any(w in dn.lower() for w in BAD_WORDS) or dn.lower().replace(" ", "") == base):
        dn = ""                                   # nombre inutil (o igual al archivo): se sigue buscando
    if dn:
        return dn, False
    t = clean_title(title)
    if low in GENERIC:
        return (t or GENERIC_LABEL.get(low) or pretty_exe(exe)), False
    strong, weak = [], []
    for n in ver_names:
        n = clean_name(n)
        if not n or any(w in n.lower() for w in BAD_WORDS):
            continue
        (weak if n.lower().replace(" ", "") == base else strong).append(n)
    if strong:
        return strong[0], False
    if t:
        return t, False
    if weak:
        return weak[0], False
    return pretty_exe(exe), False


def _aliases() -> dict:
    d = (store.data.get("settings") or {}).get("app_names")
    if not isinstance(d, dict):
        return {}
    return {str(k).strip().lower(): str(v).strip() for k, v in d.items() if str(v).strip()}


# ---------------- Windows: ventanas, informacion del .exe, icono ----------------

def _indirect_string(text: str) -> str:
    """Nombres como "@%SystemRoot%\\System32\\AudioSrv.Dll,-202" son referencias a recursos de Windows: se leen igual que
    el Mezclador de volumen. Un nombre normal se devuelve tal cual."""
    t = str(text or "").strip()
    if not t.startswith("@"):
        return t
    if os.name != "nt":
        return ""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shlwapi.SHLoadIndirectString(t, buf, 260, None) == 0:
            return buf.value.strip()
    except Exception:  # noqa: BLE001
        pass
    return ""


def _parse_iconpath(ip: str):
    """"C:\\x\\app.exe,-101" -> (ruta, indice). None si no hay un archivo utilizable."""
    p = os.path.expandvars(str(ip or "").strip().strip('"'))
    if not p or p.startswith("@"):
        return None
    idx = 0
    m = re.match(r"^(.*?),\s*(-?\d+)$", p)
    if m:
        p, idx = m.group(1).strip().strip('"'), int(m.group(2))
    return (p, idx) if os.path.isfile(p) else None


def _hicon_from_file(path: str, idx: int) -> int:
    """Manija de un icono dentro de un .exe/.dll (indice negativo = id de recurso). 0 si no se pudo."""
    if os.name != "nt":
        return 0
    try:
        import ctypes
        big = ctypes.c_void_p()
        ctypes.windll.shell32.ExtractIconExW.argtypes = [ctypes.c_wchar_p, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p),
                                                         ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint]
        n = ctypes.windll.shell32.ExtractIconExW(path, idx, ctypes.byref(big), None, 1)
        return int(big.value or 0) if n and n != 0xFFFFFFFF else 0
    except Exception:  # noqa: BLE001
        return 0

def _windows() -> dict:
    """{pid: (area, hwnd, titulo)} de la ventana principal visible de cada proceso."""
    if os.name != "nt":
        return {}
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    user32.GetWindow.argtypes = [wintypes.HWND, ctypes.c_uint]
    user32.GetWindow.restype = wintypes.HWND
    best: dict = {}

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _lp):
        try:
            if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4):      # 4 = GW_OWNER (ventanas hijas, avisos)
                return True
            n = user32.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            cloaked = ctypes.c_int(0)
            try:
                ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4)
            except Exception:  # noqa: BLE001
                pass
            if cloaked.value:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            rc = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rc))
            area = max(0, rc.right - rc.left) * max(0, rc.bottom - rc.top)
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            cur = best.get(pid.value)
            if cur is None or area > cur[0]:
                best[pid.value] = (area, int(hwnd or 0), buf.value)
        except Exception:  # noqa: BLE001
            pass
        return True

    user32.EnumWindows(cb, 0)
    return best


def _version_strings(path: str) -> list:
    """[ProductName, FileDescription] de las propiedades del .exe (pestaña Detalles). Vacio si no se pudo leer."""
    if os.name != "nt" or not path:
        return []
    try:
        import ctypes
        ver = ctypes.windll.version
        ver.GetFileVersionInfoSizeW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p]
        ver.GetFileVersionInfoW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
        ver.VerQueryValueW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p),
                                       ctypes.POINTER(ctypes.c_uint)]
        size = ver.GetFileVersionInfoSizeW(path, None)
        if not size:
            return []
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(path, 0, size, buf):
            return []
        lp, ln = ctypes.c_void_p(), ctypes.c_uint()
        langs = [(0x0409, 0x04B0), (0x0409, 0x04E4), (0x0000, 0x04B0)]
        if ver.VerQueryValueW(buf, "\\VarFileInfo\\Translation", ctypes.byref(lp), ctypes.byref(ln)) and ln.value >= 4:
            raw = ctypes.string_at(lp.value, min(ln.value, 16))
            langs = [(int.from_bytes(raw[i:i + 2], "little"), int.from_bytes(raw[i + 2:i + 4], "little"))
                     for i in range(0, len(raw) - 3, 4)] + langs
        out = []
        for key in ("ProductName", "FileDescription"):
            for lang, cp in langs:
                sub = "\\StringFileInfo\\%04x%04x\\%s" % (lang, cp, key)
                if ver.VerQueryValueW(buf, sub, ctypes.byref(lp), ctypes.byref(ln)) and ln.value:
                    val = ctypes.wstring_at(lp.value, ln.value).rstrip("\0").strip()
                    if val:
                        out.append(val)
                        break
        return out
    except Exception:  # noqa: BLE001
        return []


def _window_hicon(hwnd: int) -> int:
    """Manija del icono de una ventana (0 si no tiene)."""
    if os.name != "nt" or not hwnd:
        return 0
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, ctypes.c_uint, wintypes.WPARAM, wintypes.LPARAM,
                                               ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_size_t)]
        user32.SendMessageTimeoutW.restype = ctypes.c_size_t
        res = ctypes.c_size_t(0)
        for kind in (1, 2, 0):          # ICON_BIG, ICON_SMALL2, ICON_SMALL
            user32.SendMessageTimeoutW(hwnd, 0x7F, kind, 0, 0x2, 300, ctypes.byref(res))   # WM_GETICON, ABORTIFHUNG
            if res.value:
                return int(res.value)
        user32.GetClassLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.GetClassLongPtrW.restype = ctypes.c_size_t
        return int(user32.GetClassLongPtrW(hwnd, -14) or 0)                                  # GCL_HICON
    except Exception:  # noqa: BLE001
        return 0


def _pids_of(exe_low: str, hint: list) -> list:
    """PIDs a mirar: primero los que tienen sesion de audio (activos primero), despues cualquier proceso con ese nombre."""
    pids = [int(p) for p in hint or []]
    if psutil is not None:
        try:
            for p in psutil.process_iter(["pid", "name"]):
                if (p.info.get("name") or "").lower() == exe_low and p.info["pid"] not in pids:
                    pids.append(p.info["pid"])
        except Exception:  # noqa: BLE001
            pass
    return pids


def _exe_path(pids: list) -> str:
    if psutil is None:
        return ""
    for pid in pids:
        try:
            p = psutil.Process(pid).exe()
            if p:
                return p
        except Exception:  # noqa: BLE001
            continue
    return ""


_PS_ICON = ("Add-Type -AssemblyName System.Drawing; "
            "if($env:SD_HICON){$i=[System.Drawing.Icon]::FromHandle([IntPtr][int64]$env:SD_HICON)}"
            "elseif($env:SD_ICO){$i=New-Object System.Drawing.Icon($env:SD_ICO)}"
            "else{$i=[System.Drawing.Icon]::ExtractAssociatedIcon($env:SD_SRC)}; "
            "if($i -eq $null){exit 2}; "
            "$i.ToBitmap().Save($env:SD_OUT,[System.Drawing.Imaging.ImageFormat]::Png)")


def _extract_icon(fname: str, cands: list) -> None:
    """Hilo aparte: prueba cada origen del icono en orden (el primero que funcione gana) y avisa a main.py."""
    out = CACHE_DIR / fname
    ok = False
    try:
        for c in cands:
            env = dict(os.environ, SD_OUT=str(out), SD_SRC="", SD_HICON="", SD_ICO="")
            if c[0] == "png":                       # el programa declaro un .png como icono: se copia tal cual
                try:
                    shutil.copyfile(c[1], out)
                    ok = out.exists() and out.stat().st_size > 0
                except OSError:
                    ok = False
                if ok:
                    break
                continue
            if c[0] == "hicon":
                env["SD_HICON"] = str(c[1])
            elif c[0] == "ico":
                env["SD_ICO"] = c[1]
            elif c[0] == "exe":
                env["SD_SRC"] = c[1]
            r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_ICON],
                               env=env, capture_output=True, timeout=25, creationflags=0x08000000)
            if len(c) > 2 and c[2]:                 # manija creada por nosotros (ExtractIconEx): se libera
                try:
                    import ctypes
                    ctypes.windll.user32.DestroyIcon(ctypes.c_void_p(c[1]))
                except Exception:  # noqa: BLE001
                    pass
            if r.returncode == 0 and out.exists() and out.stat().st_size > 0:
                ok = True
                break
    except Exception:  # noqa: BLE001
        log.exception("No se pudo sacar el icono %s", fname)
    with _lock:
        _jobs.discard(fname)
        if not ok:
            _failed[fname] = time.monotonic()
    if ok and on_ready:
        try:
            on_ready()
        except Exception:  # noqa: BLE001
            pass


def _icon_url(fname: str, cands: list) -> str | None:
    """URL del icono si ya existe; si no, lo pide en segundo plano (y devuelve None por ahora)."""
    if (CACHE_DIR / fname).exists():
        return "/appicons/" + fname
    if os.name != "nt" or not cands:
        return None
    with _lock:
        if fname in _jobs or time.monotonic() - _failed.get(fname, -1e9) < RETRY_FAIL_S:
            return None
        _jobs.add(fname)
    threading.Thread(target=_extract_icon, args=(fname, cands), daemon=True, name="appicon").start()
    return None


def _icon_candidates(ipath: str, hicon: int, exe_path: str) -> list:
    """Origenes posibles del icono, del mas fiel al mas generico: el que declara el programa, el de su ventana, el del .exe."""
    c = []
    if hicon:
        c.append(("hicon", hicon))
    parsed = _parse_iconpath(ipath)
    if parsed:
        path, idx = parsed
        low = path.lower()
        if low.endswith(".png"):
            c.append(("png", path))
        elif low.endswith(".ico"):
            c.append(("ico", path))
        else:
            h = _hicon_from_file(path, idx)
            if h:
                c.append(("hicon", h, True))
    if exe_path:
        c.append(("exe", exe_path))
    return c


# ---------------- API para main.py ----------------

def _fname(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8", "ignore")).hexdigest()[:12] + ".png"


def enrich(sessions: list) -> dict:
    """Bloqueante (usar con asyncio.to_thread). Pone el nombre bueno en cada sesion (s["name"]) y devuelve
    {exe_en_minusculas: {"name", "icon", "alias"}} para completar el Mixer despues de armar la lista."""
    aliases = _aliases()
    wins = None
    out: dict = {}
    for s in sessions or []:
        exe = str(s.get("id") or "")
        low = exe.lower()
        if not exe or low in out:
            continue
        alias = aliases.get(low) or aliases.get(low[:-4] if low.endswith(".exe") else low, "")
        generic = low in GENERIC
        cached = _info.get(low)
        if cached and not generic:
            ent = cached
        else:
            pids = _pids_of(low, s.get("pids"))
            title, hwnd = "", 0
            if generic:
                if wins is None:
                    wins = _windows()
                for pid in pids:
                    w = wins.get(pid)
                    if w:
                        _, hwnd, title = w
                        break
                key = low + "|" + clean_title(title)
                if cached and cached["key"] == key + "|" + _indirect_string(s.get("dname")):
                    ent = cached
                else:
                    dn = _indirect_string(s.get("dname"))
                    name, _ = choose_name(exe, [], title, "", dn)
                    ent = {"key": key + "|" + dn, "name": name, "fname": _fname(key + "|" + dn),
                           "cands": _icon_candidates(s.get("ipath", ""), _window_hicon(hwnd) if not dn else 0, _exe_path(pids))}
                    _info[low] = ent
            else:
                path = _exe_path(pids)
                vers = _version_strings(path)
                if wins is None and not any(clean_name(v) and not any(b in v.lower() for b in BAD_WORDS) for v in vers):
                    wins = _windows()                   # el .exe no trae nombre util: se mira el titulo de la ventana
                if wins:
                    for pid in pids:
                        w = wins.get(pid)
                        if w:
                            title = w[2]
                            break
                name, _ = choose_name(exe, vers, title, "", _indirect_string(s.get("dname")))
                ent = {"key": path or low, "name": name, "fname": _fname(path or low),
                       "cands": _icon_candidates(s.get("ipath", ""), 0, path)}
                if path or vers:
                    _info[low] = ent                    # si todavia no se pudo leer nada, se reintenta en la proxima
        name, is_alias = choose_name(exe, [], "", alias) if alias else (ent["name"], False)
        icon = _icon_url(ent["fname"], ent["cands"])
        s["name"] = name
        out[low] = {"name": name, "icon": icon, "alias": is_alias}
    return out


def debug(sessions: list) -> list:
    """Para ver de donde sale cada nombre (GET /api/mixer_debug desde la PC): lo que declara el programa, su ventana,
    las propiedades del .exe y el nombre final elegido."""
    aliases = _aliases()
    wins = _windows()
    out = []
    for s in sessions or []:
        exe = str(s.get("id") or "")
        low = exe.lower()
        pids = _pids_of(low, s.get("pids"))
        path = _exe_path(pids)
        vers = _version_strings(path)
        title = ""
        for pid in pids:
            if wins.get(pid):
                title = wins[pid][2]
                break
        dn = _indirect_string(s.get("dname"))
        name, is_alias = choose_name(exe, vers, title, aliases.get(low, ""), dn)
        out.append({"exe": exe, "pids": pids, "exe_path": path, "nombre_declarado_por_el_programa": s.get("dname", ""),
                    "nombre_declarado_resuelto": dn, "icono_declarado": s.get("ipath", ""),
                    "propiedades_del_exe": vers, "titulo_de_ventana": title, "nombre_final": name, "es_alias": is_alias})
    return out
