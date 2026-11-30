// ---------------------------------------------------------------- E15 · «Cola de Forms» (solo laboratorio)
// Varios expedientes desde una pantalla: se marcan, se elige el perfil una vez y «Preparar el siguiente» va uno a uno
// (Forms rellena y verifica; el envío lo confirma la persona en Forms, modalidad supervisada). La situación de cada
// expediente en Forms se actualiza sola y, cuando aparece el resultado, queda en su historial sin pulsar «Comprobar».
// Lo ya recibido, por revisar o duplicado no se puede volver a preparar desde aquí (y Forms, además, bloquea el reenvío).
const COLA_V = {
  SIN_ENVIO: ["", "Pendiente"], NO_RECIBIDO: ["b-warn", "No recibido"], RECIBIDO: ["b-ok", "Recibido"],
  POR_REVISAR: ["b-warn", "Por revisar en Forms"], DUPLICADO: ["b-bad", "¡Duplicado!"], SIN_REFERENCIA: ["b-bad", "Sin referencia"],
  ESPERANDO: ["b-info", "Preparado: falta ENVIAR en Forms"],
};
const COLA_FILTROS = [["todos", "Todos"], ["pendientes", "Pendientes"], ["esperando", "Preparados (falta ENVIAR)"],
  ["recibidos", "Recibidos"], ["revisar", "Por revisar"], ["marcados", "Marcados"]];
const COLA_ACTIVOS = ["NUEVO", "INCOMPLETO", "EN_VALIDACION", "LISTO", "ASIGNADO", "CAPTURA_EN_PROCESO", "RESERVACION_PENDIENTE", "REVISION"];
const COLA_PAGINA = 15;
const colaS = () => (S.cola = S.cola || { sel: new Set(JSON.parse(localStorage.getItem("cauce.cola.sel") || "[]")), registrados: new Set(),
  preparados: new Set(), ocupado: false, ultimo: null, filtro: "todos", buscar: "", pagina: 0, sit: null, sitEn: 0 });
const colaGuardar = (c) => localStorage.setItem("cauce.cola.sel", JSON.stringify([...c.sel]));

function colaTramo(cls, frac) {      // ancho por CSSOM (la CSP no admite estilos en línea)
  const s = h("span", { class: cls }); s.style.width = Math.round(Math.max(0, Math.min(1, frac)) * 1000) / 10 + "%"; return s;
}

async function colaPreparar(c, fila, perfil, etapas) {
  c.ocupado = fila.codigo; c.ultimo = null; refresh(true);
  try {
    const r = await api(`/api/expedientes/${fila.id}/forms-puesto/preparar`, { method: "POST", body: { perfil, por_etapas: etapas } });
    const v = r.veredicto, persona = v && v.veredicto === "NECESITA_PERSONA";
    c.preparados.add(fila.id);
    c.ultimo = { id: fila.id, codigo: fila.codigo, ok: r.verificado && r.envio_permitido && !persona, persona,
      texto: persona ? `Forms se detuvo en la etapa ${v.etapa || "?"}: ${v.detalle || v.motivo}` :
        (r.verificado && r.envio_permitido ? "rellenado y verificado: revíselo en Forms y confirme con ENVIAR" :
          (r.motivo || (r.faltan && r.faltan.length ? "faltan datos: " + r.faltan.join(", ") : "con diferencias: no se puede enviar"))) };
  } catch (e) { c.ultimo = { id: fila.id, codigo: fila.codigo, ok: false, texto: e.message }; }
  finally { c.ocupado = false; c.sitEn = 0; refresh(true); }
}

