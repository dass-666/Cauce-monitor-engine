/* v1.5 · Captura y reservaciones de LABORATORIO (portal de prueba propio, datos ficticios).
 * v1.6 · Modalidad POR DÍA: resumen, calendario mensual por sucursal con la hora real de la última
 *        verificación, recorrido visual del expediente, campos de captura manual y rechazo con motivo.
 * Usa las utilidades de app.js (h, api, act, badge, table, card, kpi, openDrawer...).
 * Todo el contenido dinámico se inserta como texto (nunca innerHTML con datos). */
"use strict";

Object.assign(BADGE, {
  PREPARADA: "b-info", DATOS_ENVIADOS: "b-info", RETENIDA: "b-warn", CONFIRMANDO: "b-warn", FECHA_ELEGIDA: "b-warn",
  EN_VERIFICACION: "b-warn", RESERVANDO: "b-warn", EN_CAPTURA: "b-info", CONFIRMADO: "b-ok", FALLIDO: "b-bad",
  NUEVO: "", INCOMPLETO: "b-warn", EN_VALIDACION: "b-info", LISTO: "b-info", CAPTURA_EN_PROCESO: "b-info",
  RESERVACION_PENDIENTE: "b-warn", RESERVACION_CONFIRMADA: "b-ok", REQUIERE_REVISION: "b-bad", CERRADO: "",
  DESHABILITADO: "", NO_HABILITADO: "", PENDIENTE_ACTUALIZACION: "b-warn", DESCONOCIDO: "b-bad",
  preparacion: "", pendiente: "", en_proceso: "b-info", confirmado: "b-ok", revision: "b-bad", cerrado: "",
});
const GRUPOS = { preparacion: "En preparación", pendiente: "Listos o asignados", en_proceso: "En captura",
  confirmado: "Confirmados", revision: "Requieren revisión", cerrado: "Cerrados" };
const ESTADO_DIA = { DISPONIBLE: "Disponible", AGOTADO: "Agotado", DESHABILITADO: "No habilitado",
  NO_HABILITADO: "No habilitado", PENDIENTE_ACTUALIZACION: "Pendiente de actualización",
  DESCONOCIDO: "Desconocido (sin comunicación)" };
const TRAMITES = { alta: "Alta de registro (ficticio)", renovacion: "Renovación (ficticia)", constancia: "Constancia (ficticia)" };
const TABS = {
  trabajo: "Mi trabajo", resumen: "Resumen", expedientes: "Expedientes", dias: "Calendario por día", preparacion: "Preparación de formularios",
  calendario: "Calendario por horario", reservaciones: "Reservaciones", confirmaciones: "Confirmaciones", historial: "Historial",
};
const RECORRIDO = [["Preparación", ["NUEVO", "INCOMPLETO", "EN_VALIDACION"]], ["Listo", ["LISTO"]], ["Asignado", ["ASIGNADO"]],
  ["Captura", ["CAPTURA_EN_PROCESO"]], ["Fecha elegida", ["RESERVACION_PENDIENTE"]], ["Folio", ["RESERVACION_CONFIRMADA"]]];
const MOTIVOS = { NO_DISPONIBLE: "No puedo atenderlo ahora", CARGA_EXCESIVA: "Tengo demasiados casos",
  CONFLICTO_DE_INTERES: "Conflicto de interés", DATOS_DUDOSOS: "Los datos parecen incorrectos", OTRO: "Otro motivo" };
const hace = (seg) => seg === null || seg === undefined ? "nunca" : seg < 60 ? `hace ${Math.round(seg)} s` :
  seg < 3600 ? `hace ${Math.round(seg / 60)} min` : `hace ${Math.round(seg / 3600)} h`;

async function viewCaptura() {
  // v1.7: el operador entra directo a «Mi trabajo» (antes: Resumen y luego la pestaña Expedientes)
  const f = S.filters.captura || (S.filters.captura = { tab: isAdmin() ? "resumen" : "trabajo", grupo: "", region: "" });
  const tabs = h("div", { class: "tabs", role: "tablist" }, Object.entries(TABS).map(([k, t]) =>
    h("button", { class: "btn small" + (f.tab === k ? " primary" : ""), role: "tab", "aria-selected": f.tab === k ? "true" : "false",
      "data-tab": k, onclick: () => { f.tab = k; refresh(true); } }, t)));
  const body = await ({ trabajo: tabTrabajo, resumen: tabResumen, dias: tabDias, expedientes: tabExpedientes, preparacion: tabPreparacion, calendario: tabCalendario,
    reservaciones: tabReservaciones, confirmaciones: tabConfirmaciones, historial: tabHistorial }[f.tab] || tabExpedientes)(f);
  return h("div", {},
    h("div", { class: "page-head" }, h("div", {}, h("h1", {}, "Captura y reservaciones"),
      h("div", { class: "muted" }, "Laboratorio: portal de prueba propio y datos ficticios. Cada reservación la confirma una persona."))),
    tabs, body);
}

// ------------------------------------------------------------------ Expedientes
async function tabExpedientes(f) {
  const [res, list] = await Promise.all([api("/api/captura/resumen"),
    api("/api/expedientes" + (f.grupo ? "?grupo=" + f.grupo : ""))]);
  const g = res.expedientes.por_grupo;
  const kpiG = (k) => {
    const el = kpi(GRUPOS[k], num(g[k] || 0), f.grupo === k ? "Filtrando · pulsa para ver todos" : "Pulsa para filtrar");
    el.classList.add("clickable"); el.setAttribute("data-grupo", k);
    if (f.grupo === k) el.classList.add("attention");
    el.addEventListener("click", () => { f.grupo = f.grupo === k ? "" : k; refresh(true); });
    return el;
  };
  return h("div", {},
    h("div", { class: "grid kpis" }, Object.keys(GRUPOS).map(kpiG)),
    h("div", { class: "grid cols-2 section" },
      card("Expedientes" + (f.grupo ? ` · ${GRUPOS[f.grupo]}` : ""), table([
        { t: "Código", f: (e) => h("b", {}, e.codigo) },
        { t: "Titular", f: (e) => h("span", { class: "mono" }, e.nombre) },
        { t: "Trámite", f: (e) => TRAMITES[e.tipo_tramite] || e.tipo_tramite },
        { t: "Región", f: (e) => e.region + (e.sucursal ? " · " + e.sucursal : "") },
        { t: "Modo", f: (e) => e.modo === "POR_DIA" ? "Por día" : "Por horario" },
        { t: "Prio.", num: true, f: (e) => e.prioridad },
        { t: "Estado", f: (e) => h("span", {}, badge(e.estado), e.faltan && e.faltan.length ?
          h("div", { class: "muted" }, "Falta: " + e.faltan.join(", ")) : null) },
        { t: "Operador", f: (e) => e.operador || "—" },
        { t: "Actualizado", f: (e) => ago(e.actualizado) }], list, (e) => showExpediente(e.id))),
      card("Nuevo expediente", formExpediente())));
}

function formExpediente() {
  const errs = h("div", { class: "error full", role: "alert" });
  const inp = (name, attrs) => h("input", { name, autocomplete: "off", ...attrs });
  const form = h("form", { class: "form", id: "form-expediente", onsubmit: async (e) => {
    e.preventDefault(); errs.textContent = "";
    const d = formData(e.target);
    if (d.prioridad) d.prioridad = Number(d.prioridad);
    if (d.sucursales_alternativas) d.sucursales_alternativas = d.sucursales_alternativas.split(/[,;\s]+/).filter(Boolean);
    try {
      const r = await api("/api/expedientes", { method: "POST", body: d });
      toast(r.estado === "LISTO" ? `Expediente ${r.codigo} LISTO: el motor lo asignará cuando haya disponibilidad`
        : `Expediente ${r.codigo} ${r.estado.replace(/_/g, " ").toLowerCase()}` + (r.faltan && r.faltan.length ? ` · falta: ${r.faltan.join(", ")}` : ""), 5000);
      e.target.reset(); S.dirty = false; refresh(true);
    } catch (err) {
      const det = err.detalle && err.detalle.errores;
      errs.replaceChildren(err.message, det ? h("ul", {}, Object.entries(det).map(([k, v]) => h("li", {}, `${k}: ${v}`))) : "");
    }
  } },
    h("p", { class: "muted full" }, "Obligatorios: nombre (completo, o nombre(s) y apellido(s) por separado), región y trámite. Lo demás puede completarse después: mientras falte algo el expediente queda INCOMPLETO y no se asigna."),
    field("Nombre completo (ficticio)", inp("nombre", { maxlength: 128, placeholder: "Ana Ficticia Ruiz" }), "full"),
    // E15: o por separado (si se registran, el nombre completo es su unión; no hace falta escribirlo dos veces)
    field("Nombre(s) (opcional, por separado)", inp("nombres", { maxlength: 96, placeholder: "Ana" })),
    field("Apellido(s) (opcional, por separado)", inp("apellidos", { maxlength: 96, placeholder: "Ficticia Ruiz" })),
    field("Fecha de nacimiento", inp("fecha_nacimiento", { type: "date" })),
    field("Identificador de registro previo", inp("id_registro_previo", { maxlength: 32, placeholder: "REG000001" })),
    field("Teléfono (ficticio, 555…)", inp("telefono", { maxlength: 20, inputmode: "tel", placeholder: "5550000001" })),
    field("Confirma el teléfono", inp("telefono_confirmacion", { maxlength: 20, inputmode: "tel" })),
    field("Correo (ficticio, @ejemplo.test)", inp("correo", { type: "email", maxlength: 128 })),
    field("Confirma el correo", inp("correo_confirmacion", { type: "email", maxlength: 128 })),
    field("Región", regionSelect("region")),
    field("Modalidad", h("select", { name: "modo" }, h("option", { value: "POR_DIA" }, "Por día (sin hora)"), h("option", { value: "POR_HORARIO" }, "Por horario"))),
    field("Sucursal preferida (opcional)", inp("sucursal", { maxlength: 32, placeholder: "NOR-1" })),
    field("Sucursales alternativas (opcional)", inp("sucursales_alternativas", { maxlength: 170, placeholder: "NOR-2, NOR-3" })),
    field("Folio de la cita anterior (al reprogramar)", inp("folio_anterior", { maxlength: 32 })),
    field("Tipo de trámite", h("select", { name: "tipo_tramite" }, Object.entries(TRAMITES).map(([k, v]) => h("option", { value: k }, v)))),
    field("Operación", h("select", { name: "operacion" }, h("option", { value: "nueva" }, "Nueva cita"), h("option", { value: "reprogramar" }, "Reprogramar"))),
    field("Prioridad (1 = máxima)", h("select", { name: "prioridad" }, [1, 2, 3, 4, 5].map((p) => h("option", { value: p, selected: p === 3 }, p)))),
    field("Identificador externo (opcional)", inp("id_externo", { maxlength: 64 })),
    h("button", { class: "btn primary" }, "Crear expediente"), errs);
  return form;
}

