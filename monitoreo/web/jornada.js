// ---------------------------------------------------------------- E15 · «Jornada» (solo laboratorio)
// El día de trabajo en una pantalla, hecho con lo que ya existía: «Estado de Cauce» (lo que necesita a una persona y las
// conexiones), la «Cola de Forms» (situación de cada expediente en Forms, folios) y las páginas observadas
// (disponibilidad). Lo único nuevo es iniciar, pausar y finalizar la jornada (/api/jornada). En pausa no se observa ni se
// prepara nada nuevo; lo que ya está en Forms sigue esperando a la persona. La modalidad sigue siendo supervisada.
const JORNADA_E = {
  SIN_INICIAR: ["", "Sin iniciar"], EN_CURSO: ["b-ok", "En curso"], EN_PAUSA: ["b-warn", "En pausa"], FINALIZADA: ["b-info", "Finalizada"],
};
const JORNADA_FUENTE = { OBSERVANDO: ["b-ok", "Observando"], EN_PAUSA: ["b-warn", "En pausa (jornada)"], FALLO: ["b-bad", "Detenida por fallos"], DETENIDA: ["", "Detenida"] };
const JORNADA_FOLIOS = 8;
const jornadaHace = (ms) => { if (!ms) return "—"; const s = Math.max(0, Math.round((Date.now() - ms) / 1000)); return s < 60 ? `hace ${s} s` : s < 3600 ? `hace ${Math.round(s / 60)} min` : `hace ${Math.round(s / 3600)} h`; };

function jornadaControles(j) {
  if (!j.puede_controlar) return h("p", { class: "muted" }, "Solo un administrador inicia, pausa o finaliza la jornada.");
  const pedir = (accion, texto) => async (ev) => {
    ev.target.disabled = true;
    try {
      const r = await api("/api/jornada/" + accion, { method: "POST" });
      toast(texto + (r.observadores_reanudados ? ` · ${r.observadores_reanudados} fuente(s) reanudada(s)` : "") +
        (r.observadores_detenidos ? ` · ${r.observadores_detenidos} fuente(s) en pausa` : "") +
        (r.sin_autorizacion && r.sin_autorizacion.length ? ` · ${r.sin_autorizacion.length} sin autorización vigente: no se reanudan` : ""), 6000);
    } catch (e) { toast("⚠ " + e.message, 6000); }
    S.dirty = false; refresh(true);
  };
  const corre = j.estado === "EN_CURSO";
  return h("div", { class: "actions", id: "jornada-controles" },
    h("button", { class: "btn primary", id: "jornada-iniciar", disabled: corre ? true : null, onclick: pedir("iniciar", j.estado === "SIN_INICIAR" ? "Jornada iniciada" : "Jornada reanudada") },
      j.estado === "EN_PAUSA" ? "Reanudar" : j.estado === "FINALIZADA" ? "Volver a iniciar" : "Iniciar jornada"),
    h("button", { class: "btn", id: "jornada-pausar", disabled: corre ? null : true, onclick: pedir("pausar", "Jornada en pausa") }, "Pausar"),
    h("button", { class: "btn danger", id: "jornada-finalizar", disabled: j.estado === "EN_CURSO" || j.estado === "EN_PAUSA" ? null : true,
      onclick: () => { S.jornadaFinalizar = true; refresh(true); } }, "Finalizar"));
}

// E15: confirmación dentro de la pantalla (antes, un diálogo del navegador que algunos navegadores bloquean)
function jornadaConfirmarFin(j) {
  if (!S.jornadaFinalizar || !j.puede_controlar || !["EN_CURSO", "EN_PAUSA"].includes(j.estado)) return null;
  const si = h("button", { class: "btn danger", id: "jornada-finalizar-si" }, "Sí, finalizar la jornada");
  si.addEventListener("click", async () => {
    si.disabled = true;
    try { const r = await api("/api/jornada/finalizar", { method: "POST" }); toast("Jornada finalizada" + (r.observadores_detenidos ? ` · ${r.observadores_detenidos} fuente(s) en pausa` : ""), 6000); }
    catch (e) { toast("⚠ " + e.message, 6000); }
    S.jornadaFinalizar = false; S.dirty = false; refresh(true);
  });
  return h("div", { class: "jornada-confirmar", id: "jornada-confirmar", role: "alertdialog", "aria-label": "Confirmar fin de jornada" },
    h("p", {}, h("b", {}, "¿Finalizar la jornada de hoy?"), " Se detiene la observación y no se prepara ningún formulario nuevo. ",
      "Lo que ya está preparado en Forms sigue esperando su confirmación. Puede volver a iniciarla."),
    h("div", { class: "actions" }, si, h("button", { class: "btn", id: "jornada-finalizar-no", onclick: () => { S.jornadaFinalizar = false; refresh(true); } }, "Cancelar")));
}

