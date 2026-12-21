// Servicio de fondo: guarda el trabajo, abre la pestana de Moodle y atiende a moodle.js.
const MOODLE = chrome.runtime.getManifest().host_permissions[0].replace(/\/\*$/, "");

function str(v, max) {
  return typeof v === "string" ? v.slice(0, max) : "";
}

// Valida y limpia los datos que llegan de la web (nunca se confia a ciegas)
function validar(datos) {
  if (!datos || typeof datos !== "object") throw new Error("Datos vacios.");
  const id = String(datos.id_curso || "");
  if (!/^[1-9]\d{0,8}$/.test(id)) throw new Error("ID de curso invalido.");
  const nombre = str(datos.nombre_curso, 200).trim();
  if (!nombre) throw new Error("Falta el nombre del curso.");
  if (!Array.isArray(datos.tareas) || !datos.tareas.length || datos.tareas.length > 40) throw new Error("Lista de actividades invalida.");

  const tareas = datos.tareas.map((t, i) => {
    const rubrica = (Array.isArray(t.rubrica) ? t.rubrica : []).slice(0, 12).map((c) => ({
      titulo: str(c.titulo, 255),
      niveles: (Array.isArray(c.niveles) ? c.niveles : []).slice(0, 12).map((n) => ({
        desc: str(n.desc, 2000),
        puntos: String(n.puntos).replace(",", "."),
      })),
    }));
    const numero = Number(t.numero);
    if (!Number.isInteger(numero) || numero < 1 || numero > 99) throw new Error(`Actividad ${i + 1}: numero invalido.`);
    if (!rubrica.length) throw new Error(`Actividad ${numero}: sin rubrica.`);
    for (const c of rubrica) {
      if (!c.titulo || c.niveles.length < 2) throw new Error(`Actividad ${numero}: rubrica incompleta.`);
      for (const n of c.niveles) if (!n.desc || isNaN(Number(n.puntos))) throw new Error(`Actividad ${numero}: nivel invalido.`);
    }
    return {
      numero,
      nombre_actual: str(t.nombre_actual, 80),
      nuevo_nombre: str(t.nuevo_nombre, 255),
      nueva_descripcion: str(t.nueva_descripcion, 20000),
      puntaje: String(t.puntaje).replace(",", "."),
      rubrica,
    };
  });
  return { id_curso: id, nombre_curso: nombre, tareas };
}

async function trabajoDe(sender) {
  const { trabajo } = await chrome.storage.local.get("trabajo");
  if (trabajo && trabajo.activo && sender.tab && sender.tab.id === trabajo.tabId) return trabajo;
  return null;
}

chrome.runtime.onMessage.addListener((msg, sender, responder) => {
  (async () => {
    try {
      if (msg.tipo === "iniciar") {
        const datos = validar(msg.datos);
        if (msg.datos && msg.datos.moodle_url && msg.datos.moodle_url.replace(/\/+$/, "") !== MOODLE) {
          throw new Error("Esta extension esta configurada para " + MOODLE + ".");
        }
        const tab = await chrome.tabs.create({ url: `${MOODLE}/course/view.php?id=${datos.id_curso}`, active: true });
        await chrome.storage.local.set({
          trabajo: { activo: true, tabId: tab.id, datos, i: 0, fase: "curso", mapa: {}, resultados: [], notas: [], intentos: 0, inicio: Date.now() },
        });
        responder({ ok: true });
      } else if (msg.tipo === "estado") {
        responder({ trabajo: await trabajoDe(sender) });
      } else if (msg.tipo === "guardar") {
        const t = await trabajoDe(sender);
        if (!t) return responder({ ok: false });
        await chrome.storage.local.set({ trabajo: { ...t, ...msg.cambios } });
        responder({ ok: true });
      } else if (msg.tipo === "cancelar") {
        const t = await trabajoDe(sender);
        if (t) await chrome.storage.local.set({ trabajo: { ...t, activo: false } });
        responder({ ok: true });
      } else if (msg.tipo === "main") {
        // Acciones que necesitan el mundo de la pagina (TinyMCE, confirm)
        const t = await trabajoDe(sender);
        if (!t) return responder({ ok: false });
        const r = await chrome.scripting.executeScript({
          target: { tabId: sender.tab.id },
          world: "MAIN",
          func: msg.accion === "tinymce" ? accionTinymce : accionSinConfirm,
          args: msg.accion === "tinymce" ? [msg.html] : [],
        });
        responder({ ok: true, resultado: r && r[0] && r[0].result });
      } else {
        responder({ ok: false });
      }
    } catch (e) {
      responder({ ok: false, error: String(e.message || e) });
    }
  })();
  return true; // respuesta asincrona
});

// --- se ejecutan DENTRO de la pagina de Moodle ---
function accionTinymce(html) {
  try {
    if (window.tinymce) {
      const ed = window.tinymce.get("id_introeditor") || (window.tinymce.editors && window.tinymce.editors[0]);
      if (ed) { ed.setContent(html); ed.save(); return "tinymce"; }
    }
  } catch (e) { /* sigue al respaldo */ }
  const ta = document.getElementById("id_introeditor");
  const atto = document.getElementById("id_introeditoreditable");
  if (atto) atto.innerHTML = html;
  if (ta) { ta.value = html; ta.dispatchEvent(new Event("change", { bubbles: true })); return atto ? "atto" : "textarea"; }
  return "ninguno";
}

function accionSinConfirm() {
  window.confirm = () => true;
  return "ok";
}
