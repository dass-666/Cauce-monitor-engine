// ---------------------------------------------------------------- E25 · Validaciones físicas A–G (laboratorio)
// Qué hacer, quién lo hace y qué cuenta como «pasa». Las lecturas son fotos de lo que Monitor ya lee de Network Engine
// (solo lectura, procedencia directa). El veredicto lo calcula el servidor con las evidencias guardadas: aquí no hay
// botón de «aprobar». Lo que aporta una persona (informes pegados, horas, el momento de un cierre) consta como manual.
const VAL_ESTADO = {
  SIN_EVIDENCIA: ["", "Sin evidencia"], EN_CURSO: ["b-info", "En curso"], PASA: ["b-ok", "Pasa (con evidencia)"],
  FALLA: ["b-bad", "Falla"], NO_CONCLUYENTE: ["b-warn", "No concluyente"], BLOQUEADO: ["b-warn", "Bloqueado"],
};
let VAL_PASO_S = 5;
const valReg = (window.__valReg = window.__valReg || {});      // registro automático en curso por prueba (A, E y F)

async function valLeer(pid, momento) {
  return api(`/api/validaciones-fisicas/${pid}/lectura`, { method: "POST", body: { momento: momento || null } });
}

function valRegistrar(pid, segundos) {
  if (valReg[pid]) return;
  const fin = Date.now() + segundos * 1000;
  const paso = async () => {
    if (!valReg[pid]) return;
    if (Date.now() > fin) { delete valReg[pid]; refresh(true); return; }
    try { await valLeer(pid); } catch (e) { toast("Lectura fallida: " + e.message, 4000); }
    if (valReg[pid]) valReg[pid].t = setTimeout(paso, VAL_PASO_S * 1000);
  };
  valReg[pid] = { fin, t: null };
  paso();
}

function valParar(pid) {
  if (valReg[pid]) { clearTimeout(valReg[pid].t); delete valReg[pid]; }
}

function valEnlaces(x) {
  const e = x.enlaces || {};
  const k = (n, t) => { const v = (e[n] || {}).estado; return h("span", { class: "badge " + (v === "disponible" ? "b-ok" : v ? "b-bad" : "") }, `${t}: ${v ? (v === "disponible" ? "sí" : "no") : "—"}`); };
  return h("span", {}, k("ethernet", "Cable"), " ", k("wifi", "Wi‑Fi"), " ", k("telefono", "Teléfono"));
}

function valLecturas(p) {
  if (!p.lecturas.length) return null;
  const nodo = (x) => {
    const n = (x.nodos || []).find((y) => y.id === p.nodo_elegido);
    return n ? `${n.disponibilidad || "—"}${x.publicador_al_dia ? "" : " (antigua)"}` : "—";
  };
  const filas = p.lecturas.slice(-8).reverse();
  const cols = [{ t: "Hora", f: (x) => new Date(x.ts * 1000).toLocaleTimeString() },
    { t: "Momento", f: (x) => x.momento || "—" },
    { t: "Origen", f: (x) => x.origen || "desconocido" },
    { t: "Enlaces", f: valEnlaces },
    { t: "Consultas por", f: (x) => (x.continuidad || {}).activa ? ((x.continuidad || {}).usada || "—") : "inactivas" },
    { t: "Internet", f: (x) => x.internet || "—" }];
  if (p.nodo) cols.push({ t: "Nodo elegido", f: nodo });
  return h("details", { id: `val-${p.id}-lecturas` }, h("summary", {}, `Lecturas guardadas (${p.n_lecturas})`), table(cols, filas));
}

