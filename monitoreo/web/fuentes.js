/* Páginas observadas (administrador) · observador universal por URL + perfil, SIN programar.
 *
 * Quien configura escribe qué página mirar y cómo leer cada turno (selectores, formato de fecha, textos de
 * disponibilidad, tabla de ubicaciones), pulsa «Probar» (vista previa: abre la página UNA vez y enseña lo que
 * reconocería y lo que no, sin guardar nada) y solo entonces puede «Guardar y observar». Cualquier cambio en el
 * formulario invalida la prueba: lo que se guarda es exactamente lo que se probó.
 * Mismo API que ya existía: GET/POST /api/fuentes-web, POST /api/fuentes-web/probar, DELETE /api/fuentes-web/{nombre}.
 * Las reglas de acceso (sitios locales solo en laboratorio; otros sitios: https + host permitido por quien instala
 * + autorización escrita vigente; CAPTCHA o inicio de sesión = se detiene) las aplica el servidor, no esta pantalla.
 */
"use strict";

S.fuentes = S.fuentes || { borrador: null };

const FW_FORMATOS = ["DD/MM/AAAA", "ISO", "DD-MM-AAAA", "AAAA/MM/DD", "TEXTO"];   // TEXTO: mes en letra (es/en)
const FW_MOTIVOS = {
  fecha: "la fecha leída no tiene el formato elegido (revisa el selector, el patrón o el formato)",
  estado: "ese texto no está en «Textos de disponible» ni en «Textos de sin lugares»: no se interpreta",
  ubicacion: "esa ubicación no está en la tabla de ubicaciones: no se adivina la sucursal",
};
const fwLineas = (t) => (t || "").split(/\r?\n/).map((x) => x.trim()).filter(Boolean);

// regla de extracción: selector + (atributo) + (patrón). Vacía = no se usa.
function fwRegla(pref, titulo, ayuda, valores) {
  const v = valores || {};
  const sel = h("input", { name: `${pref}_selector`, value: v.selector || "", placeholder: "selector CSS dentro del elemento" });
  const atr = h("input", { name: `${pref}_atributo`, value: v.atributo || "", placeholder: "(texto)", class: "small" });
  const pat = h("input", { name: `${pref}_patron`, value: v.patron || "", placeholder: "expresión regular (opcional)" });
  return h("fieldset", { class: "fw-regla full", "data-regla": pref }, h("legend", {}, titulo),
    ayuda ? h("p", { class: "muted" }, ayuda) : null,
    h("div", { class: "form" }, h("label", {}, "Selector", sel), h("label", {}, "Atributo", atr), h("label", {}, "Patrón", pat)));
}

function fwLeerRegla(f, pref) {
  const g = (k) => (f.elements[`${pref}_${k}`] ? f.elements[`${pref}_${k}`].value.trim() : "");
  const r = {};
  if (g("selector")) r.selector = g("selector");
  if (g("atributo")) r.atributo = g("atributo");
  if (g("patron")) r.patron = g("patron");
  return r;
}

// lo que se envía al servidor: el MISMO objeto para probar y para guardar
function fwCuerpo(f) {
  const v = (k) => f.elements[k].value.trim();
  const perfil = { zona: v("zona"), elemento: v("elemento"),
    fecha: { ...fwLeerRegla(f, "fecha"), formato: v("fecha_formato") } };
  const estado = fwLeerRegla(f, "estado");
  const disp = fwLineas(v("disponible")), nodisp = fwLineas(v("no_disponible"));
  if (Object.keys(estado).length || disp.length || nodisp.length) perfil.estado = { ...estado, disponible: disp, no_disponible: nodisp };
  for (const k of ["libres", "hora", "ubicacion"]) {
    const r = fwLeerRegla(f, k);
    if (Object.keys(r).length) perfil[k] = r;
  }
  const ub = {};
  for (const l of fwLineas(v("ubicaciones"))) {
    const i = l.lastIndexOf("=");
    if (i > 0) ub[l.slice(0, i).replace(/[=>\s]+$/, "").trim()] = l.slice(i + 1).trim();
  }
  if (Object.keys(ub).length) perfil.ubicaciones = ub;
  const ign = fwLineas(v("ignorar"));
  if (ign.length) perfil.ignorar = ign;
  perfil.estabilidad_ms = parseInt(v("estabilidad_ms") || "800", 10);
  if (v("sesion_perdida")) perfil.sesion_perdida = v("sesion_perdida");
  // E16: API oficial de disponibilidad (solo lectura)
  if (f.elements.api_url && v("api_url")) {
    const ps = {};
    for (const l of fwLineas(v("api_parametros"))) { const i = l.indexOf("="); if (i > 0) ps[l.slice(0, i).trim()] = l.slice(i + 1).trim(); }
    perfil.disponibilidad_api = { url: v("api_url"), parametro_fecha: v("api_fecha") || "date", parametros: ps, horas: v("api_horas") };
  }
  const cuerpo = { nombre: v("nombre"), url: v("url"), tramite: v("tramite"), sucursal: v("sucursal") || null,
    estrategia: v("estrategia"), perfil };
  if (false) {
  }
  return cuerpo;
}

