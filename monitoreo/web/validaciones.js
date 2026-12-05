// ---------------------------------------------------------------- E25 · Validaciones físicas A–G (laboratorio)
// Qué hacer, quién lo hace y qué cuenta como «pasa». Las lecturas son fotos de lo que Monitor ya lee de Network Engine
// (solo lectura). El veredicto lo calcula el servidor con las evidencias guardadas: aquí no hay botón de «aprobar».
const VAL_ESTADO = {
  SIN_EVIDENCIA: ["", "Sin evidencia"], EN_CURSO: ["b-info", "En curso"], PASA: ["b-ok", "Pasa (con evidencia)"],
  FALLA: ["b-bad", "Falla"], NO_CONCLUYENTE: ["b-warn", "No concluyente"], BLOQUEADO: ["b-warn", "Bloqueado"],
};
const VAL_REGISTRO_S = 15 * 60, VAL_PASO_S = 5;
const valReg = (window.__valReg = window.__valReg || {});      // registro automático en curso por prueba (E y F)

async function valLeer(pid, momento) {
  const r = await api(`/api/validaciones-fisicas/${pid}/lectura`, { method: "POST", body: { momento: momento || null } });
  return r;
}

function valRegistrar(pid) {
  if (valReg[pid]) return;
  const fin = Date.now() + VAL_REGISTRO_S * 1000;
  const paso = async () => {
    if (!valReg[pid]) return;
    if (Date.now() > fin) { delete valReg[pid]; refresh(true); return; }
    try { await valLeer(pid); } catch (e) { toast("Lectura fallida: " + e.message, 4000); }
    valReg[pid].t = setTimeout(paso, VAL_PASO_S * 1000);
  };
  valReg[pid] = { fin, t: null };
  paso();
}

function valParar(pid) {
  if (valReg[pid]) { clearTimeout(valReg[pid].t); delete valReg[pid]; }
}

function valEnlaces(x) {
  const e = x.enlaces || {};
  const k = (n, t) => h("span", { class: "badge " + (e[n] === "disponible" ? "b-ok" : e[n] ? "b-bad" : "") }, `${t}: ${e[n] ? (e[n] === "disponible" ? "sí" : "no") : "—"}`);
  return h("span", {}, k("ethernet", "Cable"), " ", k("wifi", "Wi‑Fi"), " ", k("telefono", "Teléfono"));
}

function valLecturas(p) {
  if (!p.lecturas.length) return null;
  const nodo = (x) => { const n = (x.nodos || [])[0]; return n ? `${n.disponibilidad || "—"}${x.publicador_al_dia ? "" : " (antigua)"}` : "—"; };
  const filas = p.lecturas.slice(-8).reverse();
  return h("details", { id: `val-${p.id}-lecturas` },
    h("summary", {}, `Lecturas guardadas (${p.n_lecturas})`),
    table([{ t: "Hora", f: (x) => new Date(x.ts * 1000).toLocaleTimeString() },
      { t: "Momento", f: (x) => x.momento || "—" },
      { t: "Enlaces", f: valEnlaces },
      { t: "Internet", f: (x) => x.internet || "—" },
      { t: "Nodo remoto", f: nodo }], filas));
}

