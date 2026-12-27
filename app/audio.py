"""Control de audio de Windows (salida/entrada, volumen, mute, dispositivo y mixer por app)."""
import asyncio
import ctypes
import functools
import logging
import os
import re
import time

_IS_WORKER = os.environ.get("SD_COM_WORKER") == "1"
try:
    if not _IS_WORKER:
        raise ImportError("pycaw/comtypes solo se cargan en el proceso de audio (comworker.py)")
    import comtypes
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume, ISimpleAudioVolume
    PYCAW_OK = True
except Exception:
    PYCAW_OK = False

IMMDeviceEnumerator = None
if PYCAW_OK:
    try:
        from pycaw.api.mmdeviceapi import IMMDeviceEnumerator
    except Exception:
        try:
            from pycaw.pycaw import IMMDeviceEnumerator
        except Exception:
            IMMDeviceEnumerator = None

IAudioMeterInformation = None      # medidor de nivel (el mismo que mueve las barras del mezclador de Windows)
if PYCAW_OK:
    try:
        from pycaw.pycaw import IAudioMeterInformation
    except Exception:
        try:
            from pycaw.api.endpointvolume import IAudioMeterInformation
        except Exception:
            try:
                from ctypes import HRESULT, POINTER, c_float, c_uint
                from comtypes import COMMETHOD, GUID, IUnknown

                class IAudioMeterInformation(IUnknown):          # definicion propia, igual a la de endpointvolume.h
                    _iid_ = GUID("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")
                    _methods_ = (
                        COMMETHOD([], HRESULT, "GetPeakValue", (["out"], POINTER(c_float), "pfPeak")),
                        COMMETHOD([], HRESULT, "GetMeteringChannelCount", (["out"], POINTER(c_uint), "pnChannelCount")),
                        COMMETHOD([], HRESULT, "GetChannelsPeakValues", (["in"], c_uint, "u32ChannelCount"),
                                  (["in"], POINTER(c_float), "afPeakValues")),
                        COMMETHOD([], HRESULT, "QueryHardwareSupport", (["out"], POINTER(c_uint), "pdwHardwareSupportMask")),
                    )
            except Exception:
                IAudioMeterInformation = None

log = logging.getLogger("audio")

try:
    from .comexec import run as _run
except ImportError:  # pruebas fuera del paquete
    from comexec import run as _run

# 0 = render/salida, 1 = capture/entrada
FLOWS = {"output": 0, "input": 1}

_DEV_CACHE: dict[int, tuple[float, list[dict], str]] = {}
_DEV_TTL = 30.0


def _enum_val(x):
    """pycaw devuelve estado y flujo como Enum, no como int."""
    return getattr(x, "value", x)


def _is_active(state) -> bool:
    """Antes: int(state) != 1. Con un Enum eso lanza TypeError, el except lo ignoraba
    y se descartaban TODOS los dispositivos: por eso los selectores quedaban vacíos."""
    if state is None:
        return True
    name = str(getattr(state, "name", "") or "").lower()
    if name:
        return name == "active"
    try:
        return int(_enum_val(state)) == 1
    except Exception:
        return True


def _with_com(fn):
    """Verifica disponibilidad. Estas funciones se ejecutan en el proceso de audio (comworker.py)."""
    @functools.wraps(fn)  # conserva el nombre: comexec pide la función al worker por su nombre
    def _wrapped(*args, **kwargs):
        if not PYCAW_OK or os.name != "nt":
            return None
        return fn(*args, **kwargs)
    return _wrapped


def _get_endpoint_volume(flow: int):
    try:
        dev = AudioUtilities.GetSpeakers() if flow == 0 else AudioUtilities.GetMicrophone()
        if not dev:
            return None
        if hasattr(dev, "EndpointVolume") and dev.EndpointVolume is not None:
            return dev.EndpointVolume
        if hasattr(dev, "Activate"):
            iface = dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            if iface is not None:
                try:
                    return ctypes.cast(iface, ctypes.POINTER(IAudioEndpointVolume))
                except Exception:
                    return iface.QueryInterface(IAudioEndpointVolume)
    except Exception:
        log.exception("Error obteniendo control de volumen de Windows (flow=%s)", flow)
    return None


