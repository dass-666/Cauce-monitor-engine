// ---------------------------------------------------------------- E14 · «Estado de Cauce» (solo laboratorio)
// Una pantalla con los tres motores, lo que necesita a una persona, el aislamiento y la firma. No sustituye a las
// pantallas de cada cosa (Red, Recuperación, Expedientes, Forms): enlaza a ellas. Sin valores de expedientes.
const CAUCE_NIVEL = { grave: "b-bad", aviso: "b-warn", info: "b-info" };
const CAUCE_PUESTO = {
  DETENIDO: ["", "Cerrado"], COMPROBANDO: ["b-info", "Comprobando el aislamiento…"], ARRANCANDO: ["b-info", "Arrancando Forms…"],
  ACTIVO: ["b-ok", "Abierto y aislado"], DETENIENDO: ["b-warn", "Cerrando…"],
};
const CAUCE_FIN = {
  DETENIDO_POR_USUARIO: "lo cerró un administrador", MONITOR_SE_APAGA: "Monitor se apagó", PLAZO_AGOTADO: "se agotó el tiempo máximo de la sesión",
  FORMS_TERMINO: "Forms se cerró", PUERTA_CERRADA: "el aislamiento no se pudo comprobar", PUERTO_OCUPADO: "el puerto de Forms ya estaba en uso (¿otro Forms abierto?)",
  PROXY_NO_ARRANCA: "no arrancó el proxy de salida (¿puerto en uso?)", FORMS_NO_ARRANCO: "Forms no llegó a responder",
  IDENTIDAD_NO_VERIFICADA: "quien respondía en el puerto de Forms no era la cuenta restringida", FORMS_NO_CONFIGURADO: "falta la configuración de Forms",
  AISLAMIENTO: "fallo de la configuración del aislamiento", ERROR: "error inesperado", CANCELADO: "se canceló antes de arrancar",
};
const cauceFin = (m) => !m ? "" : (m.startsWith("FIRMA_DEJO_DE_VALER") ? "la firma del aislamiento dejó de valer" : (CAUCE_FIN[m] || m));

function cauceAtencion(lista) {
  if (!lista || !lista.length) return h("p", { id: "cauce-sin-atencion" }, h("span", { class: "badge b-ok" }, "Nada pendiente"), " Ningún motor pide intervención ahora.");
  return h("ul", { class: "timeline", id: "cauce-atencion" }, lista.map((a) => h("li", { "data-nivel": a.nivel },
    h("span", { class: "badge " + (CAUCE_NIVEL[a.nivel] || "") }, a.nivel === "grave" ? "Atender" : a.nivel === "aviso" ? "Aviso" : "Info"), " ", a.texto,
    a.ir && VIEWS[a.ir] && vistaVisible(VIEWS[a.ir]) && a.ir !== "cauce" ? h("span", {}, " ", h("a", { href: "#" + a.ir }, "Abrir " + VIEWS[a.ir].t)) : null)));
}

// E25: los nodos remotos junto a los tres motores (antes solo se veían bajando por la Jornada)
function cauceNodosKpi(n) {
  if (!n || n.error || !n.configurado || !(n.nodos || []).length) {
    return kpi("Nodos remotos", h("span", { "data-cauce-nodos": "ninguno" }, "—"), "sin nodos registrados");
  }
  const vigente = n.publicador === "activo" && !n.antiguo;
  const disp = n.nodos.filter((x) => ["disponible", "recuperado"].includes(x.disponibilidad)).length;
  const estado = !vigente ? ["b-warn", "Información antigua"] : disp === n.nodos.length ? ["b-ok", "Disponibles"] : ["b-bad", `${n.nodos.length - disp} sin servicio`];
  return kpi("Nodos remotos", h("span", { "data-cauce-nodos": vigente ? "vigente" : "antiguo" }, h("span", { class: "badge " + estado[0] }, estado[1])),
    h("span", {}, `${disp}/${n.nodos.length} disponibles · consultas ${n.nodos.some((x) => x.consultas_activas) ? "activas" : "pausadas"} · `, h("a", { href: "#jornada" }, "ver en Jornada")));
}

