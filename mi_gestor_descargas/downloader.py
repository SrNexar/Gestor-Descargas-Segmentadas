import json
import os
import re
import shutil
import threading
import time
from email.message import Message
from pathlib import Path
from urllib.parse import urlparse, unquote

import requests

CHUNK_SIZE = 256 * 1024
TIMEOUT = (15, 30)
MIN_STEAL = 1024 * 1024      # una conexión libre solo "roba" si quedan al menos 2 MB por bajar
STATE_VERSION = 3
HEADERS = {"Accept-Encoding": "identity", "User-Agent": "MiGestorDescargas/1.0"}


class DownloadError(Exception):
    pass


def filename_from_url(url):
    name = Path(unquote(urlparse(url).path)).name
    return name or "descarga.bin"


def sanitize_filename(name):
    """Quita caracteres no válidos en Windows y evita rutas dentro del nombre."""
    name = Path(str(name or "").replace("\\", "/")).name
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip().rstrip(". ")
    return name[:150]


def auto_parts(size):
    """Elige cuántos segmentos usar según el peso del archivo (en bytes).

    El máximo automático es 8: con el reparto dinámico las conexiones libres ayudan a las lentas,
    y muchas conexiones simultáneas suelen ser penalizadas por los servidores.
    """
    mb = 1024 * 1024
    if size <= 0 or size < 2 * mb:
        return 1
    if size < 20 * mb:
        return 2
    if size < 100 * mb:
        return 4
    return 8


def _fmt_bytes(value):
    value = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{int(value)} B" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


class _Chunk:
    """Rango [start, end] del archivo; pos es el siguiente byte por descargar."""
    __slots__ = ("start", "end", "path", "pos", "lock", "busy", "giveups", "dead")

    def __init__(self, start, end, path, pos=None):
        self.start = start
        self.end = end
        self.path = path          # cada trozo se guarda en su propio archivo
        self.pos = start if pos is None else pos
        self.lock = threading.Lock()
        self.busy = False
        self.giveups = 0
        self.dead = False


def filename_from_disposition(header):
    """Lee el nombre de Content-Disposition (admite filename y filename*)."""
    if not header:
        return ""
    try:
        msg = Message()
        msg["content-disposition"] = header
        return msg.get_filename() or ""
    except Exception:
        return ""


def _best_name(disposition, final_url, original_url):
    name = sanitize_filename(filename_from_disposition(disposition))
    if name:
        return name
    for candidate in (filename_from_url(final_url or ""), filename_from_url(original_url)):
        candidate = sanitize_filename(candidate)
        if candidate and Path(candidate).suffix:
            return candidate
    return sanitize_filename(filename_from_url(final_url or original_url)) or "descarga.bin"


def get_remote_info(url, extra_headers=None):
    """Devuelve (tamaño, acepta_ranges, nombre_sugerido)."""
    size = 0
    ranges = False
    suggested = filename_from_url(url)
    request_headers = {**HEADERS, **(extra_headers or {})}

    try:
        with requests.head(
            url, allow_redirects=True, headers=request_headers, timeout=TIMEOUT
        ) as response:
            if response.ok:
                size = int(response.headers.get("Content-Length", "0") or 0)
                ranges = response.headers.get("Accept-Ranges", "").lower() == "bytes"
                suggested = _best_name(
                    response.headers.get("Content-Disposition", ""), response.url, url
                )
    except requests.RequestException:
        pass

    # Algunos servidores no responden bien a HEAD; probar una petición de un byte.
    if not ranges or size <= 0:
        try:
            with requests.get(
                url,
                headers={**request_headers, "Range": "bytes=0-0"},
                stream=True,
                allow_redirects=True,
                timeout=TIMEOUT,
            ) as response:
                if response.ok and response.headers.get("Content-Disposition"):
                    suggested = _best_name(
                        response.headers.get("Content-Disposition", ""), response.url, url
                    )
                if response.status_code == 206:
                    ranges = True
                    content_range = response.headers.get("Content-Range", "")
                    if "/" in content_range:
                        total = content_range.rsplit("/", 1)[1]
                        if total.isdigit():
                            size = int(total)
                elif response.status_code == 200 and size <= 0:
                    size = int(response.headers.get("Content-Length", "0") or 0)
        except requests.RequestException:
            pass

    return size, ranges, suggested