# Los IDs de endpoint de Windows empiezan con "{0.0.0." (salida) o "{0.0.1." (entrada).
# Con eso se separan los dos tipos aunque la versión de pycaw no informe el flujo.
_FLOW_PREFIX = {0: "{0.0.0.", 1: "{0.0.1."}
_CLSID_ENUM = "{BCDE0395-E52F-467C-8E3D-C4579291692E}"


def _default_endpoint_id(flow: int, role: int = 0) -> str:
    """ID del dispositivo predeterminado actual (se consulta siempre fresco: es barato)."""
    try:
        if IMMDeviceEnumerator is not None:
            enum = comtypes.CoCreateInstance(comtypes.GUID(_CLSID_ENUM), IMMDeviceEnumerator, comtypes.CLSCTX_INPROC_SERVER)
            return str(enum.GetDefaultAudioEndpoint(flow, role).GetId())
    except Exception:
        log.exception("No se pudo leer el dispositivo predeterminado (flow=%s)", flow)
    try:
        dev = AudioUtilities.GetSpeakers() if flow == 0 else AudioUtilities.GetMicrophone()
        return str(getattr(dev, "id", "") or "")
    except Exception:
        return ""


def _list_devices_cached(flow: int, force: bool = False) -> tuple[list[dict], str]:
    now = time.monotonic()
    cached = _DEV_CACHE.get(flow)
    if not force and cached and (now - cached[0]) < _DEV_TTL:
        return cached[1], (_default_endpoint_id(flow) or cached[2])

    devices_out: list[dict] = []
    try:
        for d in AudioUtilities.GetAllDevices():
            try:
                dev_id = str(getattr(d, "id", "") or "")
                if not dev_id:
                    continue
                if dev_id.startswith("{0.0."):
                    if not dev_id.startswith(_FLOW_PREFIX[flow]):
                        continue
                else:
                    dflow = getattr(d, "data_flow", None)
                    if dflow is not None and int(_enum_val(dflow)) != int(flow):
                        continue
                if not _is_active(getattr(d, "state", None)):
                    continue
                name = str(getattr(d, "FriendlyName", "") or dev_id)
                if not any(x["id"] == dev_id for x in devices_out):
                    devices_out.append({"id": dev_id, "name": name})
            except Exception:
                continue
    except Exception:
        log.exception("Error listando dispositivos de audio (flow=%s)", flow)

    devices_out.sort(key=lambda x: x["name"].lower())
    default_id = _default_endpoint_id(flow)
    if not default_id and devices_out:
        default_id = devices_out[0]["id"]
    _DEV_CACHE[flow] = (now, devices_out, default_id)
    return devices_out, default_id


def _read_volume_only(flow: int) -> tuple[int | None, bool]:
    vol_pct = None
    muted = False
    try:
        ep = _get_endpoint_volume(flow)
        if ep is not None:
            lvl = float(ep.GetMasterVolumeLevelScalar())
            vol_pct = round(max(0.0, min(1.0, lvl)) * 100)
            try:
                muted = bool(ep.GetMute())
            except Exception:
                muted = False
    except Exception:
        log.exception("Error leyendo volumen (flow=%s)", flow)
    return vol_pct, muted


@_with_com
def _read_flow_state(flow: int, include_devices: bool = True, force_devices: bool = False) -> dict:
    vol_pct, muted = _read_volume_only(flow)
    if include_devices:
        devs, default_id = _list_devices_cached(flow, force=force_devices)
    else:
        cached = _DEV_CACHE.get(flow)
        devs, default_id = (cached[1], cached[2]) if cached else ([], "")
    return {
        "volume": vol_pct,
        "muted": muted,
        "default": default_id,
        "devices": devs,
    }


@_with_com
def _get_full_state(force_devices: bool = False) -> dict:
    return {
        "output": _read_flow_state(0, include_devices=True, force_devices=force_devices),
        "input": _read_flow_state(1, include_devices=True, force_devices=force_devices),
    }