function cauceFirma(f) {
  if (!f || !f.configurada) return h("p", { class: "muted" }, "No hay un resultado de aislamiento firmado configurado en este Monitor.");
  if (!f.valida) return h("p", { id: "cauce-firma" }, h("span", { class: "badge b-bad" }, "Firma no válida"), " " + (f.fallos || []).join(", ") +
    ". Hay que repetir la verificación de aislamiento y firmarla de nuevo (lo hace la persona responsable).");
  return h("p", { id: "cauce-firma", "data-dias": f.dias_restantes },
    h("span", { class: "badge " + (f.dias_restantes <= 5 ? "b-warn" : "b-ok") }, `Firma vigente · ${f.dias_restantes} día(s)`),
    ` Firmó ${f.firmado_por} el ${fmtTime(f.firmado_en)}; vence el ${fmtTime(f.vence_en)}. Cuenta restringida: ${f.cuenta}.`);
}

function caucePuesto(a) {
  const par = CAUCE_PUESTO[a.estado] || ["", a.estado];
  const fin = a.ultimo_fin;
  const abrir = h("button", { class: "btn primary", id: "btn-puesto-abrir", disabled: a.estado === "DETENIDO" && (a.firma || {}).valida ? null : true }, "Abrir el puesto Forms aislado");
  const cerrar = h("button", { class: "btn", id: "btn-puesto-cerrar", disabled: a.estado === "DETENIDO" ? true : null }, "Cerrar el puesto");
  const pedir = (ruta, boton, texto) => async () => {
    boton.disabled = true; toast(texto, 4000);
    try { await api("/api/forms-puesto/seguro/" + ruta, { method: "POST" }); } catch (e) { toast("⚠ " + e.message, 6000); }
    refresh(true, true);
  };
  abrir.addEventListener("click", pedir("arrancar", abrir, "Comprobando el aislamiento como la cuenta restringida…"));
  cerrar.addEventListener("click", pedir("detener", cerrar, "Cerrando Forms, revocando la credencial y limpiando…"));
  return h("div", { id: "cauce-puesto", "data-estado": a.estado },
    h("p", {}, h("span", { class: "badge " + par[0] }, par[1]),
      a.estado === "ACTIVO" ? ` desde ${fmtTime(a.desde)} · puerto ${a.puerto} · proxy de salida en ${a.proxy.puerto} (${(a.proxy.dominios || []).length ? a.proxy.dominios.join(", ") : "ningún dominio externo autorizado"})` : ""),
    a.puerta ? h("p", { class: a.puerta.startsWith("AISLADO") ? "muted" : "error", id: "cauce-puerta" }, a.puerta) : null,
    fin && a.estado === "DETENIDO" ? h("p", { class: "muted", id: "cauce-fin" }, `Última sesión: ${cauceFin(fin.motivo)} (${fmtTime(fin.en)}).` +
      (fin.credencial_revocada ? " Credencial del proxy revocada." : "") +
      (fin.procesos_restantes ? ` ⚠ Quedaron ${fin.procesos_restantes} proceso(s) de la cuenta sin cerrar.` : fin.procesos_restantes === 0 ? " Sin procesos de la cuenta." : "")) : null,
    cauceFirma(a.firma),
    isAdmin() ? h("div", { class: "row" }, abrir, " ", cerrar) : h("p", { class: "muted" }, "Solo un administrador abre o cierra el puesto aislado."),
    h("p", { class: "muted" }, "Al abrirlo, Monitor comprueba la firma, ejecuta la prueba de aislamiento como la cuenta restringida y solo entonces arranca Forms con esa cuenta y una credencial temporal del proxy. Sigue siendo laboratorio: solo datos ficticios."));
}