// ------------------------------------------------------------------ Ficha y flujo del operador
function recorrido(e) {
  const i = RECORRIDO.findIndex(([, ests]) => ests.includes(e.estado));
  const fuera = i < 0;
  return h("ol", { class: "recorrido", "aria-label": "Recorrido del expediente" }, RECORRIDO.map(([t], k) =>
    h("li", { class: fuera ? "" : k < i ? "hecho" : k === i ? "actual" : "", "aria-current": k === i ? "step" : null }, t)),
    fuera ? h("li", { class: "actual aviso" }, e.estado.replace(/_/g, " ")) : null);
}

async function showExpediente(id, paso) {
  const e = await api(`/api/expedientes/${id}`);
  const viva = (e.reservaciones || []).find((r) => ["PREPARADA", "DATOS_ENVIADOS", "RETENIDA", "FECHA_ELEGIDA",
    "CONFIRMANDO", "EN_VERIFICACION"].includes(r.estado));
  const conf = (e.reservaciones || []).find((r) => r.estado === "CONFIRMADA");
  const flujo = h("div", { class: "card section", id: "flujo" });
  const formsBox = h("div", { class: "card section", id: "forms-puesto" });
  openDrawer(
    h("h1", {}, e.codigo), recorrido(e),
    h("p", {}, badge(e.estado), " ", e.operador ? `Operador: ${e.operador}` : "Sin operador todavía",
      " · ", e.modo === "POR_DIA" ? "reservación por día" : "reservación por horario"),
    h("dl", { class: "kv" },
      h("dt", {}, "Titular"), h("dd", {}, e.nombre), h("dt", {}, "Nacimiento"), h("dd", {}, e.fecha_nacimiento || "— (falta)"),
      h("dt", {}, "Teléfono"), h("dd", {}, e.telefono || "— (falta)"), h("dt", {}, "Correo"), h("dd", {}, e.correo || "— (falta)"),
      h("dt", {}, "Registro previo"), h("dd", {}, e.id_registro_previo || "—"),
      h("dt", {}, "Trámite"), h("dd", {}, `${TRAMITES[e.tipo_tramite] || e.tipo_tramite} · ${e.operacion}`),
      h("dt", {}, "Región"), h("dd", {}, e.region + (e.sucursal ? " · sucursal " + e.sucursal : "")),
      e.sucursales_alternativas && e.sucursales_alternativas.length ? [h("dt", {}, "Alternativas"), h("dd", {}, e.sucursales_alternativas.join(", "))] : null,
      e.folio_anterior ? [h("dt", {}, "Folio anterior"), h("dd", {}, e.folio_anterior)] : null,
      h("dt", {}, "Prioridad"), h("dd", {}, e.prioridad),
      e.faltan && e.faltan.length ? [h("dt", {}, "Falta"), h("dd", { class: "error" }, e.faltan.join(", "))] : null,
      e.ultimo_error ? [h("dt", {}, "Último aviso"), h("dd", { class: "error" }, e.ultimo_error)] : null),
    h("p", { class: "muted" }, "Datos personales visibles solo para el operador asignado y administradores; esta consulta queda registrada."),
    flujo,
    formsBox,
    h("h3", {}, "Historial"),
    h("ul", { class: "timeline" }, e.historial.slice().reverse().map((x) => h("li", {},
      h("b", {}, x.tipo === "ESTADO" ? `${x.detalle.antes} → ${x.detalle.despues}`.replace(/_/g, " ") : historialTitulo(x.tipo)),
      h("span", { class: "muted" }, ` · ${fmtTime(x.ts)} · ${x.actor}`),
      x.asignacion ? h("span", { class: "muted" }, ` · asignación #${x.asignacion}`) : null,
      x.detalle && Object.keys(x.detalle).length && x.tipo !== "ESTADO" ? h("div", { class: "muted historial-texto" }, historialTexto(x.tipo, x.detalle)) : null))));
  await pintarFlujo(flujo, e, viva, conf, paso);
  await pintarFormsPuesto(formsBox, e);
}

// E15 · Historial en lenguaje claro (sin JSON): un título por tipo de evento y una frase con lo que importa.
const HIST_TITULO = {
  CREADO: "Alta del expediente", MODIFICADO: "Datos corregidos", IMPORTADO: "Importado de una lista",
  CONSENTIMIENTO_REGISTRADO: "Consentimiento registrado", CONSENTIMIENTO_REVOCADO: "Consentimiento revocado",
  SOLICITUD_CREADA: "Solicitud al motor creada", FORMULARIO_PREPARADO: "Formulario preparado en Forms",
  ENVIO_CONFIRMADO: "Envío confirmado (ENVIAR)", RESULTADO_FORMULARIO: "Resultado del formulario",
  RESERVACION_CONFIRMADA: "Cita confirmada", RESERVACION_CANCELADA: "Cita cancelada", PLAN_AGREGADO: "Incorporado al plan del día",
  PLAN_RETIRADO: "Retirado del plan del día", DISPONIBILIDAD_DETECTADA: "Disponibilidad detectada",
};
const HIST_CAMPO = { id_registro_previo: "registro previo", tipo_tramite: "trámite", fecha_nacimiento: "fecha de nacimiento",
  fechas_desde: "acepta desde", fechas_hasta: "acepta hasta", fecha_solicitada: "fecha pedida", sucursal: "sucursal",
  telefono: "teléfono", correo: "correo", nombre: "nombre", region: "región", operacion: "operación", folio_anterior: "folio anterior" };
const HIST_VEREDICTO = { RECIBIDO: "formulario recibido por el portal", POR_REVISAR: "resultado incierto: se revisa en Forms",
  DUPLICADO: "dos recepciones del mismo expediente: revisar", NO_RECIBIDO: "el portal no lo recibió", SIN_ENVIO: "todavía sin envío" };
function historialTitulo(tipo) {
  if (HIST_TITULO[tipo]) return HIST_TITULO[tipo];
  const s = String(tipo || "").replace(/_/g, " ").toLowerCase();
  return s.charAt(0).toUpperCase() + s.slice(1);
}
function historialTexto(tipo, d) {
  d = d || {};
  const campos = (l) => (l || []).map((k) => HIST_CAMPO[k] || String(k).replace(/_/g, " ")).join(", ");
  switch (tipo) {
    case "FORMULARIO_PREPARADO":
      if (d.solo_verificacion) return `Forms comprobó los datos con el formulario del portal («${d.perfil || "—"}»), sin enviar: ` +
        (d.verificado ? "todos los campos encajan." : "hay campos que no encajan.");
      return `Perfil «${d.perfil || "—"}»: ` + (d.verificado && d.envio_permitido ? "rellenado y verificado, listo para confirmar."
        : d.ok === false ? `Forms no lo preparó${d.forms_status ? ` (respuesta ${d.forms_status})` : ""}.`
          : "quedó con diferencias; Forms no lo envía.") + (d.faltan && d.faltan.length ? ` Faltan: ${campos(d.faltan)}.` : "") +
        (d.datos && d.datos.length ? ` Datos que salieron de Monitor: ${campos(d.datos)}.` : "") + (d.por_etapas ? " Formulario de varias etapas." : "");
    case "RESULTADO_FORMULARIO":
      return (HIST_VEREDICTO[d.veredicto] || d.veredicto || "—") + (d.folio ? ` · folio de recepción ${d.folio}` : "") + ".";
    case "ENVIO_CONFIRMADO":
      return "La persona escribió ENVIAR en la Cola y Forms pulsó el botón de envío de este expediente" + (d.estado ? ` (operación ${String(d.estado).replace(/_/g, " ")})` : "") + ".";
    case "MODIFICADO": return d.campos && d.campos.length ? `Cambió: ${campos(d.campos)}.` : "Datos corregidos.";
    case "CREADO": return d.campos && d.campos.length ? `Con ${d.campos.length} dato(s).` : "Alta del expediente.";
    case "CONSENTIMIENTO_REGISTRADO": return `Consentimiento ${d.consentimiento || ""}` + (d.medio ? ` por ${String(d.medio).replace(/_/g, " ").toLowerCase()}` : "") + ".";
    case "SOLICITUD_CREADA": return `Solicitud ${d.solicitud || ""}` + (d.modo ? `, reservación ${d.modo === "POR_DIA" ? "por día" : "por horario"}` : "") + ".";
    default: {
      const si = (v) => v === true ? "sí" : v === false ? "no" : Array.isArray(v) ? v.map((x) => typeof x === "object" ? "…" : x).join(", ") : typeof v === "object" ? "…" : v;
      return Object.entries(d).filter(([k, v]) => v !== null && v !== "" && k !== "sello" && !(Array.isArray(v) && !v.length))
        .map(([k, v]) => `${HIST_CAMPO[k] || k.replace(/_/g, " ")}: ${si(v)}`).join(" · ").slice(0, 220);
    }
  }
}

// E14: con el puesto aislado, la dirección de Forms (con su testigo de sesión) la entrega Monitor a quien inició sesión.
function abrirForms(url) {
  const b = h("a", { href: url || "#", target: "_blank", rel: "noopener", id: "forms-abrir" }, "Abrir Forms");
  b.addEventListener("click", async (ev) => {
    ev.preventDefault();
    const w = window.open("about:blank", "_blank");
    let destino = url;
    try { destino = (await api("/api/forms-puesto/seguro/abrir", { method: "POST" })).url; } catch (_) { /* sin aislar: la dirección normal */ }
    if (w) { w.opener = null; w.location = destino; } else { location.href = destino; }
  });
  return b;
}