function fwResultado(r) {
  const vista = r.vista || {};
  const bloqueada = vista.estado === "BLOQUEADO_CONTROL";
  const ok = !bloqueada && !(r.errores || []).length && vista.estado === "ACTIVA";
  const dias = r.dias || [];
  const muestras = r.muestras_no_reconocidas || [];
  const nNo = (r.no_reconocidos || []).length;
  return h("div", { id: "fw-resultado", "data-ok": ok ? "si" : "no", "data-dias": dias.length, "data-no-reconocidos": nNo },
    bloqueada ? h("p", { class: "error", id: "fw-bloqueada" },
      "La página pide un control de acceso (CAPTCHA, inicio de sesión o límite de peticiones). Cauce no lo resuelve ni lo rodea: ",
      "esta página no se puede observar. ", h("span", { class: "muted" }, vista.detalle || "")) : null,
    (r.errores || []).length ? h("p", { class: "error", id: "fw-errores" }, "No se pudo leer la página: " + r.errores.join(" · ")) : null,
    ok ? h("p", {}, h("span", { class: "badge b-ok" }, "Página leída"), " ",
      `Elementos en la zona: ${r.encontrados == null ? "—" : r.encontrados} · días reconocidos: ${dias.length} · no reconocidos: ${nNo}`) : null,
    ok && r.encontrados === 0 ? h("p", { class: "warn-text", id: "fw-sin-elementos" },
      "La zona existe pero el selector de elemento no encontró nada. Si la página tiene turnos, revisa «Elemento».") : null,
    dias.length ? table([
      { t: "Sucursal", f: (d) => h("b", {}, d.sucursal || "—") },
      { t: "Fecha", f: (d) => d.fecha },
      // E16: «Aparente» = solo el aspecto del calendario (horario de apertura), sin lugares u horas comprobados: Monitor no
      // lo cuenta. «comprobado (API)» = lo confirmó la API oficial de solo lectura del sitio.
      { t: "Estado", f: (d) => h("span", { class: "badge " + (d.estado === "DISPONIBLE" ? "b-ok" : ["SIN_CONSULTAR", "APARENTE"].includes(d.estado) ? "" : "b-warn"), "data-estado": d.estado,
          title: d.estado === "APARENTE" ? "El calendario lo muestra habilitado, pero nadie comprobó lugares ni horas: no genera avisos" : "" },
        (d.estado === "DISPONIBLE" ? "Disponible" : d.estado === "SIN_CONSULTAR" ? "Sin consultar" : d.estado === "APARENTE" ? "Aparente (sin comprobar)" : "Sin lugares")
          + (d.origen === "api" ? " · comprobado (API)" : "")) },
      { t: "Lugares", f: (d) => d.libres == null ? "—" : String(d.libres), num: true },
      { t: "Horas", f: (d) => (d.horas || []).join(", ") || "—" }], dias) : null,
    r.disponibilidad && (r.disponibilidad.aparentes || r.disponibilidad.api !== "no_declarada") ? h("p", { id: "fw-disponibilidad", class: "muted" },
      r.disponibilidad.api === "con_credencial" ? `API oficial de solo lectura: ${r.disponibilidad.comprobados_api} día(s) comprobados${r.disponibilidad.errores ? `, ${r.disponibilidad.errores} consulta(s) fallidas (${r.disponibilidad.ultimo_error || ""})` : ""}. `
        : r.disponibilidad.api === "sin_credencial" ? "La fuente declara la API de disponibilidad pero falta su credencial de lectura. " : "",
      r.disponibilidad.aparentes ? `${r.disponibilidad.aparentes} día(s) solo con disponibilidad APARENTE: el sitio no da lugares ni horas sin interactuar; un operador debe comprobarlos en la página.` : "") : null,
    // E15: horas del día elegido, días recorridos en la vista previa y zona horaria aplicada
    r.horas_del_dia ? h("p", { id: "fw-horas-dia" }, h("b", {}, "Horas del día elegido "), `${r.horas_del_dia.fecha}: `,
      (r.horas_del_dia.horas || []).join(", ") || "ninguna") : null,
    (r.recorridos || []).length ? h("p", { id: "fw-recorridos", class: "muted" }, `Vista previa: se recorrieron ${r.recorridos.length} día(s) disponibles para leer sus horas`,
      r.recorridos.some((x) => x.error) ? " (alguno no se pudo pulsar)" : "", ".") : null,
    r.zona_horaria && r.zona_horaria.pagina ? h("p", { id: "fw-zona", class: "muted" },
      `Horas convertidas de ${r.zona_horaria.pagina} a ${r.zona_horaria.operacion || "la zona de Monitor"}`, r.zona_horaria.aviso ? ` · ${r.zona_horaria.aviso}` : "", ".") : null,
    muestras.length ? h("div", { id: "fw-no-reconocidos" }, h("h3", {}, "Lo que no se reconoció (y se ignorará)"),
      h("ul", {}, muestras.map((m) => h("li", { "data-motivo": m.motivo },
        h("b", {}, m.leido ? `«${m.leido}»` : "(vacío)"), ` — ${FW_MOTIVOS[m.motivo] || m.motivo}`)))) : null);
}

