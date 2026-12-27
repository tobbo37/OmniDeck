"""Integracion con OBS Studio por su servidor WebSocket integrado (OBS 28 o mas nuevo, sin instalar plugins).

En OBS: Herramientas > Configuracion del servidor WebSocket > Activar (puerto 4455 y, si querés, contraseña).
En OmniDeck (editor > Integraciones) se completa lo mismo. Desde ahi:
  - botones que cambian de escena, inician/paran la grabacion o la transmision, silencian una fuente o guardan la repeticion
  - el estado (escena actual, grabando, transmitiendo, fuentes silenciadas) se manda a los celulares: los botones se iluminan
Protocolo obs-websocket v5: https://github.com/obsproject/obs-websocket/blob/master/docs/generated/protocol.md"""
import asyncio
import base64
import hashlib
import json
import logging
import uuid

from .config_store import store
from .hub import hub

try:
    import websockets
except Exception:  # noqa: BLE001
    websockets = None

log = logging.getLogger("obs")

SUBSCRIBE = 4 | 8 | 64          # escenas | fuentes (entradas) | salidas (grabar/transmitir/repeticion)
RPC_VERSION = 1

state: dict = {"enabled": False, "connected": False, "error": "", "scene": "", "scenes": [], "inputs": [],
               "recording": False, "streaming": False, "replay": False, "muted": {}}
_ws = None
_pending: dict = {}
_last_pub = ""


def settings() -> dict:
    s = (store.data.get("settings") or {}).get("obs")
    s = s if isinstance(s, dict) else {}
    try:
        port = int(s.get("port") or 4455)
    except (TypeError, ValueError):
        port = 4455
    return {"enabled": bool(s.get("enabled")), "host": str(s.get("host") or "127.0.0.1").strip() or "127.0.0.1",
            "port": port, "password": str(s.get("password") or "")}


async def publish(force: bool = False) -> None:
    global _last_pub
    text = json.dumps(state, sort_keys=True)
    if force or text != _last_pub:
        _last_pub = text
        await hub.broadcast("obs", state)


def _reset() -> None:
    state.update(connected=False, scene="", scenes=[], inputs=[], recording=False, streaming=False, replay=False, muted={})


def _auth_string(password: str, salt: str, challenge: str) -> str:
    secret = base64.b64encode(hashlib.sha256((password + salt).encode()).digest()).decode()
    return base64.b64encode(hashlib.sha256((secret + challenge).encode()).digest()).decode()


async def request(rtype: str, data: dict | None = None, timeout: float = 4.0) -> dict:
    ws = _ws
    if ws is None:
        raise RuntimeError("OBS no está conectado (¿está abierto y con el servidor WebSocket activado?)")
    rid = uuid.uuid4().hex[:12]
    fut = asyncio.get_running_loop().create_future()
    _pending[rid] = fut
    try:
        await ws.send(json.dumps({"op": 6, "d": {"requestType": rtype, "requestId": rid, "requestData": data or {}}}))
        d = await asyncio.wait_for(fut, timeout)
    finally:
        _pending.pop(rid, None)
    st = d.get("requestStatus") or {}
    if not st.get("result"):
        raise RuntimeError(st.get("comment") or f"OBS rechazó {rtype}")
    return d.get("responseData") or {}


async def _initial_state() -> None:
    sc = await request("GetSceneList")
    state["scene"] = sc.get("currentProgramSceneName") or ""
    state["scenes"] = [s.get("sceneName", "") for s in reversed(sc.get("scenes") or [])]     # OBS las lista de abajo hacia arriba
    state["recording"] = bool((await request("GetRecordStatus")).get("outputActive"))
    state["streaming"] = bool((await request("GetStreamStatus")).get("outputActive"))
    try:
        state["replay"] = bool((await request("GetReplayBufferStatus")).get("outputActive"))
    except Exception:  # noqa: BLE001
        state["replay"] = False                  # la repeticion instantanea no esta activada en OBS
    inputs = [i.get("inputName", "") for i in (await request("GetInputList")).get("inputs") or []][:40]
    state["inputs"] = inputs
    muted = {}
    for name in inputs:
        try:
            muted[name] = bool((await request("GetInputMute", {"inputName": name})).get("inputMuted"))
        except Exception:  # noqa: BLE001
            pass                                  # esa fuente no tiene audio
    state["muted"] = muted


async def refresh() -> None:
    if _ws is not None:
        try:
            await _initial_state()
            await publish()
        except Exception as e:  # noqa: BLE001
            log.info("No se pudo actualizar el estado de OBS: %s", e)