@_with_com
def _set_volume(flow: int, pct: int) -> dict:
    clamped = max(0, min(100, int(pct)))
    try:
        ep = _get_endpoint_volume(flow)
        if ep is not None:
            ep.SetMasterVolumeLevelScalar(clamped / 100.0, None)
            try:
                if clamped > 0 and ep.GetMute():
                    ep.SetMute(0, None)
            except Exception:
                pass
    except Exception:
        log.exception("Error aplicando volumen (flow=%s, pct=%s)", flow, clamped)
    return _read_flow_state(flow, include_devices=False)


@_with_com
def _step_volume(flow: int, delta: int) -> dict:
    try:
        ep = _get_endpoint_volume(flow)
        if ep is not None:
            try:
                cur_pct = round(float(ep.GetMasterVolumeLevelScalar()) * 100)
            except Exception:
                cur_pct = 50
            next_pct = max(0, min(100, cur_pct + int(delta)))
            ep.SetMasterVolumeLevelScalar(next_pct / 100.0, None)
            try:
                if int(delta) > 0 and next_pct > 0 and ep.GetMute():
                    ep.SetMute(0, None)
            except Exception:
                pass
    except Exception:
        log.exception("Error modificando volumen por paso (flow=%s, delta=%s)", flow, delta)
    return _read_flow_state(flow, include_devices=False)


@_with_com
def _toggle_mute(flow: int) -> dict:
    try:
        ep = _get_endpoint_volume(flow)
        if ep is not None:
            cur_mute = False
            try:
                cur_mute = bool(ep.GetMute())
            except Exception:
                cur_mute = False
            ep.SetMute(0 if cur_mute else 1, None)
    except Exception:
        log.exception("Error cambiando mute (flow=%s)", flow)
    return _read_flow_state(flow, include_devices=False)


def _vcall(ptr, index: int, argtypes: list, *args) -> int:
    """Llama al método número `index` de la vtable de un objeto COM (para interfaces sin definición en comtypes)."""
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    fn = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vtbl[index])
    return fn(ptr, *args)


def _set_default_endpoint_raw(dev_id: str) -> bool:
    """IPolicyConfig::SetDefaultEndpoint (la interfaz interna que usan SoundSwitch, NirCmd, etc.).
    Antes se pedía la interfaz como IUnknown pelada, sin el método, y el cambio nunca se aplicaba."""
    clsid = comtypes.GUID("{870AF99C-171D-4F9E-AF0D-E63DF40C2BC9}")
    iid = comtypes.GUID("{F8679F50-850A-41CF-9C72-430F290290C8}")
    ptr = ctypes.c_void_p()
    try:
        ctypes.oledll.ole32.CoCreateInstance(ctypes.byref(clsid), None, CLSCTX_ALL, ctypes.byref(iid), ctypes.byref(ptr))
    except OSError:
        log.exception("No se pudo crear PolicyConfig")
        return False
    ok = False
    try:
        for role in (0, 1, 2):  # consola, multimedia, comunicaciones
            hr = _vcall(ptr, 13, [ctypes.c_wchar_p, ctypes.c_int], dev_id, role)
            if hr < 0:
                log.warning("SetDefaultEndpoint(role=%s) devolvió 0x%08X", role, hr & 0xFFFFFFFF)
            ok = ok or hr >= 0
    finally:
        try:
            _vcall(ptr, 2, [])  # Release
        except Exception:
            pass
    return ok


@_with_com
def _set_default_device(dev_id: str) -> dict:
    if not dev_id:
        return _get_full_state()
    try:
        _set_default_endpoint_raw(dev_id)
    except Exception:
        log.exception("Error cambiando el dispositivo predeterminado")
    return _get_full_state(force_devices=True)


# ---------------- Salida por aplicación ----------------
# Windows 10 (1803+) y 11 guardan "esta app suena por este dispositivo" (Configuración > Sonido >
# Mezclador de volumen). Se usa la misma interfaz interna (IAudioPolicyConfigFactory) que EarTrumpet.
# Importante: es UNA salida por app; Windows no puede mandar una misma app a dos dispositivos a la vez.
_APC_IIDS = ("{ab3d4648-e242-459f-b02f-541c70306324}", "{2a59116d-6c4f-45e0-a74f-707e3fef9258}")
_APC_CLASS = "Windows.Media.Internal.AudioPolicyConfig"
_APC_SET, _APC_GET = 25, 26   # 3 (IUnknown) + 3 (IInspectable) + 19 métodos previos
_DEV_SUFFIX = {0: "{e6327cad-dcec-4949-ae8a-991e16a2e0eb}", 1: "{2eef81be-33fa-4800-9670-1cd474972c3f}"}
_apc_ptr = None
_cb = None


