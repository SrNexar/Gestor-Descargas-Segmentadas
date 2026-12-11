const HOST = "com.nexar.migestordescargas";

const MIME_EXT = {
  "application/zip": ".zip",
  "application/x-zip-compressed": ".zip",
  "application/x-7z-compressed": ".7z",
  "application/vnd.rar": ".rar",
  "application/x-rar-compressed": ".rar",
  "application/gzip": ".gz",
  "application/pdf": ".pdf",
  "application/x-msdownload": ".exe",
  "application/vnd.microsoft.portable-executable": ".exe",
  "application/x-msi": ".msi",
  "application/x-iso9660-image": ".iso",
  "application/vnd.android.package-archive": ".apk",
  "video/mp4": ".mp4",
  "video/x-matroska": ".mkv",
  "audio/mpeg": ".mp3",
  "image/jpeg": ".jpg",
  "image/png": ".png",
  "text/plain": ".txt"
};

function isWebDownload(item) {
  return item && /^https?:/i.test(item.url || "") && !item.byExtensionId;
}

function baseName(path) {
  return (path || "").split(/[\\/]/).pop() || "";
}

function dirName(path) {
  const parts = (path || "").split(/[\\/]/);
  parts.pop();
  return parts.join("\\");
}

// Quita caracteres no válidos en Windows.
function sanitize(name) {
  return (name || "")
    .replace(/[<>:"/\\|?*\u0000-\u001f]/g, "_")
    .trim()
    .replace(/[. ]+$/, "")
    .slice(0, 150);
}

function nameFromUrl(url) {
  try {
    const last = new URL(url).pathname.split("/").pop() || "";
    return decodeURIComponent(last);
  } catch (_) {
    return "";
  }
}

// Nombre final: el de Edge si existe; si no, el de la URL; añade extensión según el tipo MIME si falta.
function buildName(rawName, url, mime) {
  let name = sanitize(baseName(rawName)) || sanitize(nameFromUrl(url)) || "descarga";
  if (!/\.[A-Za-z0-9]{1,8}$/.test(name)) {
    const ext = MIME_EXT[(mime || "").split(";")[0].trim().toLowerCase()];
    if (ext) name += ext;
  }
  return name;
}

async function describeItem(item) {
  // Edge suele fijar el nombre unos instantes después de crear la descarga.
  let latest = item;
  try {
    await new Promise(resolve => setTimeout(resolve, 300));
    const [found] = await chrome.downloads.search({ id: item.id });
    if (found) latest = { ...item, ...found };
  } catch (_) {}
  const url = latest.finalUrl || latest.url;
  return {
    id: item.id,
    url,
    filename: buildName(latest.filename, url, latest.mime),
    edgeFolder: dirName(latest.filename),
    referrer: latest.referrer || "",
    mime: latest.mime || "",
    totalBytes: latest.totalBytes > 0 ? latest.totalBytes : 0
  };
}

async function sendToManager(info) {
  const payload = {
    url: info.url,
    filename: info.filename || "",
    folder: info.folder || "",
    referrer: info.referrer || "",
    mime: info.mime || "",
    totalBytes: info.totalBytes || 0
  };
  return new Promise((resolve, reject) => {
    chrome.runtime.sendNativeMessage(HOST, payload, response => {
      const err = chrome.runtime.lastError;
      if (err) reject(new Error(err.message));
      else if (!response || !response.ok) reject(new Error(response?.error || "No se pudo abrir el gestor"));
      else resolve(response);
    });
  });
}

async function managerRoute(info) {
  try {
    await sendToManager(info);
    await chrome.downloads.cancel(info.id);
  } catch (e) {
    // Si el gestor no responde, Edge continúa con la descarga original.
    try { await chrome.downloads.resume(info.id); } catch (_) {}
    console.error("Mi Gestor de Descargas:", e);
  }
}

chrome.downloads.onCreated.addListener(async item => {
  if (!isWebDownload(item)) return;
  const { choice, folder } = await chrome.storage.local.get({ choice: "ask", folder: "" });
  if (choice === "edge") return;
  try { await chrome.downloads.pause(item.id); } catch (_) { return; }
  const info = await describeItem(item);
  if (choice === "manager") {
    await managerRoute({ ...info, folder: folder || info.edgeFolder });
    return;
  }
  await chrome.storage.session.set({ pendingDownload: { ...info, folder: folder || info.edgeFolder } });
  chrome.windows.create({
    url: chrome.runtime.getURL("prompt.html"),
    type: "popup",
    width: 450,
    height: 470,
    focused: true
  }, async win => {
    if (win?.id != null) await chrome.storage.session.set({ promptWindowId: win.id });
  });
});

// Mantiene actualizado el nombre y el tamaño mientras la ventana está abierta.
chrome.downloads.onChanged.addListener(async delta => {
  const { pendingDownload } = await chrome.storage.session.get("pendingDownload");
  if (!pendingDownload || pendingDownload.id !== delta.id) return;
  if (delta.mime?.current) pendingDownload.mime = delta.mime.current;
  if (delta.totalBytes?.current > 0) pendingDownload.totalBytes = delta.totalBytes.current;
  if (delta.filename?.current) {
    pendingDownload.filename = buildName(delta.filename.current, pendingDownload.url, pendingDownload.mime);
    if (!pendingDownload.edgeFolder) pendingDownload.edgeFolder = dirName(delta.filename.current);
  }
  await chrome.storage.session.set({ pendingDownload });
});

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  (async () => {
    if (message?.action === "choose") {
      const { pendingDownload } = await chrome.storage.session.get("pendingDownload");
      if (!pendingDownload) throw new Error("No hay una descarga pendiente.");
      if (message.choice === "cancel") {
        // Cancela la descarga por completo y la quita de la lista de Edge.
        try { await chrome.downloads.cancel(pendingDownload.id); } catch (_) {}
        try { await chrome.downloads.erase({ id: pendingDownload.id }); } catch (_) {}
      } else {
        if (message.remember) await chrome.storage.local.set({ choice: message.choice });
        if (message.choice === "manager") {
          const filename = sanitize(message.filename) || pendingDownload.filename;
          const folder = typeof message.folder === "string" ? message.folder : (pendingDownload.folder || "");
          if (message.folderChosen && folder) await chrome.storage.local.set({ folder });
          await managerRoute({ ...pendingDownload, filename, folder });
        } else {
          try { await chrome.downloads.resume(pendingDownload.id); } catch (_) {}
        }
      }
      await chrome.storage.session.remove("pendingDownload");
      sendResponse({ ok: true });
    } else if (message?.action === "getPending") {
      const { pendingDownload } = await chrome.storage.session.get("pendingDownload");
      sendResponse({ pendingDownload: pendingDownload || null });
    }
  })().catch(error => sendResponse({ ok: false, error: error.message }));
  return true;
});

// Si el usuario cierra la ventana sin elegir, devolver la descarga a Edge.
chrome.windows.onRemoved.addListener(async windowId => {
  const state = await chrome.storage.session.get(["promptWindowId", "pendingDownload"]);
  if (state.promptWindowId === windowId && state.pendingDownload) {
    try { await chrome.downloads.resume(state.pendingDownload.id); } catch (_) {}
    await chrome.storage.session.remove(["promptWindowId", "pendingDownload"]);
  }
});