// E12 · El expediente pasa al puesto Forms del laboratorio sin archivos JSON: se elige un perfil APROBADO y Forms
// abre el formulario, rellena y verifica. El envío sigue en Forms, según su modalidad. Solo laboratorio.
const ESTADO_CAMPO = { ok: "b-ok", ok_normalizado: "b-ok", diferente: "b-bad", invalido: "b-bad", error: "b-bad", omitido: "b-warn" };
async function pintarFormsPuesto(box, e) {
  let st;
  try { st = await api("/api/forms-puesto"); } catch (_) { box.remove(); return; }
  const titulo = h("h2", {}, "Forms · preparar el formulario con este expediente");
  if (!st.disponible) { box.replaceChildren(titulo, h("p", { class: "muted" }, st.motivo)); return; }
  const aprobados = (st.perfiles || []).filter((p) => p.estado === "aprobado");
  const otros = (st.perfiles || []).filter((p) => p.estado !== "aprobado");
  const sel = h("select", { id: "forms-perfil", "aria-label": "Perfil de formulario" },
    aprobados.map((p) => h("option", { value: p.archivo }, `${p.nombre || p.archivo} · ${p.url}`)));
  // E14: se recuerda el último perfil y si era de varias etapas (con un solo perfil aprobado, no hay que elegir)
  const recordado = localStorage.getItem("cauce.forms.perfil");
  if (recordado && aprobados.some((p) => p.archivo === recordado)) sel.value = recordado;
  const etapas = h("input", { type: "checkbox", id: "forms-etapas" });
  etapas.checked = localStorage.getItem("cauce.forms.etapas." + sel.value) === "1";
  sel.addEventListener("change", () => { etapas.checked = localStorage.getItem("cauce.forms.etapas." + sel.value) === "1"; });
  const out = h("div", { id: "forms-resultado", "aria-live": "polite" });
  // E15: lo que Forms ya recibió o tiene por revisar no se vuelve a preparar (Monitor también lo rechaza)
  const sit = await api("/api/forms-puesto/cola?ids=" + e.id).then((r) => (r.expedientes || [])[0]).catch(() => null);
  const cerrado = sit && ["RECIBIDO", "POR_REVISAR", "DUPLICADO"].includes(sit.veredicto);
  const aviso = sit ? h("p", { id: "forms-situacion", "data-veredicto": sit.veredicto },
    h("span", { class: "badge " + (sit.veredicto === "RECIBIDO" ? "b-ok" : cerrado ? "b-warn" : sit.en_forms === "PREPARADO" ? "b-info" : sit.en_forms ? "b-bad" : "") },
      sit.veredicto === "RECIBIDO" ? `Formulario recibido por el portal · folio ${sit.folio}` : sit.veredicto === "POR_REVISAR" ? "Envío con resultado incierto: se revisa en Forms"
        : sit.veredicto === "DUPLICADO" ? "¡Dos recepciones! Revísalo" : sit.en_forms === "PREPARADO" ? "Preparado y verificado: confírmelo en la Cola de Forms"
          : sit.en_forms ? "Preparado con diferencias: Forms no lo envía" : "Formulario sin enviar"),
    sit.veredicto === "RECIBIDO" ? " La cita se confirma aparte: recibir el formulario no la confirma." : "") : null;
  const btn = h("button", { class: "btn primary", id: "btn-forms-preparar", disabled: aprobados.length && !cerrado ? null : true,
    title: cerrado ? "Ya recibido o por revisar: no se prepara otra vez" : "" }, "Preparar en Forms");
  btn.addEventListener("click", async () => {
    btn.disabled = true;
    out.replaceChildren(h("p", { class: "muted" }, "Forms está abriendo el formulario, rellenando y verificando…"));
    try {
      localStorage.setItem("cauce.forms.perfil", sel.value);
      localStorage.setItem("cauce.forms.etapas." + sel.value, etapas.checked ? "1" : "0");
      const r = await api(`/api/expedientes/${e.id}/forms-puesto/preparar`, { method: "POST", body: { perfil: sel.value, por_etapas: etapas.checked } });
      const v = r.veredicto;
      const persona = v && v.veredicto === "NECESITA_PERSONA";
      const ok = r.verificado && r.envio_permitido && !persona;
      out.replaceChildren(...[
        h("p", { id: "forms-veredicto" }, h("span", { class: "badge " + (ok ? "b-ok" : persona ? "b-warn" : "b-bad") },
          ok ? (v ? `Formulario de ${v.etapas} etapa(s) rellenado y verificado` : "Formulario rellenado y verificado")
            : persona ? "Forms se detuvo: necesita a una persona" : r.ok ? "Rellenado con diferencias: no se puede enviar" : "No se preparó"),
          r.motivo ? " " + r.motivo : ""),
        persona ? h("p", { id: "forms-etapa-motivo" }, `Etapa ${v.etapa || "?"}: ${v.detalle || v.motivo}` +
          (v.campos && v.campos.length ? ` (campos: ${v.campos.join(", ")})` : "") +
          ". Revise la ventana de Forms; Forms no pulsa «Siguiente» ni envía mientras tanto.") : null,
        r.faltan && r.faltan.length ? h("p", { class: "error" }, "Faltan datos en el expediente: " + r.faltan.join(", ")) : null,
        r.campos && r.campos.length ? h("ul", { class: "timeline" }, r.campos.map((c) => h("li", {},
          h("span", { class: "badge " + (ESTADO_CAMPO[c.estado] || "") }, c.estado), " ", c.campo, c.detalle ? h("span", { class: "muted" }, " · " + c.detalle) : null))) : null,
        h("p", { class: "muted" }, `Datos que salieron de Monitor: ${(r.enviados || []).join(", ") || "ninguno"} (solo los que usa el perfil).`),
        h("p", {}, ok ? "Siguiente paso en Forms: revise la ventana y envíe según la modalidad activa" +
          (st.modalidad ? ` (ahora: ${st.modalidad})` : "") + ". " : "",
          abrirForms(r.forms_url))].filter(Boolean));
    } catch (err) {
      out.replaceChildren(h("p", { class: "error", id: "forms-veredicto" }, "⚠ " + err.message));
    } finally { btn.disabled = aprobados.length && !cerrado ? null : true; }
  });
  const conc = h("div", { id: "forms-conciliacion", "aria-live": "polite" });
  const VERED = { RECIBIDO: ["b-ok", "Recibido por el portal"], DUPLICADO: ["b-bad", "¡Dos recepciones! Revísalo"],
    POR_REVISAR: ["b-warn", "Resultado incierto: necesita revisión"], NO_RECIBIDO: ["b-bad", "No recibido"],
    SIN_ENVIO: ["", "Todavía no se envió"] };
  const btnConc = h("button", { class: "btn", id: "btn-forms-conciliar" }, "Comprobar resultado en Forms");
  btnConc.addEventListener("click", async () => {
    btnConc.disabled = true;
    try {
      const r = await api(`/api/expedientes/${e.id}/forms-puesto/conciliar`, { method: "POST" });
      const [cls, txt] = VERED[r.veredicto] || ["", r.veredicto];
      conc.replaceChildren(...[h("p", { id: "forms-conciliado" }, h("span", { class: "badge " + cls }, txt), r.folio ? ` · folio ${r.folio}` : ""),
        r.operaciones.length ? h("p", { class: "muted" }, r.operaciones.map((o) => `${o.operacion}: ${o.estado}${o.folio ? " " + o.folio : ""}${o.verificable ? " (acuse verificable)" : ""}`).join(" · ")) : null,
        h("p", { class: "muted" }, "Queda anotado en el historial de este expediente.")].filter(Boolean));
    } catch (err) { conc.replaceChildren(h("p", { class: "error", id: "forms-conciliado" }, "⚠ " + err.message)); }
    finally { btnConc.disabled = null; }
  });
  box.replaceChildren(...[titulo, aviso,
    h("p", { class: "muted" }, "Elige un perfil aprobado. Solo viajan al puesto Forms de este equipo los datos que ese perfil usa, " +
      "y solo con el consentimiento vigente. Forms no envía nada todavía."),
    aprobados.length ? h("div", { class: "form" }, field("Perfil", sel),
      h("label", { class: "check" }, etapas, " Formulario de varias etapas (Forms avanza con «Siguiente» y se detiene si necesita a una persona)"), btn) :
      h("p", { class: "muted" }, "No hay perfiles aprobados en Forms. Apruebe uno en la sección «P» de Forms."),
    otros.length ? h("p", { class: "muted" }, "Sin aprobar: " + otros.map((p) => `${p.archivo} (${p.estado})`).join(", ")) : null,
    out, h("div", { class: "actions" }, btnConc), conc].filter(Boolean));   // replaceChildren no ignora null (lo pintaría como «null»)
}

// v2.0: la ventanilla pinta el mismo flujo dentro de su pantalla; tras cada acción se vuelve a pintar ahí.
function reabrirExp(id, p) { return S.flujoHook ? S.flujoHook(id, p) : showExpediente(id, p); }

function paso(n, titulo, ...cuerpo) {
  return h("div", { class: "section" }, h("h2", {}, `${n}. ${titulo}`), ...cuerpo);
}

function rechazoForm(e, reabrir) {
  const sel = h("select", { id: "motivo-rechazo" }, Object.entries(MOTIVOS).map(([k, v]) => h("option", { value: k }, v)));
  const nota = h("input", { id: "nota-rechazo", maxlength: 200, placeholder: "Nota (sin datos personales)", autocomplete: "off" });
  const errs = h("div", { class: "error", role: "alert" });
  const btn = h("button", { class: "btn small", id: "btn-rechazar" }, "Rechazar asignación");
  btn.addEventListener("click", async () => {
    errs.textContent = "";
    try {
      const r = await api(`/api/expedientes/${e.id}/rechazar`, { method: "POST", body: { motivo: sel.value, nota: nota.value } });
      toast(r.estado === "LISTO" ? "Rechazada: vuelve a la cola para otro operador" : `Rechazada: el expediente queda ${r.estado.replace(/_/g, " ")}`, 5000);
      reabrir();
    } catch (err) { errs.textContent = err.message; }
  });
  return h("details", { class: "section" }, h("summary", {}, "No puedo atender este expediente"),
    h("div", { class: "form" }, field("Motivo", sel), field("Nota", nota), btn, errs));
}

