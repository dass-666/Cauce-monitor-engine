// ---------------------------------------------------------------- E15 · asistente de páginas observadas (administrador)
// 1 dirección autorizada → 2 análisis de la estructura en SOLO LECTURA (una lectura) → 3 revisar lo propuesto
// eligiendo de listas (sin escribir selectores) → 4 vista previa de lo reconocido → 5 guardar y activar.
// Reutiliza el analizador del observador universal (POST /api/fuentes-web/analizar) y las API de siempre (probar y
// guardar). Las reglas de acceso las aplica el servidor: local solo en laboratorio; otros sitios, https + host permitido
// + dominio registrado para observarla (analizar: basta que el sitio admita la lectura). Ante un control de acceso o una estructura ambigua, el asistente se detiene.
"use strict";

S.fwa = S.fwa || { paso: 1, datos: null, cand: 0, resultado: null, probado: null };
const FWA_FREC = [["dom", 0, "Al cambiar la página (recomendado: sin consultas repetidas)"],
  ["ambas", 10000, "Al cambiar + comparación visual cada 10 s"], ["ambas", 30000, "Al cambiar + comparación visual cada 30 s"]];

function fwaRegla(c, patron) {
  if (!c) return null;
  const r = c.atributo ? { atributo: c.atributo } : { selector: c.selector };
  if (patron) r.patron = patron;
  return r;
}
const fwaId = (c) => c ? (c.atributo ? "@" + c.atributo : c.selector) : "";
const fwaTexto = (c) => c ? `${c.atributo ? "atributo " + c.atributo : "elemento " + c.selector} — p. ej. ${(c.ejemplos || []).join(" · ") || "(vacío)"}` : "";

function fwaCuerpo(form, cand) {
  const v = (k) => (form.elements[k] ? form.elements[k].value.trim() : "");
  const busca = (id) => (cand.campos || []).find((c) => fwaId(c) === id) || null;
  const perfil = { zona: cand.zona, elemento: cand.elemento, estabilidad_ms: 800, fecha: { ...cand.perfil.fecha } };
  const est = busca(v("rol_estado"));
  if (est) {
    const disp = [], nodisp = [];
    for (const el of form.querySelectorAll("select[data-estado-valor]")) {
      if (el.value === "si") disp.push(el.dataset.estadoValor); else if (el.value === "no") nodisp.push(el.dataset.estadoValor);
    }
    perfil.estado = { ...fwaRegla(est), disponible: disp, no_disponible: nodisp };
  }
  const lib = busca(v("rol_libres")); if (lib) perfil.libres = fwaRegla(lib, lib.atributo ? null : "(\\d+)");
  const hor = busca(v("rol_hora")); if (hor) perfil.hora = fwaRegla(hor, hor.atributo ? null : "(\\d{1,2}:\\d{2})");
  const ubi = busca(v("rol_ubicacion"));
  if (ubi) {
    perfil.ubicacion = fwaRegla(ubi);
    const tabla = {};
    for (const el of form.querySelectorAll("input[data-ubicacion]")) if (el.value.trim()) tabla[el.dataset.ubicacion] = el.value.trim().toUpperCase();
    perfil.ubicaciones = tabla;
  }
  // E15: horas del día elegido (otra zona de la página) y zona horaria en la que la página escribe las horas
  if (cand.horario && form.elements.usar_horario && form.elements.usar_horario.checked) {
    const { ejemplos, ...hz } = cand.horario;
    perfil.horario = { ...hz, recorrer: Math.max(0, Math.min(10, +(v("recorrer") || 0))) };
  }
  const tz = v("zona_horaria");
  if (tz) perfil.zona_horaria = tz;
  const [estrategia, intervalo] = (v("frecuencia") || "dom|0").split("|");
  const cuerpo = { nombre: v("nombre"), url: v("url"), tramite: v("tramite"), sucursal: ubi ? null : (v("sucursal") || null),
    estrategia, perfil };
  if (+intervalo) cuerpo.intervalo_visual_ms = +intervalo;
  return cuerpo;
}