// E15: el siguiente paso del operador con las citas del plan (lo mismo que Ventanilla, sin buscarlo)
function jornadaSiguienteCita(c, abiertas) {
  const els = (c.plan || {}).elementos || [];
  const seguir = els.find((e) => e.estado === "OPERACION_PREPARADA" && e.mio && !planConfirmado(e));
  const preparar = els.find((e) => e.puede_preparar);
  const espera = els.filter((e) => e.estado === "EN_ESPERA").length;
  const hechas = els.filter(planConfirmado).length;
  let texto, boton = null;
  if (!c.plan) texto = "Todavía no hay plan de citas para hoy" + (c.administrar ? ": créelo abajo con los expedientes listos." : ": lo crea un administrador.");
  else if (seguir) {
    texto = `Siguiente: confirmar la cita de ${seguir.codigo} (${seguir.fecha_asignada} · ${seguir.sucursal_asignada}) en Ventanilla.`;
    boton = h("button", { class: "btn primary", id: "jornada-cita-seguir", onclick: () => abrirEnAtencion(seguir.expediente_id, seguir.atencion_id, abiertas).catch((e) => toast("⚠ " + e.message, 6000)) }, "Continuar en Ventanilla");
  } else if (preparar) {
    texto = `Siguiente: preparar la cita de ${preparar.codigo} para el ${preparar.fecha_asignada} en ${preparar.sucursal_asignada}.`;
    boton = h("button", { class: "btn primary", id: "jornada-cita-preparar", onclick: async () => {
      try { await api(`/api/planificador/elementos/${preparar.id}/preparar`, { method: "POST" }); await abrirEnAtencion(preparar.expediente_id, null, abiertas); }
      catch (e) { toast("⚠ " + e.message, 6000); refresh(true); } } }, "Preparar cita");
  } else if (espera) texto = `${espera} expediente(s) esperan un día disponible en sus fechas y sucursales. ${hechas} cita(s) confirmada(s).`;
  else texto = els.length ? `Sin pendientes: ${hechas} cita(s) confirmada(s).` : "El plan está vacío.";
  return h("div", { class: "jornada-siguiente", id: "jornada-siguiente" }, h("p", {}, h("b", {}, texto)), boton);
}

// E15: configuración guiada (cada paso lleva a su pantalla; nada nuevo que aprender)
function jornadaGuia(st, j, lista) {
  const perfiles = (st.perfiles || []).filter((p) => p.estado === "aprobado").length;
  const fuentes = (j.fuentes || []).filter((f) => f.situacion !== "FALLO").length;
  const pasos = [
    [true, "Dominio autorizado (solo si el portal no es de este equipo)", "#cauce", "Estado de Cauce → Dominios autorizados"],
    [perfiles > 0, `Formulario: perfil aprobado en Forms (${perfiles})`, "#cauce", "Estado de Cauce → Abrir Forms → ★ Asistente"],
    [fuentes > 0, `Disponibilidad: fuente autorizada (${fuentes})`, "#fuentes-web", "Páginas observadas"],
    [lista.length > 0, `Expedientes (${lista.length})`, "#importar", "Importar"],
    [lista.some((e) => e.sucursal), "Sucursal y fechas de los expedientes", "#expedientes", "Expedientes → Sucursal y fechas"],
    [j.estado === "EN_CURSO", "Iniciar la jornada", "#jornada", "botón «Iniciar jornada»"]];
  const hechos = pasos.filter((x) => x[0]).length;
  return h("details", { class: "card section", id: "jornada-guia", open: hechos < pasos.length ? true : null },
    h("summary", {}, h("b", {}, "Configuración guiada"), ` · ${hechos} de ${pasos.length} listos`),
    h("ol", {}, pasos.map(([ok, texto, ir, donde]) => h("li", {}, h("span", { class: "badge " + (ok ? "b-ok" : "") }, ok ? "listo" : "pendiente"), " ", texto,
      " — ", h("a", { href: ir }, donde)))));
}