function valTarjeta(p) {
  const v = p.veredicto, e = VAL_ESTADO[v.estado] || ["", v.estado];
  const reg = valReg[p.id];
  const acciones = [];
  const leer = (momento) => h("button", { class: "btn" + (momento ? "" : " primary"), "data-val-leer": p.id + (momento ? ":" + momento : ""),
    onclick: async () => { try { await valLeer(p.id, momento); toast("Lectura guardada"); refresh(true); } catch (err) { toast(err.message, 4000); } } },
    momento ? `Lectura «${momento}»` : "Tomar lectura");
  if (p.modo === "lecturas" || p.modo === "evidencia+lectura") acciones.push(leer());
  if (p.modo === "momentos") (p.momentos || []).forEach((m) => acciones.push(leer(m)));
  if (p.modo === "registro") {
    acciones.push(reg
      ? h("button", { class: "btn", onclick: () => { valParar(p.id); refresh(true); } }, `Parar registro (queda ${Math.max(0, Math.round((reg.fin - Date.now()) / 60000))} min)`)
      : h("button", { class: "btn primary", "data-val-registrar": p.id, onclick: () => { valRegistrar(p.id); refresh(true); } }, "Registrar 15 min"));
  }
  let caja = null;
  if (p.modo.startsWith("evidencia")) {
    const ta = h("textarea", { rows: p.id === "G" ? 1 : 4, style: "width:100%", placeholder: p.id === "G" ? "AAAA-MM-DD HH:MM" : "Pegue aquí el informe (JSON) o escriba BLOQUEADO y el motivo" });
    caja = h("form", { class: "section", onsubmit: async (ev) => {
      ev.preventDefault();
      try { await api(`/api/validaciones-fisicas/${p.id}/evidencia`, { method: "POST", body: { texto: ta.value } }); S.dirty = false; toast("Evidencia guardada"); refresh(true); }
      catch (err) { toast(err.message, 5000); }
    } }, ta, h("button", { class: "btn", type: "submit" }, p.id === "G" ? "Guardar la hora" : "Guardar evidencia"));
  }
  const ult = p.evidencias.length ? p.evidencias[p.evidencias.length - 1] : null;
  return h("section", { class: "card", id: `val-${p.id}`, "data-veredicto": v.estado },
    h("h2", {}, `${p.id} · ${p.titulo} `, h("span", { class: "badge " + e[0], "data-val-estado": v.estado }, e[1])),
    h("p", { class: "muted" }, "Quién: " + p.quien + (p.intentos ? ` · ${p.intentos} intento(s) anterior(es) guardados` : "")),
    h("ol", {}, p.pasos.map((s) => h("li", {}, s))),
    h("p", {}, h("b", {}, "Pasa si: "), p.criterio),
    h("p", { class: "aviso-origen" + (v.estado === "PASA" ? "" : " sim") }, h("b", {}, "Resultado: "), (v.motivos || []).join(" ")),
    acciones.length ? h("div", { class: "row-actions" }, ...acciones) : null,
    caja,
    ult ? h("p", { class: "muted" }, `Última evidencia: ${new Date(ult.ts * 1000).toLocaleString()} · ${ult.por} · ${String(ult.texto).slice(0, 120)}`) : null,
    valLecturas(p),
    (p.n_lecturas || p.evidencias.length) ? h("p", {}, h("button", { class: "btn ghost small", onclick: async () => {
      valParar(p.id);
      try { await api(`/api/validaciones-fisicas/${p.id}/nuevo-intento`, { method: "POST" }); toast("Intento apartado (no se borra)"); refresh(true); } catch (err) { toast(err.message, 4000); }
    } }, "Empezar un intento nuevo")) : null);
}

async function viewValidaciones() {
  const d = await api("/api/validaciones-fisicas");
  const pasan = d.pruebas.filter((p) => p.veredicto.estado === "PASA").length;
  return h("div", { id: "validaciones" },
    h("div", { class: "page-head" }, h("div", {}, h("h1", {}, "Validaciones físicas A–G"),
      h("div", { class: "muted" }, `${pasan} de ${d.pruebas.length} con evidencia suficiente · laboratorio · ${d.nota}`))),
    h("p", { class: "aviso-origen sim" }, "No haga cortes de red si alguien depende solo del acceso remoto a esta MSI. La salida pública (P4) sigue pendiente y no se comprueba aquí. ",
      "Estado en vivo: ", h("a", { href: "#red" }, "Red"), " · ", h("a", { href: "#jornada" }, "Jornada (nodos remotos)"), " · ", h("a", { href: "#cauce" }, "Estado de Cauce"), "."),
    ...d.pruebas.map(valTarjeta));
}
