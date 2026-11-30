// ---------------------------------------------------------------- E15 · «Cola de Forms» (solo laboratorio)
// Varios expedientes desde una pantalla: se marcan, se elige el perfil una vez y «Preparar el siguiente» va uno a uno
// (Forms rellena y verifica). La revisión y la confirmación supervisada (escribir ENVIAR) se hacen AQUÍ, expediente por
// expediente, sin cambiar de pestaña: Monitor pide a Forms que envíe SOLO el expediente que Forms tiene preparado y
// verificado. La situación en Forms (preparado, con diferencias, recibido, por revisar) se consulta a Forms en cada
// repintado, así que sobrevive a recargar la página. Lo ya recibido, por revisar o duplicado no se puede volver a preparar
// (Monitor lo rechaza y Forms, además, bloquea el reenvío). «Formulario recibido» no es una cita confirmada.
const COLA_V = {
  PENDIENTE: ["", "Pendiente de preparar"], NO_RECIBIDO: ["b-warn", "No recibido: se puede preparar otra vez"],
  PREPARADO: ["b-info", "Preparado y verificado: falta confirmar"], DIFERENCIAS: ["b-bad", "Con diferencias: no se envía"],
  RECIBIDO: ["b-ok", "Formulario recibido"], POR_REVISAR: ["b-warn", "Por revisar en Forms"], DUPLICADO: ["b-bad", "¡Duplicado!"],
  SIN_REFERENCIA: ["b-bad", "Sin referencia"],
};
const COLA_FILTROS = [["todos", "Todos"], ["pendientes", "Pendientes"], ["esperando", "Preparados (falta confirmar)"],
  ["diferencias", "Con diferencias"], ["recibidos", "Recibidos"], ["revisar", "Por revisar"], ["marcados", "Marcados"]];
const COLA_ACTIVOS = ["NUEVO", "INCOMPLETO", "EN_VALIDACION", "LISTO", "ASIGNADO", "CAPTURA_EN_PROCESO", "RESERVACION_PENDIENTE", "REVISION"];
const COLA_PAGINA = 15;
const COLA_FINAL = ["RECIBIDO", "POR_REVISAR", "DUPLICADO"];
const colaLeer = (k) => new Set(JSON.parse(localStorage.getItem(k) || "[]"));
const colaS = () => (S.cola = S.cola || { sel: colaLeer("cauce.cola.sel"), registrados: new Set(), preparados: colaLeer("cauce.cola.prep"),
  ocupado: false, ultimo: null, filtro: "todos", buscar: "", pagina: 0, sit: null, sitEn: 0, frase: "" });
const colaGuardar = (c) => { localStorage.setItem("cauce.cola.sel", JSON.stringify([...c.sel])); localStorage.setItem("cauce.cola.prep", JSON.stringify([...c.preparados])); };

// La situación de un expediente en Forms, con lo que Forms dice AHORA (no lo que recuerda esta página).
function colaSitu(x) {
  if (!x) return "PENDIENTE";
  if (["RECIBIDO", "POR_REVISAR", "DUPLICADO", "SIN_REFERENCIA"].includes(x.veredicto)) return x.veredicto;
  if (x.en_forms === "PREPARADO") return "PREPARADO";
  if (x.en_forms === "CON_DIFERENCIAS") return "DIFERENCIAS";
  return x.veredicto === "NO_RECIBIDO" ? "NO_RECIBIDO" : "PENDIENTE";
}

async function colaSituacion(c, ids, forzar) {
  if (forzar || !c.sit || Date.now() - c.sitEn > 6000) {
    c.sit = ids.length ? await api("/api/forms-puesto/cola?ids=" + ids.join(",")) : { expedientes: [] };
    c.sitEn = Date.now();
  }
  return Object.fromEntries((c.sit.expedientes || []).map((x) => [x.id, x]));
}

function colaTramo(cls, frac) {      // ancho por CSSOM (la CSP no admite estilos en línea)
  const s = h("span", { class: cls }); s.style.width = Math.round(Math.max(0, Math.min(1, frac)) * 1000) / 10 + "%"; return s;
}

