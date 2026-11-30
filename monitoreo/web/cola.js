// ---------------------------------------------------------------- E15 · «Cola de Forms» (solo laboratorio)
// Varios expedientes desde una pantalla: se marcan, se elige el perfil una vez y «Preparar el siguiente» va uno a uno
// (Forms rellena y verifica; el envío lo confirma la persona en Forms). La situación de cada expediente en Forms se
// actualiza sola y, cuando aparece el resultado, queda en su historial sin pulsar «Comprobar». Lo ya recibido, por
// revisar o duplicado no se puede volver a preparar desde aquí (y Forms, además, bloquea el reenvío).
const COLA_V = {
  SIN_ENVIO: ["", "Pendiente"], NO_RECIBIDO: ["b-warn", "No recibido"], RECIBIDO: ["b-ok", "Recibido"],
  POR_REVISAR: ["b-warn", "Por revisar en Forms"], DUPLICADO: ["b-bad", "¡Duplicado!"], SIN_REFERENCIA: ["b-bad", "Sin referencia"],
};
const COLA_ACTIVOS = ["NUEVO", "INCOMPLETO", "EN_VALIDACION", "LISTO", "ASIGNADO", "CAPTURA_EN_PROCESO", "RESERVACION_PENDIENTE", "REVISION"];
const colaS = () => (S.cola = S.cola || { sel: new Set(JSON.parse(localStorage.getItem("cauce.cola.sel") || "[]")), registrados: new Set(),
  preparados: new Set(), ocupado: false, ultimo: null });
const colaGuardar = (c) => localStorage.setItem("cauce.cola.sel", JSON.stringify([...c.sel]));

async function colaPreparar(c, fila, perfil, etapas) {
  c.ocupado = fila.codigo; c.ultimo = null; refresh(true);
  try {
    const r = await api(`/api/expedientes/${fila.id}/forms-puesto/preparar`, { method: "POST", body: { perfil, por_etapas: etapas } });
    const v = r.veredicto, persona = v && v.veredicto === "NECESITA_PERSONA";
    c.preparados.add(fila.id);
    c.ultimo = { codigo: fila.codigo, ok: r.verificado && r.envio_permitido && !persona, persona, url: r.forms_url,
      texto: persona ? `Forms se detuvo en la etapa ${v.etapa || "?"}: ${v.detalle || v.motivo}` :
        (r.verificado && r.envio_permitido ? "rellenado y verificado: revíselo en Forms y confirme con ENVIAR" :
          (r.motivo || (r.faltan && r.faltan.length ? "faltan datos: " + r.faltan.join(", ") : "con diferencias: no se puede enviar"))) };
  } catch (e) { c.ultimo = { codigo: fila.codigo, ok: false, texto: e.message }; }
  finally { c.ocupado = false; refresh(true); }
}

