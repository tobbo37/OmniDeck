"""Espectro de lo que suena en la PC (los "picos" tipo DJ del mixer).

Captura el audio de salida con WASAPI loopback (librería opcional: pip install PyAudioWPatch; numpy ya se usa),
lo pasa por una FFT y lo junta en BANDS barras (graves a la izquierda, agudos a la derecha).
Responde rapido: lee el audio en bloques chicos (HOP) y calcula la FFT en cada bloque.
Solo captura mientras algún celular tiene abierto el mixer (ver ping()). Sin PyAudioWPatch, available() es False
y el celular muestra una animación decorativa en lugar del espectro real.

Importante: captura la mezcla completa de la salida predeterminada, no una sola aplicación."""
import logging
import threading
import time

try:
    import numpy as np
except Exception:  # noqa: BLE001
    np = None

log = logging.getLogger("spectrum")

BANDS = 32
FMIN, FMAX = 40.0, 16000.0
FFT_N = 2048
HOP = 512                              # frames por bloque de captura (~11 ms a 48 kHz): menos retraso
DB_FLOOR, DB_TOP = -72.0, -14.0       # rango de decibeles que se dibuja de 0 a 100
KEEPALIVE_S = 6.0                      # sin avisos del celular durante este tiempo, se apaga la captura

_lock = threading.Lock()
_latest: list[int] = [0] * BANDS
_latest_ts = 0.0
_last_ping = 0.0
_thread: threading.Thread | None = None
_err = ""
_pa_ok: bool | None = None


def available() -> bool:
    global _pa_ok
    if np is None:
        return False
    if _pa_ok is None:
        try:
            import pyaudiowpatch  # noqa: F401
            _pa_ok = True
        except Exception:  # noqa: BLE001
            _pa_ok = False
    return _pa_ok


_plans: dict = {}


def _plan(rate: int):
    """Indices de las bandas, ventana y compensacion de agudos: se calculan una vez por frecuencia de muestreo."""
    p = _plans.get(rate)
    if p is None:
        freqs = np.fft.rfftfreq(FFT_N, 1.0 / rate)
        edges = np.geomspace(FMIN, min(FMAX, rate / 2.0 - 1), BANDS + 1)
        slices = []
        for i in range(BANDS):
            lo = int(np.searchsorted(freqs, edges[i], side="left"))
            hi = int(np.searchsorted(freqs, edges[i + 1], side="left"))
            if hi <= lo:                                    # banda mas fina que la resolucion: la bin mas cercana
                c = int(np.argmin(np.abs(freqs - (edges[i] + edges[i + 1]) / 2)))
                lo, hi = c, c + 1
            slices.append((lo, hi))
        # +3 dB por banda de octava hacia arriba: compensa la caida natural de la musica hacia agudos
        tilt = np.array([3.0 * (i / BANDS) * 4 for i in range(BANDS)], dtype=np.float64)
        p = (slices, tilt, np.hanning(FFT_N).astype(np.float32))
        _plans[rate] = p
    return p


def bands_from_samples(samples, rate: int) -> list[int]:
    """samples: mono float32 en [-1, 1] (se usan las ultimas FFT_N). Devuelve BANDS enteros 0..100."""
    slices, tilt, window = _plan(rate)
    x = np.asarray(samples, dtype=np.float32)
    if x.size < FFT_N:
        x = np.concatenate([np.zeros(FFT_N - x.size, dtype=np.float32), x])
    x = x[-FFT_N:] * window
    mag = np.abs(np.fft.rfft(x)) / (FFT_N / 4.0)          # una senoidal de amplitud 1 da ~1.0
    levels = np.array([mag[lo:hi].max() for lo, hi in slices], dtype=np.float64)
    db = 20.0 * np.log10(levels + 1e-9) + tilt
    vals = np.clip((db - DB_FLOOR) / (DB_TOP - DB_FLOOR), 0.0, 1.0) * 100.0
    return [int(round(v)) for v in vals]


def _capture_loop() -> None:
    global _err, _latest, _latest_ts
    import pyaudiowpatch as pa
    p = pa.PyAudio()
    stream = None
    try:
        wasapi = p.get_host_api_info_by_type(pa.paWASAPI)
        dev = p.get_device_info_by_index(wasapi["defaultOutputDevice"])
        if not dev.get("isLoopbackDevice"):
            for lb in p.get_loopback_device_info_generator():
                if dev["name"] in lb["name"]:
                    dev = lb
                    break
        rate = int(dev["defaultSampleRate"])
        ch = max(1, int(dev["maxInputChannels"]))
        ring = np.zeros(FFT_N, dtype=np.float32)

        def cb(in_data, frame_count, time_info, status):
            nonlocal ring
            global _latest, _latest_ts
            a = np.frombuffer(in_data, dtype=np.int16).astype(np.float32) / 32768.0
            if ch > 1:
                a = a[: (a.size // ch) * ch].reshape(-1, ch).mean(axis=1)
            ring = np.concatenate([ring, a])[-FFT_N:]
            b = bands_from_samples(ring, rate)
            with _lock:
                _latest, _latest_ts = b, time.monotonic()
            return (None, pa.paContinue)

        stream = p.open(format=pa.paInt16, channels=ch, rate=rate, frames_per_buffer=HOP, input=True,
                        input_device_index=dev["index"], stream_callback=cb)
        _err = ""
        log.info("Espectro: capturando %s (%d Hz, %d canales)", dev["name"], rate, ch)
        while time.monotonic() - _last_ping < KEEPALIVE_S:
            time.sleep(0.25)
    except Exception as e:  # noqa: BLE001
        _err = f"{type(e).__name__}: {e}"
        log.warning("Espectro no disponible: %s", _err)
    finally:
        try:
            if stream is not None:
                stream.stop_stream()
                stream.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            p.terminate()
        except Exception:  # noqa: BLE001
            pass
        with _lock:
            _latest[:] = [0] * BANDS


def ping() -> None:
    """El celular avisa que está mirando el espectro; arranca la captura si hacía falta."""
    global _last_ping, _thread
    _last_ping = time.monotonic()
    if not available():
        return
    if _thread is None or not _thread.is_alive():
        _thread = threading.Thread(target=_capture_loop, daemon=True, name="spectrum")
        _thread.start()


def active() -> bool:
    return time.monotonic() - _last_ping < KEEPALIVE_S


def read() -> dict:
    """Último espectro. Si la captura no recibe datos (silencio en WASAPI) las barras bajan a cero."""
    with _lock:
        fresh = time.monotonic() - _latest_ts < 0.25
        bands = list(_latest) if fresh else [0] * BANDS
    return {"b": bands, "live": available() and not _err, "err": _err}