async function colaPreparar(c, fila, perfil, etapas) {
  c.ocupado = fila.codigo; c.ultimo = null; c.frase = ""; refresh(true);
  try {
    const r = await api(`/api/expedientes/${fila.id}/forms-puesto/preparar`, { method: "POST", body: { perfil, por_etapas: etapas } });
    const v = r.veredicto, persona = v && v.veredicto === "NECESITA_PERSONA";
    c.preparados.add(fila.id); colaGuardar(c);
    c.ultimo = { id: fila.id, codigo: fila.codigo, ok: r.verificado && r.envio_permitido && !persona, persona, campos: r.campos || [],
      texto: persona ? `Forms se detuvo en la etapa ${v.etapa || "?"}: ${v.detalle || v.motivo}` :
        (r.verificado && r.envio_permitido ? "rellenado y verificado: revíselo abajo y confirme con ENVIAR" :
          (r.motivo || (r.faltan && r.faltan.length ? "faltan datos: " + r.faltan.join(", ") : "con diferencias: Forms no lo enviará"))) };
  } catch (e) { c.ultimo = { id: fila.id, codigo: fila.codigo, ok: false, texto: e.message }; }
  finally { c.ocupado = false; c.sitEn = 0; refresh(true); }
}

async function colaEnviar(c, fila) {
  if (c.frase !== "ENVIAR") { toast("Escriba ENVIAR para confirmar el envío de " + fila.codigo, 5000); return; }
  c.ocupado = "enviar " + fila.codigo; S.dirty = false; refresh(true);
  try {
    const r = await api(`/api/expedientes/${fila.id}/forms-puesto/enviar`, { method: "POST", body: { frase: "ENVIAR" } });
    c.registrados.add(fila.id); c.preparados.delete(fila.id); colaGuardar(c);
    const ok = r.veredicto === "RECIBIDO";
    c.ultimo = { id: fila.id, codigo: fila.codigo, ok, persona: !ok,
      texto: ok ? `formulario recibido por el portal · folio ${r.folio}. Queda en su historial.` : (r.nota || "resultado sin confirmar: revíselo en Forms") };
  } catch (e) { c.ultimo = { id: fila.id, codigo: fila.codigo, ok: false, texto: e.message }; }
  finally { c.ocupado = false; c.frase = ""; c.sitEn = 0; S.dirty = false; refresh(true); }
}

function colaRevision(c, actual, dif, x) {
  if (actual) {
    const campos = c.ultimo && c.ultimo.id === actual.id ? c.ultimo.campos || [] : [];
    const boton = h("button", { class: "btn danger", id: "cola-confirmar", disabled: c.frase === "ENVIAR" && !c.ocupado ? null : true }, "Confirmar envío");
    const frase = h("input", { id: "cola-frase", autocomplete: "off", placeholder: "Escriba ENVIAR", value: c.frase, maxlength: 10, "aria-label": "Confirmación" });
    // mientras se escribe no se repinta (S.dirty), para no perder el foco ni lo escrito
    frase.addEventListener("input", () => { c.frase = frase.value.trim(); S.dirty = !!frase.value; boton.disabled = c.frase === "ENVIAR" && !c.ocupado ? null : true; });
    frase.addEventListener("keydown", (ev) => { if (ev.key === "Enter") colaEnviar(c, actual); });
    boton.addEventListener("click", () => colaEnviar(c, actual));
    return h("div", { class: "cola-revision", id: "cola-revision", "data-expediente": actual.codigo },
      h("h3", {}, `Revisar y confirmar · ${actual.codigo}`),
      h("p", {}, `Forms rellenó el formulario con el perfil «${(x[actual.id] || {}).perfil || "—"}» y verificó cada campo. `,
        "Al confirmar, Forms pulsa el botón de envío de ESTE expediente y espera el acuse del portal. Un envío por confirmación."),
      campos.length ? h("ul", { class: "cola-campos" }, campos.map((k) => h("li", {},
        h("span", { class: "badge " + (["ok", "ok_normalizado"].includes(k.estado) ? "b-ok" : k.estado === "omitido" ? "" : "b-bad") },
          ["ok", "ok_normalizado"].includes(k.estado) ? "verificado" : k.estado === "omitido" ? "sin dato" : "diferente"), " ", k.campo)))
        : h("p", { class: "muted" }, "Todos los campos del perfil quedaron verificados."),
      h("div", { class: "actions" }, frase, boton, abrirForms((S.colaForms || {}).url)),
      h("p", { class: "muted" }, "Si quiere ver el formulario relleno, «Abrir Forms» abre el puesto con su sesión. No hace falta para confirmar."));
  }
  if (dif) {
    const d = x[dif.id] || {};
    return h("div", { class: "cola-revision diferencias", id: "cola-revision", "data-expediente": dif.codigo },
      h("h3", {}, `${dif.codigo}: con diferencias, Forms no lo envía`),
      h("p", {}, (d.diferencias || []).length ? "Campos que no quedaron como se esperaba: " + d.diferencias.join(", ") + ". " : "",
        (d.faltan || []).length ? "Faltan datos: " + d.faltan.join(", ") + ". " : "",
        (d.diferencias || []).some((x) => /varias etapas/.test(x)) ? "Marque «Varias etapas» (o elija el perfil adecuado) y prepárelo de nuevo."
          : "Corrija los datos del expediente y vuelva a prepararlo."),
      h("div", { class: "actions" }, h("button", { class: "btn", onclick: () => showExpediente(dif.id) }, "Ver y corregir el expediente")));
  }
  return null;
}

