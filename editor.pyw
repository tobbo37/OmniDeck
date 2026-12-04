"""Editor de botones como ventana de programa (pywebview). Si no se puede, usa una ventana de Edge sin barras."""
import ctypes
import os
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
URL = "http://127.0.0.1:8000/editor"
TITLE = "StreamDeck - Editor"
ICON = os.path.join(HERE, "app.ico")

# pythonw no tiene consola: lo que se imprima va a un archivo de registro
os.makedirs(os.path.join(HERE, "logs"), exist_ok=True)
_log = open(os.path.join(HERE, "logs", "editor.log"), "a", encoding="utf-8", buffering=1)
sys.stdout = sys.stderr = _log

# Una sola ventana del editor a la vez + icono propio en la barra de tareas
try:
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("StreamDeck.Editor")
    _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "StreamDeckEditorWindow")
    if ctypes.windll.kernel32.GetLastError() == 183:  # ya estaba abierto
        hwnd = ctypes.windll.user32.FindWindowW(None, TITLE)
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 9)
            ctypes.windll.user32.SetForegroundWindow(hwnd)
        sys.exit(0)
except SystemExit:
    raise
except Exception:
    pass


def server_up() -> bool:
    try:
        urllib.request.urlopen("http://127.0.0.1:8000/api/config", timeout=2).read(1)
        return True
    except Exception:
        return False


def ensure_server() -> None:
    if server_up():
        return
    vbs = os.path.join(HERE, "iniciar-oculto.vbs")
    if os.path.exists(vbs):
        os.startfile(vbs)
    for _ in range(40):
        if server_up():
            return
        time.sleep(0.5)


def set_window_icon() -> None:
    """Pone el icono SD en la ventana (pywebview usa el de Python por defecto)."""
    try:
        user32 = ctypes.windll.user32
        for _ in range(40):
            hwnd = user32.FindWindowW(None, TITLE)
            if hwnd:
                break
            time.sleep(0.25)
        else:
            return
        for size, which in ((0, 1), (16, 0)):  # grande / chico
            h = user32.LoadImageW(None, ICON, 1, size, size, 0x10 | (0x40 if size == 0 else 0))
            if h:
                user32.SendMessageW(hwnd, 0x80, which, h)  # WM_SETICON
    except Exception as e:  # noqa: BLE001
        print("icono:", e)


def open_with_pywebview() -> bool:
    try:
        import webview
        webview.create_window(TITLE, URL, width=1120, height=800, min_size=(820, 560))
        webview.start(set_window_icon)
        return True
    except Exception as e:  # noqa: BLE001
        print("pywebview no disponible:", type(e).__name__, e)
        return False


def open_with_edge() -> None:
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if not base:
            continue
        exe = os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe")
        if os.path.exists(exe):
            subprocess.Popen([exe, f"--app={URL}", "--window-size=1120,800"])
            return
    os.startfile(URL)  # sin Edge: navegador normal


if __name__ == "__main__":
    ensure_server()
    if not open_with_pywebview():
        open_with_edge()
