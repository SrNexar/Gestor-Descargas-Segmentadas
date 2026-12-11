const HOST = "com.nexar.migestordescargas";
const nameInput = document.getElementById("filename");
const meta = document.getElementById("meta");
const folderBox = document.getElementById("folder");
const status = document.getElementById("status");
const manager = document.getElementById("manager");
const edge = document.getElementById("edge");
const cancel = document.getElementById("cancel");
const browse = document.getElementById("browse");
const buttons = [manager, edge, cancel, browse];

let pending = null;
let nameEdited = false;     // si el usuario escribió un nombre, no se sobrescribe
let folder = "";
let folderChosen = false;   // true cuando el usuario eligió una carpeta con "Cambiar…"
let pollTimer = null;
let polls = 0;

function formatBytes(value) {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let n = Number(value) || 0, i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  return (i === 0 ? n.toFixed(0) : n.toFixed(1)) + " " + units[i];
}

function showFolder() {
  folderBox.textContent = folder || "Descargas (predeterminada)";
  folderBox.title = folder || "";
}

function setBusy(value) {
  buttons.forEach(b => b.disabled = value);
  nameInput.disabled = value;
}

function render() {
  if (!pending) return;
  if (!nameEdited && pending.filename) nameInput.value = pending.filename;
  meta.textContent = pending.totalBytes > 0
    ? "Tamaño: " + formatBytes(pending.totalBytes)
    : "Tamaño: se detectará al iniciar la descarga";
  if (!folderChosen) { folder = pending.folder || ""; showFolder(); }
}

function refresh() {
  chrome.runtime.sendMessage({ action: "getPending" }, response => {
    pending = response?.pendingDownload || null;
    if (!pending) {
      status.textContent = "No se encontró una descarga pendiente. Puedes cerrar esta ventana.";
      setBusy(true);
      clearInterval(pollTimer);
      return;
    }
    render();
  });
}

// Edge fija el nombre unos instantes después; se actualiza durante unos segundos.
refresh();
pollTimer = setInterval(() => {
  if (++polls > 12) { clearInterval(pollTimer); return; }
  refresh();
}, 700);

nameInput.addEventListener("input", () => { nameEdited = true; });

browse.addEventListener("click", () => {
  browse.disabled = true;
  status.textContent = "Abriendo el selector de carpeta…";
  chrome.runtime.sendNativeMessage(HOST, { action: "choose_folder", initial: folder }, response => {
    browse.disabled = false;
    if (chrome.runtime.lastError || !response || !response.ok) {
      status.textContent = "No se pudo abrir el selector. Reinstala el conector del gestor.";
      return;
    }
    status.textContent = "";
    if (response.folder) {
      folder = response.folder;
      folderChosen = true;
      showFolder();
    }
  });
});

function choose(choice) {
  setBusy(true);
  clearInterval(pollTimer);
  status.textContent = choice === "manager" ? "Enviando al gestor…"
    : choice === "cancel" ? "Cancelando descarga…" : "Reanudando descarga en Edge…";
  chrome.runtime.sendMessage({
    action: "choose",
    choice,
    remember: document.getElementById("remember").checked,
    filename: nameInput.value.trim(),
    folder,
    folderChosen
  }, response => {
    if (response?.ok) window.close();
    else {
      status.textContent = response?.error || "No se pudo aplicar la opción.";
      setBusy(false);
    }
  });
}
manager.addEventListener("click", () => choose("manager"));
edge.addEventListener("click", () => choose("edge"));
cancel.addEventListener("click", () => choose("cancel"));
