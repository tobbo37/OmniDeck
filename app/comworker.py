"""Proceso de trabajo para COM (lo inicia comexec.py; no se ejecuta a mano).

Lee pedidos JSON por stdin, ejecuta la función pedida de audio.py / media.py y responde por stdout.
Si por un bug de pycaw/comtypes este proceso muere ("access violation"), el servidor principal
lo detecta y lo vuelve a iniciar. faulthandler deja en la consola el detalle del cuelgue."""
import faulthandler
import json
import os
import sys

os.environ["SD_COM_WORKER"] = "1"
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# stdout queda reservado para el protocolo; cualquier print suelto de una librería va a stderr
_OUT = sys.stdout
sys.stdout = sys.stderr
faulthandler.enable()

RECYCLE_AFTER = int(os.environ.get("SD_COM_RECYCLE", "1500"))   # pedidos antes de renovar el proceso


def _disable_com_release() -> None:
    """El cuelgue ("access violation") ocurre en comtypes, en __del__ -> Release(), cuando el recolector de
    basura libera un objeto COM. Se desactiva ese Release automático: los objetos COM de una pasada quedan
    sin liberar (unos pocos bytes) y el proceso se renueva solo cada RECYCLE_AFTER pedidos, así que no se
    acumula nada. Con SD_COM_KEEP_RELEASE=1 se deja el comportamiento original."""
    if os.environ.get("SD_COM_KEEP_RELEASE") == "1":
        return
    try:
        import comtypes
        cls = getattr(comtypes, "_compointer_base", None)
        if cls is None:
            from comtypes._post_coinit import unknwn
            cls = unknwn._compointer_base
        cls.__del__ = lambda self: None
        print("[comworker] Release automático de COM desactivado; el proceso se renueva cada %d pedidos" % RECYCLE_AFTER,
              file=sys.stderr, flush=True)
    except Exception as e:  # noqa: BLE001
        print("[comworker] no se pudo desactivar el Release de COM: %s: %s" % (type(e).__name__, e),
              file=sys.stderr, flush=True)


try:
    import comtypes
    comtypes.CoInitialize()
    _disable_com_release()
except Exception:
    pass

import audio  # noqa: E402
import media  # noqa: E402


def selftest_echo(x):
    """Prueba de ida y vuelta (la usa la verificación)."""
    return x


def selftest_crash():
    """Simula la muerte repentina del proceso (solo para pruebas)."""
    os._exit(3)


def selftest_sleep(seconds):
    import time
    time.sleep(float(seconds))
    return "ok"


MODS = {"audio": audio, "media": media, "comworker": sys.modules[__name__]}


def main() -> None:
    served = 0
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        rid = None
        weight = 1
        try:
            req = json.loads(line)
            rid = req.get("id")
            fn = getattr(MODS[req["m"]], req["f"])
            res = fn(*req.get("a", []))
            if req["f"] == "_levels" and not (isinstance(res, dict) and res.get("r")):
                weight = 0      # solo lee medidores ya guardados: no acumula objetos COM, no cuenta para renovar el proceso
            out = {"id": rid, "ok": True, "res": res}
            text = json.dumps(out, ensure_ascii=False,
                              default=lambda o: sorted(o) if isinstance(o, (set, frozenset)) else str(o))
        except Exception as e:  # noqa: BLE001
            text = json.dumps({"id": rid, "ok": False, "err": f"{type(e).__name__}: {e}"}, ensure_ascii=False)
        served += weight
        if served >= RECYCLE_AFTER:
            # Renovación programada: avisa en la respuesta y sale limpio; el servidor arranca uno nuevo.
            if text.endswith("}"):
                text = text[:-1] + ',"bye":true}'
            _OUT.write(text + "\n")
            _OUT.flush()
            os._exit(0)
        _OUT.write(text + "\n")
        _OUT.flush()


if __name__ == "__main__":
    main()