def _combase():
    global _cb
    if _cb is None:
        cb = ctypes.windll.combase
        cb.WindowsCreateString.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
        cb.WindowsDeleteString.argtypes = [ctypes.c_void_p]
        cb.WindowsGetStringRawBuffer.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        cb.WindowsGetStringRawBuffer.restype = ctypes.c_void_p
        cb.RoGetActivationFactory.argtypes = [ctypes.c_void_p, ctypes.POINTER(comtypes.GUID), ctypes.POINTER(ctypes.c_void_p)]
        _cb = cb
    return _cb


def _hstring(text: str):
    h = ctypes.c_void_p()
    hr = _combase().WindowsCreateString(text, len(text), ctypes.byref(h))
    if hr < 0:
        raise OSError(f"WindowsCreateString 0x{hr & 0xFFFFFFFF:08X}")
    return h


def _hstring_text(h) -> str:
    n = ctypes.c_uint32()
    p = _combase().WindowsGetStringRawBuffer(h, ctypes.byref(n))
    return ctypes.wstring_at(p, n.value) if p else ""


def _apc_factory():
    global _apc_ptr
    if _apc_ptr is not None:
        return _apc_ptr
    cb = _combase()
    cls = _hstring(_APC_CLASS)
    try:
        for iid_s in _APC_IIDS:
            iid = comtypes.GUID(iid_s)
            ptr = ctypes.c_void_p()
            hr = cb.RoGetActivationFactory(cls, ctypes.byref(iid), ctypes.byref(ptr))
            if hr >= 0 and ptr.value:
                _apc_ptr = ptr
                return ptr
    finally:
        cb.WindowsDeleteString(cls)
    return None


def _apc_set(pid: int, flow: int, dev_id: str) -> tuple[bool, str]:
    """Fija la salida de un proceso. dev_id vacío = volver al predeterminado del sistema.
    Devuelve (ok, detalle): ok si Windows aceptó al menos un rol; detalle lista los HRESULT que fallaron."""
    fac = _apc_factory()
    if fac is None:
        return False, "sin interfaz"
    cb = _combase()
    path = f"\\\\?\\SWD#MMDEVAPI#{dev_id}#{_DEV_SUFFIX[flow]}" if dev_id else ""
    h = _hstring(path) if path else ctypes.c_void_p(0)
    ok = False
    fails: list[str] = []
    try:
        for role in (0, 1, 2):  # consola, multimedia, comunicaciones
            hr = _vcall(fac, _APC_SET, [ctypes.c_uint32, ctypes.c_int, ctypes.c_int, ctypes.c_void_p],
                        pid, flow, role, h)
            if hr >= 0:
                ok = True
            else:
                fails.append(f"rol {role}: 0x{hr & 0xFFFFFFFF:08X}")
    finally:
        if path:
            cb.WindowsDeleteString(h)
    return ok, ", ".join(fails)


def _apc_get(pid: int, flow: int) -> str:
    fac = _apc_factory()
    if fac is None:
        return ""
    cb = _combase()
    for role in (1, 0):
        out = ctypes.c_void_p()
        try:
            hr = _vcall(fac, _APC_GET, [ctypes.c_uint32, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)],
                        pid, flow, role, ctypes.byref(out))
        except Exception:
            return ""
        if hr >= 0 and out.value:
            try:
                txt = _hstring_text(out)
            finally:
                cb.WindowsDeleteString(out)
            if txt:
                return txt
    return ""


def _id_from_path(path: str) -> str:
    m = re.search(r"MMDEVAPI#(.+?)#\{", path or "")
    return m.group(1) if m else ""