class DownloadTask:
    """Descarga con segmentos reanudables durante la sesión actual."""

    def __init__(self, url, destination, parts=8, on_update=None, on_done=None,
                 extra_headers=None, on_info=None):
        self.url = url
        self.extra_headers = dict(extra_headers or {})
        self.destination = Path(destination)
        # parts=None o "auto": los segmentos se eligen según el peso del archivo.
        self.auto_parts = parts is None or str(parts).lower() == "auto"
        self.parts = 8 if self.auto_parts else max(1, min(int(parts), 16))
        self.on_update = on_update or (lambda data: None)
        self.on_done = on_done or (lambda ok, message: None)
        self.on_info = on_info or (lambda data: None)
        self.discard = False  # True cuando el usuario cancela y quiere borrar lo parcial

        self.pause_event = threading.Event()
        self.pause_event.set()  # set = puede descargar
        self.cancel_event = threading.Event()
        self._lock = threading.Lock()
        self._bytes_downloaded = 0
        self._started = 0
        self._last_update = 0.0
        self._last_bytes = 0
        self._speed = 0.0
        self._size = 0
        self._threads = []
        self._error_lock = threading.Lock()
        self._errors = []

        self.meta_path = Path(str(self.destination) + ".download.json")
        self.work_dir = Path(str(self.destination) + ".parts")      # carpeta con los trozos
        self._chunks = []
        self._chunks_lock = threading.Lock()
        self._count_lock = threading.Lock()
        self._written = 0
        self._last_emit = 0.0
        self._saver_stop = threading.Event()

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def pause(self):
        self.pause_event.clear()

    def resume(self):
        self.pause_event.set()

    def cancel(self, discard=False):
        """Detiene la descarga. Con discard=True también borra los archivos parciales."""
        self.discard = bool(discard)
        self.cancel_event.set()
        self.pause_event.set()

    def _discard_files(self):
        """Espera a los hilos y elimina segmentos y temporales de esta descarga."""
        deadline = time.monotonic() + 5
        for t in list(self._threads):
            t.join(max(0.0, deadline - time.monotonic()))
        for _ in range(4):
            shutil.rmtree(self.work_dir, ignore_errors=True)
            if not self.work_dir.exists():
                break
            time.sleep(0.5)
        for path in (
            Path(str(self.destination) + ".part"),
            Path(str(self.destination) + ".assembling"),
            Path(str(self.meta_path) + ".tmp"),
            self.meta_path,
        ):
            try:
                path.unlink()
            except OSError:
                pass

    def _layout_matches(self, size, count):
        try:
            data = json.loads(self.meta_path.read_text(encoding="utf-8"))
            return data.get("size") == size and data.get("parts") == count
        except (OSError, ValueError):
            return False

    def _write_meta(self, size, count):
        try:
            self.meta_path.write_text(
                json.dumps({"size": size, "parts": count}), encoding="utf-8"
            )
        except OSError:
            pass

    def _wait_if_paused(self):
        while not self.cancel_event.is_set() and not self.pause_event.wait(0.2):
            pass
        if self.cancel_event.is_set():
            raise DownloadError("Descarga cancelada.")

    def _emit_progress(self, current_bytes):
        now = time.monotonic()
        with self._lock:
            self._bytes_downloaded = current_bytes
            elapsed = now - self._started
            if now - self._last_update >= 0.5:
                delta = current_bytes - self._last_bytes
                dt = now - self._last_update
                self._speed = max(0.0, delta / dt) if dt > 0 else 0.0
                self._last_update = now
                self._last_bytes = current_bytes
            speed = self._speed
        remaining = max(0, self._size - current_bytes)
        eta = remaining / speed if speed > 0 else None
        percent = (current_bytes / self._size * 100) if self._size else 0
        self.on_update({
            "phase": "downloading",
            "downloaded": current_bytes,
            "size": self._size,
            "percent": min(100.0, percent),
            "speed": speed,
            "eta": eta,
        })

    def _run(self):
        try:
            self.destination.parent.mkdir(parents=True, exist_ok=True)
            self._started = time.monotonic()
            self._last_update = self._started
            # La consulta se hace en otro hilo para poder cancelar mientras "conecta".
            probe = {}

            def _probe():
                try:
                    probe["info"] = get_remote_info(self.url, self.extra_headers)
                except Exception as exc:
                    probe["error"] = exc

            prober = threading.Thread(target=_probe, daemon=True)
            prober.start()
            while prober.is_alive():
                if self.cancel_event.is_set():
                    raise DownloadError("Descarga cancelada.")
                prober.join(0.1)
            if "error" in probe:
                raise probe["error"]
            size, supports_ranges, suggested = probe["info"]
            self._size = size

            if self.cancel_event.is_set():
                raise DownloadError("Descarga cancelada.")

            if self.auto_parts:
                self.parts = auto_parts(size)
            # Si quedó una descarga de la versión 1.2 a medias, se termina con su mismo método.
            legacy_parts = self._legacy_parts(size) if size > 0 else None
            if legacy_parts:
                self.parts = legacy_parts
            # Con soporte de rangos siempre se usa el motor con reintentos y reanudación,
            # aunque sea con una sola conexión. La descarga simple queda para servidores sin rangos.
            segmented = size > 0 and supports_ranges
            self.on_info({
                "size": size,
                "ranges": supports_ranges,
                "suggested": suggested,
                "auto": self.auto_parts,
                "parts": self.parts if segmented else 1,
            })

            if segmented:
                if legacy_parts:
                    self._download_segmented(size)
                else:
                    self._download_dynamic(size)
            else:
                self._download_single(size, supports_ranges)

            if self.cancel_event.is_set():
                raise DownloadError("Descarga cancelada.")

            # Combinar segmentos solo después de completar todos.
            if self.work_dir.exists():
                self.work_dir.rmdir() if not any(self.work_dir.iterdir()) else None
            self.on_update({
                "phase": "completed",
                "downloaded": self._size,
                "size": self._size,
                "percent": 100.0,
                "speed": 0.0,
                "eta": 0,
            })
            try:
                self.meta_path.unlink()
            except OSError:
                pass
            self.on_done(True, f"Descarga completada: {self.destination}")
        except Exception as exc:
            message = str(exc)
            if self.cancel_event.is_set() and self.discard:
                self._discard_files()
                message = "Descarga cancelada. Se eliminaron los archivos parciales."
            self.on_done(False, message)

    def _download_segmented(self, size):
        count = min(self.parts, max(1, size))
        # Si quedaron segmentos de otra descarga con distinta división, no se pueden reutilizar.
        if self.work_dir.exists() and not self._layout_matches(size, count):
            shutil.rmtree(self.work_dir, ignore_errors=True)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self._write_meta(size, count)
        segment_size = (size + count - 1) // count
        segments = []
        total_existing = 0

        for index in range(count):
            start = index * segment_size
            end = min(size - 1, start + segment_size - 1)
            if start > end:
                continue
            path = self.work_dir / f"segment_{index:02d}.part"
            existing = path.stat().st_size if path.exists() else 0
            expected = end - start + 1
            if existing > expected:
                path.unlink()
                existing = 0
            total_existing += existing
            segments.append((index, start, end, path, existing))

        self._emit_progress(total_existing)
        errors = []
        err_lock = threading.Lock()

        def worker(index, start, end, path, existing):
            expected = end - start + 1
            written = existing
            tries = 0
            while written < expected and not self.cancel_event.is_set():
                self._wait_if_paused()
                headers = {**HEADERS, **self.extra_headers, "Range": f"bytes={start + written}-{end}"}
                try:
                    with requests.get(
                        self.url, headers=headers, stream=True,
                        allow_redirects=True, timeout=TIMEOUT
                    ) as response:
                        if response.status_code != 206:
                            raise DownloadError(
                                f"El servidor dejó de aceptar rangos (HTTP {response.status_code})."
                            )
                        content_range = response.headers.get("Content-Range", "")
                        if not content_range.startswith(f"bytes {start + written}-"):
                            raise DownloadError("El servidor devolvió un segmento inesperado.")
                        with open(path, "ab") as output:
                            for chunk in response.iter_content(CHUNK_SIZE):
                                if self.cancel_event.is_set():
                                    break
                                self._wait_if_paused()
                                if chunk:
                                    output.write(chunk)
                                    written += len(chunk)
                                    self._emit_progress(
                                        sum(
                                            (p.stat().st_size if p.exists() else 0)
                                            for _, _, _, p, _ in segments
                                        )
                                    )
                    if written < expected:
                        tries += 1
                        if tries >= 4:
                            raise DownloadError(f"Segmento {index + 1}: conexión interrumpida.")
                        time.sleep(0.5 * tries)
                except (requests.RequestException, OSError, DownloadError) as exc:
                    if self.cancel_event.is_set():
                        return
                    tries += 1
                    if tries >= 4:
                        with err_lock:
                            errors.append(str(exc))
                        return
                    time.sleep(0.5 * tries)

        for args in segments:
            t = threading.Thread(target=worker, args=args, daemon=True)
            t.start()
            self._threads.append(t)

        for t in self._threads:
            while t.is_alive():
                t.join(0.2)
                if self.cancel_event.is_set():
                    break

        if self.cancel_event.is_set():
            raise DownloadError("Descarga cancelada. Los segmentos se conservaron.")
        if errors:
            raise DownloadError("No se completó la descarga: " + "; ".join(errors))

        self._assemble(
            [(str(index + 1), path, end - start + 1) for index, start, end, path, _ in segments], size
        )
        for _, _, _, path, _ in segments:
            try:
                path.unlink()
            except OSError:
                pass
        try:
            self.work_dir.rmdir()
        except OSError:
            pass

    def _assemble(self, items, size):
        """Une los trozos en orden dentro de un archivo temporal y lo renombra al final."""
        # Verificar tamaños y unir en orden. Esta fase tiene su propio progreso.
        temporary = Path(str(self.destination) + ".assembling")
        merged_bytes = 0
        merge_started = time.monotonic()
        last_report = merge_started
        last_report_bytes = 0
        self.on_update({
            "phase": "merging",
            "downloaded": size,
            "size": size,
            "percent": 0.0,
            "merge_bytes": 0,
            "merge_percent": 0.0,
            "speed": 0.0,
            "eta": None,
        })
        with open(temporary, "wb") as output:
            for label, path, expected in items:
                if not path.exists() or path.stat().st_size != expected:
                    raise DownloadError(f"El segmento {label} está incompleto.")
                with open(path, "rb") as part_file:
                    while True:
                        if self.cancel_event.is_set():
                            raise DownloadError("Unión cancelada. Se conservó el archivo temporal de unión.")
                        chunk = part_file.read(1024 * 1024)
                        if not chunk:
                            break
                        output.write(chunk)
                        merged_bytes += len(chunk)
                        now = time.monotonic()
                        # Actualizar con frecuencia suficiente sin saturar la interfaz.
                        if now - last_report >= 0.15 or merged_bytes == size:
                            interval = max(now - last_report, 0.001)
                            merge_speed = (merged_bytes - last_report_bytes) / interval
                            remaining = max(0, size - merged_bytes)
                            merge_eta = remaining / merge_speed if merge_speed > 0 else None
                            merge_percent = merged_bytes / size * 100 if size else 100.0
                            self.on_update({
                                "phase": "merging",
                                "downloaded": size,
                                "size": size,
                                "percent": merge_percent,
                                "merge_bytes": merged_bytes,
                                "merge_percent": merge_percent,
                                "speed": merge_speed,
                                "eta": merge_eta,
                            })
                            last_report = now
                            last_report_bytes = merged_bytes
        if temporary.stat().st_size != size:
            raise DownloadError("El tamaño final no coincide con el tamaño esperado.")
        os.replace(temporary, self.destination)

    # ------------------------------------------------------------------
    # Segmentos dinámicos: cada trozo se guarda en su propio archivo (como en la versión 1.2, que es
    # lo que mejor funciona en discos USB) y cuando una conexión termina toma la mitad pendiente del
    # trozo más lento. Al final los trozos se unen en orden.
    # ------------------------------------------------------------------
    def _chunk_path(self, start):
        return self.work_dir / f"chunk_{start:013d}.part"

    def _legacy_parts(self, size):
        """Número de partes de una descarga de la versión 1.2 que se puede reanudar, o None."""
        if not self.work_dir.exists():
            return None
        try:
            data = json.loads(self.meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        try:
            if isinstance(data, dict):
                if data.get("version") == STATE_VERSION:
                    return None  # progreso del motor actual: se reanuda con _load_chunks
                parts = data.get("parts")
                if (data.get("size") == size and isinstance(parts, int)
                        and 1 < parts <= 16 and any(self.work_dir.iterdir())):
                    return parts
        except OSError:
            pass
        shutil.rmtree(self.work_dir, ignore_errors=True)  # restos que no se pueden reutilizar
        return None

    def _load_chunks(self, size):
        """Lee el progreso guardado y lo ajusta a lo que realmente hay en disco."""
        try:
            data = json.loads(self.meta_path.read_text(encoding="utf-8"))
            if data.get("version") != STATE_VERSION or data.get("size") != size:
                return None
            expected = 0
            chunks = []
            for start, end, pos in sorted(data["chunks"], key=lambda c: c[0]):
                if start != expected or end < start or not (start <= pos <= end + 1):
                    return None
                path = self._chunk_path(start)
                on_disk = path.stat().st_size if path.exists() else 0
                pos = min(pos, start + on_disk)
                if on_disk != pos - start:
                    with open(path, "r+b") as handle:
                        handle.truncate(pos - start)
                chunks.append(_Chunk(start, end, path, pos))
                expected = end + 1
            if expected != size or not chunks:
                return None
            keep = {c.path.name for c in chunks}
            for leftover in self.work_dir.iterdir():
                if leftover.name not in keep:
                    try:
                        leftover.unlink()
                    except OSError:
                        pass
            return chunks
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None

    def _save_state(self, size, sync=True):
        """Guarda el progreso. Con sync=True primero se fuerza a disco lo ya escrito, así lo guardado
        nunca promete más bytes de los que existen. Solo lo usa el hilo guardián, nunca las descargas."""
        with self._chunks_lock:
            snapshot = [(c.start, c.end, c.pos, c.path) for c in self._chunks]
        if sync:
            for start, _end, pos, path in snapshot:
                if pos > start:
                    try:
                        with open(path, "r+b") as handle:
                            os.fsync(handle.fileno())
                    except OSError:
                        pass
        tmp = Path(str(self.meta_path) + ".tmp")
        try:
            tmp.write_text(
                json.dumps({
                    "version": STATE_VERSION, "size": size,
                    "chunks": [[start, end, pos] for start, end, pos, _ in snapshot],
                }),
                encoding="utf-8",
            )
            os.replace(tmp, self.meta_path)
        except OSError:
            pass

    def _state_saver(self, size):
        while not self._saver_stop.wait(2.0):
            self._save_state(size)

    def _acquire_chunk(self):
        """Devuelve un trozo para descargar: uno libre o la mitad pendiente del más lento."""
        with self._chunks_lock:
            for chunk in self._chunks:
                if not chunk.busy and not chunk.dead and chunk.pos <= chunk.end:
                    chunk.busy = True
                    return chunk
            busy = [c for c in self._chunks if c.busy and not c.dead]
            for victim in sorted(busy, key=lambda c: c.end - c.pos, reverse=True):
                with victim.lock:
                    remaining = victim.end - victim.pos + 1
                    if remaining < 2 * MIN_STEAL:
                        break  # los demás tienen aún menos pendiente
                    middle = victim.pos + remaining // 2
                    stolen = _Chunk(middle, victim.end, self._chunk_path(middle))
                    victim.end = middle - 1
                try:
                    stolen.path.unlink()  # por si quedó un resto con ese nombre
                except OSError:
                    pass
                stolen.busy = True
                self._chunks.append(stolen)
                return stolen
        return None

    def _count(self, amount):
        with self._count_lock:
            self._written += amount
            total = self._written
        now = time.monotonic()
        if now - self._last_emit >= 0.1:
            self._last_emit = now
            self._emit_progress(total)

    @staticmethod
    def _write_all(handle, data):
        view = memoryview(data)
        while view:
            written = handle.write(view)
            view = view[written:]

    def _give_up(self, chunk, message):
        with self._chunks_lock:
            chunk.giveups += 1
            chunk.dead = chunk.giveups >= 3
            self._errors.append(message)

    def _fetch_chunk(self, chunk):
        tries = 0
        try:
            out = open(chunk.path, "ab", buffering=0)
        except OSError as exc:
            self._give_up(chunk, str(exc))
            return
        with out:
            while not self.cancel_event.is_set() and chunk.pos <= chunk.end:
                before = chunk.pos
                try:
                    self._wait_if_paused()
                    before = chunk.pos
                    expected_size = chunk.pos - chunk.start
                    if os.fstat(out.fileno()).st_size != expected_size:
                        out.truncate(expected_size)  # sobra algo de un intento anterior
                    headers = {**HEADERS, **self.extra_headers, "Range": f"bytes={before}-{chunk.end}"}
                    with requests.get(
                        self.url, headers=headers, stream=True,
                        allow_redirects=True, timeout=TIMEOUT
                    ) as response:
                        if response.status_code != 206:
                            raise DownloadError(
                                f"El servidor dejó de aceptar rangos (HTTP {response.status_code})."
                            )
                        content_range = response.headers.get("Content-Range", "")
                        if not content_range.startswith(f"bytes {before}-"):
                            raise DownloadError("El servidor devolvió un segmento inesperado.")
                        for block in response.iter_content(CHUNK_SIZE):
                            if self.cancel_event.is_set():
                                return
                            self._wait_if_paused()
                            if not block:
                                continue
                            with chunk.lock:
                                # chunk.end puede haber bajado si otra conexión tomó la mitad final.
                                take = min(len(block), chunk.end - chunk.pos + 1)
                                if take > 0:
                                    self._write_all(out, block if take == len(block) else block[:take])
                                    chunk.pos += take
                                finished = chunk.pos > chunk.end
                            if take > 0:
                                self._count(take)
                            if finished:
                                break
                    if chunk.pos > chunk.end:
                        return
                    raise DownloadError("conexión interrumpida")
                except (requests.RequestException, OSError, DownloadError) as exc:
                    if self.cancel_event.is_set():
                        return
                    # Si hubo avance, el fallo no cuenta como intento perdido.
                    tries = 0 if chunk.pos > before else tries + 1
                    if tries >= 4:
                        self._give_up(chunk, str(exc))
                        return
                    self.cancel_event.wait(min(5.0, 0.5 * max(tries, 1)))

    def _dynamic_worker(self):
        while not self.cancel_event.is_set():
            try:
                self._wait_if_paused()
            except DownloadError:
                return
            chunk = self._acquire_chunk()
            if chunk is None:
                return
            try:
                self._fetch_chunk(chunk)
            finally:
                with self._chunks_lock:
                    chunk.busy = False

    def _download_dynamic(self, size):
        chunks = self._load_chunks(size) if self.work_dir.exists() else None
        if chunks is None:
            shutil.rmtree(self.work_dir, ignore_errors=True)
            for stale in (self.meta_path, Path(str(self.destination) + ".part")):
                try:
                    stale.unlink()
                except OSError:
                    pass
            count = min(self.parts, max(1, size))
            piece = (size + count - 1) // count
            chunks = []
            for index in range(count):
                start = index * piece
                end = min(size - 1, start + piece - 1)
                if start <= end:
                    chunks.append(_Chunk(start, end, self._chunk_path(start)))
        written = sum(c.pos - c.start for c in chunks)

        # Hace falta espacio para los trozos y para el archivo final unido.
        try:
            free = shutil.disk_usage(self.destination.parent).free
        except OSError:
            free = None
        needed = 2 * size - written
        if free is not None and free < needed + 64 * 1024 * 1024:
            raise DownloadError(
                f"No hay espacio suficiente en el disco: se necesitan unos {_fmt_bytes(needed)} "
                f"(los trozos y el archivo final unido) y hay {_fmt_bytes(free)} libres."
            )

        self.work_dir.mkdir(parents=True, exist_ok=True)
        self._chunks = chunks
        self._written = written
        self._save_state(size, sync=False)
        self._emit_progress(written)

        self._saver_stop = threading.Event()
        saver = threading.Thread(target=self._state_saver, args=(size,), daemon=True)
        saver.start()
        workers = [threading.Thread(target=self._dynamic_worker, daemon=True) for _ in range(self.parts)]
        for worker in workers:
            worker.start()
        self._threads.extend(workers)
        while any(w.is_alive() for w in workers) and not self.cancel_event.is_set():
            self.cancel_event.wait(0.1)
        self._saver_stop.set()

        pending = [c for c in self._chunks if c.pos <= c.end]
        if self.cancel_event.is_set():
            self._save_state(size, sync=False)
            raise DownloadError("Descarga cancelada. El progreso se conservó para continuar después.")
        if pending:
            self._save_state(size, sync=False)
            detail = "; ".join(dict.fromkeys(self._errors)) or "conexión interrumpida"
            raise DownloadError("No se completó la descarga: " + detail)

        ordered = sorted(self._chunks, key=lambda c: c.start)
        self._assemble(
            [(str(number), c.path, c.end - c.start + 1) for number, c in enumerate(ordered, 1)], size
        )
        for chunk in ordered:
            try:
                chunk.path.unlink()
            except OSError:
                pass
        try:
            self.work_dir.rmdir()
        except OSError:
            pass
        try:
            self.meta_path.unlink()
        except OSError:
            pass

    def _download_single(self, size, supports_ranges):
        # Para descarga simple se usa un .part que se conserva al pausar/cancelar.
        partial = Path(str(self.destination) + ".part")
        if self.meta_path.exists():
            # Ese .part pertenece a una descarga por segmentos: no sirve para continuar en modo simple.
            partial.unlink(missing_ok=True)
            self.meta_path.unlink(missing_ok=True)
        existing = partial.stat().st_size if partial.exists() else 0
        if size and existing > size:
            partial.unlink()
            existing = 0

        headers = {**HEADERS, **self.extra_headers}
        mode = "wb"
        if existing and supports_ranges:
            headers["Range"] = f"bytes={existing}-"
            mode = "ab"
        elif existing:
            # No se puede continuar de forma segura si el servidor no admite Range.
            partial.unlink(missing_ok=True)
            existing = 0

        current = existing
        self._emit_progress(current)
        try:
            with requests.get(
                self.url, headers=headers, stream=True,
                allow_redirects=True, timeout=TIMEOUT
            ) as response:
                if existing and response.status_code != 206:
                    partial.unlink(missing_ok=True)
                    raise DownloadError(
                        "El servidor no permitió reanudar. Pulsa Iniciar para comenzar de nuevo."
                    )
                response.raise_for_status()
                with open(partial, mode) as output:
                    for chunk in response.iter_content(CHUNK_SIZE):
                        if self.cancel_event.is_set():
                            break
                        self._wait_if_paused()
                        if chunk:
                            output.write(chunk)
                            current += len(chunk)
                            self._emit_progress(current)
        except requests.RequestException as exc:
            raise DownloadError(f"Error de red: {exc}") from exc

        if self.cancel_event.is_set():
            raise DownloadError("Descarga cancelada. El archivo parcial se conservó.")
        if size and current != size:
            raise DownloadError(
                f"Descarga incompleta: se recibieron {current} de {size} bytes."
            )
        os.replace(partial, self.destination)