// Forms aislado guarda su testigo de sesión donde solo lo lee la cuenta restringida: la dirección completa la da Monitor.
function cauceAbrirForms(forms, ais) {
  if (ais && ais.exigido) {
    const b = h("button", { class: "btn", id: "cauce-abrir-forms", disabled: ais.estado === "ACTIVO" ? null : true }, "Abrir Forms");
    b.addEventListener("click", async () => {
      const w = window.open("about:blank", "_blank");
      try {
        const r = await api("/api/forms-puesto/seguro/abrir", { method: "POST" });
        if (w) { w.opener = null; w.location = r.url; } else { location.href = r.url; }
      } catch (e) { if (w) w.close(); toast("⚠ " + e.message, 6000); }
    });
    return h("p", {}, b, ais.estado === "ACTIVO" ? "" : " (abra antes el puesto aislado)");
  }
  return forms.url ? h("p", {}, h("a", { href: forms.url, target: "_blank", rel: "noopener", id: "cauce-abrir-forms" }, "Abrir Forms")) : null;
}

// E15 · Conexiones en tiempo real (la pantalla se repinta cada 4 s). Lo mide Network Engine; aquí solo se muestra.
function cauceConexiones(r) {
  if (!r || !r.interfaces) return h("p", { class: "muted" }, "Sin datos de Network Engine.");
  if (!r.interfaces.length) return h("p", { class: "muted" }, r.network_engine === "disponible" ? "Network Engine aún no informa interfaces." : "Network Engine no está disponible.");
  const salud = { SANA: "b-ok", DEGRADADA: "b-warn", "CAÍDA": "b-bad", "SIN MEDIR": "", "SIN VERIFICAR": "b-warn", "RECUPERÁNDOSE": "b-info" };
  const sim = r.origen_datos === "SIMULADO", real = r.origen_datos === "MEDIDO";
  return h("div", { id: "cauce-conexiones", "data-origen": r.origen_datos || "" },
    h("div", { class: "aviso-origen " + (real ? "real" : "sim") },
      h("span", { class: "badge " + (real ? "b-ok" : "b-warn") }, real ? "MEDICIONES REALES" : sim ? "SIMULACIÓN" : "ORIGEN SIN INDICAR"), " ",
      real ? "Network Engine mide las interfaces de este equipo ahora mismo (sondeos TCP al destino autorizado)."
        : "Estos enlaces son del simulador de laboratorio: no son conexiones de este equipo. Para medir las reales: panel «Cauce E14» → «Iniciar (mediciones reales)»."),
    h("div", { class: "conexiones" }, r.interfaces.map((i) => h("div", { class: "conexion " + (i.disponible ? "on" : "off") + (real ? " origen-real" : " origen-sim"), "data-interfaz": i.nombre },
      h("div", { class: "conexion-cab" }, h("span", { class: "dot " + (i.disponible ? "on" : "off") }), h("b", {}, i.nombre),
        h("span", { class: "badge " + (real ? "b-ok" : "b-warn") }, real ? "real" : "simulada")),
      h("div", {}, h("span", { class: "badge " + (salud[i.salud] || "") }, i.salud || "—"), " ", i.veredicto || ""),
      h("div", { class: "muted" }, (i.latencia_ms === null || i.latencia_ms === undefined ? "latencia —" : `latencia ${num(i.latencia_ms, 0)} ms`) +
        (i.disponibilidad_pct === null || i.disponibilidad_pct === undefined ? "" : ` · ${num(i.disponibilidad_pct, 1)} % disponible`)),
      h("div", { class: "muted" }, i.medida_hace_s === null || i.medida_hace_s === undefined ? "" : `medida hace ${num(i.medida_hace_s, 0)} s`)))),
    real ? h("p", { class: "muted", id: "conexiones-faltan" }, CAUCE_TIPOS.filter(([tp]) => !r.interfaces.some((i) => i.tipo === tp))
      .map(([tp, como]) => `${tp}: no detectado (${como}; aparece solo en unos segundos)`).join(" · ")) : null,
    h("p", { class: "muted" }, "Se actualiza sola cada 4 s. Diagnóstico completo, pérdidas y recuperaciones: ",
      h("a", { href: "#red" }, "pantalla Red"), "."));
}