async function viewCola() {
  const c = colaS();
  const [lista, st] = await Promise.all([api("/api/expedientes?limit=200"), api("/api/forms-puesto")]);
  const activos = lista.filter((e) => COLA_ACTIVOS.includes(e.estado) && !e.anonimizado).slice(0, 40);
  const head = h("div", { class: "page-head" }, h("div", {}, h("h1", {}, "Cola de Forms"),
    h("div", { class: "muted" }, "Prepare varios expedientes seguidos. Forms rellena y verifica cada uno; usted confirma el envío en Forms. Laboratorio: datos ficticios.")));
  if (!st.disponible) return h("div", { id: "cola" }, head, card(null, h("p", {}, h("span", { class: "badge b-warn" }, "Forms no disponible"), " ", st.motivo || ""),
    h("p", {}, h("a", { href: "#cauce" }, "Ir a «Estado de Cauce»"))));
  const sit = activos.length ? await api("/api/forms-puesto/cola?ids=" + activos.map((e) => e.id).join(",")) : { disponible: true, expedientes: [] };
  const por = Object.fromEntries((sit.expedientes || []).map((x) => [x.id, x]));
  // el resultado que aparece en Forms queda en el historial del expediente, una vez, sin pulsar nada
  for (const x of sit.expedientes || []) {
    if (c.preparados.has(x.id) && !c.registrados.has(x.id) && ["RECIBIDO", "POR_REVISAR", "DUPLICADO"].includes(x.veredicto)) {
      c.registrados.add(x.id);
      api(`/api/expedientes/${x.id}/forms-puesto/conciliar`, { method: "POST" }).catch(() => c.registrados.delete(x.id));
    }
  }
  const aprobados = (st.perfiles || []).filter((p) => p.estado === "aprobado");
  const sel = h("select", { id: "cola-perfil", "aria-label": "Perfil de formulario" }, aprobados.map((p) => h("option", { value: p.archivo }, p.nombre || p.archivo)));
  const rec = localStorage.getItem("cauce.forms.perfil");
  if (rec && aprobados.some((p) => p.archivo === rec)) sel.value = rec;
  const etapas = h("input", { type: "checkbox", id: "cola-etapas" });
  etapas.checked = localStorage.getItem("cauce.forms.etapas." + sel.value) === "1";
  sel.addEventListener("change", () => { localStorage.setItem("cauce.forms.perfil", sel.value); etapas.checked = localStorage.getItem("cauce.forms.etapas." + sel.value) === "1"; });
  etapas.addEventListener("change", () => localStorage.setItem("cauce.forms.etapas." + sel.value, etapas.checked ? "1" : "0"));
  const preparables = activos.filter((e) => (por[e.id] || {}).preparable);
  // preparado en esta sesión y aún sin resultado en Forms: falta que la persona confirme ENVIAR; no se ofrece otra vez
  const esperando = (e) => c.preparados.has(e.id) && ["SIN_ENVIO", "NO_RECIBIDO"].includes((por[e.id] || {}).veredicto);
  const siguiente = preparables.find((e) => c.sel.has(e.id) && !esperando(e));
  const marcados = activos.filter((e) => c.sel.has(e.id));
  const hechos = marcados.filter((e) => ["RECIBIDO"].includes((por[e.id] || {}).veredicto)).length;
  const btn = h("button", { class: "btn primary", id: "cola-siguiente", disabled: !siguiente || c.ocupado || !aprobados.length ? true : null },
    c.ocupado ? `Preparando ${c.ocupado}…` : siguiente ? `Preparar el siguiente (${siguiente.codigo})` : "Nada pendiente en la selección");
  btn.addEventListener("click", () => siguiente && colaPreparar(c, siguiente, sel.value, etapas.checked));
  const todos = h("input", { type: "checkbox", id: "cola-todos", "aria-label": "Marcar todos los pendientes" });
  todos.checked = preparables.length > 0 && preparables.every((e) => c.sel.has(e.id));
  todos.addEventListener("change", () => { preparables.forEach((e) => todos.checked ? c.sel.add(e.id) : c.sel.delete(e.id)); colaGuardar(c); refresh(true); });
  const u = c.ultimo;
  return h("div", { id: "cola" }, head,
    h("div", { class: "grid kpis" },
      kpi("Marcados", h("span", { id: "cola-marcados" }, num(marcados.length)), `${hechos} recibido(s)`),
      kpi("Pendientes de preparar", num(marcados.filter((e) => (por[e.id] || {}).preparable).length), "en la selección"),
      kpi("Por revisar en Forms", num((sit.expedientes || []).filter((x) => ["POR_REVISAR", "DUPLICADO"].includes(x.veredicto)).length), "no se vuelven a preparar"),
      kpi("Modalidad de Forms", st.modalidad || "—", "el envío lo confirma una persona")),
    h("div", { class: "section" }, card("Preparar",
      aprobados.length ? h("div", { class: "form cola-barra" }, field("Perfil", sel),
        h("label", { class: "check" }, etapas, " Varias etapas"), btn, abrirForms(st.url))
        : h("p", { class: "muted" }, "No hay perfiles aprobados en Forms: apruebe uno en Forms."),
      u ? h("p", { id: "cola-ultimo", class: u.ok ? "" : "error" }, h("span", { class: "badge " + (u.ok ? "b-ok" : u.persona ? "b-warn" : "b-bad") }, u.codigo), " ", u.texto) : null)),
    h("div", { class: "section" }, card(`Expedientes activos (${activos.length})`,
      activos.length ? table([
        { t: todos, f: (e) => {
          const x = por[e.id] || {};
          const cb = h("input", { type: "checkbox", "data-cola": e.id, disabled: x.preparable || c.sel.has(e.id) ? null : true, "aria-label": "Marcar " + e.codigo });
          cb.checked = c.sel.has(e.id);
          cb.addEventListener("change", () => { cb.checked ? c.sel.add(e.id) : c.sel.delete(e.id); colaGuardar(c); refresh(true); });
          return cb; } },
        { t: "Expediente", f: (e) => h("a", { href: "#", onclick: (ev) => { ev.preventDefault(); showExpediente(e.id); } }, h("b", {}, e.codigo)) },
        { t: "Trámite", f: (e) => e.tipo_tramite || "—" },
        { t: "Estado", f: (e) => e.estado.replace(/_/g, " ") },
        { t: "En Forms", f: (e) => { const x = por[e.id] || {}; const v = esperando(e) ? ["b-info", "Preparado: falta ENVIAR en Forms"] : (COLA_V[x.veredicto] || ["", x.veredicto || "—"]);
          return h("span", { class: "badge " + v[0], "data-cola-veredicto": x.veredicto || "" }, v[1] + (x.folio ? " · " + x.folio : "")); } },
        { t: "", f: (e) => { const x = por[e.id] || {};
          const b = h("button", { class: "btn small", disabled: !x.preparable || c.ocupado || !aprobados.length ? true : null }, "Preparar");
          b.addEventListener("click", () => colaPreparar(c, e, sel.value, etapas.checked));
          return b; } }], activos)
        : h("p", { class: "muted" }, "No hay expedientes activos que usted pueda ver."))));
}