function valNodo(p, nodos) {
  if (!p.nodo) return null;
  const sel = h("select", { "data-val-nodo": p.id }, h("option", { value: "" }, "— elija el nodo —"),
    ...nodos.map((n) => h("option", { value: n.id, selected: n.id === p.nodo_elegido ? "selected" : null }, `${n.nombre || n.id} (${n.id})`)));
  sel.onchange = async () => {
    if (!sel.value) return;
    try { await api(`/api/validaciones-fisicas/${p.id}/nodo`, { method: "POST", body: { nodo: sel.value } }); toast("Nodo elegido"); refresh(true); }
    catch (err) { toast(err.message, 5000); refresh(true); }
  };
  return h("p", {}, h("b", {}, "Nodo que se valida: "), sel,
    p.nodo_elegido ? null : h("span", { class: "muted" }, " (obligatorio: no se toma ninguno por defecto)"));
}

function valTarjeta(p, nodos) {
  const v = p.veredicto, e = VAL_ESTADO[v.estado] || ["", v.estado];
  const reg = valReg[p.id];
  const falta_nodo = p.nodo && !p.nodo_elegido;
  const acciones = [];
  const leer = (momento) => h("button", { class: "btn" + (momento ? "" : " primary"), disabled: falta_nodo ? "disabled" : null,
    "data-val-leer": p.id + (momento ? ":" + momento : ""),
    onclick: async () => { try { await valLeer(p.id, momento); toast("Lectura guardada"); refresh(true); } catch (err) { toast(err.message, 5000); } } },
    momento ? `Lectura «${momento}»` : "Tomar lectura");
  if (p.modo === "lecturas" || p.modo === "evidencia+lectura") acciones.push(leer());
  if (p.modo === "momentos") (p.momentos || []).forEach((m) => acciones.push(leer(m)));
  if (p.modo === "registro") {
    const min = Math.round(p.registro_s / 60);
    acciones.push(reg
      ? h("button", { class: "btn", onclick: () => { valParar(p.id); refresh(true); } }, `Parar registro (queda ${Math.max(0, Math.round((reg.fin - Date.now()) / 60000))} min)`)
      : h("button", { class: "btn primary", "data-val-registrar": p.id, disabled: falta_nodo ? "disabled" : null,
        onclick: () => { valRegistrar(p.id, p.registro_s); refresh(true); } }, `Registrar ${min} min`));
  }
  if (p.id === "F") {
    acciones.push(h("button", { class: "btn", "data-val-marca": "F", disabled: (falta_nodo || !p.n_lecturas) ? "disabled" : null,
      onclick: async () => { try { await api("/api/validaciones-fisicas/F/marca", { method: "POST" }); toast("Momento del cierre marcado"); refresh(true); } catch (err) { toast(err.message, 5000); } } },
      "Ronaldo cierra ahora"));
  }
  if (p.id === "D") {
    acciones.push(h("button", { class: "btn" + (p.sid ? "" : " primary"), "data-val-sesion": "D", disabled: (p.sid && p.evidencias.length) ? "disabled" : null,
      onclick: async () => { try { await api("/api/validaciones-fisicas/D/sesion", { method: "POST" }); refresh(true); } catch (err) { toast(err.message, 5000); } } },
      p.sid ? "Generar otra sesión" : "Generar sesión"));
  }
  let caja = null;
  if (p.modo.startsWith("evidencia")) {
    const ta = h("textarea", { rows: p.id === "G" ? 1 : 4, style: "width:100%", placeholder: p.id === "G" ? "AAAA-MM-DD HH:MM" : "Pegue aquí el informe /session-report (JSON); /stats en otra evidencia. O escriba BLOQUEADO y el motivo" });
    caja = h("form", { class: "section", onsubmit: async (ev) => {
      ev.preventDefault();
      try { await api(`/api/validaciones-fisicas/${p.id}/evidencia`, { method: "POST", body: { texto: ta.value } }); S.dirty = false; toast("Evidencia guardada"); refresh(true); }
      catch (err) { toast(err.message, 5000); }
    } }, ta, h("button", { class: "btn", type: "submit", disabled: falta_nodo ? "disabled" : null }, p.id === "G" ? "Guardar la hora" : "Guardar evidencia"));
  }
  const ult = p.evidencias.length ? p.evidencias[p.evidencias.length - 1] : null;
  const marca = p.marcas && p.marcas.length ? p.marcas[p.marcas.length - 1] : null;
  return h("section", { class: "card", id: `val-${p.id}`, "data-veredicto": v.estado },
    h("h2", {}, `${p.id} · ${p.titulo} `, h("span", { class: "badge " + e[0], "data-val-estado": v.estado }, e[1]),
      v.procedencia === "manual" ? h("span", { class: "badge b-warn", title: "Parte de la evidencia la aportó una persona" }, "incluye evidencia manual") : null),
    h("p", { class: "muted" }, "Quién: " + p.quien + (p.intentos ? ` · ${p.intentos} intento(s) anterior(es) guardados completos` : "")),
    valNodo(p, nodos),
    h("ol", {}, p.pasos.map((s) => h("li", {}, s))),
    h("p", {}, h("b", {}, "Pasa si: "), p.criterio),
    h("p", { class: "aviso-origen" + (v.estado === "PASA" ? "" : " sim") }, h("b", {}, "Resultado: "), (v.motivos || []).join(" ")),
    v.independencia ? h("p", { class: "muted", "data-independencia": v.independencia.estado }, h("b", {}, "Independencia de proveedor (aparte, no cuenta para el resultado): "), v.independencia.texto) : null,
    p.sid ? h("p", {}, h("b", {}, "Sesión de este intento: "), h("code", {}, p.sid.sid), " → abra ", h("code", {}, `/session?sid=${p.sid.sid}`), " en el servidor de validación.") : null,
    marca ? h("p", { class: "muted" }, `Cierre marcado a mano: ${new Date(marca.ts * 1000).toLocaleTimeString()} · ${marca.por}`) : null,
    acciones.length ? h("div", { class: "row-actions" }, ...acciones) : null,
    p.modo === "registro" && reg ? h("p", { class: "muted" }, "Mantenga esta pantalla visible: si el navegador la oculta, el registro deja huecos y la prueba no será concluyente.") : null,
    caja,
    ult ? h("p", { class: "muted" }, `Última evidencia (manual): ${new Date(ult.ts * 1000).toLocaleString()} · ${ult.por} · ${String(ult.texto).slice(0, 120)}`) : null,
    valLecturas(p),
    (p.n_lecturas || p.evidencias.length || p.sid) ? h("p", {}, h("button", { class: "btn ghost small", onclick: async () => {
      valParar(p.id);
      try { await api(`/api/validaciones-fisicas/${p.id}/nuevo-intento`, { method: "POST" }); toast("Intento guardado completo; empieza uno nuevo"); refresh(true); } catch (err) { toast(err.message, 5000); }
    } }, "Empezar un intento nuevo")) : null);
}

async function viewValidaciones() {
  const d = await api("/api/validaciones-fisicas");
  VAL_PASO_S = d.registro_paso_s || 5;
  const pasan = d.pruebas.filter((p) => p.veredicto.estado === "PASA").length;
  return h("div", { id: "validaciones" },
    h("div", { class: "page-head" }, h("div", {}, h("h1", {}, "Validaciones físicas A–G"),
      h("div", { class: "muted" }, `${pasan} de ${d.pruebas.length} con evidencia suficiente · laboratorio · ${d.nota}`))),
    h("p", { class: "aviso-origen sim" }, "Solo cuentan mediciones reales y recientes de Network Engine. No haga cortes de red si alguien depende solo del acceso remoto a esta MSI. La salida pública (P4) sigue pendiente y no se comprueba aquí. ",
      "Estado en vivo: ", h("a", { href: "#red" }, "Red"), " · ", h("a", { href: "#jornada" }, "Jornada (nodos remotos)"), " · ", h("a", { href: "#cauce" }, "Estado de Cauce"), "."),
    ...d.pruebas.map((p) => valTarjeta(p, d.nodos || [])));
}