// E15: registrar un dominio para observación y operación (un paso; sin documentos dentro del programa). Analizar una
// página pública de solo lectura no lo necesita. Vale desde la próxima apertura del puesto Forms.
async function cauceDominios() {
  let d;
  try { d = await api("/api/forms-puesto/dominios"); } catch (_) { return null; }
  const errs = h("div", { class: "error", role: "alert", id: "dominio-error" });
  const dom = h("input", { name: "dominio", placeholder: "citas.ejemplo.gob", maxlength: 260, autocomplete: "off" });
  const btn = h("button", { class: "btn primary", id: "btn-dominio" }, "Registrar dominio");
  btn.addEventListener("click", async () => {
    errs.textContent = "";
    try {
      await api("/api/forms-puesto/dominios", { method: "POST", body: { dominio: dom.value.trim() } });
      toast("Dominio registrado: vale desde la próxima apertura del puesto Forms", 6000); S.dirty = false; refresh(true);
    } catch (e) { errs.textContent = e.message; }
  });
  const lista = d.dominios.length ? table([{ t: "Dominio", f: (x) => h("b", {}, x.dominio) },
    { t: "Registrado", f: (x) => x.por ? `${x.por} · ${fmtTime(x.en)}` : "al instalar" },
    { t: "", f: (x) => h("button", { class: "btn small", onclick: async () => { try { await api(`/api/forms-puesto/dominios/${encodeURIComponent(x.dominio)}`, { method: "DELETE" }); refresh(true); } catch (e) { errs.textContent = e.message; } } }, "Retirar") }], d.dominios)
    : h("p", { class: "muted", id: "sin-dominios" }, "Ningún dominio externo registrado: Forms y el observador solo trabajan con páginas de este equipo.");
  return card("Dominios autorizados", h("div", { id: "dominios" },
    h("p", { class: "muted" }, "Para observar u operar con un sitio que no es de este equipo. Analizar una página pública de solo lectura no lo necesita. " +
      "Se aplica al proxy del puesto aislado, a Forms y a las páginas observadas; CAPTCHA, inicio de sesión y los límites del sitio siguen deteniendo."),
    lista, h("div", { class: "form" }, field("Dominio", dom), btn), errs));
}

// E15: los tipos de conexión que el equipo puede usar y aún no aparecen (para saber qué conectar)
const CAUCE_TIPOS = [["Cable (Ethernet)", "conecte el cable de red"], ["Wi-Fi", "active el Wi-Fi"], ["Teléfono (anclaje)", "conecte el teléfono por USB y active «Módem USB»"]];