// E18b · principal/respaldo de Network Engine: la elegida, la asignada y la REALMENTE usada (comprobada por el motor)
const JORNADA_VIA = { local: ["b-ok", "local (127.0.0.1), sin enlace"], continuidad: ["b-info", "ruta de continuidad del motor"], windows: ["", "ruta de Windows"] };
function jornadaContinuidad(cont) {
  if (!cont || !cont.motor_responde || !cont.motor) return h("p", { class: "muted", id: "jornada-cont-sin" }, "Network Engine no informa ahora mismo de la continuidad: no se da por buena ninguna conexión.");
  const m = cont.motor;
  if (!m.configurada) return h("p", { class: "muted", id: "jornada-cont-sin" }, "Sin conexión principal ni de respaldo elegidas (Network Engine → Conexiones → Continuidad). Las consultas salen por la ruta de Windows.");
  const est = m.detenida_por_limite ? ["b-warn", "Detenida por una restricción del servicio (no se cambia de conexión)"] : m.activa ? ["b-ok", "Consultas seguras activas"] : ["", "Consultas seguras detenidas"];
  const nom = (x) => x ? `${x.name}${x.kind ? " (" + x.kind + ")" : ""}` : "—";
  return h("div", {},
    h("p", {}, h("span", { class: "badge " + est[0], id: "jornada-cont-estado" }, est[1])),
    h("div", { class: "kv" },
      h("span", {}, "Elegida (principal)"), h("b", {}, nom(m.seleccionada)),
      h("span", {}, "Respaldo"), h("span", {}, nom(m.respaldo)),
      h("span", {}, "Asignada ahora"), h("b", { id: "jornada-cont-asignada" }, nom(m.asignada)),
      h("span", {}, "Realmente usada"), m.usada_ultima ? h("span", { id: "jornada-cont-usada", "data-coincide": m.coincide ? "si" : "no" },
        h("b", {}, nom(m.usada_ultima)), " ", h("span", { class: "badge " + (m.coincide ? "b-ok" : "b-warn") }, m.coincide ? "= la elegida" : "≠ la elegida (respaldo)"),
        h("span", { class: "muted" }, ` · comprobada por el motor ${jornadaHace(Date.now() - (m.usada_ultima.age_s || 0) * 1000)}`))
        : h("span", { class: "muted", id: "jornada-cont-usada" }, "aún sin consultas"),
      h("span", {}, "Cambios de conexión"), h("span", {}, num(m.conmutaciones || 0))),
    cont.consultas.length ? table([{ t: "Consulta de Monitor", f: (x) => h("b", {}, x.host || "—") },
      { t: "Salió por", f: (x) => { const v = JORNADA_VIA[x.via] || ["", x.via]; return h("span", { class: "badge " + v[0], "data-via": x.via }, x.via === "continuidad" ? `${x.conexion || "?"} · ${v[1]}` : v[1]); } },
      { t: "Resultado", f: (x) => x.resultado === "ok" ? "correcta" : x.resultado === "restriccion" ? `restricción HTTP ${x.http}: fuente detenida` : x.resultado.replace(/_/g, " ") },
      { t: "Cuándo", f: (x) => fmtTime(new Date(x.ts * 1000).toISOString()) }], cont.consultas.slice(0, 6))
      : h("p", { class: "muted" }, "Monitor aún no ha consultado ningún servicio propio desde que arrancó."));
}

// E21 · nodos remotos: el nodo que EJECUTÓ cada consulta autorizada, y desconexión / recuperación / restricción por separado
const NODO_ESTADO = { online: ["b-ok", "Disponible"], offline: ["b-bad", "Sin respuesta"], unauthorized: ["b-bad", "Credencial rechazada"], mismatch: ["b-bad", "Identidad distinta"],
  sin_actualizar: ["b-warn", "Información antigua"], error: ["b-bad", "Error"], locked: ["b-warn", "Bloqueado"], desconocido: ["", "Desconocido"] };