async function viewCola() {
  const c = colaS();
  const [lista, st] = await Promise.all([api("/api/expedientes?limit=500"), api("/api/forms-puesto")]);
  S.colaForms = st;
  const activos = lista.filter((e) => COLA_ACTIVOS.includes(e.estado) && !e.anonimizado);
  const head = h("div", { class: "page-head" }, h("div", {}, h("h1", {}, "Cola de Forms"),
    h("div", { class: "muted" }, "Prepare, revise y confirme varios expedientes desde aquí, uno por uno. Forms rellena y verifica; usted confirma cada envío con ENVIAR. Laboratorio: datos ficticios.")));
  if (!st.disponible) return h("div", { id: "cola" }, head, card(null, h("p", {}, h("span", { class: "badge b-warn" }, "Forms no disponible"), " ", st.motivo || ""),
    h("p", {}, h("a", { href: "#cauce" }, "Ir a «Estado de Cauce»"))));
  const por = await colaSituacion(c, activos.map((e) => e.id));
  for (const x of c.sit.expedientes || []) {           // el resultado de un envío hecho en Forms queda en el historial, una vez
    if (["PREPARADO", "CON_DIFERENCIAS"].includes(x.en_forms) && !c.preparados.has(x.id)) { c.preparados.add(x.id); colaGuardar(c); }
    if (c.preparados.has(x.id) && !c.registrados.has(x.id) && COLA_FINAL.includes(x.veredicto)) {
      c.registrados.add(x.id); c.preparados.delete(x.id); colaGuardar(c);
      api(`/api/expedientes/${x.id}/forms-puesto/conciliar`, { method: "POST" }).catch(() => c.registrados.delete(x.id));
    }
  }
  const situ = (e) => colaSitu(por[e.id]);
  const aprobados = (st.perfiles || []).filter((p) => p.estado === "aprobado");
  const sel = h("select", { id: "cola-perfil", "aria-label": "Perfil de formulario" }, aprobados.map((p) => h("option", { value: p.archivo }, p.nombre || p.archivo)));
  const rec = localStorage.getItem("cauce.forms.perfil");
  if (rec && aprobados.some((p) => p.archivo === rec)) sel.value = rec;
  const etapas = h("input", { type: "checkbox", id: "cola-etapas" });
  etapas.checked = localStorage.getItem("cauce.forms.etapas." + sel.value) === "1";
  sel.addEventListener("change", () => { localStorage.setItem("cauce.forms.perfil", sel.value); etapas.checked = localStorage.getItem("cauce.forms.etapas." + sel.value) === "1"; });
  etapas.addEventListener("change", () => localStorage.setItem("cauce.forms.etapas." + sel.value, etapas.checked ? "1" : "0"));
  const preparable = (e) => (por[e.id] || {}).preparable && situ(e) !== "PREPARADO";
  const actual = activos.find((e) => situ(e) === "PREPARADO");
  const dif = activos.find((e) => situ(e) === "DIFERENCIAS");
  const siguiente = activos.find((e) => c.sel.has(e.id) && preparable(e) && situ(e) !== "DIFERENCIAS");
  // progreso de la selección
  const marcados = activos.filter((e) => c.sel.has(e.id));
  const cuenta = (...k) => marcados.filter((e) => k.includes(situ(e))).length;
  const hechos = cuenta("RECIBIDO"), revisar = cuenta("POR_REVISAR", "DUPLICADO"), espera = cuenta("PREPARADO"), difs = cuenta("DIFERENCIAS");
  const pendientes = marcados.length - hechos - revisar - espera - difs;
  const progreso = marcados.length ? h("div", { class: "cola-progreso", id: "cola-progreso" },
    h("div", { class: "cola-barra-progreso" },
      colaTramo("p-ok", hechos / marcados.length), colaTramo("p-info", espera / marcados.length), colaTramo("p-warn", (revisar + difs) / marcados.length)),
    h("span", { class: "muted" }, `${hechos} de ${marcados.length} recibidos · ${espera} por confirmar · ${difs} con diferencias · ${revisar} por revisar · ${pendientes} por preparar`)) : null;
  // filtros, búsqueda y paginación
  const buscar = h("input", { id: "cola-buscar", type: "search", placeholder: "Buscar por código…", value: c.buscar, autocomplete: "off" });
  buscar.addEventListener("input", () => { c.buscar = buscar.value; c.pagina = 0; S.dirty = false; refresh(true); setTimeout(() => { const b = $("cola-buscar"); if (b) { b.focus(); b.setSelectionRange(b.value.length, b.value.length); } }, 0); });
  const filtros = h("div", { class: "chips", role: "group", "aria-label": "Filtrar" }, COLA_FILTROS.map(([k, t]) =>
    h("button", { class: "chip" + (c.filtro === k ? " on" : ""), "data-filtro": k, onclick: () => { c.filtro = k; c.pagina = 0; refresh(true); } }, t)));
  const pasa = (e) => {
    const s = situ(e);
    if (c.buscar && !e.codigo.toLowerCase().includes(c.buscar.trim().toLowerCase())) return false;
    return c.filtro === "todos" || (c.filtro === "pendientes" && (s === "PENDIENTE" || s === "NO_RECIBIDO")) || (c.filtro === "esperando" && s === "PREPARADO")
      || (c.filtro === "diferencias" && s === "DIFERENCIAS") || (c.filtro === "recibidos" && s === "RECIBIDO")
      || (c.filtro === "revisar" && (s === "POR_REVISAR" || s === "DUPLICADO")) || (c.filtro === "marcados" && c.sel.has(e.id));
  };
  const filtrados = activos.filter(pasa);
  const paginas = Math.max(1, Math.ceil(filtrados.length / COLA_PAGINA));
  c.pagina = Math.min(c.pagina, paginas - 1);
  const pagina = filtrados.slice(c.pagina * COLA_PAGINA, (c.pagina + 1) * COLA_PAGINA);
  const nav = h("div", { class: "actions cola-paginas" },
    h("button", { class: "btn small ghost", id: "cola-anterior", disabled: c.pagina === 0 ? true : null, onclick: () => { c.pagina--; refresh(true); } }, "‹ Anterior"),
    h("span", { class: "muted" }, `Página ${c.pagina + 1} de ${paginas} · ${filtrados.length} expediente(s)`),
    h("button", { class: "btn small ghost", id: "cola-siguiente-pagina", disabled: c.pagina >= paginas - 1 ? true : null, onclick: () => { c.pagina++; refresh(true); } }, "Siguiente ›"));
  // Forms tiene UN expediente preparado a la vez: mientras haya uno por confirmar, no se prepara otro encima
  const btn = h("button", { class: "btn primary", id: "cola-siguiente", disabled: !siguiente || c.ocupado || actual || !aprobados.length ? true : null },
    c.ocupado ? (String(c.ocupado).startsWith("enviar") ? `Enviando ${c.ocupado.slice(7)}…` : `Preparando ${c.ocupado}…`)
      : actual ? `Confirme antes ${actual.codigo}` : siguiente ? `Preparar el siguiente (${siguiente.codigo})` : "Nada pendiente en la selección");
  btn.addEventListener("click", () => siguiente && colaPreparar(c, siguiente, sel.value, etapas.checked));
  const visiblesPreparables = pagina.filter(preparable);
  const todos = h("input", { type: "checkbox", id: "cola-todos", "aria-label": "Marcar los pendientes de esta página" });
  todos.checked = visiblesPreparables.length > 0 && visiblesPreparables.every((e) => c.sel.has(e.id));
  todos.addEventListener("change", () => { visiblesPreparables.forEach((e) => todos.checked ? c.sel.add(e.id) : c.sel.delete(e.id)); colaGuardar(c); refresh(true); });
  // el último mensaje se actualiza con lo que diga Forms (no se queda en «confirme» si ya hay folio)
  let u = c.ultimo;
  if (u && por[u.id]) {
    const s = situ({ id: u.id });
    if (s === "RECIBIDO") u = { ...u, ok: true, persona: false, texto: `formulario recibido por el portal · folio ${por[u.id].folio || "—"}. Queda en su historial.` };
    else if (s === "POR_REVISAR" || s === "DUPLICADO") u = { ...u, ok: false, persona: true, texto: "resultado incierto: revíselo en Forms antes de nada (no se reenvía)." };
  }
  return h("div", { id: "cola" }, head,
    h("div", { class: "grid kpis" },
      kpi("Marcados", h("span", { id: "cola-marcados" }, num(marcados.length)), `${pendientes} por preparar`),
      kpi("Por confirmar", h("span", { id: "cola-por-confirmar" }, num(espera)), "preparados y verificados"),
      kpi("Con diferencias o por revisar", h("span", { id: "cola-con-problemas" }, num(difs + revisar)), "no se envían solos"),
      kpi("Formularios recibidos", h("span", { id: "cola-recibidos" }, num(hechos)), "la cita se confirma aparte")),
    h("div", { class: "section" }, card("Preparar, revisar y confirmar",
      aprobados.length ? h("div", { class: "form cola-barra" }, field("Perfil", sel),
        h("label", { class: "check" }, etapas, " Varias etapas"), btn, abrirForms(st.url))
        : h("p", { class: "muted" }, "No hay perfiles aprobados en Forms: créelo con el asistente de Forms («Abrir Forms»)."),
      progreso,
      u ? h("p", { id: "cola-ultimo", class: u.ok ? "" : "error" }, h("span", { class: "badge " + (u.ok ? "b-ok" : u.persona ? "b-warn" : "b-bad") }, u.codigo), " ", u.texto) : null,
      colaRevision(c, actual, dif, por))),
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
        { t: "Formulario", f: (e) => { const x = por[e.id] || {}; const s = situ(e); const v = COLA_V[s] || ["", s];
          return h("span", { class: "badge " + v[0], "data-cola-veredicto": s }, v[1] + (x.folio && s === "RECIBIDO" ? " · folio " + x.folio : "")); } },
        { t: "Cita", f: (e) => h("span", { class: "muted" }, ["CONFIRMADO", "CERRADO"].includes(e.estado) ? "confirmada" : "sin confirmar") },
        { t: "", f: (e) => {
          const b = h("button", { class: "btn small", disabled: !preparable(e) || c.ocupado || actual || !aprobados.length ? true : null }, situ(e) === "DIFERENCIAS" ? "Preparar de nuevo" : "Preparar");
          b.addEventListener("click", () => colaPreparar(c, e, sel.value, etapas.checked));
          return b; } }], pagina)
        : h("p", { class: "muted" }, activos.length ? "Ningún expediente coincide con el filtro." : "No hay expedientes activos que usted pueda ver."),
      nav,
      h("p", { class: "muted" }, "«Formulario recibido» significa que el portal recibió el formulario y dio un folio de recepción. La cita se confirma aparte (Ventanilla o plan del día)."))));
}
