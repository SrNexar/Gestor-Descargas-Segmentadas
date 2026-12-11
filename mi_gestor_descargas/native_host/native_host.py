"""Native Messaging host: receives a download from Edge and launches the desktop app."""
import json
import os
import struct
import subprocess
import sys
import base64
from pathlib import Path

APP_NAME = "Mi Gestor de Descargas"

def read_message():
    raw_len = sys.stdin.buffer.read(4)
    if len(raw_len) != 4:
        return None
    length = struct.unpack("<I", raw_len)[0]
    if length > 1024 * 1024:
        raise ValueError("Mensaje demasiado grande")
    payload = sys.stdin.buffer.read(length)
    if len(payload) != length:
        raise ValueError("Mensaje incompleto")
    return json.loads(payload.decode("utf-8"))

def write_message(data):
    payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
    sys.stdout.buffer.write(struct.pack("<I", len(payload)))
    sys.stdout.buffer.write(payload)
    sys.stdout.buffer.flush()

def app_executable():
    """Devuelve el comando para abrir el gestor, o None si no se encuentra."""
    if getattr(sys, "frozen", False):
        # Conector compilado: buscar el gestor junto a él o en la carpeta dist del proyecto.
        base = Path(sys.executable).resolve().parent
        for candidate in (base / "MiGestorDescargas.exe", base / "dist" / "MiGestorDescargas.exe"):
            if candidate.exists():
                return [str(candidate)]
        return None
    # Modo desarrollo: el host se encuentra en el proyecto y Python está disponible.
    project = Path(__file__).resolve().parent.parent
    exe = project / "dist" / "MiGestorDescargas.exe"
    if exe.exists():
        return [str(exe)]
    return [sys.executable, str(project / "app.py")]


def choose_folder(initial=""):
    """Abre el selector de carpetas de Windows y devuelve la ruta ("" si se cancela)."""
    import tkinter as tk
    from tkinter import filedialog

    start = initial if initial and os.path.isdir(initial) else str(Path.home() / "Downloads")
    root = tk.Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)
        folder = filedialog.askdirectory(
            parent=root, title="Elegir carpeta de descarga", initialdir=start, mustexist=True
        )
    finally:
        root.destroy()
    return os.path.normpath(folder) if folder else ""


def main():
    try:
        data = read_message()
        action = data.get("action", "download") if isinstance(data, dict) else "download"
        if action == "ping":
            write_message({"ok": True})
            return
        if action == "choose_folder":
            write_message({"ok": True, "folder": choose_folder(str(data.get("initial", "")))})
            return
        if not isinstance(data, dict) or not str(data.get("url", "")).startswith(("http://", "https://")):
            write_message({"ok": False, "error": "URL no válida"})
            return
        encoded = base64.urlsafe_b64encode(json.dumps(data).encode("utf-8")).decode("ascii")
        command = app_executable()
        if not command:
            write_message({"ok": False, "error": "No se encontró MiGestorDescargas.exe junto al conector."})
            return
        flags = 0x00000008 | 0x00000200 if sys.platform == "win32" else 0  # DETACHED_PROCESS | NEW_PROCESS_GROUP
        subprocess.Popen(
            command + ["--browser-download", encoded],
            close_fds=True, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=flags
        )
        write_message({"ok": True})
    except Exception as exc:
        try:
            write_message({"ok": False, "error": str(exc)})
        except Exception:
            pass

if __name__ == "__main__":
    main()