function fwFormulario(inicial, lista) {
  const p = (inicial && inicial.perfil) || {};
  const st = { probado: null, resultado: null };
  const out = h("div", { id: "fw-prueba" });
  const errs = h("div", { class: "error", role: "alert", id: "fw-error" });
  const tram = h("select", { name: "tramite" }, Object.entries(TRAMITES).map(([k, v]) =>
    h("option", { value: k, selected: inicial && inicial.tramite === k ? true : null }, v)));
  const fmt = h("select", { name: "fecha_formato" }, FW_FORMATOS.map((x) =>
    h("option", { value: x, selected: (p.fecha && p.fecha.formato) === x ? true : null }, x)));
  const estr = h("select", { name: "estrategia" }, [["dom", "Contenido de la página (recomendado)"], ["ambas", "Contenido + comparación visual"],
    ["visual", "Solo comparación visual (dispara relecturas)"]].map(([k, t]) =>
    h("option", { value: k, selected: (inicial && inicial.estrategia) === k ? true : null }, t)));
  const ta = (name, valor, ph) => h("textarea", { name, rows: 3, placeholder: ph }, valor || "");
  const aut = (inicial && inicial.autorizacion) || {};
  const sha = h("input", { name: "aut_sha", value: aut.documento_sha256 || "", placeholder: "64 caracteres hexadecimales", class: "mono" });
  const archivo = h("input", { type: "file", id: "fw-aut-archivo", onchange: async () => {
    const f0 = archivo.files[0];
    if (!f0) return;
    const hx = await sha256Archivo(f0);
    if (hx) { sha.value = hx; invalidar(); } else errs.textContent = "Este navegador no calcula la huella aquí: pégala a mano.";
  } });
  const guardar = h("button", { type: "button", class: "btn primary", id: "btn-fw-guardar", disabled: true, onclick: async () => {
    errs.textContent = ""; guardar.disabled = true;
    try {
      const cuerpo = fwCuerpo(form);
      if (JSON.stringify(cuerpo) !== st.probado) throw new Error("El formulario cambió desde la prueba: vuelve a probar.");
      await api("/api/fuentes-web", { method: "POST", body: cuerpo });
      S.fuentes.borrador = null;
      toast("Página guardada: el observador ya la está mirando", 4000);
      refresh(true, true);
    } catch (err) { errs.textContent = err.message; actualizarGuardar(); }
  } }, "Guardar y observar");
  const actualizarGuardar = () => {
    const vigente = st.probado && JSON.stringify(fwCuerpo(form)) === st.probado;
    guardar.disabled = !(vigente && st.resultado && st.resultado.ok);
    guardar.title = guardar.disabled ? "Primero pulsa «Probar» con estos mismos datos y comprueba el resultado" : "";
  };
  const invalidar = () => {
    try { S.fuentes.borrador = fwCuerpo(form); } catch (_) { /* formulario a medias */ }
    if (st.probado && JSON.stringify(fwCuerpo(form)) !== st.probado) {
      out.setAttribute("data-vigente", "no");
      const aviso = out.querySelector("#fw-cambio");
      if (!aviso) out.prepend(h("p", { class: "warn-text", id: "fw-cambio" }, "Cambiaste el perfil: esta prueba ya no vale. Vuelve a probar."));
    }
    actualizarGuardar();
  };
  const probar = h("button", { type: "button", class: "btn", id: "btn-fw-probar", onclick: async () => {
    errs.textContent = ""; probar.disabled = true; guardar.disabled = true;
    out.replaceChildren(h("p", { class: "muted" }, "Abriendo la página una vez (sin guardar nada)…"));
    try {
      const cuerpo = fwCuerpo(form);
      const r = await api("/api/fuentes-web/probar", { method: "POST", body: cuerpo });
      st.probado = JSON.stringify(cuerpo);
      // E15: si hay elementos y NINGUNO se reconoce como día, el perfil no sirve: no se puede guardar
      const nada = (r.encontrados || 0) > 0 && !(r.dias || []).length && (r.no_reconocidos || []).length > 0;
      st.resultado = { ok: !(r.errores || []).length && r.vista && r.vista.estado === "ACTIVA" && !nada };
      out.setAttribute("data-vigente", "si");
      out.replaceChildren(fwResultado(r));
    } catch (err) { out.replaceChildren(); errs.textContent = err.message; st.probado = null; }
    probar.disabled = false; actualizarGuardar();
  } }, "Probar (vista previa)");

  const form = h("form", { class: "form", id: "form-fuente-web", oninput: () => invalidar(), onchange: () => invalidar(),
    onsubmit: (ev) => ev.preventDefault() },
    h("label", {}, "Nombre corto", h("input", { name: "nombre", value: (inicial && inicial.nombre) || "", placeholder: "turnos-norte", maxlength: 41 })),
    h("label", { class: "full" }, "Dirección de la página (URL)", h("input", { name: "url", value: (inicial && inicial.url) || "", placeholder: "https://…" })),
    h("label", {}, "Trámite de Cauce", tram),
    h("label", {}, "Sucursal fija (si la página no dice la ubicación)", h("input", { name: "sucursal", value: (inicial && inicial.sucursal && inicial.sucursal !== "*" ? inicial.sucursal : ""), placeholder: "NOR-1", maxlength: 32 })),
    h("label", {}, "Cómo detectar cambios", estr),
    h("h3", { class: "full" }, "Dónde están los turnos"),
    h("label", {}, "Zona (selector CSS)", h("input", { name: "zona", value: p.zona || "", placeholder: "#turnos" })),
    h("label", {}, "Elemento: cada turno o día", h("input", { name: "elemento", value: p.elemento || "", placeholder: ".turno" })),
    fwRegla("fecha", "Fecha (obligatoria)", "Dónde está la fecha dentro de cada elemento y en qué formato la escribe la página.", p.fecha),
    h("label", {}, "Formato de la fecha", fmt),
    fwRegla("estado", "Disponibilidad (opcional)", "Sin regla, todo elemento presente cuenta como disponible. Con regla, solo cuentan los textos de las listas: lo demás se ignora.", p.estado),
    h("label", {}, "Textos de «disponible» (uno por línea)", ta("disponible", ((p.estado || {}).disponible || []).join("\n"), "Disponible")),
    h("label", {}, "Textos de «sin lugares» (uno por línea)", ta("no_disponible", ((p.estado || {}).no_disponible || []).join("\n"), "Sin lugares")),
    fwRegla("libres", "Lugares libres (opcional)", null, p.libres),
    fwRegla("hora", "Hora (opcional; se guarda como evidencia)", null, p.hora),
    fwRegla("ubicacion", "Ubicación (opcional)", "Si la página lista varias oficinas. Cada texto debe estar en la tabla de abajo: lo que no esté, se ignora.", p.ubicacion),
    h("label", { class: "full" }, "Tabla de ubicaciones: «texto de la página = SUCURSAL», una por línea",
      ta("ubicaciones", Object.entries(p.ubicaciones || {}).map(([k, v]) => `${k} = ${v}`).join("\n"), "Oficina Norte Centro = NOR-1")),
    h("h3", { class: "full" }, "Ruido y sesión"),
    h("label", { class: "full" }, "Ignorar (relojes, anuncios, animaciones): un selector por línea", ta("ignorar", (p.ignorar || []).join("\n"), ".reloj")),
    h("label", {}, "Un cambio debe mantenerse (ms)", h("input", { name: "estabilidad_ms", type: "number", min: 0, max: 60000, step: 100, value: p.estabilidad_ms == null ? 800 : p.estabilidad_ms })),
    h("label", {}, "Señal de sesión caducada (selector, opcional)", h("input", { name: "sesion_perdida", value: p.sesion_perdida || "", placeholder: "#sesion-expirada" })),
    // E16: disponibilidad COMPROBADA por la API oficial de solo lectura del sitio (si la tiene). Sin ella, lo que el
    // calendario muestra habilitado es disponibilidad APARENTE y la comprueba un operador en la página.
    h("h3", { class: "full" }, "API oficial de disponibilidad (opcional, solo lectura)"),
    h("label", {}, "Ruta de la API (mismo sitio)", h("input", { name: "api_url", value: ((p.disponibilidad_api || {}).url) || "", placeholder: "/index.php/api/v1/availabilities" })),
    h("label", {}, "Parámetro con la fecha", h("input", { name: "api_fecha", value: ((p.disponibilidad_api || {}).parametro_fecha) || "", placeholder: "date" })),
    h("label", {}, "Otros parámetros fijos («nombre = valor», uno por línea)",
      ta("api_parametros", Object.entries((p.disponibilidad_api || {}).parametros || {}).map(([k, x]) => `${k} = ${x}`).join("\n"), "serviceId = 1")),
    h("label", {}, "Dónde está la lista de horas en la respuesta (vacío: es la respuesta)", h("input", { name: "api_horas", value: ((p.disponibilidad_api || {}).horas) || "", placeholder: "data.horas" })),
    h("label", {}, "Credencial de lectura (se guarda en Monitor, nunca en el perfil)",
      h("span", { class: "linea" }, h("input", { id: "fw-api-token", type: "password", autocomplete: "off", placeholder: "token de solo lectura" }),
        h("button", { type: "button", class: "btn small", id: "btn-fw-api-token", onclick: async () => {
          errs.textContent = "";
          try {
            const nombre = form.elements.nombre.value.trim(), t = document.getElementById("fw-api-token");
            await api(`/api/fuentes-web/${encodeURIComponent(nombre)}/credencial-lectura`, { method: "POST", body: { token: t.value } });
            t.value = ""; toast("Credencial de lectura guardada", 3000);
          } catch (err) { errs.textContent = err.message; }
        } }, "Guardar credencial"))),
    h("p", { class: "muted full", id: "fw-autorizacion" }, "Sitio que no es de este equipo: registre su dominio en «Estado de Cauce → Dominios autorizados»."));
  // al volver a la pantalla (o al copiar una fuente) el formulario conserva el borrador
  setTimeout(actualizarGuardar, 0);
  return card(inicial && inicial.nombre ? `Página: ${inicial.nombre}` : "Nueva página a observar",
    h("p", { class: "muted" }, "Indica qué página mirar y cómo leer cada turno. «Probar» abre la página una vez y te enseña lo que Cauce ",
      "reconocería, sin guardar nada. Solo puedes guardar lo que probaste. Observar nunca envía formularios ni reserva."),
    form, h("div", { class: "actions" }, probar, guardar), errs, out,
    h("details", { class: "section" }, h("summary", {}, "Perfil en JSON (para copiar o revisar)"),
      h("pre", { class: "mono", id: "fw-json" }, ""), h("button", { type: "button", class: "btn ghost small", onclick: (ev) => {
        ev.target.previousSibling.textContent = JSON.stringify(fwCuerpo(form), null, 2);
      } }, "Mostrar")));
}