def _app_pids(app_id: str) -> list[int]:
    """PIDs de los procesos de esa app que tienen sesión de audio (Edge, Spotify y los juegos usan varios)."""
    target = str(app_id or "").lower()
    pids: set[int] = set()
    try:
        for s in AudioUtilities.GetAllSessions():
            proc = getattr(s, "Process", None)
            if proc is None:
                continue
            try:
                if str(proc.name() or "").lower() == target:
                    pids.add(int(proc.pid))
            except Exception:
                continue
    except Exception:
        log.exception("Error buscando procesos de %s", app_id)
    return sorted(pids)


@_with_com
def _get_app_output(app_id: str) -> dict:
    devs, default_id = _list_devices_cached(0)
    pids = _app_pids(app_id)
    current = ""
    if pids:
        try:
            current = _id_from_path(_apc_get(pids[0], 0))
        except Exception:
            log.exception("Error leyendo la salida de %s", app_id)
    return {"ok": True, "app": app_id, "devices": devs, "default": default_id,
            "current": current, "running": bool(pids)}


@_with_com
def _set_app_output(app_id: str, dev_id: str) -> dict:
    pids = _app_pids(app_id)
    err = ""
    if not pids:
        err = "La app todavía no tiene audio abierto: reproducí algo y volvé a elegir."
    elif _apc_factory() is None:
        err = "Esta versión de Windows no permite cambiar la salida por app desde acá."
    else:
        accepted = 0
        fails: list[str] = []
        for pid in pids:
            try:
                ok, detail = _apc_set(pid, 0, dev_id)
            except Exception:
                log.exception("Error cambiando la salida de pid %s", pid)
                ok, detail = False, "excepción"
            if ok:
                accepted += 1
            if detail:
                fails.append(f"pid {pid} ({detail})")
        # Apps como Edge o Spotify tienen varios procesos: alcanza con que Windows acepte alguno
        if accepted == 0:
            err = "Windows rechazó el cambio: " + "; ".join(fails[:3]) + "."
            log.warning("Salida por app rechazada para %s: %s", app_id, fails)
        elif fails:
            log.info("Algunos procesos de %s no aceptaron el cambio: %s", app_id, fails)
    info = _get_app_output(app_id) or {"app": app_id}
    info["ok"] = not err
    if err:
        info["err"] = err
    return info


@_with_com
def _audio_debug() -> dict:
    try:
        from importlib.metadata import version
        ver = version("pycaw")
    except Exception:
        ver = "?"
    out_devs, out_def = _list_devices_cached(0, force=True)
    in_devs, in_def = _list_devices_cached(1, force=True)
    sessions = []
    try:
        for s in AudioUtilities.GetAllSessions():
            proc = getattr(s, "Process", None)
            if proc is not None:
                try:
                    sessions.append({"exe": proc.name(), "pid": proc.pid, "state": int(getattr(s, "State", -1))})
                except Exception:
                    pass
    except Exception as e:
        sessions = [f"error: {e}"]
    return {"pycaw": ver, "enumerator_ok": IMMDeviceEnumerator is not None,
            "output_default": out_def, "outputs": out_devs,
            "input_default": in_def, "inputs": in_devs,
            "per_app_output_api": _apc_factory() is not None, "sessions": sessions}


def _simple_volume(session):
    try:
        ctl = session._ctl
        if hasattr(ctl, "QueryInterface"):
            return ctl.QueryInterface(ISimpleAudioVolume)
    except Exception:
        pass
    return getattr(session, "SimpleAudioVolume", None)


