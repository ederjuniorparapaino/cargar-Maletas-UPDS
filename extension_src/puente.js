// Puente entre la pagina web de Carga de Maletas y la extension.
// Solo acepta mensajes de la propia pagina (mismo origen).
(() => {
  const VERSION = chrome.runtime.getManifest().version;
  const avisar = (m) => window.postMessage(m, location.origin);

  window.addEventListener("message", (e) => {
    if (e.source !== window || e.origin !== location.origin) return;
    const m = e.data;
    if (!m || typeof m !== "object") return;

    if (m.tipo === "MALETA_PING") {
      avisar({ tipo: "MALETA_EXT_LISTA", version: VERSION });
    } else if (m.tipo === "MALETA_APLICAR") {
      chrome.runtime.sendMessage({ tipo: "iniciar", datos: m.datos }, (resp) => {
        if (chrome.runtime.lastError) {
          avisar({ tipo: "MALETA_EXT_ERROR", mensaje: "La extension no responde: " + chrome.runtime.lastError.message });
        } else if (!resp || !resp.ok) {
          avisar({ tipo: "MALETA_EXT_ERROR", mensaje: (resp && resp.error) || "La extension rechazo los datos." });
        } else {
          avisar({ tipo: "MALETA_EXT_INICIADA" });
        }
      });
    }
  });

  avisar({ tipo: "MALETA_EXT_LISTA", version: VERSION });
})();