// E22 · disponibilidad CLASIFICADA por el publicador de Network Engine: un fallo puntual no es una desconexión.
// Con un Network Engine anterior (sin «availability») se usa el estado bruto de NODO_ESTADO, como antes.
const NODO_DISP = { disponible: ["b-ok", "Disponible"], degradado: ["b-warn", "Conectividad degradada"], desconectado: ["b-bad", "Desconectado"],
  recuperando: ["b-warn", "Responde de nuevo (sin confirmar)"], recuperado: ["b-ok", "Recuperado"], rechazado: ["b-bad", "Responde pero rechaza"],
  sin_confirmar: ["b-warn", "Sin respuesta (sin confirmar)"], sin_actualizar: ["b-warn", "Información antigua"], desconocido: ["", "Desconocido"],
  revocado: ["b-bad", "Revocado"], pausado: ["", "Pausado por el operador"] };
const NODO_ADAPT = { fresh: ["b-ok", "actual"], stale: ["b-warn", "antigua"], expired: ["b-bad", "caducada: no se usa"], pending: ["", "sin medir aún"],
  disabled: ["", "sin detección"], no_informado: ["", "no informada"] };
function nodoEstado(x) {
  // E27: el estado administrativo (revocado/pausado por el operador) manda sobre la disponibilidad medida
  if (x.status === "revocado" || x.status === "pausado") { const v = NODO_DISP[x.status];
    return h("span", { class: "badge " + v[0], "data-disponibilidad": x.status }, v[1]); }
  const a = x.availability;
  const v = a ? (NODO_DISP[a.display] || ["", a.display]) : (NODO_ESTADO[x.state] || ["", x.state]);
  const extra = a && a.classified && a.consecutive_failures ? ` · ${a.consecutive_failures} fallo(s) seguido(s)` : "";
  return h("span", { class: "badge " + v[0], "data-disponibilidad": a ? a.display : x.state }, v[1] + extra);
}
function nodoAdaptadores(x) {
  const d = x.adapters; if (!d) return h("span", { class: "muted", "data-adaptadores": "no_informado" }, "no informada");
  const v = NODO_ADAPT[d.state] || ["", d.state];
  return h("span", { class: "badge " + v[0], "data-adaptadores": d.state }, v[1] + (d.age_s != null ? ` · ${Math.round(d.age_s)} s` : ""));
}
const NODO_EVENTO = { fallo_puntual: ["b-warn", "Fallo puntual"], desconexion: ["b-bad", "Desconexión"], recuperado: ["b-ok", "Recuperación"], restriccion: ["b-warn", "Restricción del servicio"], consultas: ["b-info", "Consultas"],
  registrado: ["b-info", "Registro"], retirado: ["", "Retirado"], cambio: ["", "Cambio"] };
// E27 · domicilio de cada nodo y sus conexiones físicas (sin IP: Monitor recibe la vista de lectura)
const ENLACE = { disponible: ["b-ok", "ok"], degradado: ["b-warn", "degradada"], recuperando: ["b-warn", "recuperándose"], sin_internet: ["b-bad", "sin internet"],
  sin_enlace: ["b-bad", "sin adaptador"], restringido: ["b-warn", "servicio restringido"], desconocido: ["", "sin medir"], caducada: ["b-warn", "medición caducada"] };