async function pintarFlujo(box, e, viva, conf, pasoPrevio) {
  const reabrir = (p) => reabrirExp(e.id, p);
  const cancelarExp = () => h("button", { class: "btn small danger", onclick: async () => {
    await act(() => api(`/api/expedientes/${e.id}/cancelar`, { method: "POST" }), "Expediente cancelado"); reabrir(); } }, "Cancelar expediente");
  const revalidar = () => h("button", { class: "btn small", id: "btn-revalidar", onclick: async () => {
    await act(() => api(`/api/expedientes/${e.id}/revalidar`, { method: "POST" }), (r) => `Expediente ${r.estado.replace(/_/g, " ")}`); reabrir(); } }, "Volver a validar");
  if (conf && conf.evidencia && conf.evidencia.fuente === "PERSONA_PORTAL_OFICIAL") {
    pintarCitaAsistida(box, conf, e, reabrir);
    return;
  }
  if (conf) {
    box.replaceChildren(paso(4, "Reservación confirmada",
      h("p", {}, "Folio: ", h("b", { id: "folio", "data-folio": conf.folio }, conf.folio)),
      h("dl", { class: "kv" }, h("dt", {}, "Sucursal"), h("dd", {}, conf.sucursal), h("dt", {}, "Fecha"), h("dd", { id: "fecha-confirmada" }, conf.fecha),
        conf.hora ? [h("dt", {}, "Horario"), h("dd", {}, conf.hora)] : null, h("dt", {}, "Confirmada por"), h("dd", {}, conf.confirmada_por || "—"),
        h("dt", {}, "Evidencia"), h("dd", { class: "mono" }, `${conf.evidencia.fuente} · ${conf.evidencia.estado_portal} · verificada ${fmtTime(conf.evidencia.verificada_en)}`)),
      h("div", { class: "actions" }, h("button", { class: "btn danger", onclick: async () => {
        if (!confirm(`¿Cancelar la reservación ${conf.folio} en el portal de prueba?`)) return;
        await act(() => api(`/api/reservaciones/${conf.id}/cancelar`, { method: "POST" }), "Reservación cancelada"); reabrir(); } }, "Cancelar reservación"))));
    return;
  }
  if (["NUEVO", "INCOMPLETO", "EN_VALIDACION"].includes(e.estado)) {
    box.replaceChildren(h("p", {}, e.estado === "INCOMPLETO" ? `Incompleto: falta ${(e.faltan || []).join(", ")}. Complétalo (editar) y vuelve a validarlo; mientras tanto NO se asigna.`
      : "En validación."), h("div", { class: "actions" }, e.estado === "INCOMPLETO" ? revalidar() : null, cancelarExp()));
    return;
  }
  if (e.estado === "REQUIERE_REVISION") {
    box.replaceChildren(h("p", { class: "error" }, e.ultimo_error || "Requiere revisión de una persona."),
      viva && viva.estado === "EN_VERIFICACION" ? h("p", { class: "muted" }, "Hay una reservación en verificación: espera su resultado antes de revalidar.") : null,
      h("div", { class: "actions" }, isAdmin() ? revalidar() : null, cancelarExp()));
    return;
  }
  if (e.estado === "LISTO" || e.estado === "PENDIENTE") {
    box.replaceChildren(h("p", {}, "Listo y esperando disponibilidad: el motor lo asignará a un operador cuando el calendario tenga cupo en sus sucursales."),
      h("div", { class: "actions" }, cancelarExp()));
    return;
  }
  if (["CERRADO", "CANCELADO", "FALLIDO"].includes(e.estado)) {
    box.replaceChildren(h("p", { class: "muted" }, `Expediente cerrado${e.motivo_cierre ? " · " + e.motivo_cierre.toLowerCase() : ""}.`)); return;
  }
  // Piloto asistido: la cita la agenda una persona en el portal oficial (Cauce no se conecta a él).
  const asis = ["ASIGNADO", "CAPTURA_EN_PROCESO"].includes(e.estado)
    ? await api(`/api/expedientes/${e.id}/asistida`).catch(() => null) : null;
  if (asis && asis.viva) { await pintarAsistida(box, e, asis.viva, reabrir); return; }
  // 1) preparar (también retoma un intento abierto)
  if (!viva || viva.estado === "PREPARADA") {
    const btn = h("button", { class: "btn primary", id: "btn-preparar" }, "Preparar formulario");
    const btnAsis = asis ? h("button", { class: "btn" + (labOn() ? "" : " primary"), id: "btn-asistida-abrir", onclick: async () => {
      try { await api(`/api/expedientes/${e.id}/asistida/abrir`, { method: "POST" }); reabrir(); }
      catch (err) { toast("⚠ " + err.message, 6000); }
    } }, "Agendar a mano en el portal oficial") : null;
    box.replaceChildren(
      labOn() ? paso(1, "Preparación del formulario", h("p", { class: "muted" },
        "El motor lee el expediente y llena los campos del portal según el contrato. Revísalos antes de enviarlos."), btn) : null,
      btnAsis ? paso(labOn() ? "1b" : 1, "Cita en el portal oficial (modo asistido)", h("p", { class: "muted" },
        "Tú agendas la cita en el portal oficial con la persona presente. Cauce guarda tu revisión de los datos y el folio que te dé el portal. ",
        h("b", {}, "Cauce no se conecta al portal ni comprueba el folio.")), btnAsis) : null,
      ["ASIGNADO", "CAPTURA_EN_PROCESO"].includes(e.estado) ? rechazoForm(e, reabrir) : null,
      h("div", { class: "actions section" }, cancelarExp()));
    btn.addEventListener("click", async () => {
      try { const r = await api(`/api/expedientes/${e.id}/preparar`, { method: "POST" }); mostrarRevision(box, e, r); }
      catch (err) { toast("⚠ " + err.message, 5000); }
    });
    if (pasoPrevio === "preparar" && labOn()) btn.click();   // en producción no hay formulario de laboratorio
    return;
  }
  if (viva.estado === "DATOS_ENVIADOS") {
    box.replaceChildren(paso(2, "Calendario", h("p", { class: "muted" }, "Cargando el calendario del portal…")));
    try {
      const r = await api(`/api/reservaciones/${viva.id}/calendario` + (viva.modo === "POR_DIA" && viva.sucursal ? `?sucursal=${encodeURIComponent(viva.sucursal)}` : ""));
      if (viva.modo === "POR_DIA") mostrarCalendarioDia(box, e, viva, r.calendario, r.permitidas);
      else mostrarCalendario(box, e, viva, r.calendario);
    } catch (err) {
      box.replaceChildren(paso(2, "Calendario", h("p", { class: "error" }, err.message),
        h("button", { class: "btn", onclick: () => reabrir("preparar") }, "Volver a preparar y enviar datos")));
    }
    return;
  }
  if (viva.estado === "RETENIDA" || viva.estado === "FECHA_ELEGIDA") { mostrarConfirmacion(box, e, viva); return; }
  if (viva.estado === "CONFIRMANDO" || viva.estado === "EN_VERIFICACION") {
    box.replaceChildren(paso(3, "Confirmación en verificación",
      h("p", {}, "Se envió la confirmación pero no se pudo comprobar el resultado con el portal. El motor lo verifica solo con la clave de confirmación."),
      viva.error_codigo === "FOLIO_DUPLICADO" ? h("p", { class: "error" }, viva.error) : null,
      h("p", { class: "muted" }, "No repitas la reservación por otro medio. Recarga en unos segundos."),
      h("button", { class: "btn", onclick: () => reabrir() }, "Recargar")));
  }
}

function campoManual(c) {
  const err = h("span", { class: "error", "data-error-de": c.campo });
  let input;
  if (c.tipo === "casilla") {
    input = h("input", { type: "checkbox", name: c.campo, id: "manual-" + c.campo, "data-manual": "1" });
  } else {
    input = h("input", { name: c.campo, id: "manual-" + c.campo, "data-manual": "1", autocomplete: "off", spellcheck: "false",
      maxlength: (c.validacion && c.validacion.max_len) || 64, "aria-describedby": "ayuda-" + c.campo });
    if (c.sin_pegar) {
      // Se respeta la regla del portal: este dato se teclea (no se pega). No es un mecanismo para saltarla.
      input.setAttribute("data-sin-pegar", "1");
      input.addEventListener("paste", (ev) => { ev.preventDefault(); err.textContent = "Este dato debe teclearse, no pegarse."; });
      input.addEventListener("drop", (ev) => ev.preventDefault());
    }
  }
  input.addEventListener("input", () => { err.textContent = ""; });
  return { c, input, err, nodo: h("div", { class: "manual" },
    c.tipo === "casilla" ? h("label", { class: "check-line" }, input, c.etiqueta) : field(c.etiqueta, input),
    h("div", { class: "muted", id: "ayuda-" + c.campo }, c.instrucciones || ""), err) };
}

function mostrarRevision(box, e, r) {
  const rev = r.revision;
  const auto = rev.campos.filter((c) => !c.manual);
  const manuales = rev.campos.filter((c) => c.manual).map(campoManual);
  const porDia = rev.modo === "POR_DIA";
  const sucSel = porDia && rev.sucursales_permitidas && rev.sucursales_permitidas.length ? h("select", { id: "sucursal-envio" },
    rev.sucursales_permitidas.map((s) => h("option", { value: s }, s))) : null;
  const chk = h("input", { type: "checkbox", id: "chk-revisado" });
  const enviar = h("button", { class: "btn primary", id: "btn-enviar", disabled: true }, "Enviar datos al portal");
  chk.addEventListener("change", () => { enviar.disabled = !chk.checked || !rev.listo; });
  const errs = h("div", { class: "error", role: "alert" });
  enviar.addEventListener("click", async () => {
    enviar.disabled = true; errs.textContent = "";
    manuales.forEach((m) => { m.err.textContent = ""; });
    const body = { revisado: true };
    if (manuales.length) {
      body.manuales = {};
      for (const m of manuales) {
        const v = m.c.tipo === "casilla" ? (m.input.checked ? "si" : "") : m.input.value;
        if (v) body.manuales[m.c.campo] = v;
      }
    }
    if (sucSel) body.sucursal = sucSel.value;
    try {
      const out = await api(`/api/reservaciones/${r.reservacion.id}/enviar-datos`, { method: "POST", body });
      if (porDia) mostrarCalendarioDia(box, e, out.reservacion, out.calendario, out.permitidas);
      else mostrarCalendario(box, e, out.reservacion, out.calendario);
    } catch (err) {
      const d = err.detalle && err.detalle.errores;
      // Lo tecleado se conserva: solo se marcan los campos que fallaron.
      const restantes = {};
      for (const [k, v] of Object.entries(d || {})) {
        const m = manuales.find((x) => x.c.campo === k);
        if (m) m.err.textContent = v; else restantes[k] = v;
      }
      errs.replaceChildren(err.message, Object.keys(restantes).length ?
        h("ul", {}, Object.entries(restantes).map(([k, v]) => h("li", {}, `${k}: ${v}`))) : "");
      enviar.disabled = !chk.checked;
    }
  });
  box.replaceChildren(paso(1, "Revisión de campos preparados",
    h("p", { class: "muted" }, `Contrato ${rev.contrato} v${rev.version}. Los datos personales se muestran enmascarados.`),
    table([{ t: "Campo del portal", f: (c) => c.etiqueta }, { t: "Valor", f: (c) => h("span", { class: "mono" }, c.valor ?? "—") },
      { t: "Origen", f: (c) => c.origen }, { t: "", f: (c) => badge(c.listo ? "OK" : "ERROR") }], auto),
    rev.faltan.length ? h("p", { class: "error" }, "Faltan datos obligatorios: " + rev.faltan.join(", ") + ". Corrige el expediente antes de enviar.") : null,
    labOn() ? formsVerificar(e) : null,      // verificación automática: informa; «He revisado» lo marca SIEMPRE el operador
    manuales.length ? h("div", { class: "section", id: "captura-manual" }, h("h3", {}, "Captura manual (la teclea el operador)"),
      h("p", { class: "muted" }, "El motor no escribe ni guarda estos datos: se envían al portal solo en este paso."),
      manuales.map((m) => m.nodo)) : null,
    sucSel ? field("Sucursal del calendario", sucSel) : null,
    h("label", { class: "check-line" }, chk, "He revisado los campos y son correctos"),
    h("div", { class: "actions" }, enviar), errs));
}

