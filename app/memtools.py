"""Liberar RAM en Windows.

1) Recorta el "working set" de los procesos (EmptyWorkingSet): Windows saca de la RAM lo que cada programa
   no está usando ahora y lo deja disponible. Es seguro: lo que se necesita se vuelve a cargar solo.
2) Si el servidor corre como administrador, además vacía la lista "en espera" (standby) del sistema,
   que es la caché que Windows guarda y que no siempre se libera sola.

Devuelve cuántos MB quedaron libres de más. Sin Windows o sin psutil no hace nada."""
import ctypes
import logging
import os

try:
    import psutil
except Exception:  # noqa: BLE001
    psutil = None

log = logging.getLogger("memtools")

PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_SET_QUOTA = 0x0100
SE_PRIVILEGE_ENABLED = 0x00000002
TOKEN_ADJUST_PRIVILEGES = 0x0020
TOKEN_QUERY = 0x0008
SYSTEM_MEMORY_LIST_INFORMATION = 80
MEMORY_PURGE_STANDBY_LIST = 4


def _trim_working_sets() -> int:
    """Recorta todos los procesos a los que se puede acceder. Devuelve cuántos se recortaron."""
    k32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    psapi.EmptyWorkingSet.argtypes = [ctypes.c_void_p]
    me = os.getpid()
    done = 0
    for p in psutil.process_iter(["pid"]):
        pid = p.info["pid"]
        if pid in (0, 4, me):
            continue
        h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_SET_QUOTA, False, pid)
        if not h:
            continue                      # protegido (sistema u otro usuario): se salta
        try:
            if psapi.EmptyWorkingSet(h):
                done += 1
        finally:
            k32.CloseHandle(h)
    return done


def _enable_privilege(name: str) -> bool:
    from ctypes import wintypes

    class LUID(ctypes.Structure):
        _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

    class TOKEN_PRIVILEGES(ctypes.Structure):
        _fields_ = [("Count", wintypes.DWORD), ("Luid", LUID), ("Attributes", wintypes.DWORD)]

    adv = ctypes.windll.advapi32
    k32 = ctypes.windll.kernel32
    k32.GetCurrentProcess.restype = ctypes.c_void_p
    tok = ctypes.c_void_p()
    if not adv.OpenProcessToken(ctypes.c_void_p(k32.GetCurrentProcess()),
                                TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY, ctypes.byref(tok)):
        return False
    try:
        luid = LUID()
        if not adv.LookupPrivilegeValueW(None, name, ctypes.byref(luid)):
            return False
        tp = TOKEN_PRIVILEGES(1, luid, SE_PRIVILEGE_ENABLED)
        adv.AdjustTokenPrivileges(tok, False, ctypes.byref(tp), 0, None, None)
        return ctypes.GetLastError() == 0      # 1300 = el usuario no tiene ese privilegio (no es administrador)
    finally:
        k32.CloseHandle(tok)


def _purge_standby() -> bool:
    """Vacía la lista en espera. Solo funciona como administrador; si no, devuelve False sin molestar."""
    try:
        if not _enable_privilege("SeProfileSingleProcessPrivilege"):
            return False
        cmd = ctypes.c_int(MEMORY_PURGE_STANDBY_LIST)
        status = ctypes.windll.ntdll.NtSetSystemInformation(
            SYSTEM_MEMORY_LIST_INFORMATION, ctypes.byref(cmd), ctypes.sizeof(cmd))
        return status == 0
    except Exception:  # noqa: BLE001
        log.exception("No se pudo vaciar la lista en espera")
        return False


def free_ram() -> dict:
    """Bloqueante (se llama con asyncio.to_thread). {"ok", "freed_mb", "trimmed", "standby", "used_pct"}"""
    if os.name != "nt" or psutil is None:
        return {"ok": False, "err": "Solo disponible en Windows"}
    before = psutil.virtual_memory()
    try:
        trimmed = _trim_working_sets()
    except Exception:  # noqa: BLE001
        log.exception("Error recortando procesos")
        trimmed = 0
    standby = _purge_standby()
    after = psutil.virtual_memory()
    freed = max(0, int((after.available - before.available) / 2**20))
    return {"ok": True, "freed_mb": freed, "trimmed": trimmed, "standby": standby, "used_pct": round(after.percent)}