@_with_com
def _list_sessions() -> list[dict]:
    grouped: dict[str, dict] = {}
    try:
        sessions = AudioUtilities.GetAllSessions()
        for s in sessions:
            proc = getattr(s, "Process", None)
            if proc is None:
                continue
            try:
                exe_name = str(proc.name() or "")
            except Exception:
                exe_name = ""
            if not exe_name:
                continue
            clean_name = exe_name[:-4] if exe_name.lower().endswith(".exe") else exe_name
            raw_dname = str(getattr(s, "DisplayName", "") or "").strip()      # lo que el programa declara (puede estar vacio)
            raw_ipath = str(getattr(s, "IconPath", "") or "").strip()         # idem para el icono
            display_name = raw_dname or clean_name.capitalize()
            vol_iface = _simple_volume(s)
            if vol_iface is None:
                continue
            try:
                lvl = float(vol_iface.GetMasterVolume())
                vol_pct = round(max(0.0, min(1.0, lvl)) * 100)
                muted = bool(vol_iface.GetMute())
            except Exception:
                continue
            try:
                active = int(getattr(s, "State", 0)) == 1  # 1 = AudioSessionStateActive (está sonando)
            except Exception:
                active = False

            try:
                pid = int(proc.pid)
            except Exception:
                pid = 0
            key = exe_name.lower()
            if key not in grouped:
                grouped[key] = {
                    "id": exe_name,
                    "name": display_name,
                    "volume": vol_pct,
                    "muted": muted,
                    "active": active,
                    "pids": [pid] if pid else [],
                    "dname": raw_dname,
                    "ipath": raw_ipath,
                }
            else:
                grouped[key]["volume"] = max(grouped[key]["volume"], vol_pct)
                grouped[key]["muted"] = grouped[key]["muted"] and muted
                grouped[key]["active"] = grouped[key]["active"] or active
                if raw_dname and not grouped[key].get("dname"):
                    grouped[key]["dname"] = raw_dname
                if raw_ipath and not grouped[key].get("ipath"):
                    grouped[key]["ipath"] = raw_ipath
                if pid and pid not in grouped[key]["pids"]:
                    # los procesos que suenan van primero: de ahi sale el titulo/icono de la ventana del juego
                    if active:
                        grouped[key]["pids"].insert(0, pid)
                    else:
                        grouped[key]["pids"].append(pid)
    except Exception:
        log.exception("Error listando sesiones de audio de Windows")
    return sorted(grouped.values(), key=lambda x: x["name"].lower())


@_with_com
def _set_app_volume(app_id: str, pct: int) -> list[dict]:
    clamped = max(0, min(100, int(pct)))
    target = str(app_id or "").lower()
    try:
        for s in AudioUtilities.GetAllSessions():
            proc = getattr(s, "Process", None)
            if proc is None:
                continue
            try:
                exe_name = str(proc.name() or "")
            except Exception:
                exe_name = ""
            if exe_name.lower() != target:
                continue
            vol_iface = _simple_volume(s)
            if vol_iface is not None:
                vol_iface.SetMasterVolume(clamped / 100.0, None)
                try:
                    if clamped > 0 and vol_iface.GetMute():
                        vol_iface.SetMute(0, None)
                except Exception:
                    pass
    except Exception:
        log.exception("Error ajustando volumen de %s", app_id)
    return _list_sessions()


@_with_com
def _toggle_app_mute(app_id: str) -> list[dict]:
    target = str(app_id or "").lower()
    try:
        matched = []
        for s in AudioUtilities.GetAllSessions():
            proc = getattr(s, "Process", None)
            if proc is None:
                continue
            try:
                exe_name = str(proc.name() or "")
            except Exception:
                exe_name = ""
            if exe_name.lower() != target:
                continue
            vol_iface = _simple_volume(s)
            if vol_iface is not None:
                matched.append(vol_iface)
        if matched:
            cur_mute = False
            try:
                cur_mute = bool(matched[0].GetMute())
            except Exception:
                cur_mute = False
            next_mute = 0 if cur_mute else 1
            for iface in matched:
                try:
                    iface.SetMute(next_mute, None)
                except Exception:
                    pass
    except Exception:
        log.exception("Error muteando %s", app_id)
    return _list_sessions()


_METERS: dict = {"ids": (), "t": 0.0, "by": {}}    # medidores guardados entre llamadas: app -> [IAudioMeterInformation]
_METER_REFRESH_S = 5.0