function nodoConexiones(x) {
  const L = x.links; if (!L || !L.reported) return h("span", { class: "muted", "data-conexiones": "no_informado" }, "no informadas");
  return h("span", { "data-conexiones": L.links.length }, ...L.links.map((l) => { const v = ENLACE[l.state] || ["", l.state];
    return h("span", { class: "badge " + v[0], "data-enlace": l.id, title: `${l.role} · proveedor declarado ${l.provider}` },
      `${l.name}${l.active ? " (en uso)" : ""}: ${v[1]}${l.latency_ms != null ? " · " + Math.round(l.latency_ms) + " ms" : ""}`); }));
}
function nodoDomicilio(n, x) {
  const loc = (n.locations || []).find((l) => (l.nodes || []).includes(x.id));
  return loc ? h("span", { "data-domicilio": loc.id }, loc.name || loc.id) : h("span", { class: "muted" }, "—");
}
function jornadaFlota(n) {
  const f = n.fleet; if (!f) return null;
  const out = [];
  if (f.paused_all) out.push(h("p", { "data-pausa-general": "1" }, h("span", { class: "badge b-warn" }, "Pausa general de consultas"), " decidida en Network Engine → Conexiones."));
  (f.blocked_services || []).forEach((s) => out.push(h("p", { "data-servicio-restringido": s }, h("span", { class: "badge b-warn" }, "Servicio restringido"),
    ` ${s}: no se consulta desde NINGÚN nodo ni conexión hasta que pase la pausa o una persona lo levante.`)));
  if (f.uncertain_operations) out.push(h("p", { "data-inciertas": f.uncertain_operations }, h("span", { class: "badge b-bad" }, `${f.uncertain_operations} consulta(s) con resultado incierto`),
    " No se reenvían: se revisan en Network Engine → Conexiones."));
  return out.length ? h("div", {}, ...out) : null;
}
function jornadaNodos(n) {
  if (!n || !n.motor_responde) return h("p", { class: "muted", id: "jornada-nodos-sin" }, "Network Engine no informa ahora mismo de los nodos remotos: no se da por buena ninguna consulta.");
  if (!n.configured || !(n.nodes || []).length) return h("p", { class: "muted", id: "jornada-nodos-sin" }, "No hay nodos remotos registrados (Network Engine → Conexiones → Nodos remotos). Las consultas permanecen pausadas.");
  const pub = n.publisher === "activo" && !n.stale;
  const nombre = (x) => x.name || x.id;
  return h("div", {},
    h("p", {}, h("span", { class: "badge " + (pub ? "b-ok" : "b-warn"), id: "jornada-nodos-publicador", "data-publicador": n.publisher }, pub ? "Información vigente" : "Información antigua: el publicador está " + n.publisher),
      pub ? null : h("span", { id: "jornada-nodos-accion" }, " Para reanudarlo: panel de Cauce → «Detener todo» → «Iniciar (mediciones reales)». "),
      " ", h("span", { class: "muted" }, "Cada consulta la ejecuta el nodo indicado, no esta máquina. Monitor solo muestra; las consultas están pausadas salvo que alguien las active.")),
    jornadaFlota(n),
    table([{ t: "Nodo", f: (x) => h("b", { "data-nodo": x.id }, nombre(x)) },
      { t: "Domicilio", f: (x) => nodoDomicilio(n, x) },
      { t: "Disponibilidad", f: nodoEstado },
      { t: "Conexiones", f: nodoConexiones },
      { t: "Medición de adaptadores", f: nodoAdaptadores },
      { t: "Latencia", f: (x) => x.rtt_ms != null ? `${x.rtt_ms} ms` : "—" },
      { t: "Consultas", f: (x) => x.queries.active ? h("span", { class: "badge b-ok", "data-consultas": "activas" }, `Activas · cada ${x.queries.interval_s} s`)
          : h("span", { class: "badge " + (x.queries.paused_by_restriction ? "b-warn" : ""), "data-consultas": "pausadas" }, x.queries.paused_by_restriction ? "Pausadas por restricción" : "Pausadas") },
      { t: "Destinos", f: (x) => (x.targets || []).join(", ") || "—" }], n.nodes),
    h("h3", {}, "Consultas recientes y el nodo que las ejecutó"),
    (n.history || []).length ? table([{ t: "Cuándo", f: (x) => fmtTime(new Date(x.ts * 1000).toISOString()) },
      { t: "Ejecutó el nodo", f: (x) => h("b", { "data-ejecuto": x.node_id }, x.node_name || x.node_id) },
      { t: "Destino", f: (x) => `${x.target} (${x.kind})` },
      { t: "Resultado", f: (x) => h("span", { class: "badge " + (x.outcome === "ok" ? "b-ok" : "b-warn") }, x.outcome + (x.http_status ? ` · HTTP ${x.http_status}` : "")) },
      { t: "Origen", f: (x) => x.origin }], n.history.slice(0, 8)) : h("p", { class: "muted" }, "Todavía no hay consultas."),
    (n.events || []).length ? h("div", {}, h("h3", {}, "Fallos puntuales, desconexiones, recuperaciones y restricciones"),
      table([{ t: "Cuándo", f: (e) => fmtTime(new Date(e.ts * 1000).toISOString()) }, { t: "Nodo", f: (e) => e.node_id },
        { t: "Tipo", f: (e) => { const v = NODO_EVENTO[e.kind] || ["", e.kind]; return h("span", { class: "badge " + v[0], "data-evento": e.kind }, v[1]); } },
        { t: "Detalle", f: (e) => e.text }], n.events.slice(0, 6))) : null);
}