async function viewCola() {
  const c = colaS();
  const [lista, st] = await Promise.all([api("/api/expedientes?limit=500"), api("/api/forms-puesto")]);
  const activos = lista.filter((e) => COLA_ACTIVOS.includes(e.estado) && !e.anonimizado);
  const head = h("div", { class: "page-head" }, h("div", {}, h("h1", {}, "Cola de Forms"),
    h("div", { class: "muted" }, "Prepare varios expedientes seguidos. Forms rellena y verifica cada uno; usted confirma el envío en Forms. Laboratorio: datos ficticios.")));
  if (!st.disponible) return h("div", { id: "cola" }, head, card(null, h("p", {}, h("span", { class: "badge b-warn" }, "Forms no disponible"), " ", st.motivo || ""),
    h("p", {}, h("a", { href: "#cauce" }, "Ir a «Estado de Cauce»"))));
  // situación en Forms de todos los activos (una consulta; se reutiliza unos segundos entre repintados)
  if (!c.sit || Date.now() - c.sitEn > 6000) {
    c.sit = activos.length ? await api("/api/forms-puesto/cola?ids=" + activos.map((e) => e.id).join(",")) : { expedientes: [] };
    c.sitEn = Date.now();
  }
  const por = Object.fromEntries((c.sit.expedientes || []).map((x) => [x.id, x]));
  for (const x of c.sit.expedientes || []) {          // el resultado queda en el historial del expediente, una vez
    if (c.preparados.has(x.id) && !c.registrados.has(x.id) && ["RECIBIDO", "POR_REVISAR", "DUPLICADO"].includes(x.veredicto)) {
      c.registrados.add(x.id);
      api(`/api/expedientes/${x.id}/forms-puesto/conciliar`, { method: "POST" }).catch(() => c.registrados.delete(x.id));
    }
  }
  const esperando = (e) => c.preparados.has(e.id) && ["SIN_ENVIO", "NO_RECIBIDO"].includes((por[e.id] || {}).veredicto);
  const situ = (e) => esperando(e) ? "ESPERANDO" : (por[e.id] || {}).veredicto || "SIN_ENVIO";
  const aprobados = (st.perfiles || []).filter((p) => p.estado === "aprobado");
  const sel = h("select", { id: "cola-perfil", "aria-label": "Perfil de formulario" }, aprobados.map((p) => h("option", { value: p.archivo }, p.nombre || p.archivo)));
  const rec = localStorage.getItem("cauce.forms.perfil");
  if (rec && aprobados.some((p) => p.archivo === rec)) sel.value = rec;
  const etapas = h("input", { type: "checkbox", id: "cola-etapas" });
  etapas.checked = localStorage.getItem("cauce.forms.etapas." + sel.value) === "1";
  sel.addEventListener("change", () => { localStorage.setItem("cauce.forms.perfil", sel.value); etapas.checked = localStorage.getItem("cauce.forms.etapas." + sel.value) === "1"; });
  etapas.addEventListener("change", () => localStorage.setItem("cauce.forms.etapas." + sel.value, etapas.checked ? "1" : "0"));
  const preparable = (e) => (por[e.id] || {}).preparable && !esperando(e);
  const siguiente = activos.find((e) => c.sel.has(e.id) && preparable(e));
  // progreso de la selección
  const marcados = activos.filter((e) => c.sel.has(e.id));
  const cuenta = (k) => marcados.filter((e) => situ(e) === k).length;
  const hechos = cuenta("RECIBIDO"), revisar = cuenta("POR_REVISAR") + cuenta("DUPLICADO"), espera = cuenta("ESPERANDO");
  const pendientes = marcados.length - hechos - revisar - espera;
  const progreso = marcados.length ? h("div", { class: "cola-progreso", id: "cola-progreso" },
    h("div", { class: "cola-barra-progreso" },
      colaTramo("p-ok", hechos / marcados.length), colaTramo("p-info", espera / marcados.length), colaTramo("p-warn", revisar / marcados.length)),
    h("span", { class: "muted" }, `${hechos} de ${marcados.length} recibidos · ${espera} esperan ENVIAR · ${revisar} por revisar · ${pendientes} por preparar`)) : null;
  // filtros, búsqueda y paginación
  const buscar = h("input", { id: "cola-buscar", type: "search", placeholder: "Buscar por código…", value: c.buscar, autocomplete: "off" });
  buscar.addEventListener("input", () => { c.buscar = buscar.value; c.pagina = 0; S.dirty = false; refresh(true); setTimeout(() => { const b = $("cola-buscar"); if (b) { b.focus(); b.setSelectionRange(b.value.length, b.value.length); } }, 0); });
  const filtros = h("div", { class: "chips", role: "group", "aria-label": "Filtrar" }, COLA_FILTROS.map(([k, t]) =>
    h("button", { class: "chip" + (c.filtro === k ? " on" : ""), "data-filtro": k, onclick: () => { c.filtro = k; c.pagina = 0; refresh(true); } }, t)));
  const pasa = (e) => {
    const s = situ(e);
    if (c.buscar && !e.codigo.toLowerCase().includes(c.buscar.trim().toLowerCase())) return false;
    return c.filtro === "todos" || (c.filtro === "pendientes" && (s === "SIN_ENVIO" || s === "NO_RECIBIDO")) || (c.filtro === "esperando" && s === "ESPERANDO")
      || (c.filtro === "recibidos" && s === "RECIBIDO") || (c.filtro === "revisar" && (s === "POR_REVISAR" || s === "DUPLICADO")) || (c.filtro === "marcados" && c.sel.has(e.id));
  };
  const filtrados = activos.filter(pasa);
  const paginas = Math.max(1, Math.ceil(filtrados.length / COLA_PAGINA));
  c.pagina = Math.min(c.pagina, paginas - 1);
  const pagina = filtrados.slice(c.pagina * COLA_PAGINA, (c.pagina + 1) * COLA_PAGINA);
  const nav = h("div", { class: "actions cola-paginas" },
    h("button", { class: "btn small ghost", id: "cola-anterior", disabled: c.pagina === 0 ? true : null, onclick: () => { c.pagina--; refresh(true); } }, "‹ Anterior"),
    h("span", { class: "muted" }, `Página ${c.pagina + 1} de ${paginas} · ${filtrados.length} expediente(s)`),
    h("button", { class: "btn small ghost", id: "cola-siguiente-pagina", disabled: c.pagina >= paginas - 1 ? true : null, onclick: () => { c.pagina++; refresh(true); } }, "Siguiente ›"));
  const btn = h("button", { class: "btn primary", id: "cola-siguiente", disabled: !siguiente || c.ocupado || !aprobados.length ? true : null },
    c.ocupado ? `Preparando ${c.ocupado}…` : siguiente ? `Preparar el siguiente (${siguiente.codigo})` : "Nada pendiente en la selección");
  btn.addEventListener("click", () => siguiente && colaPreparar(c, siguiente, sel.value, etapas.checked));
  const visiblesPreparables = pagina.filter(preparable);
  const todos = h("input", { type: "checkbox", id: "cola-todos", "aria-label": "Marcar los pendientes de esta página" });
  todos.checked = visiblesPreparables.length > 0 && visiblesPreparables.every((e) => c.sel.has(e.id));
  todos.addEventListener("change", () => { visiblesPreparables.forEach((e) => todos.checked ? c.sel.add(e.id) : c.sel.delete(e.id)); colaGuardar(c); refresh(true); });
  // el último mensaje se actualiza con lo que diga Forms (no se queda en «confirme con ENVIAR» si ya hay folio)
  let u = c.ultimo;
  if (u && u.ok && por[u.id]) {
    const x = por[u.id];
    if (x.veredicto === "RECIBIDO") u = { ...u, texto: `recibido por el portal · folio ${x.folio || "—"}. Queda en su historial.` };
    else if (x.veredicto === "POR_REVISAR" || x.veredicto === "DUPLICADO") u = { ...u, ok: false, persona: true, texto: "resultado incierto: revíselo en Forms antes de nada." };
  }
  return h("div", { id: "cola" }, head,
    h("div", { class: "grid kpis" },
      kpi("Marcados", h("span", { id: "cola-marcados" }, num(marcados.length)), `${hechos} recibido(s)`),
      kpi("Por preparar", num(pendientes), "en la selección"),
      kpi("Esperan ENVIAR", num(espera), "confírmelos en Forms"),
      kpi("Por revisar en Forms", num(revisar), "no se vuelven a preparar")),
    h("div", { class: "section" }, card("Preparar",
      aprobados.length ? h("div", { class: "form cola-barra" }, field("Perfil", sel),
        h("label", { class: "check" }, etapas, " Varias etapas"), btn, abrirForms(st.url))
        : h("p", { class: "muted" }, "No hay perfiles aprobados en Forms: créelo con el asistente de Forms («Abrir Forms»)."),
      progreso,
      u ? h("p", { id: "cola-ultimo", class: u.ok ? "" : "error" }, h("span", { class: "badge " + (u.ok ? "b-ok" : u.persona ? "b-warn" : "b-bad") }, u.codigo), " ", u.texto) : null)),
    h("div", { class: "section" }, card(`Expedientes activos (${activos.length})`,
      h("div", { class: "cola-filtros" }, buscar, filtros),
      pagina.length ? table([
        { t: todos, f: (e) => {
          const cb = h("input", { type: "checkbox", "data-cola": e.id, disabled: preparable(e) || c.sel.has(e.id) ? null : true, "aria-label": "Marcar " + e.codigo });
          cb.checked = c.sel.has(e.id);
          cb.addEventListener("change", () => { cb.checked ? c.sel.add(e.id) : c.sel.delete(e.id); colaGuardar(c); refresh(true); });
          return cb; } },
        { t: "Expediente", f: (e) => h("a", { href: "#", onclick: (ev) => { ev.preventDefault(); showExpediente(e.id); } }, h("b", {}, e.codigo)) },
        { t: "Trámite", f: (e) => e.tipo_tramite || "—" },
        { t: "Estado", f: (e) => e.estado.replace(/_/g, " ") },
        { t: "En Forms", f: (e) => { const x = por[e.id] || {}; const s = situ(e); const v = COLA_V[s] || ["", s];
          return h("span", { class: "badge " + v[0], "data-cola-veredicto": s }, v[1] + (x.folio ? " · " + x.folio : "")); } },
        { t: "", f: (e) => {
          const b = h("button", { class: "btn small", disabled: !preparable(e) || c.ocupado || !aprobados.length ? true : null }, "Preparar");
          b.addEventListener("click", () => colaPreparar(c, e, sel.value, etapas.checked));
          return b; } }], pagina)
        : h("p", { class: "muted" }, activos.length ? "Ningún expediente coincide con el filtro." : "No hay expedientes activos que usted pueda ver."),
      nav)));
}