async def _on_event(ev: dict) -> None:
    t, d = ev.get("eventType"), ev.get("eventData") or {}
    if t == "CurrentProgramSceneChanged":
        state["scene"] = d.get("sceneName") or ""
    elif t == "SceneListChanged":
        state["scenes"] = [s.get("sceneName", "") for s in reversed(d.get("scenes") or [])]
    elif t == "RecordStateChanged":
        state["recording"] = bool(d.get("outputActive"))
    elif t == "StreamStateChanged":
        state["streaming"] = bool(d.get("outputActive"))
    elif t == "ReplayBufferStateChanged":
        state["replay"] = bool(d.get("outputActive"))
    elif t == "InputMuteStateChanged":
        state["muted"][d.get("inputName", "")] = bool(d.get("inputMuted"))
    else:
        return
    await publish()


async def _reader(ws) -> None:
    try:
        async for raw in ws:
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            op, d = msg.get("op"), msg.get("d") or {}
            if op == 7:
                fut = _pending.get(d.get("requestId"))
                if fut and not fut.done():
                    fut.set_result(d)
            elif op == 5:
                try:
                    await _on_event(d)
                except Exception:  # noqa: BLE001
                    log.exception("Error en un evento de OBS")
    finally:
        for fut in list(_pending.values()):
            if not fut.done():
                fut.set_exception(RuntimeError("Se perdió la conexión con OBS"))


def _friendly(e: Exception) -> str:
    code = getattr(getattr(e, "rcvd", None), "code", None) or getattr(e, "code", None)
    if code == 4009:
        return "Contraseña de OBS incorrecta"
    if isinstance(e, (ConnectionRefusedError, OSError)) and not isinstance(e, asyncio.TimeoutError):
        return "No se pudo conectar con OBS: ¿está abierto y con el servidor WebSocket activado?"
    if isinstance(e, (asyncio.TimeoutError, TimeoutError)):
        return "OBS no respondió"
    return str(e) or type(e).__name__


async def _session(cfg: dict) -> None:
    global _ws
    uri = f"ws://{cfg['host']}:{cfg['port']}"
    async with websockets.connect(uri, subprotocols=["obswebsocket.json"], open_timeout=5, max_size=2 ** 22) as ws:
        hello = json.loads(await asyncio.wait_for(ws.recv(), 5))
        ident = {"rpcVersion": RPC_VERSION, "eventSubscriptions": SUBSCRIBE}
        auth = (hello.get("d") or {}).get("authentication")
        if auth:
            if not cfg["password"]:
                raise RuntimeError("OBS pide contraseña: completala en el editor (Integraciones → OBS)")
            ident["authentication"] = _auth_string(cfg["password"], auth.get("salt", ""), auth.get("challenge", ""))
        await ws.send(json.dumps({"op": 1, "d": ident}))
        ok = json.loads(await asyncio.wait_for(ws.recv(), 5))
        if ok.get("op") != 2:
            raise RuntimeError("OBS no aceptó la conexión")
        _ws = ws
        reader = asyncio.create_task(_reader(ws))
        try:
            await _initial_state()
            state.update(connected=True, error="")
            log.info("Conectado a OBS (%s)", uri)
            await publish()
            while not reader.done():
                await asyncio.sleep(2)
                if settings() != cfg:                # cambiaron host/puerto/contraseña: reconectar
                    return
        finally:
            _ws = None
            reader.cancel()
            _reset()


async def loop() -> None:
    delay = 3.0
    while True:
        cfg = settings()
        state["enabled"] = cfg["enabled"]
        if not cfg["enabled"] or websockets is None:
            err = "" if cfg["enabled"] is False else "Falta instalar 'websockets'"
            if state["connected"] or state["error"] != err:
                _reset()
                state["error"] = err
                await publish()
            await asyncio.sleep(3)
            continue
        try:
            await _session(cfg)
            delay = 3.0
            continue
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            msg = _friendly(e)
            if state["error"] != msg:
                log.info("OBS: %s", msg)
            _reset()
            state["error"] = msg
            await publish()
        await asyncio.sleep(delay)
        delay = min(delay * 1.6, 15.0)


async def run(action: dict) -> None:
    """Ejecuta un boton de tipo "obs". Si falla, avisa con un cartel en el celular."""
    cmd = action.get("cmd")
    try:
        if cmd == "scene":
            await request("SetCurrentProgramScene", {"sceneName": str(action.get("scene", ""))})
        elif cmd == "record_toggle":
            await request("ToggleRecord")
        elif cmd == "stream_toggle":
            await request("ToggleStream")
        elif cmd == "mute_toggle":
            await request("ToggleInputMute", {"inputName": str(action.get("input", ""))})
        elif cmd == "replay_save":
            await request("SaveReplayBuffer")
        elif cmd == "replay_toggle":
            await request("ToggleReplayBuffer")
        else:
            raise RuntimeError("Comando de OBS desconocido")
    except Exception as e:  # noqa: BLE001
        await hub.broadcast("toast", {"msg": "OBS: " + (str(e) or "falló la acción")}, cache=False)