async function viewJornada() {
  const [j, d, redDet, lista, st, citas, vent, cont, nodos] = await Promise.all([api("/api/jornada"), api("/api/cauce/resumen"), api("/api/red").catch(() => null),
    api("/api/expedientes?limit=500"), api("/api/forms-puesto"), api("/api/planificador/jornada").catch(() => null),
    api("/api/ventanilla").catch(() => null), api("/api/red/continuidad").catch(() => null), api("/api/red/nodos").catch(() => null)]);
  const forms = d.forms || {}, ais = d.aislamiento || {}, e = JORNADA_E[j.estado] || ["", j.estado];
  // situación en Forms: la misma consulta y la misma memoria que la Cola (no se repite trabajo entre las dos pantallas)
  const c = colaS();
  const activos = lista.filter((x) => COLA_ACTIVOS.includes(x.estado) && !x.anonimizado);
  if (st.disponible && (!c.sit || Date.now() - c.sitEn > 6000)) {
    c.sit = activos.length ? await api("/api/forms-puesto/cola?ids=" + activos.map((x) => x.id).join(",")).catch(() => ({ expedientes: [] })) : { expedientes: [] };
    c.sitEn = Date.now();
  }
  const por = Object.fromEntries(((st.disponible && c.sit) ? c.sit.expedientes || [] : []).map((x) => [x.id, x]));
  const situ = (x) => colaSitu(por[x.id]);
  const pendientes = activos.filter((x) => (por[x.id] || {}).preparable && ["PENDIENTE", "NO_RECIBIDO"].includes(situ(x)));
  const preparados = activos.filter((x) => situ(x) === "PREPARADO");
  const revisar = activos.filter((x) => ["POR_REVISAR", "DUPLICADO", "SIN_REFERENCIA", "DIFERENCIAS"].includes(situ(x)) || x.estado === "REVISION");
  // E15: una CITA verificada (consulta de solo lectura del sistema de citas) no es lo mismo que un formulario recibido
  const verif = st.disponible ? await api("/api/forms-puesto/citas-verificadas").catch(() => null) : null;
  const citasVerif = (verif && verif.citas) || [];
  const expDe = Object.fromEntries(activos.filter((x) => (por[x.id] || {}).operacion_verificada).map((x) => [por[x.id].operacion_verificada, x]));
  const recibidos = activos.filter((x) => situ(x) === "RECIBIDO" && !(por[x.id] || {}).operacion_verificada);
  const plan = j.plan || {}, pe = plan.por_estado || {};
  const corre = j.estado === "EN_CURSO" || j.estado === "SIN_INICIAR";
  const atencion = (d.atencion || []).filter((a) => a.nivel !== "info");
  const enlace = (x) => h("a", { href: "#", onclick: (ev) => { ev.preventDefault(); showExpediente(x.id); } }, h("b", {}, x.codigo));
  const ir = h("button", { class: "btn primary", id: "jornada-ir-cola", disabled: st.disponible && ((corre && pendientes.length) || preparados.length) ? null : true,
    onclick: () => { c.sel = new Set(pendientes.map((x) => x.id)); colaGuardar(c); c.filtro = "pendientes"; c.pagina = 0; location.hash = "#cola"; } }, preparados.length ? `Revisar y confirmar en la Cola (${preparados.length})` : pendientes.length ? `Preparar en la Cola (${pendientes.length} pendiente(s))` : "Nada pendiente de preparar");
  return h("div", { id: "jornada", "data-estado": j.estado },
    h("div", { class: "page-head" }, h("div", {}, h("h1", {}, "Jornada ", h("span", { class: "badge " + e[0], id: "jornada-estado" }, e[1])),
      h("div", { class: "muted" }, `${j.fecha} · laboratorio, datos ficticios · Forms en modalidad ${forms.modalidad || "supervisada"} (la automática sigue apagada)`)),
      jornadaControles(j)),
    jornadaConfirmarFin(j),
    j.puede_controlar ? jornadaGuia(st, j, lista) : null,
    j.estado === "EN_PAUSA" ? h("p", { class: "aviso-origen sim", id: "jornada-aviso" }, "En pausa: la observación está detenida y no se prepara ningún formulario nuevo. Lo que ya está en Forms sigue esperando su confirmación.") :
      j.estado === "FINALIZADA" ? h("p", { class: "aviso-origen sim", id: "jornada-aviso" }, "Jornada finalizada: observación detenida y preparación cerrada hasta que se vuelva a iniciar.") : null,
    h("div", { class: "grid kpis" },
      kpi("Pendientes de preparar", h("span", { id: "jornada-pendientes" }, num(pendientes.length)), `${activos.length} expediente(s) activos` + (plan.id ? ` · ${num(plan.vivos)} en el plan de hoy` : "")),
      kpi("Preparados", h("span", { id: "jornada-preparados" }, num(preparados.length)), "verificados: falta confirmar en la Cola"),
      kpi("Requieren intervención", h("span", { id: "jornada-intervencion" }, num(revisar.length + atencion.length)), `${revisar.length} expediente(s) · ${atencion.length} aviso(s)`),
      kpi("Formularios recibidos", h("span", { id: "jornada-folios" }, num(recibidos.length)), "folio de RECEPCIÓN, sin cita verificada"),
      kpi("Citas verificadas (consulta)", h("span", { id: "jornada-citas-verificadas" }, verif ? num(citasVerif.length) : "—"), "comprobadas en el sistema de citas"),
      kpi("Citas confirmadas", h("span", { id: "jornada-citas-confirmadas" }, num((((citas || {}).plan || {}).por_estado || {}).CONFIRMADO || 0)), "folio de CITA comprobado en el portal")),
    h("div", { class: "section" }, card("Requieren intervención",
      cauceAtencion(atencion),
      revisar.length ? table([{ t: "Expediente", f: enlace }, { t: "Estado", f: (x) => x.estado.replace(/_/g, " ") },
        { t: "Por qué", f: (x) => { const v = COLA_V[situ(x)]; return v ? h("span", { class: "badge " + v[0] }, v[1]) : "en revisión en Monitor"; } }], revisar.slice(0, 10)) : null)),
    citas ? h("div", { class: "section", id: "jornada-citas" }, jornadaSiguienteCita(citas, (vent || {}).abiertas || []),
      planDelDia(citas, (vent || {}).abiertas || [])) : null,
    h("div", { class: "section" }, card("Preparación supervisada de formularios",
      st.disponible ? h("div", {},
        h("p", {}, "Forms rellena y verifica cada expediente; la persona revisa y confirma con ENVIAR en Forms. Lo ya recibido o por revisar no se vuelve a preparar."),
        h("div", { class: "actions" }, ir, cauceAbrirForms(forms, ais)),
        !corre ? h("p", { class: "muted" }, "Reanude la jornada para preparar.") : null,
        pendientes.length ? h("p", { class: "muted", id: "jornada-siguientes" }, "Siguientes: ", pendientes.slice(0, 6).map((x) => x.codigo).join(" · ")) : null,
        preparados.length ? h("p", {}, h("span", { class: "badge b-info" }, "Esperan ENVIAR"), " ", preparados.map((x) => x.codigo).join(" · ")) : null)
        : h("p", {}, h("span", { class: "badge b-warn" }, "Forms no disponible"), " ", st.motivo || "", " ", h("a", { href: "#cauce" }, "Estado de Cauce")))),
    h("div", { class: "section" }, card("Disponibilidad detectada en fuentes autorizadas",
      j.fuentes.length ? table([{ t: "Fuente", f: (f) => h("b", {}, f.nombre) }, { t: "Tipo", f: (f) => f.tipo === "pagina" ? "página observada" : "calendario del portal" },
        { t: "Situación", f: (f) => { const v = JORNADA_FUENTE[f.situacion] || ["", f.situacion]; return h("span", { class: "badge " + v[0], "data-fuente": f.situacion }, v[1]); } },
        { t: "Última lectura", f: (f) => jornadaHace(f.ultimo_latido) }], j.fuentes)
        : h("p", { class: "muted" }, "No hay fuentes configuradas."),
      h("p", { class: "muted" }, `${num(j.disponibilidad.ultimas_24h)} día(s) disponibles detectados en 24 h. Configurar fuentes: `, h("a", { href: "#fuentes-web" }, "Páginas observadas"), "."),
      j.disponibilidad.recientes.some((r) => r.consumo === "SIN_CANDIDATOS") ? h("p", { class: "muted", id: "jornada-sin-candidatos" },
        "«Sin candidatos»: ningún expediente acepta esa sucursal y fecha. Asígnelas en ", h("a", { href: "#expedientes" }, "Expedientes"),
        " → marque los expedientes → «Sucursal y fechas a los marcados».") : null,
      j.disponibilidad.recientes.length ? table([{ t: "Día", f: (r) => h("b", {}, r.fecha || "—") }, { t: "Sucursal", f: (r) => r.sucursal }, { t: "Trámite", f: (r) => r.tramite },
        { t: "Lugares", num: true, f: (r) => r.unidades === null || r.unidades === undefined ? "—" : num(r.unidades) }, { t: "Uso", f: (r) => r.consumo.replace(/_/g, " ").toLowerCase() },
        { t: "Detectado", f: (r) => fmtTime(r.detectado_en) }], j.disponibilidad.recientes) : null)),
    h("div", { class: "section", id: "jornada-continuidad" }, card("Conexión que usa el motor", jornadaContinuidad(cont))),
    h("div", { class: "section", id: "jornada-nodos" }, card("Nodos remotos: quién ejecuta cada consulta", jornadaNodos(nodos))),
    h("div", { class: "section" }, card("Conexiones físicas", cauceConexiones(redDet))),
    h("div", { class: "section", id: "jornada-verificadas" }, card("Citas verificadas por Forms en el sistema de citas de laboratorio",
      h("p", { class: "muted" }, "Confirmadas con una consulta de solo lectura al sistema de destino (correo y, cuando hay dato, identidad, servicio, fecha y hora). No son un simple acuse de formulario."),
      !verif ? h("p", { class: "muted" }, "Forms no disponible: no se pueden listar.") : !citasVerif.length ? h("p", { class: "muted", id: "jornada-sin-verificadas" }, "Todavía no hay citas verificadas.")
        : table([{ t: "Expediente", f: (c2) => expDe[c2.operacion] ? enlace(expDe[c2.operacion]) : h("span", { class: "muted" }, "sin expediente activo en Monitor") },
          { t: "Estado", f: () => h("span", { class: "badge b-ok" }, "Cita verificada") },
          { t: "Folio de cita", f: (c2) => h("b", { "data-verificada": c2.operacion }, c2.folio || "—") },
          { t: "Fecha y hora", f: (c2) => c2.cita.fecha ? `${c2.cita.fecha} ${c2.cita.hora || ""}${c2.cita.zona ? " (" + c2.cita.zona + ")" : ""}` : "sin dato de lo pedido" },
          { t: "Comprobado", f: (c2) => ["correo", ...(c2.comprobado || [])].join(", ") },
          { t: "Verificada", f: (c2) => fmtTime(c2.verificada) }], citasVerif.slice(0, JORNADA_FOLIOS)))),
    h("div", { class: "section" }, card("Formularios recibidos y citas",
      recibidos.length ? table([{ t: "Expediente", f: enlace }, { t: "Formulario", f: () => h("span", { class: "badge b-ok" }, "Recibido por el portal") },
        { t: "Folio de recepción", f: (x) => h("b", { "data-folio": x.id }, (por[x.id] || {}).folio || "—") },
        { t: "Cita", f: (x) => h("span", { class: "muted" }, ["CONFIRMADO", "CERRADO"].includes(x.estado) ? "confirmada" : "sin confirmar") }], recibidos.slice(0, JORNADA_FOLIOS))
        : h("p", { class: "muted" }, "Todavía no hay folios recibidos entre los expedientes activos."),
      recibidos.length > JORNADA_FOLIOS ? h("p", { class: "muted" }, `Y ${recibidos.length - JORNADA_FOLIOS} más: todos en la `, h("a", { href: "#cola", onclick: () => { c.filtro = "recibidos"; c.pagina = 0; } }, "Cola de Forms"), ", filtro «Recibidos».") : null,
      plan.id ? h("p", { class: "muted" }, `Plan de hoy: ${num(pe.CONFIRMADO || 0)} cita(s) confirmada(s) · ${num(pe.ASIGNADO || 0)} asignada(s) · ${num(pe.EN_ESPERA || 0)} en espera.`) : null)));
}
