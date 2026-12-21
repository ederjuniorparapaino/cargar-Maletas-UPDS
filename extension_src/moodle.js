// Robot dentro de Moodle: avanza por fases entre cargas de pagina usando la sesion del docente.
// El estado vive en chrome.storage (via background.js) y solo actua en la pestana que abrio la extension.
(async () => {
  const MAX_INTENTOS = 6;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const norm = (s) => (s || "").replace(/\s+/g, " ").trim().toLowerCase(); // tildes cuentan: "Fisica I" != "Física I"
  const enviar = (m) => new Promise((res) => chrome.runtime.sendMessage(m, (r) => res(chrome.runtime.lastError ? null : r)));
  const esperar = async (fn, ms = 15000, paso = 250) => {
    const fin = Date.now() + ms;
    while (Date.now() < fin) { const v = fn(); if (v) return v; await sleep(paso); }
    return null;
  };

  const resp = await enviar({ tipo: "estado" });
  let T = resp && resp.trabajo;
  if (!T) return;                       // esta pestana no es la del robot

  // ---------- panel ----------
  const panel = document.createElement("div");
  panel.id = "maleta-panel";
  const cab = document.createElement("div"); cab.className = "mp-cab"; cab.textContent = "Carga de Maletas UPDS";
  const cuerpo = document.createElement("div"); cuerpo.className = "mp-cuerpo";
  const est = document.createElement("div"); est.className = "mp-estado";
  const bar = document.createElement("div"); bar.className = "mp-barra"; const barIn = document.createElement("div"); bar.appendChild(barIn);
  const lista = document.createElement("ul");
  const nota = document.createElement("div"); nota.className = "mp-nota";
  const btn = document.createElement("button"); btn.textContent = "Cancelar";
  cuerpo.append(est, bar, lista, btn, nota); panel.append(cab, cuerpo);
  document.documentElement.appendChild(panel);

  btn.onclick = async () => {
    if (btn.className === "cerrar") { panel.remove(); return; }
    await enviar({ tipo: "cancelar" });
    estado("Cancelado por ti. No se hicieron mas cambios.", "error");
    btn.textContent = "Cerrar"; btn.className = "cerrar";
    detenido = true;
  };
  let detenido = false;

  function estado(txt, clase) { est.textContent = txt; est.className = "mp-estado " + (clase || ""); }
  function pintar() {
    const n = T.datos.tareas.length;
    barIn.style.width = Math.round((Math.min(T.i, n) / n) * 100) + "%";
    lista.textContent = "";
    for (const r of T.resultados) {
      const li = document.createElement("li");
      li.className = r.nivel; li.textContent = r.texto; lista.appendChild(li);
    }
  }
  async function guardar(c) { Object.assign(T, c); await enviar({ tipo: "guardar", cambios: c }); }
  async function nota_(nivel, texto) { T.resultados.push({ nivel, texto }); await guardar({ resultados: T.resultados }); pintar(); }
  const ir = (url) => { location.href = url; };
  const tarea = () => T.datos.tareas[T.i];
  const base = location.origin;
  const parametro = (n) => new URL(location.href).searchParams.get(n);

  async function terminarTodo(texto, clase) {
    await guardar({ activo: false });
    estado(texto, clase); btn.textContent = "Cerrar"; btn.className = "cerrar"; pintar();
    nota.textContent = "Puedes revisar los resultados en tu curso.";
  }
  async function fatal(texto) {
    await nota_("error", texto);
    await terminarTodo("Detenido. No se hicieron mas cambios.", "error");
  }
  async function siguiente(textoResultado, nivel) {
    if (textoResultado) await nota_(nivel || "ok", textoResultado);
    T.i += 1;
    await guardar({ i: T.i, fase: "buscar", intentos: 0, cmid: null, crear: false });
    pintar();
    if (T.i >= T.datos.tareas.length) {
      const errores = T.resultados.filter((r) => r.nivel === "error").length;
      return terminarTodo(errores ? `Terminado con ${errores} problema(s). Revisa la lista.` : "Listo: todas las actividades fueron aplicadas.", errores ? "error" : "ok");
    }
    ir(`${base}/course/view.php?id=${T.datos.id_curso}`);
  }
  async function falloTarea(texto) { return siguiente(`Actividad ${String(tarea().numero).padStart(2, "0")}: ${texto}`, "error"); }

  // ---------- login ----------
  if (/\/login\//.test(location.pathname)) {
    estado("Inicia sesion en Moodle. La extension continua sola despues.");
    nota.textContent = "Nunca se envia tu contrasena a la extension ni al servidor.";
    return;
  }

  // ---------- control de bucles ----------
  const clave = `${T.i}:${T.fase}`;
  if (T.clave === clave) T.intentos = (T.intentos || 0) + 1; else T.intentos = 0;
  await guardar({ clave, intentos: T.intentos });
  pintar();
  if (T.intentos > MAX_INTENTOS) {
    if (T.i < T.datos.tareas.length) return falloTarea(`se detuvo por repetirse la fase "${T.fase}".`);
    return;
  }

  // ---------- utilidades Moodle ----------
  const idCursoPagina = () => {
    const m = (document.body.className || "").match(/(?:^|\s)course-(\d+)(?:\s|$)/);
    return m ? m[1] : null;
  };
  const nombreCursoPagina = () => {
    const h = document.querySelector(".page-header-headings h1, #page-header h1, h1");
    return h ? h.textContent.replace(/\s+/g, " ").trim() : "";
  };
  async function cursosDelUsuario() {
    try {
      const a = document.querySelector('a[href*="login/logout.php?sesskey="]');
      const sk = a && new URL(a.href).searchParams.get("sesskey");
      if (!sk) return [];
      const r = await fetch(`${base}/lib/ajax/service.php?sesskey=${sk}&info=core_course_get_enrolled_courses_by_timeline_classification`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify([{ index: 0, methodname: "core_course_get_enrolled_courses_by_timeline_classification", args: { offset: 0, limit: 0, classification: "all", sort: "fullname" } }]),
      });
      const j = await r.json();
      return (j[0] && j[0].data && j[0].data.courses || []).map((c) => ({ id: String(c.id), nombre: c.fullname }));
    } catch (e) { return []; }
  }
  const fechaHoy = () => new Date().toLocaleDateString("es-BO");

  // ---------- fases ----------
  if (T.fase === "curso") {
    estado("Verificando que el curso sea el correcto...");
    const id = idCursoPagina(), nombre = nombreCursoPagina();
    const okId = id === T.datos.id_curso;
    const okNombre = norm(nombre) === norm(T.datos.nombre_curso);
    if (okId && okNombre) {
      await nota_("ok", `Curso verificado: "${nombre}" (ID ${id}).`);
      await guardar({ fase: "buscar" });
      return ir(`${base}/course/view.php?id=${T.datos.id_curso}`);
    }
    const cursos = await cursosDelUsuario();
    let msg;
    const porNombre = cursos.find((c) => norm(c.nombre) === norm(T.datos.nombre_curso));
    if (porNombre && porNombre.id !== T.datos.id_curso) msg = `ID INCORRECTO. El ID de "${porNombre.nombre}" es ${porNombre.id}, no ${T.datos.id_curso}. Corrige el ID y vuelve a intentar.`;
    else if (okId && !okNombre) msg = `El ID ${T.datos.id_curso} es el curso "${nombre}", pero escribiste "${T.datos.nombre_curso}". Revisa el nombre (las tildes cuentan). No se modifico nada.`;
    else msg = `El curso con ID ${T.datos.id_curso} no coincide con "${T.datos.nombre_curso}"${nombre ? ` (esa pagina es "${nombre}")` : ""}. No se modifico nada.`;
    if (cursos.length && !porNombre) msg += " Tus cursos: " + cursos.slice(0, 12).map((c) => `${c.id}=${c.nombre}`).join("; ") + ".";
    return fatal(msg);
  }

  if (T.i >= T.datos.tareas.length) return;
  const t = tarea();
  const etiqueta = `Actividad ${String(t.numero).padStart(2, "0")}`;
  estado(`${etiqueta} (${T.i + 1}/${T.datos.tareas.length}) - ${T.fase}`);

  if (T.fase === "buscar") {
    if (idCursoPagina() !== T.datos.id_curso) return fatal("La pagina del curso cambio; se detuvo por seguridad.");
    let cmid = null;
    for (const a of document.querySelectorAll('a[href*="/mod/assign/view.php"]')) {
      const s = a.querySelector(".instancename") || a;
      const c = s.cloneNode(true); c.querySelectorAll(".accesshide").forEach((x) => x.remove());
      const txt = norm(c.textContent);
      if (txt === norm(t.nombre_actual) || txt === norm(t.nuevo_nombre)) { cmid = new URL(a.href).searchParams.get("id"); break; }
    }
    await guardar({ fase: "ajustes", cmid, crear: !cmid, intentos: 0 });
    if (cmid) return ir(`${base}/course/modedit.php?update=${cmid}&return=0`);
    return ir(`${base}/course/modedit.php?add=assign&course=${T.datos.id_curso}&section=0&return=0`);
  }

  if (T.fase === "ajustes") {
    if (!/\/course\/modedit\.php/.test(location.pathname)) return falloTarea("no se abrio el formulario de la tarea.");
    const nombre = await esperar(() => document.getElementById("id_name"), 15000);
    if (!nombre) return falloTarea("no se encontro el campo Nombre.");
    nombre.value = t.nuevo_nombre; nombre.dispatchEvent(new Event("input", { bubbles: true })); nombre.dispatchEvent(new Event("change", { bubbles: true }));

    // El campo de puntos esta oculto en una seccion plegada: se fija por JS (fill normal fallaria)
    const pts = document.getElementById("id_grade_modgrade_point");
    if (pts) { pts.value = t.puntaje; pts.dispatchEvent(new Event("input", { bubbles: true })); pts.dispatchEvent(new Event("change", { bubbles: true })); }
    else await nota_("aviso", `${etiqueta}: no se hallo el campo de puntos; revisa la nota maxima.`);

    await esperar(() => document.querySelector(".tox-tinymce, #id_introeditor_ifr, #id_introeditoreditable, #id_introeditor"), 10000);
    await sleep(800);
    const r = await enviar({ tipo: "main", accion: "tinymce", html: t.nueva_descripcion });
    if (!r || !r.ok || r.resultado === "ninguno") await nota_("aviso", `${etiqueta}: no se pudo escribir la descripcion.`);

    await guardar({ fase: "tras_ajustes", intentos: 0 });
    const b = document.getElementById("id_submitbutton"); // Guardar y mostrar
    if (!b) return falloTarea("no se encontro el boton Guardar.");
    b.click();
    return;
  }

  if (T.fase === "tras_ajustes") {
    if (/\/mod\/assign\/view\.php/.test(location.pathname)) {
      const cmid = parametro("id");
      await guardar({ cmid, fase: "gradlink", intentos: 0 });
      return location.reload();
    }
    const err = document.querySelector(".invalid-feedback:not(:empty), .alert-danger, .form-control.is-invalid");
    return falloTarea(err ? "Moodle rechazo el formulario: " + (err.textContent || "campo invalido").trim().slice(0, 120) : "no se confirmo el guardado de la tarea.");
  }

  if (T.fase === "gradlink") {
    const cmid = T.cmid || parametro("id");
    const a = await esperar(() => document.querySelector('a[href*="/grade/grading/manage.php"]'), 10000);
    await guardar({ fase: "metodo", intentos: 0 });
    if (a) return ir(a.href);
    return ir(`${base}/grade/grading/manage.php?contextid=0&component=mod_assign&area=submissions&cmid=${cmid}`); // ultimo recurso; si falla se reporta
  }

  if (T.fase === "metodo") {
    if (!/\/grade\/grading\/manage\.php/.test(location.pathname)) return falloTarea("no se abrio la pagina de Calificacion avanzada.");
    const sel = await esperar(() => document.querySelector('select[name="setmethod"]'), 10000);
    if (sel && sel.value !== "rubric") {
      if (![...sel.options].some((o) => o.value === "rubric")) return falloTarea("este Moodle no ofrece el metodo Rubrica.");
      sel.value = "rubric";
      sel.dispatchEvent(new Event("change", { bubbles: true }));
      await sleep(1500);
      if (document.body.contains(sel) && sel.form) sel.form.submit();   // por si no se envia solo
      return;                                                             // recarga y vuelve aqui
    }
    // Ya es rubrica: ¿existe una definicion?
    const existente = document.querySelector(".gradingform_rubric, table.criteria, [id^='rubric-']");
    if (existente) return siguiente(`${etiqueta}: ya tenia una rubrica; no se reemplazo (borrala en Moodle si quieres rehacerla).`, "aviso");
    const nuevo = await esperar(() => document.querySelector('a[href*="form/rubric/edit.php"]'), 20000);
    if (!nuevo) return falloTarea("no aparecio el enlace para crear la rubrica.");
    await guardar({ fase: "editor", intentos: 0 });
    return ir(nuevo.href);
  }

  if (T.fase === "editor") {
    if (!/form\/rubric\/edit\.php/.test(location.pathname)) return falloTarea("no se abrio el editor de rubricas.");
    const criterios = () => [...document.querySelectorAll("tr.criterion")];
    if (!await esperar(() => criterios().length, 15000)) return falloTarea("el editor de rubricas no cargo.");
    const clic = (el) => el.click();

    const nom = document.getElementById("id_name");
    if (nom) { nom.value = `Rubrica ${t.nuevo_nombre}`.slice(0, 250); nom.dispatchEvent(new Event("change", { bubbles: true })); }

    // 1) criterios necesarios
    let guard = 0;
    while (criterios().length < t.rubrica.length && guard++ < 20) {
      const antes = criterios().length;
      const b = document.querySelector('input[name$="[addcriterion]"]');
      if (!b) return falloTarea("no se hallo el boton Agregar criterio.");
      clic(b);
      if (!await esperar(() => criterios().length > antes, 5000)) return falloTarea("no se pudo agregar un criterio.");
    }
    if (criterios().length > t.rubrica.length) return falloTarea("el editor ya tenia criterios de mas; no se toco.");

    // 2) niveles por criterio
    for (let c = 0; c < t.rubrica.length; c++) {
      const need = t.rubrica[c].niveles.length;
      guard = 0;
      while (criterios()[c].querySelectorAll('textarea[name$="[definition]"]').length < need && guard++ < 20) {
        const antes = criterios()[c].querySelectorAll('textarea[name$="[definition]"]').length;
        const b = criterios()[c].querySelector('input[name$="[addlevel]"]');
        if (!b) return falloTarea("no se hallo el boton Agregar nivel.");
        clic(b);
        if (!await esperar(() => criterios()[c].querySelectorAll('textarea[name$="[definition]"]').length > antes, 5000)) return falloTarea("no se pudo agregar un nivel.");
      }
      if (criterios()[c].querySelectorAll('textarea[name$="[definition]"]').length !== need) return falloTarea("cantidad de niveles distinta a la esperada.");
    }

    // 3) rellenar
    const poner = (el, v) => { el.value = v; el.dispatchEvent(new Event("input", { bubbles: true })); el.dispatchEvent(new Event("change", { bubbles: true })); el.dispatchEvent(new Event("blur", { bubbles: true })); };
    for (let c = 0; c < t.rubrica.length; c++) {
      const tr = criterios()[c], crit = t.rubrica[c];
      poner(tr.querySelector('textarea[name$="[description]"]'), crit.titulo);
      const defs = tr.querySelectorAll('textarea[name$="[definition]"]');
      const scores = tr.querySelectorAll('input[name$="[score]"]');
      crit.niveles.forEach((n, k) => { poner(defs[k], n.desc); poner(scores[k], n.puntos); });
    }

    await guardar({ fase: "tras_rubrica", intentos: 0 });
    const g = document.querySelector('input[name="saverubric"]');
    if (!g) return falloTarea("no se hallo el boton Guardar rubrica.");
    g.click();
    return;
  }

  if (T.fase === "tras_rubrica") {
    if (/\/grade\/grading\/manage\.php/.test(location.pathname) && !document.querySelector(".alert-danger")) {
      return siguiente(`${etiqueta}: tarea y rubrica listas.`, "ok");
    }
    const err = document.querySelector(".invalid-feedback:not(:empty), .alert-danger, .error");
    return falloTarea(err ? "Moodle rechazo la rubrica: " + err.textContent.trim().slice(0, 140) : "no se confirmo el guardado de la rubrica.");
  }
})();