function fwAsistente() {
  const a = S.fwa;
  const errs = h("div", { class: "error", role: "alert", id: "fwa-error" });
  const form = h("form", { class: "fwa", id: "fwa", onsubmit: (ev) => ev.preventDefault() });
  const d = a.datos || {};
  const pasos = h("div", { class: "chips", id: "fwa-pasos" }, ["1 · Dirección", "2 · Análisis", "3 · Revisar", "4 · Vista previa", "5 · Guardar y activar"]
    .map((t, i) => h("span", { class: "chip" + (a.paso === i + 1 ? " on" : "") }, t)));
  const campo = (lab, el) => h("label", {}, lab, el);
  const local = () => { try { return ["127.0.0.1", "localhost"].includes(new URL(form.elements.url.value).hostname); } catch (_) { return true; } };
  // ---- paso 1
  const url = h("input", { name: "url", value: d.url || "", placeholder: "http://127.0.0.1:8770/turnos.html", required: true });
  const nombre = h("input", { name: "nombre", value: d.nombre || "", placeholder: "turnos-norte", maxlength: 41 });
  const tram = h("select", { name: "tramite" }, Object.entries(TRAMITES).map(([k, v]) => h("option", { value: k, selected: d.tramite === k ? true : null }, v)));
  const aut = h("p", { class: "muted full" }, "Sitio externo: se puede analizar si es público y admite la lectura automática; para guardarlo y observarlo, registre antes su dominio en «Estado de Cauce → Dominios autorizados».");
  const analizar = h("button", { class: "btn primary", id: "fwa-analizar", type: "button" }, a.ocupado === "analizar" ? "Analizando (solo lectura)…" : "Analizar la página");
  analizar.disabled = !!a.ocupado;
  analizar.addEventListener("click", async () => {
    errs.textContent = "";
    if (!/^[a-z0-9][a-z0-9-]{1,40}$/.test(nombre.value.trim())) { errs.textContent = "Nombre: minúsculas, dígitos y guiones (2–41)."; return; }
    a.datos = { url: url.value.trim(), nombre: nombre.value.trim(), tramite: tram.value };
    a.ocupado = "analizar"; a.analisis = null; a.resultado = null; a.probado = null; a.cand = 0; refresh(true);
    try {
      const body = { url: a.datos.url };
      a.analisis = await api("/api/fuentes-web/analizar", { method: "POST", body });
      a.paso = a.analisis.candidatos && a.analisis.candidatos.length ? 3 : 2;
    } catch (e) { a.analisis = { estado: "ERROR", motivo: e.message, candidatos: [] }; a.paso = 2; }
    finally { a.ocupado = null; refresh(true); }
  });
  form.append(h("div", { class: "form" }, campo("Dirección de la página", url), campo("Nombre de la fuente", nombre), campo("Trámite", tram), analizar), aut);
  const an = a.analisis;
  if (an && an.estado !== "PROPUESTA" && an.estado !== "AMBIGUO") {
    form.append(h("p", { class: "error", id: "fwa-detenido", "data-estado": an.estado },
      h("span", { class: "badge b-bad" }, an.estado === "BLOQUEADO" ? "Detenido: control de acceso" : an.estado === "SIN_ESTRUCTURA" ? "Detenido: sin estructura" : "No se pudo analizar"),
      " ", an.motivo || "", an.estado === "BLOQUEADO" ? " Cauce no resuelve ni rodea controles de acceso: esta página no se puede observar." : ""));
  }
  if (an && an.candidatos && an.candidatos.length) {
    const cands = an.candidatos, cand = cands[Math.min(a.cand, cands.length - 1)];
    if (an.estado === "AMBIGUO") {
      form.append(h("div", { class: "aviso-origen sim", id: "fwa-ambiguo" }, h("b", {}, "Hay más de una estructura plausible. "),
        "Elija cuál contiene los turnos; hasta entonces no se puede guardar.",
        h("div", { class: "chips" }, cands.map((c, i) => h("button", { type: "button", class: "chip" + (i === a.cand && a.elegido ? " on" : ""), "data-candidato": i,
          onclick: () => { a.cand = i; a.elegido = true; a.resultado = null; a.probado = null; refresh(true); } },
          `${c.elemento} dentro de ${c.zona} (${c.elementos}) · ${(c.fecha.ejemplos || [])[0] || ""}`)))));
    }
    const bloqueadoAmb = an.estado === "AMBIGUO" && !a.elegido;
    const opciones = (sel, permitirVacio = true) => [permitirVacio ? h("option", { value: "" }, "— no se usa —") : null,
      ...(cand.campos || []).map((c) => h("option", { value: fwaId(c), selected: fwaId(c) === sel ? true : null }, fwaTexto(c)))];
    a.sel = a.sel || {};
    const valor = (k, prop) => (a.sel[k] !== undefined ? a.sel[k] : fwaId(prop));
    const selRol = (k, titulo, prop) => {
      const s = h("select", { name: "rol_" + k, "data-rol": k }, opciones(valor(k, prop)));
      s.addEventListener("change", () => { a.sel[k] = s.value; a.resultado = null; a.probado = null; refresh(true); });
      return campo(titulo, s);
    };
    const busca = (id) => (cand.campos || []).find((c) => fwaId(c) === id) || null;
    const estSel = busca(valor("estado", cand.estado)), ubiSel = busca(valor("ubicacion", cand.ubicacion));
    a.clasif = a.clasif || {}; a.ubic = a.ubic || {};
    const valoresEstado = estSel ? (estSel === busca(fwaId(cand.estado)) && cand.estado ? cand.estado.valores : (estSel.ejemplos || []).map((t) => ({ texto: t, propuesta: "" }))) : [];
    form.append(h("div", { class: "section" }, h("h3", {}, "3 · Revise lo que propone Cauce"),
      h("p", { class: "muted" }, `Turnos: ${cand.elementos} elementos «${cand.elemento}» dentro de «${cand.zona}». Fecha: ${fwaTexto({ selector: cand.fecha.selector || "(el propio elemento)", atributo: cand.fecha.atributo, ejemplos: cand.fecha.ejemplos })} · formato ${cand.fecha.formato}.`),
      h("div", { class: "form" }, selRol("estado", "Disponibilidad", cand.estado), selRol("libres", "Lugares libres", cand.libres),
        selRol("hora", "Hora", cand.hora), selRol("ubicacion", "Sucursal / ubicación", cand.ubicacion)),
      valoresEstado.length ? h("div", {}, h("h4", {}, "¿Qué significa cada texto de disponibilidad?"),
        table([{ t: "Texto leído", f: (x) => x.texto === "*" ? h("span", {}, h("b", {}, "*"), " cualquier otro día visible (sin marca de «no disponible»)") : h("b", {}, x.texto) }, { t: "Significa", f: (x) => {
          const s = h("select", { "data-estado-valor": x.texto }, [["si", "Disponible"], ["no", "Sin lugares"], ["", "No sé (no se interpreta)"]].map(([k, t]) =>
            h("option", { value: k, selected: (a.clasif[x.texto] !== undefined ? a.clasif[x.texto] : (x.propuesta === "disponible" ? "si" : x.propuesta === "no_disponible" ? "no" : "")) === k ? true : null }, t)));
          s.addEventListener("change", () => { a.clasif[x.texto] = s.value; a.resultado = null; a.probado = null; });
          return s; } }], valoresEstado)) : null,
      ubiSel ? h("div", {}, h("h4", {}, "¿A qué sucursal de Monitor corresponde cada ubicación?"),
        table([{ t: "Ubicación leída", f: (x) => h("b", {}, x) }, { t: "Sucursal (código)", f: (x) => {
          const i = h("input", { "data-ubicacion": x, value: a.ubic[x] || "", placeholder: "p. ej. NOR-1", maxlength: 32 });
          i.addEventListener("input", () => { a.ubic[x] = i.value; a.resultado = null; a.probado = null; });
          return i; } }], (ubiSel === busca(fwaId(cand.ubicacion)) && cand.ubicacion ? cand.ubicacion.valores : ubiSel.ejemplos)))
        : campo("Sucursal fija (la página no indica ubicación)", h("input", { name: "sucursal", value: a.sucursal || "", placeholder: "NOR-1", oninput: (ev) => { a.sucursal = ev.target.value; } })),
      campo("Frecuencia de observación", h("select", { name: "frecuencia", onchange: (ev) => { a.frec = ev.target.value; } },
        FWA_FREC.map(([e, i, t]) => h("option", { value: `${e}|${i}`, selected: (a.frec || "dom|0") === `${e}|${i}` ? true : null }, t)))),
      // E15: horas que dependen del día y zona horaria
      cand.horario ? h("div", { class: "form", id: "fwa-horario" },
        h("label", {}, h("input", { type: "checkbox", name: "usar_horario", checked: a.usarHorario === false ? null : true,
          onchange: (ev) => { a.usarHorario = ev.target.checked; a.resultado = null; } }),
          ` Leer las horas del día elegido (${cand.horario.zona}: ${(cand.horario.ejemplos || []).join(" · ")})`),
        campo("Vista previa: recorrer hasta N días disponibles (0–10; la observación continua no recorre)",
          h("input", { name: "recorrer", type: "number", min: 0, max: 10, value: a.recorrer == null ? 3 : a.recorrer,
            oninput: (ev) => { a.recorrer = ev.target.value; a.resultado = null; } }))) : null,
      campo("Zona horaria en la que la página escribe las horas (IANA, p. ej. Europe/Madrid, o «@selector» de la página)",
        h("input", { name: "zona_horaria", value: a.tz != null ? a.tz : (cand.zona_horaria || ""), placeholder: "vacío = la de Monitor",
          oninput: (ev) => { a.tz = ev.target.value; a.resultado = null; } }))));
    // ---- vista previa y guardar
    const previa = h("button", { type: "button", class: "btn", id: "fwa-previa", disabled: bloqueadoAmb || a.ocupado ? true : null }, a.ocupado === "previa" ? "Leyendo…" : "4 · Vista previa");
    const guardar = h("button", { type: "button", class: "btn primary", id: "fwa-guardar" }, "5 · Guardar y activar la observación");
    const r = a.resultado;
    const listo = r && r.ok;
    guardar.disabled = !listo || bloqueadoAmb || !!a.ocupado;
    guardar.title = listo ? "" : "Primero la vista previa: debe reconocer días y no dejar textos sin interpretar";
    previa.addEventListener("click", async () => {
      errs.textContent = "";
      const cuerpo = fwaCuerpo(form, cand);
      a.ocupado = "previa"; refresh(true);
      try {
        const res = await api("/api/fuentes-web/probar", { method: "POST", body: cuerpo });
        const vista = res.vista || {};
        res.ok = vista.estado === "ACTIVA" && (res.dias || []).length > 0 && !(res.no_reconocidos || []).length && !(res.errores || []).length;
        a.resultado = res; a.probado = JSON.stringify(cuerpo); a.paso = 4;
      } catch (e) { errs.textContent = e.message; }
      finally { a.ocupado = null; refresh(true); }
    });
    guardar.addEventListener("click", async () => {
      errs.textContent = "";
      const cuerpo = fwaCuerpo(form, cand);
      if (JSON.stringify(cuerpo) !== a.probado) { errs.textContent = "Cambió algo desde la vista previa: vuelva a pulsar «Vista previa»."; return; }
      try {
        await api("/api/fuentes-web", { method: "POST", body: cuerpo });
        toast("Página guardada: el observador ya la está mirando", 4000);
        // el formulario del asistente ya no tiene nada pendiente: la lista debe volver a repintarse sola (estado, lecturas)
        S.fwa = { paso: 1, datos: null, cand: 0 }; S.dirty = false; refresh(true, true);
      } catch (e) { errs.textContent = e.message; }
    });
    const editar = h("button", { type: "button", class: "btn ghost small", id: "fwa-avanzado", onclick: () => {
      S.fuentes.borrador = fwaCuerpo(form, cand); refresh(true, true); toast("Copiado al editor avanzado (abajo)", 3000); } }, "Abrir en el editor avanzado");
    form.append(h("div", { class: "actions" }, previa, guardar, editar));
    if (r) form.append(...[fwResultado(r),     // append() pintaría «null»: se filtra
      !r.ok && r.vista && r.vista.estado === "ACTIVA" ? h("p", { class: "warn-text", id: "fwa-no-listo" },
        (r.dias || []).length ? "Hay textos sin interpretar: clasifíquelos arriba (o asigne la sucursal) y repita la vista previa." : "No se reconoció ningún día: revise las asignaciones.") : null].filter(Boolean));
  }
  return card("Asistente: nueva página observada", h("p", { class: "muted" },
    "Analiza la página en solo lectura y propone dónde están fechas, disponibilidad y sucursales. Usted solo elige de listas. ",
    "No se envía nada al sitio; ante un control de acceso o una estructura ambigua, el asistente se detiene."), pasos, form, errs);
}
