"""Todo lo que usa COM (pycaw/comtypes) corre en un PROCESO APARTE (comworker.py).

Por qué: pycaw/comtypes en algunos equipos terminan con "Windows fatal exception: access violation"
al liberar objetos COM, y eso tira abajo el proceso entero. Ni cambiar de hilo ni apagar el GC lo evitó.
Con un proceso aparte, si eso vuelve a pasar se cae solo el worker: el servidor sigue vivo, este módulo
lo detecta, lo reinicia y el dashboard sigue funcionando (el audio se recupera en ~1 segundo).

Protocolo: una línea JSON por pedido/respuesta por stdin/stdout del worker.
La API pública es run(fn, *args): igual que antes, devuelve un awaitable. Si el worker falla devuelve None."""
import asyncio
import atexit
import json
import logging
import os
import queue
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

log = logging.getLogger("comexec")

HERE = os.path.dirname(os.path.abspath(__file__))
WORKER = os.path.join(HERE, "comworker.py")
IS_WORKER = os.environ.get("SD_COM_WORKER") == "1"

if not IS_WORKER:
    print("[comexec] activo: el audio de Windows (COM) corre en un proceso aparte", file=sys.stderr, flush=True)


class _Client:
    """Habla con el worker. Se usa SIEMPRE desde un único hilo (ver _EXEC), así que no necesita locks."""

    def __init__(self) -> None:
        self.p: subprocess.Popen | None = None
        self.q: "queue.Queue[str | None]" = queue.Queue()
        self.n = 0
        self.last_spawn = 0.0
        self.timeout = 8.0          # segundos por pedido
        self.first_timeout = 20.0   # el primer pedido incluye arrancar Python e importar pycaw
        self.warned: set[str] = set()
        atexit.register(self.stop)

    def _warn(self, key: str, msg: str) -> None:
        if key not in self.warned:
            self.warned.add(key)
            log.warning(msg)

    def _spawn(self) -> bool:
        # Si acaba de caerse, no reiniciarlo en bucle: espera al menos 1 s entre arranques
        if time.monotonic() - self.last_spawn < 1.0:
            return False
        self.last_spawn = time.monotonic()
        env = dict(os.environ, SD_COM_WORKER="1", PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        try:
            p = subprocess.Popen(
                [sys.executable, "-u", WORKER], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=None,  # hereda la consola: ahí aparece el detalle si el worker se cae
                cwd=HERE, env=env, text=True, encoding="utf-8", bufsize=1,
                creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            )
        except Exception as e:
            log.warning("No se pudo iniciar el proceso de audio: %s", e)
            return False
        q: "queue.Queue[str | None]" = queue.Queue()

        def reader(proc=p, out=q) -> None:
            try:
                for line in proc.stdout:
                    out.put(line)
            except Exception:
                pass
            out.put(None)  # fin de la salida: el worker murió

        threading.Thread(target=reader, daemon=True, name="comreader").start()
        self.p, self.q = p, q
        return True

    def stop(self) -> None:
        p, self.p = self.p, None
        if p is None:
            return
        try:
            p.stdin.close()
        except Exception:
            pass
        try:
            p.wait(timeout=1.0)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass

    def call(self, mod: str, name: str, args: list):
        fresh = False
        if self.p is None or self.p.poll() is not None:
            self.stop()
            if not self._spawn():
                return None
            fresh = True
        self.n += 1
        rid = self.n
        try:
            self.p.stdin.write(json.dumps({"id": rid, "m": mod, "f": name, "a": args}) + "\n")
            self.p.stdin.flush()
        except Exception:
            self._warn("pipe", "El proceso de audio no responde; se reinicia")
            self.stop()
            return None

        deadline = time.monotonic() + (self.first_timeout if fresh else self.timeout)
        while True:
            try:
                line = self.q.get(timeout=max(0.01, deadline - time.monotonic()))
            except queue.Empty:
                self._warn("timeout", f"El proceso de audio tardó demasiado en {mod}.{name}; se reinicia")
                self.stop()
                return None
            if line is None:
                code = self.p.poll() if self.p else None
                log.warning("El proceso de audio se cayó (código %s) en %s.%s; se reinicia solo", code, mod, name)
                self.p = None
                return None
            try:
                msg = json.loads(line)
            except ValueError:
                continue  # ruido en stdout: se ignora
            if msg.get("id") != rid:
                continue
            if msg.get("bye"):          # renovación programada del worker: se cierra y el próximo pedido arranca otro
                res = msg.get("res") if msg.get("ok") else None
                self.stop()
                self.last_spawn = 0.0   # fue una salida planeada: sin espera para el próximo arranque
                return res
            if msg.get("ok"):
                return msg.get("res")
            self._warn(f"err:{mod}.{name}", f"Error en {mod}.{name}: {msg.get('err')}")
            return None


_client = _Client()
_EXEC = ThreadPoolExecutor(max_workers=1, thread_name_prefix="comclient")


def run(fn, *args):
    """Ejecuta fn(*args) en el proceso COM. Devuelve un awaitable (None si el worker falló).
    Los argumentos y el resultado deben poder pasar por JSON (tuplas -> listas, sets -> listas)."""
    mod = fn.__module__.rsplit(".", 1)[-1]
    return asyncio.get_running_loop().run_in_executor(_EXEC, _client.call, mod, fn.__name__, list(args))