async function viewCauce() {
  const [d, redDet] = await Promise.all([api("/api/cauce/resumen"), api("/api/red").catch(() => null)]);
  if (!d.laboratorio) return h("div", {}, h("h1", {}, "Estado de Cauce"), h("p", { class: "muted" }, "Disponible solo en laboratorio."));
  const red = d.red || {}, forms = d.forms || {}, exp = d.expedientes || {}, ais = d.aislamiento || {}, ops = forms.operaciones;
  const motorRed = (typeof RED_MOTOR !== "undefined" && RED_MOTOR[red.estado]) || ["", red.estado || "—"];
  const ri = red.interfaces;
  return h("div", { id: "cauce" },
    h("div", { class: "page-head" }, h("div", {}, h("h1", {}, "Estado de Cauce"),
      h("div", { class: "muted" }, "Los tres motores en una pantalla. Laboratorio: datos ficticios."))),
    h("div", { class: "section" }, card("Qué necesita atención", cauceAtencion(d.atencion))),
    h("div", { class: "grid kpis" },
      kpi("Monitor", h("span", { class: "badge b-ok", "data-cauce-monitor": "en_marcha" }, "En marcha"), `versión ${d.monitor.version}` + (d.monitor.planificador ? " · planificador activo" : "")),
      kpi("Network Engine", h("span", { "data-cauce-red": red.estado || "" }, h("span", { class: "badge " + motorRed[0] }, motorRed[1])),
        ri ? `${ri.total} interfaces · ${ri.sanas} sanas · ${ri.caidas} caídas` + (red.origen === "SIMULADO" ? " · SIMULADO" : "") : "sin datos de red"),
      kpi("Forms", h("span", { "data-cauce-forms": forms.disponible ? "disponible" : "no" }, h("span", { class: "badge " + (forms.disponible ? "b-ok" : "b-warn") }, forms.disponible ? "Disponible" : "No disponible")),
        forms.disponible ? `modalidad ${forms.modalidad || "—"} · ${forms.aprobados} perfil(es) aprobado(s)` : (forms.motivo || "")),
      kpi("Expedientes pendientes", h("span", { "data-cauce-activos": exp.activos }, num(exp.activos)),
        exp.por_estado ? Object.entries(exp.por_estado).map(([k, v]) => `${v} ${k}`).join(" · ") : ""),
      cauceNodosKpi(d.nodos)),
    h("div", { class: "section" }, card("Conexiones", cauceConexiones(redDet))),
    h("div", { class: "section" }, card("Expedientes en Forms",
      h("p", {}, "Varios expedientes seguidos desde una sola pantalla: ", h("a", { href: "#cola", id: "cauce-ir-cola" }, h("b", {}, "Cola de Forms")), "."),
      h("p", {}, "Perfil nuevo de formulario: «Abrir Forms» → ", h("b", {}, "Asistente: nuevo perfil"), " (dirección → analizar → asignar datos → aprobar)."),
      h("p", {}, "Fuentes de disponibilidad autorizadas (estado, frecuencia y última actualización): ", h("a", { href: "#fuentes-web" }, "Páginas observadas"), "."))),
    h("div", { class: "section" }, card("Operaciones inciertas",
      h("p", {}, "Una operación incierta nunca se repite sola ni se convierte en una nueva: la resuelve una persona."),
      table([{ t: "Dónde", f: (r) => h("b", {}, r[0]) }, { t: "Cuántas", num: true, f: (r) => typeof r[1] === "number" ? num(r[1]) : r[1] }, { t: "Cómo se resuelve", f: (r) => r[2] }], [
        ["Citas en Monitor (confirmación sin respuesta)", exp.reservaciones_inciertas || 0, "Monitor pregunta al portal por la clave de la operación; si hay recuperación pendiente, la concilia un administrador."],
        ["Envíos en Forms (inciertos o interrumpidos)", ops ? ops.por_revisar : "—", ops ? "Se revisan en Forms; después «Comprobar resultado en Forms» en la ficha del expediente." : (forms.disponible ? "Forms no informó sus operaciones." : "Forms no está disponible.")],
        ["Sesiones de navegador (Network Engine)", red.requieren_persona || 0, "Pantalla Red → Revisiones pendientes."]]))),
    h("div", { class: "section" }, card("Perfiles de formulario", forms.disponible
      ? (forms.perfiles.length ? table([{ t: "Perfil", f: (p) => h("b", {}, p.nombre || p.archivo) },
        { t: "Estado", f: (p) => h("span", { class: "badge " + (p.estado === "aprobado" ? "b-ok" : "b-warn") }, p.estado) }], forms.perfiles)
        : h("p", { class: "muted" }, "Forms no tiene perfiles todavía: se crean y aprueban en Forms."))
      : h("p", { class: "muted" }, forms.motivo || "Forms no está disponible."),
      cauceAbrirForms(forms, ais))),
    isAdmin() ? h("div", { class: "section" }, await cauceDominios()) : null,
    h("div", { class: "section" }, card("Aislamiento del puesto Forms", ais.exigido === false && !(ais.firma || {}).configurada
      ? h("p", { class: "muted" }, "Este laboratorio no exige el puesto aislado: Forms corre con el mismo usuario que Monitor. Solo datos ficticios.")
      : caucePuesto(ais))),
    h("div", { class: "section" }, card("Diagnóstico",
      h("p", {}, h("a", { href: "#salud" }, "Salud del motor"), " · ", h("a", { href: "#red" }, "Red"), isAdmin() ? h("span", {}, " · ", h("a", { href: "#recuperacion" }, "Recuperación"), " · ", h("a", { href: "#config" }, "Configuración")) : null),
      h("p", { class: "muted" }, `Actualizado ${fmtTime(d.hora)}. Esta pantalla se repinta sola.`))));
}