// E15 · Ventanilla + Forms: Forms abre la página del portal de citas con el perfil aprobado, rellena con los datos del
// expediente (los que ya tiene Monitor) y verifica campo a campo, SIN enviar nada (no deja aprobación de envío). Si todo
// cuadra, lo dice; la aprobación («He revisado») sigue siendo expresa del operador, que además teclea lo manual, elige el
// día y confirma, como siempre.
function formsVerificar(e) {
  const box = h("div", { class: "section forms-verificar", id: "forms-verificar" });
  (async () => {
    let st;
    try { st = await api("/api/forms-puesto"); } catch (_) { box.remove(); return; }
    if (!st.disponible) { box.replaceChildren(h("p", { class: "muted" }, "Forms no está disponible: revise los campos a mano. ", st.motivo || "")); return; }
    const aprobados = (st.perfiles || []).filter((p) => p.estado === "aprobado");
    // primero los perfiles del portal de citas; cualquier otro aprobado también vale (un portal autorizado nuevo)
    const citas = [...aprobados.filter((p) => /\/cita(\b|$)/.test(p.url || "")), ...aprobados.filter((p) => !/\/cita(\b|$)/.test(p.url || ""))];
    if (!citas.length) { box.replaceChildren(h("p", { class: "muted" }, "No hay un perfil de Forms aprobado: revise los campos a mano.")); return; }
    const sel = h("select", { id: "forms-verificar-perfil", "aria-label": "Perfil del portal de citas" }, citas.map((p) => h("option", { value: p.archivo }, p.nombre || p.archivo)));
    const out = h("div", { id: "forms-verificar-resultado", "aria-live": "polite" });
    const btn = h("button", { class: "btn", id: "btn-forms-verificar" }, "Comprobar con Forms");
    btn.addEventListener("click", async () => {
      btn.disabled = true; out.replaceChildren(h("p", { class: "muted" }, "Forms está abriendo el formulario del portal y comprobando cada campo (no envía nada)…"));
      try {
        const r = await api(`/api/expedientes/${e.id}/forms-puesto/preparar`, { method: "POST", body: { perfil: sel.value, solo_verificar: true } });
        const ok = r.verificado_sin_diferencias;
        out.replaceChildren(h("p", { id: "forms-verificar-veredicto", "data-ok": ok ? "si" : "no" },
          h("span", { class: "badge " + (ok ? "b-ok" : "b-bad") }, ok ? "Datos del expediente verificados en el formulario del portal" : "Hay campos que no encajan"),
          ok ? " Es una comprobación automática: la aprobación («He revisado») es suya." : ""),
          r.campos && r.campos.length ? h("ul", { class: "cola-campos" }, r.campos.map((c) => h("li", {},
            h("span", { class: "badge " + (ESTADO_CAMPO[c.estado] || "") }, ["ok", "ok_normalizado"].includes(c.estado) ? "verificado" : c.estado === "omitido" ? "manual" : c.estado),
            " ", String(c.campo || "").replace(/^[^:]*::/, "")))) : "",
          (r.faltan || []).filter((f) => !(r.manuales || []).includes(f)).length ? h("p", { class: "error" }, "Faltan en el expediente: " + r.faltan.filter((f) => !(r.manuales || []).includes(f)).join(", ")) : "",
          (r.manuales || []).length ? h("p", { class: "muted" }, "Los teclea el operador (no están en Monitor): " + r.manuales.join(", ") + ".") : "");
      } catch (err) { out.replaceChildren(h("p", { class: "error", id: "forms-verificar-veredicto" }, "⚠ " + err.message)); }
      finally { btn.disabled = false; }
    });
    box.replaceChildren(h("h3", {}, "Comprobar con Forms"),
      h("p", { class: "muted" }, "Forms rellena el formulario del portal con los datos que ya tiene el expediente y verifica cada campo. No envía nada ni cuenta como formulario recibido: la cita se pide y se confirma aquí, como siempre."),
      h("div", { class: "actions" }, sel, btn), out);
  })();
  return box;
}