@_with_com
def _levels(ids: list) -> dict:
    """Nivel (0..100) que emite ahora cada programa pedido, leido del medidor de SU sesion de Windows.
    Guarda los medidores entre llamadas y solo vuelve a enumerar las sesiones cada ~5 s (o antes si falta
    alguna app): asi se puede preguntar muchas veces por segundo sin acumular objetos COM."""
    if IAudioMeterInformation is None:
        return {"p": {}, "r": False}
    want = tuple(sorted({str(i or "").lower() for i in (ids or []) if i}))
    now = time.monotonic()
    st = _METERS
    missing = any(not st["by"].get(w) for w in want)
    refreshed = False
    if st["ids"] != want or now - st["t"] > _METER_REFRESH_S or (missing and now - st["t"] > 1.5):
        names = {w: {w, w + ".exe"} for w in want}          # "MSEdge" tambien busca "msedge.exe"
        by: dict = {w: [] for w in want}
        try:
            for s in AudioUtilities.GetAllSessions():
                proc = getattr(s, "Process", None)
                if proc is None:
                    continue
                try:
                    exe = str(proc.name() or "").lower()
                except Exception:
                    continue
                for w, ns in names.items():
                    if exe in ns:
                        try:
                            by[w].append(s._ctl.QueryInterface(IAudioMeterInformation))
                        except Exception:
                            pass
        except Exception:
            log.exception("Error leyendo los medidores de audio")
        st["ids"], st["t"], st["by"] = want, now, by
        refreshed = True
    peaks = {w: 0.0 for w in want}
    for n in range(3):                                      # el medidor solo recuerda ~10 ms: varias lecturas, se queda el pico
        if n:
            time.sleep(0.012)
        for w in want:
            for m in st["by"].get(w, []):
                try:
                    peaks[w] = max(peaks[w], float(m.GetPeakValue()))
                except Exception:
                    st["t"] = 0.0                           # sesion vieja: la proxima vez se vuelve a enumerar
    return {"p": {w: int(round(max(0.0, min(1.0, v)) * 100)) for w, v in peaks.items()}, "r": refreshed}


async def get_state() -> dict | None:
    return await _run(_get_full_state)


async def set_volume(flow: str, pct: int):
    return await _run(_set_volume, FLOWS.get(flow, 0), int(pct))


async def step_volume(flow: str, delta: int):
    return await _run(_step_volume, FLOWS.get(flow, 0), int(delta))


async def toggle_mute(flow: str):
    return await _run(_toggle_mute, FLOWS.get(flow, 0))


async def set_default(dev_id: str):
    return await _run(_set_default_device, dev_id)


async def cycle(flow: str, favorites: list):
    """Pasa al siguiente dispositivo. Si config.json define favoritos, alterna solo entre esos."""
    st = await _run(_read_flow_state, FLOWS.get(flow, 0), True, False)
    if not st or not st.get("devices"):
        return
    devs = st["devices"]
    if favorites:
        only = [d for d in devs if d["id"] in favorites]
        if len(only) >= 2:
            devs = only
    cur = st.get("default")
    idx = next((i for i, d in enumerate(devs) if d["id"] == cur), -1)
    nxt = devs[(idx + 1) % len(devs)]["id"]
    await _run(_set_default_device, nxt)


async def get_sessions() -> list[dict]:
    res = await _run(_list_sessions)
    return res or []


async def get_levels(ids: list) -> dict:
    """Nivel de sonido (0..100) de cada programa pedido; {} si el proceso de audio no respondio."""
    res = await _run(_levels, list(ids))
    return (res or {}).get("p", {}) if isinstance(res, dict) else {}


async def set_app_volume(app_id: str, pct: int) -> list[dict]:
    res = await _run(_set_app_volume, app_id, int(pct))
    return res or []


async def toggle_app_mute(app_id: str) -> list[dict]:
    res = await _run(_toggle_app_mute, app_id)
    return res or []

async def get_app_output(app_id: str) -> dict:
    res = await _run(_get_app_output, app_id)
    return res or {"ok": False, "app": app_id, "devices": [], "default": "", "current": "", "running": False,
                   "err": "El proceso de audio no respondió."}


async def set_app_output(app_id: str, dev_id: str) -> dict:
    res = await _run(_set_app_output, app_id, dev_id)
    return res or {"ok": False, "app": app_id, "devices": [], "default": "", "current": "", "running": False,
                   "err": "El proceso de audio no respondió."}


async def debug_info() -> dict:
    return await _run(_audio_debug) or {"error": "el proceso de audio no respondió (mirá la consola)"}