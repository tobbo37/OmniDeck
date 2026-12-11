"""Abre el editor del OmniDeck en una ventana propia (sin navegador).

Requisitos (una sola vez):
    pip install pywebview        (ya está en requirements.txt)

Uso:
    python editor_window.py                      -> abre http://127.0.0.1:8000/editor
    python editor_window.py http://127.0.0.1:PUERTO/RUTA

El ícono de la ventana es omnideck.ico (en esta misma carpeta).

Cierre: con la X la ventana se cierra al instante. Si hay cambios sin guardar, la página muestra
"¿Guardar los cambios?" (Guardar y cerrar / Cerrar sin guardar / Cancelar).
"""
import os
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

import webview

HERE = Path(__file__).resolve().parent
ICON = HERE / "omnideck.ico"
TITLE = "OmniDeck · Editor"
APP_ID = "OmniDeck.Editor"
DEFAULT_URL = "http://127.0.0.1:8000/editor"
URL = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_URL

# Estado compartido con la página. Va en variables del módulo (no dentro de Api) para que pywebview
# no intente recorrer la ventana como si fuera parte de la API.
_state = {"dirty": False, "force": False, "asking": False}
_window = None


class Api:
    """Funciones que la página puede llamar (window.pywebview.api.*)."""

    def open_external(self, url):
        webbrowser.open(url)

    def set_dirty(self, value=False, *_):
        """La página avisa cada vez que cambia "hay cambios sin guardar"."""
        _state["dirty"] = bool(value)

    def cancel_close(self, *_):
        _state["asking"] = False

    def close_now(self, *_):
        """La página ya resolvió qué hacer (guardó o descartó): cerrar sin preguntar más."""
        _state["force"] = True
        # Respaldo: si por algún motivo la ventana no llega a cerrarse, el programa termina igual a los 2 s
        t = threading.Timer(2.0, lambda: os._exit(0))
        t.daemon = True
        t.start()
        if _window is not None:
            _window.destroy()


def wait_for_server(url, seconds=15):
    end = time.time() + seconds
    while time.time() < end:
        try:
            urllib.request.urlopen(url, timeout=1).close()
            return True
        except Exception:
            time.sleep(0.4)
    return False


def alert(text):
    """Aviso visible aunque se haya abierto sin consola (pythonw)."""
    print(text)
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, text, TITLE, 0x10)
        except Exception:
            pass


def set_taskbar_identity():
    """Sin esto, Windows agrupa la ventana bajo python.exe y en la barra de tareas se ve el ícono de Python."""
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass


def apply_window_icon():
    """Pone omnideck.ico en la barra de título y en la barra de tareas (Windows)."""
    if os.name != "nt" or not ICON.exists():
        return
    try:
        import ctypes
        user32 = ctypes.windll.user32
        hwnd = 0
        for _ in range(40):                         # la ventana tarda un instante en existir
            hwnd = user32.FindWindowW(None, TITLE)
            if hwnd:
                break
            time.sleep(0.1)
        if not hwnd:
            return
        LR_LOADFROMFILE, IMAGE_ICON, WM_SETICON = 0x10, 1, 0x80
        for kind, size in ((0, 16), (1, 32)):       # 0 = ICON_SMALL (título), 1 = ICON_BIG (barra de tareas / Alt+Tab)
            h = user32.LoadImageW(None, str(ICON), IMAGE_ICON, size, size, LR_LOADFROMFILE)
            if h:
                user32.SendMessageW(hwnd, WM_SETICON, kind, h)
    except Exception:
        pass


def _ask_in_page():
    """Hilo aparte: pide a la página que muestre "¿Guardar los cambios?". Nunca se llama desde el evento de
    cierre porque ahí la ventana está ocupada y esperar a la página la deja colgada ("no responde")."""
    try:
        _window.evaluate_js("window.__askClose && window.__askClose()")
    except Exception:
        # La página no contestó: pregunta con el cuadro nativo para no dejar la ventana imposible de cerrar
        ok = True
        try:
            ok = bool(_window.create_confirmation_dialog("Cambios sin guardar", "Tenés cambios sin guardar. ¿Cerrar igual?"))
        except Exception:
            pass
        if ok:
            _state["force"] = True
            _window.destroy()
        else:
            _state["asking"] = False
    # Si la página mostró la pregunta, "asking" se libera cuando la persona elige (cancel_close / close_now)


def on_closing():
    """Se ejecuta al apretar la X. Tiene que volver enseguida (sin esperar a la página)."""
    if _state["force"] or not _state["dirty"]:
        return True                                 # nada sin guardar: se cierra y listo
    if not _state["asking"]:
        _state["asking"] = True
        threading.Thread(target=_ask_in_page, daemon=True).start()
    return False                                    # se queda abierta hasta que la persona decida


def main():
    global _window
    if not wait_for_server(URL):
        alert(f"No pude conectar con {URL}.\n¿Está corriendo OmniDeck? Abrilo con abrir.bat o el acceso directo del escritorio.")
        sys.exit(1)

    set_taskbar_identity()
    _window = webview.create_window(
        TITLE,
        URL,
        js_api=Api(),
        width=1180,
        height=760,
        min_size=(860, 560),
    )
    _window.events.closing += on_closing
    _window.events.shown += apply_window_icon
    webview.start()


if __name__ == "__main__":
    main()
