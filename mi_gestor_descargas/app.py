import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from pathlib import Path
import time
import os
import subprocess
import sys
import json
import base64

from downloader import DownloadTask, filename_from_url, get_remote_info, sanitize_filename

# Nombres de relleno que no deben usarse como nombre real del archivo.
PLACEHOLDER_NAMES = {"", "descarga", "descarga.bin"}
APP_VERSION = "1.3.1"


def format_bytes(value):
    value = float(value or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} TB"


def format_time(seconds):
    if seconds is None:
        return "Calculando..."
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min {seconds % 60} s"
    return f"{seconds // 3600} h {(seconds % 3600) // 60} min"


class DownloadApp:
    def __init__(self, root, browser_download=None):
        self.root = root
        self.root.title("Mi Gestor de Descargas")
        try:
            icon_path = Path(__file__).resolve().parent / "assets" / "gestor.ico"
            if icon_path.exists():
                self.root.iconbitmap(str(icon_path))
        except Exception:
            pass
        self.root.geometry("760x520")
        self.root.minsize(680, 470)
        self.events = queue.Queue()
        self.task = None
        self.destination = None
        self.busy = False
        self.paused = False
        self.last_event = None
        self.user_cancelled = False
        self.browser_download = browser_download or {}

        self._build_ui()
        if self.browser_download.get("url"):
            captured_url = self.browser_download.get("url", "")
            captured_name = sanitize_filename(self.browser_download.get("filename") or "")
            chosen_folder = (self.browser_download.get("folder") or "").strip()
            self.browser_folder = Path(chosen_folder) if chosen_folder else Path.home() / "Downloads"
            self.url_var.set(captured_url)
            if captured_name.lower() not in PLACEHOLDER_NAMES:
                self.path_var.set(str(self.browser_folder / captured_name))
                self.status_var.set("Enlace recibido desde Microsoft Edge. Preparando descarga...")
                self.root.after(700, self._start)
            else:
                # Edge aún no conocía el nombre: se consulta al servidor antes de empezar.
                self.path_var.set(str(self.browser_folder / sanitize_filename(filename_from_url(captured_url))))
                self.status_var.set("Enlace recibido desde Microsoft Edge. Obteniendo el nombre del archivo...")
                threading.Thread(
                    target=self._resolve_name,
                    args=(captured_url, self.browser_download.get("referrer", "")),
                    daemon=True,
                ).start()
        self.root.after(100, self._poll_events)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _resolve_name(self, url, referrer):
        try:
            headers = {"Referer": referrer} if referrer else None
            _, _, suggested = get_remote_info(url, headers)
        except Exception:
            suggested = filename_from_url(url)
        self.events.put(("name", suggested))

    def _build_ui(self):
        outer = ttk.Frame(self.root, padding=18)
        outer.pack(fill="both", expand=True)

        ttk.Label(
            outer,
            text=f"Mi Gestor de Descargas v{APP_VERSION}",
            font=("Segoe UI", 18, "bold"),
        ).pack(anchor="w")
        ttk.Label(
            outer,
            text="Descargas segmentadas, progreso en tiempo real y reanudación compatible.",
        ).pack(anchor="w", pady=(2, 16))

        ttk.Label(outer, text="URL del archivo").pack(anchor="w")
        self.url_var = tk.StringVar()
        self.url_entry = ttk.Entry(outer, textvariable=self.url_var)
        self.url_entry.pack(fill="x", pady=(4, 12))

        row = ttk.Frame(outer)
        row.pack(fill="x")
        ttk.Label(row, text="Guardar como").pack(side="left")
        self.path_var = tk.StringVar()
        self.path_entry = ttk.Entry(row, textvariable=self.path_var)
        self.path_entry.pack(side="left", fill="x", expand=True, padx=8)
        self.browse_btn = ttk.Button(row, text="Examinar...", command=self._browse)
        self.browse_btn.pack(side="right")

        controls = ttk.Frame(outer)
        controls.pack(fill="x", pady=14)
        ttk.Label(controls, text="Segmentos:").pack(side="left")
        self.parts_var = tk.StringVar(value="Auto")
        self.parts_combo = ttk.Combobox(
            controls, textvariable=self.parts_var, values=("Auto", "1", "2", "4", "8", "16"),
            width=5, state="readonly"
        )
        self.parts_combo.pack(side="left", padx=(6, 14))
        self.start_btn = ttk.Button(controls, text="Iniciar descarga", command=self._start)
        self.start_btn.pack(side="left")
        self.pause_btn = ttk.Button(controls, text="Pausar", command=self._pause, state="disabled")
        self.pause_btn.pack(side="left", padx=6)
        self.resume_btn = ttk.Button(controls, text="Reanudar", command=self._resume, state="disabled")
        self.resume_btn.pack(side="left")
        self.cancel_btn = ttk.Button(controls, text="Cancelar", command=self._cancel, state="disabled")
        self.cancel_btn.pack(side="left", padx=6)
        self.open_btn = ttk.Button(controls, text="Abrir carpeta", command=self._open_folder, state="disabled")
        self.open_btn.pack(side="right")

        ttk.Separator(outer).pack(fill="x", pady=(4, 14))
        self.status_var = tk.StringVar(value="Listo para descargar.")
        ttk.Label(outer, textvariable=self.status_var, font=("Segoe UI", 10, "bold")).pack(anchor="w")
        self.progress = ttk.Progressbar(outer, maximum=100, mode="determinate")
        self.progress.pack(fill="x", pady=10)

        stats = ttk.Frame(outer)
        stats.pack(fill="x")
        self.downloaded_var = tk.StringVar(value="Descargado: 0 B / —")
        self.speed_var = tk.StringVar(value="Velocidad: —")
        self.eta_var = tk.StringVar(value="Tiempo restante: —")
        self.parts_info_var = tk.StringVar(value="Segmentos: —")
        ttk.Label(stats, textvariable=self.downloaded_var).grid(row=0, column=0, sticky="w", padx=(0, 20), pady=3)
        ttk.Label(stats, textvariable=self.speed_var).grid(row=0, column=1, sticky="w", pady=3)
        ttk.Label(stats, textvariable=self.eta_var).grid(row=1, column=0, sticky="w", padx=(0, 20), pady=3)
        ttk.Label(stats, textvariable=self.parts_info_var).grid(row=1, column=1, sticky="w", pady=3)
        ttk.Label(stats, text="Nota: algunos servidores no permiten segmentación o reanudación.").grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(14, 0)
        )
        stats.columnconfigure(1, weight=1)

    def _browse(self):
        current = self.path_var.get().strip()
        initialdir = str(Path(current).parent) if current else str(Path.home() / "Downloads")
        initialfile = Path(current).name if current else ""
        filename = filedialog.asksaveasfilename(
            title="Guardar archivo como",
            initialdir=initialdir,
            initialfile=initialfile,
            defaultextension="",
        )
        if filename:
            self.path_var.set(filename)

    def _start(self):
        if self.busy:
            return
        url = self.url_var.get().strip()
        if not url.lower().startswith(("http://", "https://")):
            messagebox.showerror("URL inválida", "Pega una URL que comience con http:// o https://.")
            return
        destination = self.path_var.get().strip()
        if not destination:
            destination = str(Path.home() / "Downloads" / filename_from_url(url))
            self.path_var.set(destination)
        self.destination = Path(destination)
        if self.destination.exists():
            if not messagebox.askyesno("Confirmar", "El archivo ya existe. ¿Quieres reemplazarlo al finalizar?"):
                return
        selected = self.parts_var.get().strip()
        if selected.lower() == "auto":
            parts = None  # el motor decide según el peso del archivo
        else:
            try:
                parts = int(selected)
            except ValueError:
                parts = None

        self.busy = True
        self.paused = False
        self.user_cancelled = False
        self.parts_info_var.set("Segmentos: calculando...")
        self._set_running_controls()
        self.status_var.set("Conectando con el servidor...")
        self.progress["value"] = 0
        self.downloaded_var.set("Descargado: 0 B / calculando...")
        self.speed_var.set("Velocidad: calculando...")
        self.eta_var.set("Tiempo restante: calculando...")

        self.task = DownloadTask(
            url, self.destination, parts=parts,
            on_update=lambda data: self.events.put(("progress", data)),
            on_done=lambda ok, message: self.events.put(("done", ok, message)),
            on_info=lambda data: self.events.put(("info", data)),
            extra_headers={"Referer": self.browser_download.get("referrer", "")} if self.browser_download.get("referrer") else None,
        )
        self.task.start()

    def _set_running_controls(self):
        self.start_btn.configure(state="disabled")
        self.url_entry.configure(state="disabled")
        self.path_entry.configure(state="disabled")
        self.browse_btn.configure(state="disabled")
        self.parts_combo.configure(state="disabled")
        self.pause_btn.configure(state="normal")
        self.resume_btn.configure(state="disabled")
        self.cancel_btn.configure(state="normal")

    def _cancel(self):
        if not (self.task and self.busy):
            return
        if not messagebox.askyesno(
            "Cancelar descarga",
            "¿Seguro que quieres cancelar la descarga?\nSe eliminarán los archivos parciales."
        ):
            return
        if not (self.task and self.busy):  # terminó mientras se mostraba la pregunta
            return
        self.user_cancelled = True
        self.cancel_btn.configure(state="disabled")
        self.pause_btn.configure(state="disabled")
        self.resume_btn.configure(state="disabled")
        self.status_var.set("Cancelando...")
        self.task.cancel(discard=True)
        self.root.after(8000, self._cancel_watchdog)

    def _cancel_watchdog(self):
        # Si el disco o la red tardan en responder, que se note que la app sigue viva.
        if self.busy and self.user_cancelled:
            self.status_var.set("Cancelando... el disco o la red están tardando en responder.")

    def _pause(self):
        if self.task and self.busy and not self.paused:
            self.task.pause()
            self.paused = True
            self.pause_btn.configure(state="disabled")
            self.resume_btn.configure(state="normal")
            self.status_var.set("Pausando... se detendrá al terminar el bloque de red actual.")

    def _resume(self):
        if self.task and self.busy and self.paused:
            self.task.resume()
            self.paused = False
            self.pause_btn.configure(state="normal")
            self.resume_btn.configure(state="disabled")
            self.status_var.set("Descargando...")

    def _poll_events(self):
        try:
            while True:
                event = self.events.get_nowait()
                if event[0] == "progress":
                    data = event[1]
                    phase = data.get("phase", "downloading")
                    self.progress["value"] = data["percent"]
                    size_text = format_bytes(data["size"]) if data["size"] else "tamaño desconocido"

                    if phase == "merging":
                        merge_bytes = data.get("merge_bytes", 0)
                        merge_percent = data.get("merge_percent", data["percent"])
                        self.status_var.set(f"Uniendo segmentos: {merge_percent:.1f}%")
                        self.downloaded_var.set(
                            f"Unido: {format_bytes(merge_bytes)} / {size_text}  ({merge_percent:.1f}%)"
                        )
                        self.speed_var.set(f"Velocidad de unión: {format_bytes(data['speed'])}/s")
                        self.eta_var.set(f"Tiempo estimado de unión: {format_time(data['eta'])}")
                        # La pausa está pensada para la transferencia de red, no para la unión local.
                        self.pause_btn.configure(state="disabled")
                        self.resume_btn.configure(state="disabled")
                    elif phase == "completed":
                        self.progress["value"] = 100
                        self.status_var.set("Descarga completada.")
                        self.downloaded_var.set(f"Descargado: {size_text} / {size_text}  (100.0%)")
                        self.speed_var.set("Velocidad: —")
                        self.eta_var.set("Tiempo restante: 0 s")
                    else:
                        self.downloaded_var.set(
                            f"Descargado: {format_bytes(data['downloaded'])} / {size_text}  ({data['percent']:.1f}%)"
                        )
                        self.speed_var.set(f"Velocidad: {format_bytes(data['speed'])}/s")
                        self.eta_var.set(f"Tiempo restante: {format_time(data['eta'])}")
                        if self.busy and not self.paused:
                            self.status_var.set("Descargando...")
                        self.pause_btn.configure(state="normal" if self.busy and not self.paused else "disabled")
                        self.resume_btn.configure(state="normal" if self.busy and self.paused else "disabled")
                elif event[0] == "info":
                    data = event[1]
                    if self.busy and not self.paused and not self.user_cancelled:
                        self.status_var.set("Preparando la descarga...")
                    mode = "automático" if data.get("auto") else "manual"
                    if data["parts"] > 1:
                        self.parts_info_var.set(f"Segmentos: {data['parts']} ({mode})")
                    elif not data.get("ranges"):
                        self.parts_info_var.set("Segmentos: 1 (el servidor no permite segmentar)")
                    else:
                        self.parts_info_var.set(f"Segmentos: 1 ({mode})")
                elif event[0] == "name":
                    if not self.busy:
                        name = sanitize_filename(event[1]) or "descarga.bin"
                        self.path_var.set(str(self.browser_folder / name))
                        self.root.after(300, self._start)
                elif event[0] == "done":
                    ok, message = event[1], event[2]
                    self.busy = False
                    self.paused = False
                    self.start_btn.configure(state="normal")
                    self.url_entry.configure(state="normal")
                    self.path_entry.configure(state="normal")
                    self.browse_btn.configure(state="normal")
                    self.parts_combo.configure(state="readonly")
                    self.pause_btn.configure(state="disabled")
                    self.resume_btn.configure(state="disabled")
                    self.cancel_btn.configure(state="disabled")
                    if not ok and self.user_cancelled:
                        self.progress["value"] = 0
                        self.status_var.set("Descarga cancelada.")
                        self.downloaded_var.set("Descargado: 0 B / —")
                        self.speed_var.set("Velocidad: —")
                        self.eta_var.set("Tiempo restante: —")
                        self.parts_info_var.set("Segmentos: —")
                    elif ok:
                        self.progress["value"] = 100
                        self.status_var.set("Descarga completada.")
                        self.open_btn.configure(state="normal")
                        messagebox.showinfo("Descarga completada", message)
                    else:
                        self.status_var.set("Descarga detenida o con error.")
                        messagebox.showerror("Descarga", message)
        except queue.Empty:
            pass
        self.root.after(100, self._poll_events)

    def _open_folder(self):
        if not self.destination:
            return
        folder = str(self.destination.parent)
        try:
            if sys.platform == "win32":
                os.startfile(folder)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", folder])
            else:
                subprocess.Popen(["xdg-open", folder])
        except Exception as exc:
            messagebox.showerror("Error", str(exc))

    def _on_close(self):
        if self.busy:
            if not messagebox.askyesno(
                "Salir",
                "Hay una descarga activa. Si sales, se detendrá y conservará los segmentos parciales. ¿Salir?"
            ):
                return
            self.task.cancel()
        self.root.destroy()


if __name__ == "__main__":
    browser_download = None
    if "--browser-download" in sys.argv:
        try:
            raw = sys.argv[sys.argv.index("--browser-download") + 1]
            browser_download = json.loads(base64.urlsafe_b64decode(raw.encode("ascii")).decode("utf-8"))
        except Exception:
            browser_download = None
    root = tk.Tk()
    app = DownloadApp(root, browser_download=browser_download)
    root.mainloop()