function fwEstado(f) {
  const o = f.observador;
  const vista = o && o.vista ? Object.values(o.vista)[0] : null;
  if (!f.activo) return h("span", { class: "badge" }, "detenida");
  if (f.estado === "DETENIDO_POR_FALLOS") return h("span", {}, h("span", { class: "badge b-bad" }, "Detenida"), " ", f.motivo || "");
  if (vista === "ACTIVA") return h("span", { class: "badge b-ok" }, "Mirando");
  return h("span", { class: "badge b-warn" }, (vista || f.estado || "arrancando").toLowerCase().replace(/_/g, " "));
}

async function viewFuentesWeb() {
  let d;
  try { d = await api("/api/fuentes-web"); } catch (err) {
    return h("div", { id: "fuentes-web", "data-disponible": "no" }, card("Páginas observadas", h("p", {}, err.message)));
  }
  const fuentes = d.fuentes || [];
  const errs = h("div", { class: "error", role: "alert" });
  const lista = table([
    { t: "Nombre", f: (f) => h("b", { "data-fuente": f.nombre }, f.nombre) },
    { t: "Página", f: (f) => h("span", { class: "mono" }, (() => { try { const u = new URL(f.url); return u.host + u.pathname; } catch (_) { return f.url; } })()) },
    { t: "Trámite", f: (f) => TRAMITES[f.tramite] || f.tramite },
    { t: "Estado", f: (f) => fwEstado(f) },
    { t: "Frecuencia", f: (f) => f.estrategia === "visual" || f.estrategia === "ambas"
      ? `cambios en la página + captura cada ${num((f.intervalo_visual_ms || 0) / 1000, 1)} s` : "al cambiar la página (continuo)" },
    { t: "Última actualización", f: (f) => {
      const o = f.observador || {};
      if (o.ultimo_latido) { const s = Math.max(0, Math.round((Date.now() - o.ultimo_latido) / 1000));
        return h("span", { class: s > 60 ? "badge b-warn" : "" }, s < 90 ? `hace ${s} s` : `hace ${Math.round(s / 60)} min`); }
      return h("span", { class: "muted" }, f.activo ? "sin lectura todavía" : "—"); } },
    { t: "Lecturas", num: true, f: (f) => num(((f.observador || {}).eventos) || 0) },
    { t: "", f: (f) => h("span", {},
      h("button", { class: "btn ghost small", "data-copiar": f.nombre, onclick: (ev) => {
        ev.stopPropagation();
        S.fuentes.borrador = { ...f, nombre: f.nombre + "-2" };
        refresh(true, true);
      } }, "Usar como base"),
      f.activo ? h("button", { class: "btn small", "data-detener": f.nombre, onclick: async (ev) => {
        ev.stopPropagation(); errs.textContent = "";
        try { await api(`/api/fuentes-web/${encodeURIComponent(f.nombre)}`, { method: "DELETE" }); toast("Observación detenida", 3000); refresh(true); }
        catch (err) { errs.textContent = err.message; }
      } }, "Detener") : null) }], fuentes);
  return h("div", { id: "fuentes-web", "data-fuentes": fuentes.length },
    h("div", { class: "page-head" }, h("div", {}, h("h1", {}, "Páginas observadas"),
      h("div", { class: "muted" }, "Cauce mira estas páginas y avisa al plan del día cuando aparece un día disponible. ",
        "Se configuran sin programar; un cambio solo cuenta si se reconoce con el perfil y se mantiene."),
      h("div", { class: "chips", id: "fw-pasos" }, ["1 · Dirección autorizada y trámite", "2 · Probar: ver qué reconoce", "3 · Guardar: empieza a mirar"]
        .map((x) => h("span", { class: "chip" }, x))))),
    h("div", { class: "section" }, fwAsistente()),
    card("Configuradas", lista, h("div", { class: "actions" },
      h("button", { class: "btn ghost small", onclick: () => refresh(true) }, "Actualizar estado")), errs),
    h("details", { class: "section", open: S.fuentes.borrador ? true : null }, h("summary", {}, "Editor avanzado (selectores a mano)"),
      fwFormulario(S.fuentes.borrador, fuentes)));
}