// ---- POR DÍA: calendario mensual del portal (lo que muestra el portal en esta sesión)
function mesGrid(cal, onElegir) {
  const [y, m] = (cal.mes || (cal.dias[0] && cal.dias[0].fecha.slice(0, 7)) || "").split("-").map(Number);
  if (!y) return h("div", { class: "empty" }, "El portal no mostró días para este mes.");
  const porFecha = Object.fromEntries(cal.dias.map((d) => [d.fecha, d]));
  const primero = new Date(Date.UTC(y, m - 1, 1)).getUTCDay();      // 0 = domingo
  const total = new Date(Date.UTC(y, m, 0)).getUTCDate();
  const celdas = [];
  for (let i = 0; i < (primero + 6) % 7; i++) celdas.push(h("div", { class: "dia vacio" }));
  for (let d = 1; d <= total; d++) {
    const fe = `${y}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
    const x = porFecha[fe];
    const est = x ? x.estado : "NO_HABILITADO";
    const libre = est === "DISPONIBLE" && !!onElegir;
    celdas.push(h(libre ? "button" : "div", { class: "dia e-" + est.toLowerCase(), "data-fecha": fe, "data-estado": est,
      title: `${fe} · ${ESTADO_DIA[est] || est}` + (x && x.libres ? ` · ${x.libres} libres` : ""),
      onclick: libre ? () => onElegir(x) : null }, h("b", {}, d), x && est === "DISPONIBLE" && x.libres !== null && x.libres !== undefined ? h("small", {}, `${x.libres}`) : null));
  }
  return h("div", { class: "mes" }, ["L", "M", "M", "J", "V", "S", "D"].map((d) => h("div", { class: "dsem" }, d)), celdas);
}

function leyendaDias() {
  return h("p", { class: "leyenda" }, ["DISPONIBLE", "AGOTADO", "NO_HABILITADO", "PENDIENTE_ACTUALIZACION", "DESCONOCIDO"].map((k) =>
    h("span", { class: "chip e-" + k.toLowerCase() }, ESTADO_DIA[k])));
}

function mostrarCalendarioDia(box, e, res, cal, permitidas, aviso) {
  const errs = h("div", { class: "error", role: "alert" }, aviso || "");
  const sucs = (permitidas && permitidas.length ? permitidas : [cal.sucursal]).filter(Boolean);
  const recargar = async (suc, mes) => {
    errs.textContent = "";
    try {
      const q = new URLSearchParams({ sucursal: suc }); if (mes) q.set("mes", mes);
      const r = await api(`/api/reservaciones/${res.id}/calendario?` + q);
      mostrarCalendarioDia(box, e, res, r.calendario, r.permitidas);
    } catch (err) { errs.textContent = err.message; }
  };
  const mesAnt = () => { const [y, m] = cal.mes.split("-").map(Number); const d = new Date(Date.UTC(y, m - 2, 1)); return d.toISOString().slice(0, 7); };
  const mesSig = () => { const [y, m] = cal.mes.split("-").map(Number); const d = new Date(Date.UTC(y, m, 1)); return d.toISOString().slice(0, 7); };
  const elegir = async (dia) => {
    errs.textContent = "";
    try {
      const out = await api(`/api/reservaciones/${res.id}/seleccionar-dia`, { method: "POST", body: { fecha: dia.fecha, sucursal: cal.sucursal } });
      mostrarConfirmacion(box, e, out.reservacion);
    } catch (err) {
      if (err.detalle && err.detalle.calendario) { mostrarCalendarioDia(box, e, res, err.detalle.calendario, permitidas, err.message); return; }
      errs.textContent = err.message;
    }
  };
  const disp = cal.dias.filter((d) => d.estado === "DISPONIBLE").length;
  box.replaceChildren(paso(2, "Calendario por día",
    h("div", { class: "ficha" }, Object.entries(cal.ficha || {}).map(([k, v]) => h("span", { class: "chip" }, `${k.replace("ficha_", "")}: ${v}`))),
    h("div", { class: "filters" },
      h("select", { id: "sucursal-cal", onchange: (ev) => recargar(ev.target.value, cal.mes) }, sucs.map((s) => h("option", { value: s, selected: s === cal.sucursal }, s))),
      h("button", { class: "btn small", onclick: () => recargar(cal.sucursal, mesAnt()) }, "◀ Mes anterior"),
      h("b", { "data-mes": cal.mes }, cal.mes),
      h("button", { class: "btn small", onclick: () => recargar(cal.sucursal, mesSig()) }, "Mes siguiente ▶")),
    cal.aviso ? h("p", { class: "aviso-mes", id: "aviso-mes", role: "status" }, cal.aviso) : null,
    h("p", { class: "muted" }, `${disp} días disponibles en ${cal.sucursal}. Pulsa un día disponible para elegirlo (no se aparta: se gana al confirmar).`),
    leyendaDias(), errs, mesGrid(cal, elegir)));
}

function mostrarCalendario(box, e, res, cal, aviso) {
  const porFecha = {};
  for (const x of cal.horarios) (porFecha[x.fecha] = porFecha[x.fecha] || []).push(x);
  const errs = h("div", { class: "error", role: "alert" }, aviso || "");
  const elegir = async (hid) => {
    errs.textContent = "";
    try {
      const out = await api(`/api/reservaciones/${res.id}/seleccionar`, { method: "POST", body: { horario: hid } });
      mostrarConfirmacion(box, e, out.reservacion, out.resumen);
    } catch (err) {
      if (err.detalle && err.detalle.calendario) { mostrarCalendario(box, e, res, err.detalle.calendario, err.message); return; }
      errs.textContent = err.message;
    }
  };
  box.replaceChildren(paso(2, "Calendario de horarios",
    h("p", { class: "muted" }, `Horarios libres del portal (${cal.horarios.length}). Elegir uno lo aparta unos minutos.`),
    errs,
    Object.keys(porFecha).length ? h("div", { class: "table-wrap" }, h("table", {}, h("tbody", {}, Object.keys(porFecha).sort().map((fe) =>
      h("tr", { "data-fecha": fe }, h("th", {}, fe), h("td", {}, h("div", { class: "actions" }, porFecha[fe].map((x) =>
        h("button", { class: "btn small", "data-horario": x.id, onclick: () => elegir(x.id) }, `${x.hora} · ${x.sucursal}`))))))))) :
      h("div", { class: "empty" }, "No hay horarios libres para este trámite ahora.")));
}

function mostrarConfirmacion(box, e, res, resumen) {
  const chk = h("input", { type: "checkbox", id: "chk-confirmo" });
  const btn = h("button", { class: "btn primary", id: "btn-confirmar", disabled: true }, "Confirmar reservación");
  chk.addEventListener("change", () => { btn.disabled = !chk.checked; });
  const errs = h("div", { class: "error", role: "alert" });
  btn.addEventListener("click", async () => {
    btn.disabled = true; errs.textContent = "";
    try {
      const out = await api(`/api/reservaciones/${res.id}/confirmar`, { method: "POST", body: { confirmo: true }, withStatus: true });
      toast(out.status === 200 ? `Reservación confirmada: folio ${out.data.reservacion.folio}` : "Confirmación enviada; el motor está verificando el resultado", 5000);
      if (S.flujoHook) { S.flujoHook(e.id); return; }     // v2.0: en ventanilla sigue el cierre de la atención
      await showExpediente(e.id);
      ofrecerSiguiente(e.id);          // v1.7: paso 12, continuar con el siguiente sin volver a la lista
    } catch (err) {
      if (porDia && err.detalle && err.detalle.calendario) {    // el día se agotó: calendario al día, elige otro
        mostrarCalendarioDia(box, e, err.detalle.reservacion || res, err.detalle.calendario, null, err.message); return;
      }
      toast("⚠ " + err.message, 6000); reabrirExp(e.id);
    }
  });
  const porDia = res.modo === "POR_DIA";
  box.replaceChildren(paso(3, "Confirmación",
    h("dl", { class: "kv" }, h("dt", {}, "Sucursal"), h("dd", {}, (resumen && resumen.sucursal) || res.sucursal),
      h("dt", {}, "Fecha"), h("dd", { id: "fecha-elegida" }, res.fecha),
      porDia ? null : [h("dt", {}, "Horario"), h("dd", {}, res.hora), h("dt", {}, "Apartado hasta"), h("dd", {}, fmtTime(res.vence_en))]),
    porDia ? h("p", { class: "muted" }, "El día no queda apartado: si alguien toma la última unidad antes, el portal lo dirá y podrás elegir otro.") : null,
    h("label", { class: "check-line" }, chk, "Confirmo esta reservación con los datos del expediente"),
    h("div", { class: "actions" }, btn,
      h("button", { class: "btn ghost", onclick: async () => {
        try {
          const r = await api(`/api/reservaciones/${res.id}/calendario` + (porDia && res.sucursal ? `?sucursal=${encodeURIComponent(res.sucursal)}` : ""));
          if (porDia) mostrarCalendarioDia(box, e, res, r.calendario, r.permitidas); else mostrarCalendario(box, e, res, r.calendario);
        } catch (err) { errs.textContent = err.message; } } }, porDia ? "Elegir otro día" : "Elegir otro horario"),
      h("button", { class: "btn ghost danger", onclick: async () => {
        await act(() => api(`/api/reservaciones/${res.id}/cancelar`, { method: "POST" }), "Intento descartado"); reabrirExp(e.id); } }, "Descartar")),
    errs));
}


// ------------------------------------------------------------------ v1.7: MI TRABAJO (consola del operador)
// Una sola lista con lo que el operador tiene que hacer, ordenada por urgencia, con el SIGUIENTE PASO
// de cada expediente. «Continuar» abre el expediente en ese paso (si toca preparar, lo prepara).
// Todo sale del servidor: si se perdió la conexión o se cerró el navegador, al volver se retoma
// donde quedó (el estado vive en la base de datos, no en la pantalla).
async function tabTrabajo() {
  const d = await api("/api/captura/mi-trabajo");
  const r = d.resumen;
  const item = (x) => h("div", { class: "trabajo-item" + (x.urgente ? " urgente" : "") + (x.interrumpido ? " interrumpido" : ""),
    "data-trabajo": x.id },
    h("div", { class: "prio", title: "Prioridad (1 = más alta)" }, "P" + x.prioridad),
    h("div", {},
      h("div", {}, h("b", {}, x.codigo), " · ", TRAMITES[x.tipo_tramite] || x.tipo_tramite, x.sucursal ? " · " + x.sucursal : "", " ", badge(x.estado)),
      h("div", { class: "paso", "data-paso": x.paso.clave }, `Paso ${x.paso.n} de 12: ${x.paso.texto}`),
      x.faltan.length ? h("div", { class: "error" }, "Faltan datos: " + x.faltan.join(", ")) : null,
      x.interrumpido ? h("div", { class: "muted" }, "Operación a medias: se retoma en el paso guardado.") : null,
      x.avisos.map((a) => h("div", { class: "muted" }, a))),
    h("div", { class: "actions" }, x.paso.accion ? h("button", { class: "btn primary", "data-continuar": x.id,
      onclick: () => showExpediente(x.id, x.paso.clave === "preparar" ? "preparar" : undefined) }, x.interrumpido ? "Retomar" : "Continuar")
      : h("button", { class: "btn small", onclick: () => showExpediente(x.id) }, "Ver")));
  return h("div", {},
    h("div", { class: "grid kpis" },
      kpi("Por empezar", num(r.por_empezar), "asignados a ti"), kpi("A medias", num(r.a_medias), "se retoman donde quedaron"),
      kpi("En verificación", num(r.en_verificacion), "el motor comprueba el folio"), kpi("Confirmados hoy", num(r.confirmados_hoy))),
    d.items.length ? h("div", { class: "trabajo section", id: "mi-trabajo" }, d.items.map(item))
      : h("div", { class: "empty section" }, "No tienes expedientes asignados. Cuando el motor te asigne uno aparecerá aquí."),
    h("p", { class: "muted" }, "Solo ves tus expedientes. Los datos personales se muestran al abrir cada uno y esa consulta queda registrada."));
}

async function ofrecerSiguiente(actual) {
  try {
    const d = await api("/api/captura/mi-trabajo");
    const sig = d.items.find((x) => x.id !== actual && x.paso.accion);
    const box = $("flujo");
    if (!box) return;
    box.append(h("div", { class: "siguiente", id: "siguiente" }, sig ? [
      h("p", {}, `Siguiente: ${sig.codigo} (P${sig.prioridad}) · paso ${sig.paso.n}: ${sig.paso.texto}`),
      h("button", { class: "btn primary", id: "btn-siguiente", onclick: () => showExpediente(sig.id, sig.paso.clave === "preparar" ? "preparar" : undefined) },
        "Siguiente expediente")] : h("p", {}, "No te quedan expedientes pendientes.")));
  } catch (_) { /* sin conexión: la lista de «Mi trabajo» lo mostrará al volver */ }
}

// ------------------------------------------------------------------ Otras pestañas
async function tabPreparacion() {
  const [k, res] = await Promise.all([api("/api/captura/contrato"), api("/api/reservaciones")]);   // contrato de la modalidad vigente
  const abiertas = res.filter((r) => ["PREPARADA", "DATOS_ENVIADOS"].includes(r.estado));
  return h("div", { class: "grid cols-2" },
    card("Formularios en preparación", table([{ t: "Expediente", f: (r) => h("b", {}, r.expediente) }, { t: "Estado", f: (r) => badge(r.estado) },
      { t: "Aviso", f: (r) => r.error || "" }, { t: "Actualizado", f: (r) => ago(r.actualizada) }], abiertas, (r) => showExpediente(r.expediente_id))),
    card(`Contrato de campos · ${k.nombre} v${k.version}`, h("p", { class: "muted" },
      "Lo que el motor llena en la pantalla de datos del portal. Si el portal cambia un campo, el motor se detiene y pide revisión."),
      table([{ t: "Campo", f: (c) => h("span", { class: "mono" }, c.campo) }, { t: "Etiqueta", f: (c) => c.etiqueta },
        { t: "Tipo", f: (c) => c.tipo }, { t: "Del expediente", f: (c) => c.modo === "MANUAL_REQUIRED" ? "lo teclea el operador" : c.origen },
        { t: "Obligatorio", f: (c) => c.requerido_si ? `si ${c.requerido_si.campo} = ${c.requerido_si.igual}` : c.obligatorio ? "Sí" : "No" }], k.campos)));
}

async function tabCalendario(f) {
  let cal, err = null;
  try { cal = await api("/api/captura/calendario" + (f.region ? "?region=" + f.region : "")); } catch (e) { err = e.message; }
  const filtro = h("div", { class: "filters" }, h("select", { onchange: (e) => { f.region = e.target.value; refresh(true); } },
    h("option", { value: "" }, "Todas las regiones"), S.regions.map((r) => h("option", { value: r.code, selected: f.region === r.code }, r.name))));
  if (err) return card("Calendario de laboratorio", filtro, h("p", { class: "error" }, err),
    h("p", { class: "muted" }, "¿Está en marcha el portal de prueba? (iniciar_portal.bat)"));
  return h("div", {}, card("Calendario de laboratorio", filtro,
    h("p", { class: "muted" }, `${num(cal.total_libres)} horarios libres de ${num(cal.total_horarios)} · solo lectura (no aparta nada)`),
    h("p", {}, badge("DISPONIBLE"), " libre   ", badge("OCUPADO"), " ocupado o apartado")),
    cal.sucursales.map((s) => card(`${s.nombre} (${s.sucursal}) · ${s.libres} libres`, h("div", { class: "table-wrap" }, h("table", {},
      h("tbody", {}, s.dias.map((d) => h("tr", {}, h("th", {}, d.fecha), h("td", {}, h("div", { class: "actions" },
        d.horarios.map((x) => badge(x.libres > 0 ? "DISPONIBLE" : "OCUPADO")).map((b, i) => { b.textContent = d.horarios[i].hora; return b; })))))))))));
}

async function tabReservaciones() {
  const res = await api("/api/reservaciones");
  return card("Reservaciones", table([
    { t: "#", num: true, f: (r) => r.id }, { t: "Expediente", f: (r) => h("b", {}, r.expediente) }, { t: "Estado", f: (r) => badge(r.estado) },
    { t: "Sucursal", f: (r) => r.sucursal || "—" }, { t: "Fecha", f: (r) => r.fecha ? `${r.fecha} ${r.hora || ""}` : "—" },
    { t: "Folio", f: (r) => r.folio ? h("span", { class: "mono" }, r.folio) : "—" }, { t: "Intentos", num: true, f: (r) => r.intentos_confirmacion },
    { t: "Aviso", f: (r) => r.error || "" }, { t: "Actualizada", f: (r) => ago(r.actualizada) }], res, (r) => showExpediente(r.expediente_id)));
}

async function tabConfirmaciones() {
  const res = await api("/api/reservaciones");
  const pend = res.filter((r) => ["RETENIDA", "FECHA_ELEGIDA", "CONFIRMANDO", "EN_VERIFICACION"].includes(r.estado));
  const hechas = res.filter((r) => r.estado === "CONFIRMADA");
  return h("div", { class: "grid cols-2" },
    card("Por confirmar o en verificación", table([{ t: "Expediente", f: (r) => h("b", {}, r.expediente) }, { t: "Estado", f: (r) => badge(r.estado) },
      { t: "Día / horario", f: (r) => `${r.sucursal || "—"} · ${r.fecha || ""} ${r.hora || ""}` },
      { t: "Aviso", f: (r) => r.error_codigo || (r.vence_en ? "apartado hasta " + fmtTime(r.vence_en) : "") }], pend, (r) => showExpediente(r.expediente_id))),
    card("Confirmadas (con evidencia del portal)", table([{ t: "Folio", f: (r) => h("span", { class: "mono" }, r.folio) },
      { t: "Expediente", f: (r) => r.expediente }, { t: "Día / horario", f: (r) => `${r.sucursal} · ${r.fecha} ${r.hora || ""}` },
      { t: "Evidencia", f: (r) => r.evidencia.fuente || "—" }, { t: "Por", f: (r) => r.confirmada_por || "—" }], hechas, (r) => showExpediente(r.expediente_id))));
}

async function tabHistorial() {
  const ev = await api("/api/captura/historial?limit=300");
  return card("Historial de expedientes", h("p", { class: "muted" }, "Eventos normalizados del motor y cambios de cada expediente (sin datos personales)."),
    table([{ t: "Cuándo", f: (e) => fmtTime(e.ts) }, { t: "Expediente", f: (e) => h("b", {}, e.expediente) },
      { t: "Evento", f: (e) => e.normalizado ? badge(e.tipo) : h("span", { class: "muted" }, e.tipo.replace(/_/g, " ")) },
      { t: "Actor", f: (e) => e.actor }, { t: "Asignación", f: (e) => e.asignacion ? "#" + e.asignacion : "—" },
      { t: "Detalle", f: (e) => h("span", { class: "mono" }, JSON.stringify(e.detalle)) }], ev, (e) => showExpediente(e.expediente_id)));
}

// ------------------------------------------------------------------ v1.6 · Resumen para el día a día
async function tabResumen(f) {
  const r = await api("/api/captura/resumen");
  const pe = r.expedientes.por_estado, pr = r.reservaciones.por_estado;
  const n = (o, ...ks) => ks.reduce((a, k) => a + (o[k] || 0), 0);
  const ir = (tab, grupo) => () => { f.tab = tab; if (grupo !== undefined) f.grupo = grupo; refresh(true); };
  const k = (label, value, sub, onClick, alerta) => {
    const el = kpi(label, num(value), sub); if (onClick) { el.classList.add("clickable"); el.addEventListener("click", onClick); }
    if (alerta && value) el.classList.add("attention"); return el;
  };
  const fuentes = r.calendarios.fuentes || [];
  const peor = fuentes.reduce((a, x) => Math.max(a, x.segundos_desde_verificacion ?? 1e9), 0);
  return h("div", {},
    h("div", { class: "grid kpis" },
      k("Listos para asignar", pe.LISTO || 0, "esperan cupo", ir("expedientes", "pendiente")),
      k("Incompletos", n(pe, "NUEVO", "INCOMPLETO", "EN_VALIDACION"), "no se asignan", ir("expedientes", "preparacion"), true),
      k("Requieren revisión", pe.REQUIERE_REVISION || 0, "decide una persona", ir("expedientes", "revision"), true),
      k("Operadores activos", r.operadores.activos, `${r.operadores.con_trabajo} con casos · ${r.operadores.capacidad_libre} lugares libres`),
      k("Asignaciones por tomar", r.asignaciones.por_tomar, `${r.asignaciones.en_cola} solicitudes en cola`),
      k("En verificación", n(pr, "CONFIRMANDO", "EN_VERIFICACION"), "resultado incierto: lo comprueba el motor", ir("confirmaciones"), true),
      k("Confirmadas", pr.CONFIRMADA || 0, "con folio y evidencia", ir("confirmaciones")),
      k("Errores", r.errores.length, "ver abajo", null, true)),
    card("Recorrido de los expedientes", h("p", { class: "muted" }, "De la preparación al folio. Cada flecha es un paso que da el motor o una persona."),
      h("ol", { class: "recorrido grande" }, RECORRIDO.map(([t, ests]) => h("li", {}, h("b", {}, num(n(pe, ...ests))), " ", t)))),
    h("div", { class: "grid cols-2 section" },
      card("Calendarios por sucursal", fuentes.length ? h("p", { class: peor > 60 ? "error" : "muted" },
        fuentes.map((x) => `Fuente ${x.source_id} (${x.mecanismo === "EVENTOS" ? "eventos" : "consulta periódica"}): verificado ${hace(x.segundos_desde_verificacion)}` +
          (x.sin_verificar ? ` · SIN VERIFICAR (${x.ultimo_error_codigo || "?"})` : "")).join(" · ")) :
        h("p", { class: "muted" }, "Todavía no hay calendarios por día conectados."),
        table([{ t: "Sucursal", f: (s) => h("b", {}, s.sucursal) }, { t: "Región", f: (s) => s.region },
          { t: "Disponibles", num: true, f: (s) => s.dias.DISPONIBLE || 0 }, { t: "Agotados", num: true, f: (s) => s.dias.AGOTADO || 0 },
          { t: "Sin verificar", num: true, f: (s) => (s.dias.DESCONOCIDO || 0) + (s.dias.PENDIENTE_ACTUALIZACION || 0) }],
          r.calendarios.sucursales, (s) => { f.tab = "dias"; f.sucursal = s.sucursal; refresh(true); })),
      card("Errores y avisos", r.errores.length ? h("ul", {}, r.errores.map((x) => h("li", {}, badge(x.tipo), " ", x.detalle))) :
        h("div", { class: "empty" }, "Sin errores ahora."))));
}

// ------------------------------------------------------------------ v1.6 · Calendario por día del MOTOR
async function tabDias(f) {
  const q = new URLSearchParams();
  if (f.sucursal) q.set("sucursal", f.sucursal);
  if (f.tramite) q.set("tramite", f.tramite);
  const [v, cambios] = await Promise.all([api("/api/captura/calendario-dias?" + q), api("/api/captura/calendario-dias/cambios?ultimos=true&limite=15")]);
  const todas = v.sucursales;
  const suc = todas.find((s) => s.sucursal === f.sucursal) || todas[0];
  const filtros = h("div", { class: "filters" },
    h("select", { id: "f-sucursal", onchange: (e) => { f.sucursal = e.target.value; refresh(true); } },
      todas.map((s) => h("option", { value: s.sucursal, selected: suc && s.sucursal === suc.sucursal }, `${s.sucursal} · ${s.nombre}`))),
    h("select", { id: "f-tramite", onchange: (e) => { f.tramite = e.target.value; refresh(true); } },
      h("option", { value: "" }, "Todos los trámites"), Object.entries(TRAMITES).map(([k2, t2]) => h("option", { value: k2, selected: f.tramite === k2 }, t2))));
  const banner = v.fuentes.map((x) => h("p", { class: x.sin_verificar ? "error" : "muted", "data-fuente": x.source_id },
    x.sin_verificar ? `⚠ Sin comunicación con el calendario (${x.ultimo_error_codigo || "error"}). Se muestra lo ALMACENADO; ` +
      `última verificación real: ${x.verificado_en ? fmtTime(x.verificado_en) : "nunca"}. No es falta de disponibilidad.`
      : `Información ACTUAL · verificada ${hace(x.segundos_desde_verificacion)} (${fmtTime(x.verificado_en)}) · ` +
        `${x.mecanismo === "EVENTOS" ? "recibe cambios al momento" : "consulta periódica"} · zona ${v.zona_horaria}`));
  if (!suc) return card("Calendario por día", banner, h("div", { class: "empty" }, "Todavía no hay días recibidos de ningún portal."));
  const meses = {};
  for (const [tr, dias] of Object.entries(suc.tramites)) {
    if (f.tramite && tr !== f.tramite) continue;
    for (const d of dias) (meses[d.fecha.slice(0, 7)] = meses[d.fecha.slice(0, 7)] || {})[tr] = [...((meses[d.fecha.slice(0, 7)] || {})[tr] || []), d];
  }
  const bloques = [];
  for (const mes of Object.keys(meses).sort()) for (const [tr, dias] of Object.entries(meses[mes])) {
    bloques.push(card(`${TRAMITES[tr] || tr} · ${mes}`, mesGrid({ mes, dias }, null)));
  }
  return h("div", {}, card(`Calendario por día · ${suc.nombre} (${suc.sucursal}, ${suc.region})`, filtros, banner, leyendaDias(),
      h("p", { class: "muted" }, "Esta vista se actualiza sola cada pocos segundos sin recargar la página. Muestra lo que el motor sabe; no aparta nada.")),
    h("div", { class: "grid cols-2 section" }, bloques),
    card("Últimos cambios detectados", table([{ t: "Cuándo", f: (c) => fmtTime(c.detectado_en) }, { t: "Cambio", f: (c) => badge(c.tipo) },
      { t: "Día", f: (c) => c.fecha ? `${c.sucursal} · ${c.tramite} · ${c.fecha}` : "—" },
      { t: "Antes → después", f: (c) => c.antes ? `${c.antes} → ${c.despues}` : "" }, { t: "Por", f: (c) => c.mecanismo === "EVENTOS" ? "evento" : "consulta" }],
      cambios.cambios.slice().reverse())));
}

// ================================================================ piloto asistido · confirmación humana persistente
// Cada paso es una acción explícita de la persona, guardada en el servidor. Cerrar el navegador o perder la red
// no aprueba nada: al volver, la ficha muestra el mismo paso en el que se quedó.
function revocarAsistida(e, reabrir) {
  const motivo = h("input", { id: "asis-motivo", maxlength: 200, placeholder: "Motivo (sin datos personales)", autocomplete: "off" });
  const errs = h("div", { class: "error", role: "alert" });
  const btn = h("button", { class: "btn small danger", id: "btn-asistida-revocar", onclick: async () => {
    errs.textContent = "";
    try { await api(`/api/expedientes/${e.id}/asistida/revocar`, { method: "POST", body: { motivo: motivo.value } }); toast("Revisión revocada", 4000); reabrir(); }
    catch (err) { errs.textContent = err.message; }
  } }, "Revocar esta revisión");
  return h("details", { class: "section" }, h("summary", {}, "No voy a agendar ahora / hay un error en los datos"),
    h("div", { class: "form" }, field("Motivo", motivo), btn, errs));
}

async function sha256Archivo(file) {
  if (!(window.crypto && crypto.subtle)) return null;     // sin contexto seguro: se pega la huella a mano
  const buf = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
  return Array.from(new Uint8Array(buf)).map((b) => b.toString(16).padStart(2, "0")).join("");
}

// Los datos que la persona teclea en el portal oficial, completos (la consulta queda registrada en el servidor).
function datosParaTeclear(d) {
  const fila = (t, v, k) => v ? [h("dt", {}, t), h("dd", { class: "mono", "data-dato": k }, v)] : null;
  return h("div", { class: "section", id: "asis-datos" }, h("h3", {}, "Datos para teclear en el portal oficial"),
    h("dl", { class: "kv" },
      fila("Titular", d.nombre, "nombre"), fila("Nacimiento", d.fecha_nacimiento, "fecha_nacimiento"),
      fila("Teléfono", d.telefono, "telefono"), fila("Correo", d.correo, "correo"),
      fila("Registro previo", d.id_registro_previo, "id_registro_previo"),
      fila("Trámite", `${TRAMITES[d.tipo_tramite] || d.tipo_tramite} · ${d.operacion}`, "tipo_tramite"),
      fila("Región · sucursal", d.region + (d.sucursal ? " · " + d.sucursal : ""), "region"),
      fila("Alternativas", (d.sucursales_alternativas || []).join(", "), "sucursales_alternativas"),
      fila("Folio anterior", d.folio_anterior, "folio_anterior"),
      fila("Fechas aceptables", d.fechas_desde ? `${d.fechas_desde} a ${d.fechas_hasta || "—"}` : d.fecha_solicitada, "fechas")),
    d.datos_completos ? null : h("p", { class: "error" }, "No tienes acceso a los datos completos de este expediente."));
}

async function pintarAsistida(box, e, c, reabrir) {
  const d = await api(`/api/expedientes/${e.id}`).catch(() => ({}));
  const corta = c.huella_datos.slice(0, 12);
  if (c.estado === "ABIERTA") {
    const frase = h("input", { id: "asis-frase", maxlength: 64, autocomplete: "off", spellcheck: "false", placeholder: c.frase });
    const errs = h("div", { class: "error", role: "alert" });
    const btn = h("button", { class: "btn primary", id: "btn-asistida-revisar", onclick: async () => {
      errs.textContent = "";
      try { await api(`/api/expedientes/${e.id}/asistida/revisar`, { method: "POST", body: { frase: frase.value, huella: c.huella_datos } }); reabrir(); }
      catch (err) { errs.textContent = err.message; }
    } }, "Confirmar revisión");
    box.replaceChildren(paso(1, "Revisa los datos que vas a teclear en el portal oficial",
      h("p", {}, "Comprueba con la persona presente estos datos. ",
        "Si algo está mal, corrígelo antes: si los datos cambian, esta revisión deja de valer."), datosParaTeclear(d),
      h("dl", { class: "kv" }, h("dt", {}, "Abierta por"), h("dd", {}, c.persona), h("dt", {}, "Desde"), h("dd", {}, fmtTime(c.abierta_en)),
        h("dt", {}, "Huella de los datos"), h("dd", { class: "mono", id: "asis-huella", "data-huella": c.huella_datos }, corta + "…")),
      field(`Escribe exactamente «${c.frase}» (mínimo ${c.min_revision_s} s con la revisión abierta)`, frase, "full"),
      h("div", { class: "actions" }, btn), errs), revocarAsistida(e, reabrir));
    return;
  }
  // REVISADA: la persona agenda en el portal oficial y registra aquí el resultado
  const inp = (name, attrs) => h("input", { name, id: "asis-" + name, autocomplete: "off", spellcheck: "false", ...attrs });
  const folio2 = inp("folio_confirmacion", { required: true, maxlength: 32 });
  folio2.addEventListener("paste", (ev) => { ev.preventDefault(); errs.textContent = "Teclea el folio otra vez mirando el portal (no lo pegues)."; });
  const sha = inp("comprobante_sha256", { maxlength: 64, placeholder: "se calcula al elegir el archivo" });
  const archivo = h("input", { type: "file", id: "asis-archivo", accept: ".pdf,.png,.jpg,.jpeg" });
  archivo.addEventListener("change", async () => {
    const f = archivo.files && archivo.files[0];
    if (!f) return;
    const hx = await sha256Archivo(f);
    if (hx) sha.value = hx; else toast("Este navegador no calcula la huella aquí: pégala a mano o deja solo la referencia", 6000);
  });
  const errs = h("div", { class: "error", role: "alert", id: "asis-error" });
  const form = h("form", { class: "form", id: "form-asistida-registrar", onsubmit: async (ev) => {
    ev.preventDefault(); errs.textContent = "";
    const d = formData(ev.target);
    d.declaro = !!ev.target.querySelector("[name=declaro]").checked;
    for (const k of ["hora", "sucursal", "comprobante_sha256", "comprobante_ref"]) if (!d[k]) d[k] = null;
    try {
      const r = await api(`/api/expedientes/${e.id}/asistida/registrar`, { method: "POST", body: d });
      toast(`Cita registrada con folio ${r.confirmacion.folio}`, 5000); S.dirty = false; reabrir();
    } catch (err) {
      const det = err.detalle && err.detalle.errores;
      errs.replaceChildren(err.message, det ? h("ul", {}, Object.entries(det).map(([k, v]) => h("li", {}, v))) : "");
    }
  } },
    field("Folio que muestra el portal", inp("folio", { required: true, maxlength: 32 })),
    field("Vuelve a teclear el folio", folio2),
    field("Fecha de la cita", inp("fecha", { type: "date", required: true })),
    field("Hora (si la hay)", inp("hora", { type: "time" })),
    field("Sucursal (si la hay)", inp("sucursal", { maxlength: 32, value: e.sucursal || "" })),
    field("Comprobante (PDF o captura): no se sube, solo se calcula su huella", archivo),
    field("Huella SHA-256 del comprobante", sha),
    field("Dónde se guarda el comprobante", inp("comprobante_ref", { maxlength: 64, placeholder: "Carpeta PILOTO-01" })),
    h("label", { class: "full check" }, h("input", { type: "checkbox", name: "declaro", id: "asis-declaro" }),
      " El portal oficial me mostró este folio al terminar (sin folio no hay cita)"),
    h("button", { class: "btn primary", id: "btn-asistida-registrar" }, "Registrar la cita"), errs);
  box.replaceChildren(paso(2, "Agenda en el portal oficial y registra el folio",
    h("p", {}, "Revisión confirmada por ", h("b", {}, c.persona), ` el ${fmtTime(c.revisada_en)}. Ahora agenda la cita en el portal oficial con la persona presente.`),
    datosParaTeclear(d),
    h("p", { class: "muted" }, "Si el portal no te dio un folio, no registres nada: revoca la revisión y deja una nota."), form), revocarAsistida(e, reabrir));
}

function pintarCitaAsistida(box, conf, e, reabrir) {
  const ev = conf.evidencia || {};
  const comp = { CON_HUELLA: "con huella del comprobante", SOLO_REFERENCIA: "solo referencia del comprobante", SIN_COMPROBANTE: "sin comprobante" }[ev.comprobante] || "—";
  box.replaceChildren(paso(3, "Cita agendada por una persona en el portal oficial",
    h("p", {}, "Folio: ", h("b", { id: "folio", "data-folio": conf.folio }, conf.folio)),
    h("dl", { class: "kv" }, h("dt", {}, "Fecha"), h("dd", { id: "fecha-confirmada" }, conf.fecha),
      conf.hora ? [h("dt", {}, "Hora"), h("dd", {}, conf.hora)] : null,
      conf.sucursal ? [h("dt", {}, "Sucursal"), h("dd", {}, conf.sucursal)] : null,
      h("dt", {}, "Registrada por"), h("dd", {}, conf.confirmada_por || "—"),
      h("dt", {}, "Revisada"), h("dd", {}, `${ev.revisada_por || "—"} · ${fmtTime(ev.revisada_en)}`),
      h("dt", {}, "Comprobante"), h("dd", { class: "mono", "data-comprobante": ev.comprobante }, comp + (ev.comprobante_ref ? ` · ${ev.comprobante_ref}` : "")),
      ev.comprobante_sha256 ? [h("dt", {}, "Huella"), h("dd", { class: "mono" }, ev.comprobante_sha256.slice(0, 16) + "…")] : null),
    h("p", { class: "muted", id: "asis-aviso" }, "Declarada por una persona: Cauce no la comprobó con el proveedor. Si la persona cancela en el portal, avisa al administrador.")),
    isAdmin() && e ? anularAsistida(e, conf, reabrir) : null);
}

// Solo administrador: la persona canceló. Primero se cancela en el portal oficial; después se declara aquí.
function anularAsistida(e, conf, reabrir) {
  const folio = h("input", { id: "anu-folio", maxlength: 32, placeholder: "Vuelve a teclear el folio", autocomplete: "off", spellcheck: "false" });
  folio.addEventListener("paste", (ev) => { ev.preventDefault(); toast("Teclea el folio: no se admite pegar", 3000); });
  const motivo = h("input", { id: "anu-motivo", maxlength: 200, placeholder: "Motivo (sin datos personales)", autocomplete: "off" });
  const declaro = h("input", { type: "checkbox", id: "anu-declaro" });
  const errs = h("div", { class: "error", role: "alert", id: "anu-error" });
  const btn = h("button", { class: "btn small danger", id: "btn-asistida-anular", onclick: async () => {
    errs.textContent = "";
    try {
      await api(`/api/expedientes/${e.id}/asistida/anular`, { method: "POST", body: { folio: folio.value, motivo: motivo.value, declaro: declaro.checked } });
      toast(`Cita ${conf.folio} anulada: el expediente queda cerrado (CANCELADO)`, 5000); reabrir();
    } catch (err) { errs.textContent = err.message; }
  } }, "Anular la cita");
  return h("details", { class: "section", id: "asis-anular" }, h("summary", {}, "La persona canceló esta cita (administrador)"),
    h("p", { class: "muted" }, "Cancela primero la cita en el portal oficial. Cauce no lo comprueba: queda declarado a tu nombre. El folio no se podrá volver a usar."),
    h("div", { class: "form" }, field("Folio", folio), field("Motivo", motivo),
      h("label", { class: "check" }, declaro, " Cancelé esta cita en el portal oficial"), btn, errs));
}
