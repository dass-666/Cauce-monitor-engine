// Observador universal de páginas web (Playwright/Chromium), configurable por URL con un PERFIL (sin código por sitio).
// Lo lanza monitoreo/planificador/observador.py (ObservadorWeb) y habla el MISMO protocolo que observador_calendario.js:
//   INICIAL  días reconocidos al abrir: [{sucursal, fecha, estado, libres, horas}]
//   CELDA    un día cambió (sucursal, fecha, anterior, estado, libres, horas, ts_ms, evidencia {sha256, html, imagen})
//   VISTA    ACTIVA | SESION_CADUCADA | DESCONECTADO | BLOQUEADO_CONTROL (CAPTCHA, inicio de sesión, 401/403/429)
//   LATIDO   cada 2 s, con contadores (mutaciones ignoradas por ruido, elementos no reconocidos, cambios visuales)
//   CAMBIO_VISUAL  la captura de la zona (con el ruido tapado) cambió; dispara una relectura, no crea días
// Órdenes por stdin: {"cmd":"reabrir"} · {"cmd":"salir"}.  Con "una_vez": abre, lee, emite INICIAL y termina.
//
// Reglas que no se configuran: nunca envía formularios (toda navegación que no sea GET se aborta), no rellena campos,
// no resuelve CAPTCHA ni inicia sesión; ante un control de acceso se detiene. Un texto que el perfil no reconoce no
// se interpreta (el elemento se ignora y se cuenta). La página se mantiene ABIERTA: no se recarga para observar.
const emit = (o) => process.stdout.write("OBS " + JSON.stringify(o) + "\n");
let chromium;
try {
  ({ chromium } = require("playwright"));
} catch (e) {
  emit({ tipo: "ERROR", estrategia: "arranque", mensaje: "no se encontró el módulo playwright: " + String(e.message || e).split("\n")[0].slice(0, 200), ts_ms: Date.now() });
  process.exit(4);
}
const crypto = require("crypto");
const fs = require("fs");
const path = require("path");
const readline = require("readline");

const cfg = JSON.parse(fs.readFileSync(process.argv[2], "utf-8"));
const P = cfg.perfil || { zona: "body", elemento: "*", fecha: {} };
const estrategia = cfg.estrategia || "dom";
const usaVisual = estrategia !== "dom";
const intervaloVisual = Math.max(250, cfg.intervalo_visual_ms || 1000);
const estabilidad = Math.max(0, P.estabilidad_ms == null ? 800 : P.estabilidad_ms);
const evid = cfg.evidencia_dir || null;
if (evid) fs.mkdirSync(evid, { recursive: true });
const origen = new URL(cfg.url).origin;
const sha = (b) => crypto.createHash("sha256").update(b).digest("hex");
const CONTROLES = ["iframe[src*='recaptcha']", "iframe[src*='hcaptcha']", "iframe[src*='turnstile']", ".g-recaptcha",
  ".h-captcha", ".cf-turnstile", "[data-sitekey]", "input[type=password]"];

let browser, ctx, page, salir = false, abriendo = false, bloqueado = false;
let cola = Promise.resolve();
const conPagina = (fn) => { const r = cola.then(fn, fn); cola = r.catch(() => {}); return r; };
let confirmados = new Map();          // sucursal|fecha -> {sucursal, fecha, estado, libres, horas, firma, html}
let estadoVista = null;
const stats = { extracciones: 0, mutaciones_relevantes: 0, mutaciones_ruido: 0, no_reconocidos: 0, cambios_visuales: 0,
                navegaciones_bloqueadas: 0 };
let nEvid = 0;

function vista(estado, detalle) {
  if (estadoVista === estado) return;
  estadoVista = estado;
  emit({ tipo: "VISTA", estrategia: "dom", estado, ts_ms: Date.now(), detalle: (detalle || "").slice(0, 200) });
}

function bloquear(detalle) {
  if (bloqueado) return;
  bloqueado = true;
  vista("BLOQUEADO_CONTROL", detalle);
}

// ------------------------------------------------------------------ extracción (corre DENTRO de la página)
function extraerEnPagina(p) {
  const norm = (s) => (s == null ? "" : String(s)).replace(/\s+/g, " ").trim();
  const clave = (s) => norm(s).toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "");
  // E15 · fechas con el mes en letra, en español o inglés («1 de diciembre de 2026», «December 1, 2026», «lun. 1 dic.
  // 2026»). El año es obligatorio: no se adivina. (Misma función que en analizarEnPagina: corre dentro de la página.)
  const fechaTexto = (v) => {
    const MES = { enero: 1, ene: 1, january: 1, jan: 1, febrero: 2, feb: 2, february: 2, marzo: 3, mar: 3, march: 3,
      abril: 4, abr: 4, april: 4, apr: 4, mayo: 5, may: 5, junio: 6, jun: 6, june: 6, julio: 7, jul: 7, july: 7,
      agosto: 8, ago: 8, august: 8, aug: 8, septiembre: 9, setiembre: 9, sep: 9, sept: 9, set: 9, september: 9,
      octubre: 10, oct: 10, october: 10, noviembre: 11, nov: 11, november: 11, diciembre: 12, dic: 12, december: 12, dec: 12 };
    const t = clave(v).replace(/[.,]/g, " ").replace(/\b(\d{1,2})(st|nd|rd|th|º|°|o)\b/g, "$1").replace(/\bde(l)?\b/g, " ")
      .replace(/\s+/g, " ").trim().split(" ").filter((w) => !/^(lunes|martes|miercoles|jueves|viernes|sabado|domingo|lun|mie|jue|vie|sab|dom|monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)$/.test(w));
    const mes = (w) => MES[w];
    let r = null;
    for (let i = 0; i + 2 < t.length + 0 && !r; i++) {
      const [a, b, c] = [t[i], t[i + 1], t[i + 2]];
      if (/^\d{1,2}$/.test(a) && mes(b) && /^\d{4}$/.test(c)) r = [c, mes(b), a];          // 1 diciembre 2026
      else if (mes(a) && /^\d{1,2}$/.test(b) && /^\d{4}$/.test(c)) r = [c, mes(a), b];     // December 1 2026
      else if (/^\d{4}$/.test(a) && mes(b) && /^\d{1,2}$/.test(c)) r = [a, mes(b), c];     // 2026 dic 1
    }
    return r;
  };
  // E15: «2:00 pm», «14:00», «2.00 p. m.» → «14:00»; sin hora reconocible, null
  const hora24 = (v) => {
    const m = String(v || "").toLowerCase().match(/(\d{1,2})[:.](\d{2})\s*(a\.?\s?m\.?|p\.?\s?m\.?)?/);
    if (!m) return null;
    let h = +m[1]; const mi = +m[2], ap = m[3] ? m[3].replace(/[^ap]/g, "") : "";
    if (mi > 59 || h > 23 || (ap && (h < 1 || h > 12))) return null;
    if (ap === "p" && h < 12) h += 12; else if (ap === "a" && h === 12) h = 0;
    return String(h).padStart(2, "0") + ":" + String(mi).padStart(2, "0");
  };
  const ign = p.ignorar || [];
  const enRuido = (el) => ign.some((s) => el.closest && el.closest(s));
  const leer = (item, r) => {
    if (!r) return null;
    const el = r.selector ? item.querySelector(r.selector) : item;
    if (!el) return null;
    let v = r.atributo ? el.getAttribute(r.atributo) : el.textContent;
    v = norm(v);
    if (r.patron) {
      const m = v.match(new RegExp(r.patron));
      if (!m) return null;
      v = norm(m[1] != null ? m[1] : m[0]);
    }
    return v || null;
  };
  const fechaIso = (v, fmt) => {
    if (!v) return null;
    let y, mo, d, m;
    if (fmt === "ISO" && (m = v.match(/^(\d{4})-(\d{2})-(\d{2})/))) [y, mo, d] = [m[1], m[2], m[3]];
    else if (fmt === "DD/MM/AAAA" && (m = v.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})$/))) [d, mo, y] = [m[1], m[2], m[3]];
    else if (fmt === "DD-MM-AAAA" && (m = v.match(/^(\d{1,2})-(\d{1,2})-(\d{4})$/))) [d, mo, y] = [m[1], m[2], m[3]];
    else if (fmt === "AAAA/MM/DD" && (m = v.match(/^(\d{4})\/(\d{1,2})\/(\d{1,2})$/))) [y, mo, d] = [m[1], m[2], m[3]];
    else if (fmt === "TEXTO" && (m = fechaTexto(v))) [y, mo, d] = m;
    else return null;
    const iso = `${y}-${String(mo).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
    const t = new Date(iso + "T00:00:00Z");
    return !isNaN(t) && t.toISOString().slice(0, 10) === iso ? iso : null;
  };
  const zona = document.querySelector(p.zona);
  if (!zona) return { zona: false, items: [], no: [], muestras: [], total: 0 };
  const disp = (p.estado && p.estado.disponible || []).map(clave), nodisp = (p.estado && p.estado.no_disponible || []).map(clave);
  const ubic = {};
  for (const [k, v] of Object.entries(p.ubicaciones || {})) ubic[clave(k)] = v;
  const items = [], no = [], muestras = [];
  // muestras: lo que se LEYÓ en los elementos no reconocidos (solo el valor del campo que falló, corto), para que
  // quien escribe el perfil vea por qué; solo se emite en la vista previa (una_vez)
  const nore = (motivo, leido) => { no.push(motivo); if (muestras.length < 8) muestras.push({ motivo, leido: (leido || "").slice(0, 80) }); };
  for (const [indice, it] of [...zona.querySelectorAll(p.elemento)].entries()) {
    if (enRuido(it)) continue;
    const fechaLeida = leer(it, p.fecha);
    const fecha = fechaIso(fechaLeida, p.fecha.formato || "ISO");
    if (!fecha) { nore("fecha", fechaLeida); continue; }
    let estado = "DISPONIBLE", aparente = false;
    if (p.estado) {
      const leido = leer(it, p.estado), e = clave(leido);
      estado = disp.includes(e) ? "DISPONIBLE" : nodisp.includes(e) ? "AGOTADO" : null;
      // E15 · calendarios: la disponibilidad va en las CLASES del día (p. ej. «flatpickr-disabled», «prevMonthDay») o en
      // aria-disabled. Un día visible NO es un día disponible: cuenta como no disponible si lleva cualquier marca de la
      // lista «sin lugares» o está deshabilitado; como disponible solo si lleva una marca de «disponible» o si la lista de
      // disponibles tiene «*» (todo día visible sin marca de no disponible).
      if (!estado && p.estado.atributo === "class") {
        const el = p.estado.selector ? it.querySelector(p.estado.selector) : it;
        const toks = el ? [...el.classList].map(clave) : [];
        const deshabilitado = !!el && (el.getAttribute("aria-disabled") === "true" || el.hasAttribute("disabled"));
        estado = deshabilitado || toks.some((t) => nodisp.includes(t)) ? "AGOTADO"
          : toks.some((t) => disp.includes(t)) || disp.includes("*") ? "DISPONIBLE" : null;
        // E16: «disponible» deducido del ASPECTO del día (clases, día habilitado): es disponibilidad APARENTE (el horario de
        // apertura, no los lugares libres) hasta que la confirmen horas leídas o la API oficial
        aparente = estado === "DISPONIBLE";
      }
      if (!estado) { nore("estado", leido); continue; }
    }
    let sucursal = null;
    if (p.ubicacion) {
      const leido = leer(it, p.ubicacion);
      sucursal = ubic[clave(leido)] || null;
      if (!sucursal) { nore("ubicacion", leido); continue; }
    }
    let libres = null;
    if (p.libres) { const n = parseInt(leer(it, p.libres), 10); libres = isNaN(n) ? null : n; }
    const hora = p.hora ? (hora24(leer(it, p.hora)) || leer(it, p.hora)) : null;
    const seleccionado = !!(p.horario && p.horario.seleccionado && it.matches(p.horario.seleccionado));
    items.push({ fecha, estado, sucursal, libres, hora, seleccionado, indice, aparente, html: it.outerHTML.slice(0, 300) });
  }
  // E15 · horas que dependen de la fecha: la página enseña las horas del día ELEGIDO en otra zona. Se asignan a ese día
  // (y solo si es un día disponible). Sin día elegido, no se atribuyen a ninguno.
  let horasDelDia = null;
  if (p.horario) {
    const sel = items.filter((x) => x.seleccionado);
    const hz = document.querySelector(p.horario.zona);
    if (sel.length === 1 && hz) {
      const hs = [];
      for (const h of hz.querySelectorAll(p.horario.elemento)) {
        if (h.getClientRects().length === 0 || h.disabled || h.getAttribute("aria-disabled") === "true") continue;
        const v = hora24(leer(h, p.horario.hora || {}));
        if (v) hs.push(v);
      }
      horasDelDia = { fecha: sel[0].fecha, horas: [...new Set(hs)] };
      if (sel[0].estado === "DISPONIBLE") for (const h of horasDelDia.horas) items.push({ ...sel[0], hora: h, seleccionado: false, aparente: false });
    }
  }
  // zona horaria en la que la página ESCRIBE las horas: declarada en el perfil o leída de un control de la página
  let tz = null;
  if (p.zona_horaria) {
    if (p.zona_horaria.startsWith("@")) { const el = document.querySelector(p.zona_horaria.slice(1)); tz = el ? norm(el.value || el.textContent) : null; }
    else tz = p.zona_horaria;
  }
  return { zona: true, items, no, muestras, total: zona.querySelectorAll(p.elemento).length, horas_del_dia: horasDelDia, tz };
}

// E15 · zonas horarias: la hora que la página escribe (en `desde`) se lleva a la zona de operación de Monitor (`hacia`).
// Puede cambiar el día (01:00 en Madrid el 1-dic son las 18:00 del 30-nov en Ciudad de México): se devuelve fecha y hora.
function enZona(fecha, hhmm, desde, hacia) {
  if (!desde || !hacia || desde === hacia) return { fecha, hora: hhmm };
  const off = (tz, ms) => {                       // minutos de diferencia entre la hora de `tz` y UTC en ese instante
    const f = new Intl.DateTimeFormat("en-US", { timeZone: tz, hourCycle: "h23", year: "numeric", month: "2-digit",
      day: "2-digit", hour: "2-digit", minute: "2-digit" }).formatToParts(new Date(ms));
    const g = (t) => +f.find((x) => x.type === t).value;
    return (Date.UTC(g("year"), g("month") - 1, g("day"), g("hour"), g("minute")) - ms) / 60000;
  };
  try {
    const [y, mo, d] = fecha.split("-").map(Number), [h, mi] = hhmm.split(":").map(Number);
    const local = Date.UTC(y, mo - 1, d, h, mi);
    let utc = local - off(desde, local) * 60000;
    utc = local - off(desde, utc) * 60000;          // segunda pasada: cambio de horario de verano
    const o = off(hacia, utc), t = new Date(utc + o * 60000);
    return { fecha: t.toISOString().slice(0, 10), hora: t.toISOString().slice(11, 16) };
  } catch (_) { return null; }                    // zona desconocida: no se convierte ni se inventa
}

function agrupar(items) {
  const dias = new Map();
  for (const it of items) {
    const suc = it.sucursal || cfg.sucursal || null;
    const k = `${suc}|${it.fecha}`;
    const d = dias.get(k) || { sucursal: suc, fecha: it.fecha, estado: "AGOTADO", libres: null, horas: [], htmls: [], aparente: true };
    if (it.estado === "DISPONIBLE") {
      d.estado = "DISPONIBLE";
      if (!it.aparente || it.hora || (it.libres != null && it.libres > 0)) d.aparente = false;
      if (it.libres != null) d.libres = (d.libres || 0) + it.libres;
      if (it.hora) d.horas.push(it.hora);
    }
    d.htmls.push(it.html);
    dias.set(k, d);
  }
  for (const d of dias.values()) {
    d.horas = [...new Set(d.horas)].sort();
    d.firma = `${d.estado}|${d.libres}|${d.horas.join(",")}`;
    d.html = d.htmls.join("").slice(0, 300);
    delete d.htmls;
  }
  return dias;
}

const consultadas = new Set();     // E15: fechas (de la página) cuyas horas se leyeron

// ------------------------------------------------------------------ E16 · disponibilidad comprobada por la API oficial
// Solo si el perfil declara `disponibilidad_api` y Monitor dio una credencial de LECTURA (CAUCE_OBS_API_TOKEN). Solo GET,
// al MISMO sitio que la página, sin seguir redirecciones. Lo que la API confirma es disponibilidad COMPROBADA (horas o
// AGOTADO); si la API falla, el día se queda como estaba (aparente o sin consultar): nunca se inventa.
const API = P.disponibilidad_api || null;
const API_TOKEN = process.env.CAUCE_OBS_API_TOKEN || null;
delete process.env.CAUCE_OBS_API_TOKEN;
const cacheApi = new Map();        // fecha -> {t, horas|null}
const statsApi = { consultas: 0, comprobados: 0, errores: 0, ultimo_error: null };
const hoyIso = () => new Date().toISOString().slice(0, 10);
async function horasPorApi(fecha) {
  const c = cacheApi.get(fecha);
  if (c && Date.now() - c.t < 60000) return c.horas;
  const u = new URL(API.url, origen);
  if (u.origin !== origen) return null;
  for (const [k, v] of Object.entries(API.parametros || {})) u.searchParams.set(k, v);
  u.searchParams.set(API.parametro_fecha, fecha);
  let horas = null;
  try {
    statsApi.consultas++;
    const r = await fetch(u, { method: "GET", redirect: "error", headers: { Authorization: "Bearer " + API_TOKEN, Accept: "application/json" },
                               signal: AbortSignal.timeout(10000) });
    if (!r.ok) throw new Error("HTTP " + r.status);
    let j = await r.json();
    for (const p of (API.horas ? API.horas.split(".") : [])) j = j == null ? null : j[p];
    if (!Array.isArray(j)) throw new Error("respuesta sin lista de horas");
    horas = [...new Set(j.map((x) => {
      const m = String(typeof x === "object" && x ? (x.hora || x.time || x.start || "") : x).match(/(\d{1,2}):(\d{2})/);
      return m && +m[1] < 24 && +m[2] < 60 ? m[1].padStart(2, "0") + ":" + m[2] : null; }).filter(Boolean))].sort();
  } catch (e) {
    statsApi.errores++; statsApi.ultimo_error = String(e.message || e).slice(0, 120);
  }
  cacheApi.set(fecha, { t: Date.now(), horas });
  return horas;
}
async function comprobarConApi(dias) {
  if (!API || !API_TOKEN) return;
  const hoy = hoyIso();
  const pend = [...dias.values()].filter((d) => ["APARENTE", "SIN_CONSULTAR"].includes(d.estado) && d.fecha >= hoy)
    .sort((a, b) => a.fecha.localeCompare(b.fecha)).slice(0, 14);
  for (const d of pend) {
    const h = await horasPorApi(d.fecha);
    if (h == null) continue;
    statsApi.comprobados++;
    d.horas = h; d.estado = h.length ? "DISPONIBLE" : "AGOTADO"; d.origen = "api"; d.aparente = false;
    d.firma = `${d.estado}|${d.libres}|${d.horas.join(",")}`;
  }
}

async function leerDias() {
  const r = await page.evaluate(extraerEnPagina, P);
  stats.extracciones++;
  stats.no_reconocidos = r.no.length;
  // E15: horas en la zona de operación de Monitor (la de la página, declarada o leída, se convierte)
  const hacia = cfg.zona_operacion || Intl.DateTimeFormat().resolvedOptions().timeZone || null;
  let aviso_tz = null;
  if (r.tz && hacia && r.tz !== hacia) {
    for (const it of r.items) {
      if (!it.hora || !/^\d{1,2}:\d{2}$/.test(it.hora)) continue;
      const c = enZona(it.fecha, it.hora.padStart(5, "0"), r.tz, hacia);
      if (c) { it.fecha = c.fecha; it.hora = c.hora; } else aviso_tz = `zona horaria desconocida: ${r.tz}`;
    }
  }
  stats.zona_pagina = r.tz || null;
  const dias = agrupar(r.items);
  // E15 · con horas por día, el aspecto del calendario NO basta: un día solo es DISPONIBLE si se leyeron horas para él;
  // si se consultó y no tiene ninguna, AGOTADO; si no se consultó, SIN_CONSULTAR (Monitor no lo cuenta ni a favor ni
  // en contra: no genera eventos).
  if (r.horas_del_dia && r.horas_del_dia.fecha) consultadas.add(r.horas_del_dia.fecha);
  if (P.horario) {
    for (const d of dias.values()) {
      if (d.estado !== "DISPONIBLE") continue;
      d.estado = d.horas.length ? "DISPONIBLE" : consultadas.has(d.fecha) ? "AGOTADO" : "SIN_CONSULTAR";
      d.firma = `${d.estado}|${d.libres}|${d.horas.join(",")}`;
    }
  } else {
    // E16 · sin horas por día: un día «disponible» solo por su aspecto es APARENTE (Monitor no lo cuenta: no genera
    // eventos). Lo es DISPONIBLE solo si la página da lugares u horas, o lo confirma la API oficial.
    for (const d of dias.values()) {
      if (d.estado !== "DISPONIBLE" || !d.aparente || d.horas.length || (d.libres != null && d.libres > 0)) continue;
      d.estado = "APARENTE";
      d.firma = `${d.estado}|${d.libres}|`;
    }
  }
  await comprobarConApi(dias);
  return { zona: r.zona, dias, no: r.no, muestras: r.muestras, total: r.total,
           horas_del_dia: r.horas_del_dia, tz: { pagina: r.tz || null, operacion: hacia, aviso: aviso_tz } };
}

async function controlPresente() {
  return page.evaluate((sels) => {
    for (const s of sels) {
      const el = document.querySelector(s);
      if (el && (el.offsetParent !== null || el.tagName === "IFRAME")) return s;
    }
    return null;
  }, CONTROLES).catch(() => null);
}

async function capturaZona(pref) {
  const loc = page.locator(P.zona).first();
  const mask = (P.ignorar || []).map((s) => page.locator(s));
  const buf = await loc.screenshot({ type: "png", animations: "disabled", caret: "hide", mask, timeout: 5000 });
  let ruta = null;
  if (evid && pref) { ruta = path.join(evid, `${pref}-${String(++nEvid).padStart(5, "0")}.png`); fs.writeFileSync(ruta, buf); }
  return { buf, sha: sha(buf), ruta };
}

// ------------------------------------------------------------------ E15 · análisis de estructura (solo lectura)
// Con "analizar": abre la página UNA vez (mismas reglas: solo GET, ante un control de acceso se detiene), espera a que
// aparezcan fechas y PROPONE un perfil: la zona, el elemento que se repite y, dentro de él, dónde están la fecha, el
// estado, los lugares, la hora y la ubicación, con los valores distintos que se leyeron para que una persona los
// clasifique. No escribe selectores a mano nadie: se calculan aquí. Si hay dos estructuras igual de plausibles, lo dice.
function analizarEnPagina() {
  const norm = (s) => (s == null ? "" : String(s)).replace(/\s+/g, " ").trim();
  const FECHAS = [["DD/MM/AAAA", /(\d{1,2}\/\d{1,2}\/\d{4})/], ["ISO", /(\d{4}-\d{2}-\d{2})/], ["DD-MM-AAAA", /(\d{1,2}-\d{1,2}-\d{4})/],
    ["AAAA/MM/DD", /(\d{4}\/\d{1,2}\/\d{1,2})/]];
  const esc = (s) => (window.CSS && CSS.escape ? CSS.escape(s) : s.replace(/[^a-zA-Z0-9_-]/g, "\\$&"));
  // E15: la firma de «elemento que se repite» es la etiqueta y la clase BASE (la primera): las clases de estado («selected»,
  // «disabled», «today») no deben separar un día de sus hermanos
  const firma = (el) => el.tagName.toLowerCase() + (el.classList.length ? "." + el.classList[0] : "");
  const selElem = (el) => {
    if (el.classList.length) return "." + esc(el.classList[0]);
    const d = [...el.attributes].find((a) => a.name.startsWith("data-"));
    return d ? `[${d.name}]` : el.tagName.toLowerCase();
  };
  const selZona = (el) => {
    if (el.id) return "#" + esc(el.id);
    for (const a of el.attributes) if (a.name.startsWith("data-")) {
      const s = `[${a.name}${a.value ? `="${a.value.replace(/"/g, '\\"')}"` : ""}]`;
      if (document.querySelectorAll(s).length === 1) return s;
    }
    if (el.classList.length && document.querySelectorAll("." + esc(el.classList[0])).length === 1) return "." + esc(el.classList[0]);
    return null;
  };
  // E15 · fechas con el mes en letra (es/en), misma función que extraerEnPagina
  const clave = (s) => norm(s).toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "");
  const fechaTexto = (v) => {
    const MES = { enero: 1, ene: 1, january: 1, jan: 1, febrero: 2, feb: 2, february: 2, marzo: 3, mar: 3, march: 3,
      abril: 4, abr: 4, april: 4, apr: 4, mayo: 5, may: 5, junio: 6, jun: 6, june: 6, julio: 7, jul: 7, july: 7,
      agosto: 8, ago: 8, august: 8, aug: 8, septiembre: 9, setiembre: 9, sep: 9, sept: 9, set: 9, september: 9,
      octubre: 10, oct: 10, october: 10, noviembre: 11, nov: 11, november: 11, diciembre: 12, dic: 12, december: 12, dec: 12 };
    const t = clave(v).replace(/[.,]/g, " ").replace(/\b(\d{1,2})(st|nd|rd|th|º|°|o)\b/g, "$1").replace(/\bde(l)?\b/g, " ")
      .replace(/\s+/g, " ").trim().split(" ").filter((w) => !/^(lunes|martes|miercoles|jueves|viernes|sabado|domingo|lun|mie|jue|vie|sab|dom|monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)$/.test(w));
    const mes = (w) => MES[w];
    let r = null;
    for (let i = 0; i + 2 < t.length + 0 && !r; i++) {
      const [a, b, c] = [t[i], t[i + 1], t[i + 2]];
      if (/^\d{1,2}$/.test(a) && mes(b) && /^\d{4}$/.test(c)) r = [c, mes(b), a];
      else if (mes(a) && /^\d{1,2}$/.test(b) && /^\d{4}$/.test(c)) r = [c, mes(a), b];
      else if (/^\d{4}$/.test(a) && mes(b) && /^\d{1,2}$/.test(c)) r = [a, mes(b), c];
    }
    return r;
  };
  // 1. dónde hay fechas: en el texto propio de un elemento o en un atributo (data-*, aria-label, title, datetime)
  const hallazgos = [];
  for (const el of document.body.querySelectorAll("*")) {
    if (["SCRIPT", "STYLE", "NOSCRIPT"].includes(el.tagName)) continue;
    const propio = norm([...el.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent).join(" "));
    let visto = false;
    for (const [fmt, re] of FECHAS) {
      if (propio && re.test(propio) && !el.querySelector("*:not(br)") ) { hallazgos.push({ el, fmt, re, atributo: null }); visto = true; break; }
    }
    if (!visto && propio && propio.length <= 60 && !el.querySelector("*:not(br)") && fechaTexto(propio)) {
      hallazgos.push({ el, fmt: "TEXTO", re: null, atributo: null }); visto = true;
    }
    for (const a of el.attributes) {
      if (visto) break;
      if ((a.name.startsWith("data-") || a.name === "datetime") && /^\d{4}-\d{2}-\d{2}/.test(a.value)) { hallazgos.push({ el, fmt: "ISO", re: FECHAS[1][1], atributo: a.name }); break; }
      if (["aria-label", "title", "data-date", "data-day"].includes(a.name) && a.value.length <= 80 && fechaTexto(a.value)) { hallazgos.push({ el, fmt: "TEXTO", re: null, atributo: a.name }); break; }
    }
  }
  // 2. el elemento que se repite: el antepasado cuyos hermanos comparten firma
  const grupos = new Map();
  for (const hz of hallazgos) {
    let it = hz.el;
    while (it && it.parentElement && it.parentElement !== document.body) {
      const p = it.parentElement, f = firma(it);
      const iguales = [...p.children].filter((c) => firma(c) === f).length;
      if (iguales >= 2) break;
      it = p;
    }
    if (!it || !it.parentElement || it.parentElement === document.body) continue;
    // la zona: el antepasado más cercano con selector único
    let z = it.parentElement, zs = null;
    while (z && z !== document.body && !(zs = selZona(z))) z = z.parentElement;
    if (!zs) continue;
    const k = zs + " » " + selElem(it);
    const g = grupos.get(k) || { zona: zs, elemento: selElem(it), items: new Set(), fechas: [] };
    g.items.add(it); g.fechas.push(hz); grupos.set(k, g);
  }
  const cand = [...grupos.values()].filter((g) => g.items.size >= 2).sort((a, b) => b.items.size - a.items.size);
  const propuesta = (g) => {
    const items = [...g.items], hz = g.fechas[0], it0 = items[0];
    const relativo = (el, item) => el === item ? null : selElem(el);
    const perfil = { zona: g.zona, elemento: g.elemento, estabilidad_ms: 800 };
    const selF = relativo(hz.el, it0.contains(hz.el) ? it0 : hz.el);
    perfil.fecha = hz.atributo ? { selector: selF, atributo: hz.atributo, formato: hz.fmt }
      : hz.re ? { selector: selF, patron: hz.re.source, formato: hz.fmt } : { selector: selF, formato: "TEXTO" };
    if (!perfil.fecha.selector) delete perfil.fecha.selector;
    const usados = new Set([perfil.fecha.selector]);
    // hijos con su texto en cada elemento, agrupados por selector relativo
    const campos = new Map();
    for (const it of items) for (const ch of it.querySelectorAll("*")) {
      if (ch.querySelector("*:not(br)")) continue;
      const s = selElem(ch); const t = norm(ch.textContent);
      if (!t || usados.has(s)) continue;
      const c = campos.get(s) || { selector: s, valores: [] }; c.valores.push(t); campos.set(s, c);
    }
    // atributos data-* (estado o lugares en atributos)
    const attrs = {};
    for (const it of items) for (const a of it.attributes) if (a.name.startsWith("data-") && a.name !== perfil.fecha.atributo) (attrs[a.name] = attrs[a.name] || []).push(a.value);
    const VOC_SI = /disponible|libre|abierto|hay lugar|available|open/i, VOC_NO = /agotad|sin lugar|lleno|cerrad|no disponible|no habilitad|deshabilitad|full|closed/i;
    const distintos = (v) => [...new Set(v)];
    let estado = null, libres = null, hora = null, ubic = null;
    for (const c of campos.values()) {
      const d = distintos(c.valores);
      if (!hora && c.valores.every((v) => /\b\d{1,2}:\d{2}\b/.test(v))) { hora = { selector: c.selector, patron: "(\\d{1,2}:\\d{2})" }; continue; }
      if (!libres && c.valores.every((v) => /\b\d+\b/.test(v)) && !d.some((v) => VOC_SI.test(v) && !/\d/.test(v))) { libres = { selector: c.selector, patron: "(\\d+)" }; continue; }
      if (!estado && d.length <= 8 && d.some((v) => VOC_SI.test(v) || VOC_NO.test(v))) { estado = { selector: c.selector, valores: d }; continue; }
      if (!ubic && d.length <= 30 && !d.some((v) => /\d{1,2}[\/:-]\d/.test(v))) ubic = { selector: c.selector, valores: d };
    }
    for (const [n, v] of Object.entries(attrs)) {
      const d = distintos(v);
      if (!estado && d.length <= 8 && d.some((x) => VOC_SI.test(x) || VOC_NO.test(x))) estado = { atributo: n, valores: d };
      else if (!libres && v.every((x) => /^\d+$/.test(x))) libres = { atributo: n };
    }
    // E15 · calendarios: si ningún texto dice la disponibilidad, se mira lo que DISTINGUE a unos días de otros en sus
    // clases (y aria-disabled). Un día visible no es un día disponible: las marcas de «no disponible» (deshabilitado,
    // pasado, de otro mes, ocupado…) se proponen como tales y el resto de días visibles queda como «*» (disponible), para
    // que una persona lo confirme.
    const TOK_NO = /disabled|unavailable|inactive|past|booked|full|closed|blocked|prev.?month|next.?month|other.?month|outside|locked|agotad|ocupad|deshabilit|no.?disp|not.?avail|otro.?mes|fuera|pasad|bloquead|cerrad|lleno/i;
    if (!estado) {
      const comunes = items.map((x) => new Set([...x.classList].map(clave))).reduce((a, s) => new Set([...a].filter((t) => s.has(t))));
      const distintivos = distintos(items.flatMap((x) => [...x.classList].map(clave).filter((t) => !comunes.has(t))));
      const conAria = items.some((x) => x.getAttribute("aria-disabled") === "true");
      if (distintivos.length && distintivos.length <= 12) {
        estado = { atributo: "class", valores: [...distintivos, "*"] };
        estado.clasificar = (v) => v === "*" ? "disponible" : TOK_NO.test(v) ? "no_disponible" : "";
      } else if (conAria) {
        estado = { atributo: "class", valores: ["*"] };
        estado.clasificar = () => "disponible";
      }
    }
    // E15 · horas que dependen del día: un grupo de botones/elementos con «HH:MM» FUERA del calendario y un día marcado
    // como elegido («selected», «active», aria-selected/aria-pressed)
    let horario = null;
    const elegido = items.find((x) => /(^|\s)(selected|active|is-selected|current)(\s|$)/i.test(x.className || "")
      || x.getAttribute("aria-selected") === "true" || x.getAttribute("aria-pressed") === "true");
    const zonaCal = document.querySelector(g.zona);
    const botonesHora = [...document.querySelectorAll("button, a, li, span, div")].filter((b) => !b.querySelector("*:not(br)")
      && /^\s*\d{1,2}:\d{2}\s*(am|pm)?\s*$/i.test(b.textContent) && !(zonaCal && zonaCal.contains(b)) && b.getClientRects().length);
    if (botonesHora.length >= 1) {
      let zh = botonesHora[0].parentElement, zhs = null;
      while (zh && zh !== document.body && !(zhs = selZona(zh))) zh = zh.parentElement;
      if (zhs) {
        const tok = elegido ? ([...elegido.classList].find((c) => /^(selected|active|is-selected|current)$/i.test(c))) : null;
        horario = { zona: zhs, elemento: botonesHora[0].tagName.toLowerCase(),
          seleccionado: tok ? "." + esc(tok) : elegido && elegido.getAttribute("aria-selected") === "true" ? "[aria-selected=true]" : null,
          ejemplos: distintos(botonesHora.map((b) => norm(b.textContent))).slice(0, 6), recorrer: 0 };
      }
    }
    // zona horaria visible en la página (un desplegable de zonas con una IANA elegida)
    let zonaHoraria = null;
    for (const s of document.querySelectorAll("select")) {
      if (/^[A-Za-z]+\/[A-Za-z_]+/.test(s.value || "") && s.options.length > 20) { zonaHoraria = (s.id ? "@#" + esc(s.id) : null); break; }
    }
    const clas = (v) => (estado && estado.clasificar) ? estado.clasificar(v) : VOC_NO.test(v) ? "no_disponible" : VOC_SI.test(v) ? "disponible" : "";
    return { zona: g.zona, elemento: g.elemento, elementos: items.length, perfil, horario, zona_horaria: zonaHoraria,
      fecha: { ...perfil.fecha, ejemplos: g.fechas.slice(0, 3).map((x) => norm(x.atributo ? x.el.getAttribute(x.atributo) : x.el.textContent).slice(0, 60)) },
      estado: estado ? { ...(({ clasificar, ...e }) => e)(estado), valores: estado.valores.map((v) => ({ texto: v.slice(0, 60), propuesta: clas(v) })) } : null,
      libres, hora, ubicacion: ubic ? { selector: ubic.selector, valores: ubic.valores.slice(0, 30).map((v) => v.slice(0, 80)) } : null,
      // todo lo que hay dentro del elemento, para que la persona corrija una asignación eligiendo (sin escribir selectores)
      campos: [...[...campos.values()].map((c) => ({ selector: c.selector, ejemplos: distintos(c.valores).slice(0, 4).map((v) => v.slice(0, 50)),
        distintos: distintos(c.valores).length })),
        ...Object.entries(attrs).map(([n, v]) => ({ atributo: n, ejemplos: distintos(v).slice(0, 4).map((x) => x.slice(0, 50)), distintos: distintos(v).length })),
        // E15: la disponibilidad por clases también se puede elegir en la lista (si no, la pantalla no la usaría)
        ...(estado && estado.atributo === "class" ? [{ atributo: "class", ejemplos: estado.valores.filter((x) => x !== "*").slice(0, 4), distintos: estado.valores.length }] : [])],
      ejemplo_html: it0.outerHTML.slice(0, 400) };
  };
  const out = cand.slice(0, 3).map(propuesta);
  const ambiguo = cand.length >= 2 && cand[1].items.size >= cand[0].items.size * 0.8;
  return { candidatos: out, ambiguo, fechas_vistas: hallazgos.length };
}

async function analizarPagina() {
  const r = await page.goto(cfg.url, { waitUntil: "load", timeout: 20000 });
  if (r && [401, 403, 429].includes(r.status())) { bloquear(`la página respondió HTTP ${r.status()}`); return; }
  let c = await controlPresente();
  if (c) { bloquear(`la página pide un control de acceso (${c})`); return; }
  // el contenido puede cargarse por JavaScript: se espera (máx. 10 s) a que aparezca alguna fecha
  // E15: también calendarios que se pintan por JavaScript con el mes en letra (texto o aria-label)
  await page.waitForFunction(() => {
    const MES = /\b(enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|setiembre|octubre|noviembre|diciembre|january|february|march|april|may|june|july|august|september|october|november|december)\b/i;
    return /\d{1,2}\/\d{1,2}\/\d{4}|\d{4}-\d{2}-\d{2}/.test(document.body.innerText)
      || !!document.querySelector("[data-dia],[data-fecha],[data-date],time[datetime]")
      || [...document.querySelectorAll("[aria-label]")].some((e) => MES.test(e.getAttribute("aria-label")) && /\d{4}/.test(e.getAttribute("aria-label")));
  }, null, { timeout: 10000 }).catch(() => {});
  await new Promise((r2) => setTimeout(r2, 1500));          // los días y las horas se completan por peticiones de la página
  c = await controlPresente();
  if (c) { bloquear(`la página pide un control de acceso (${c})`); return; }
  const a = await page.evaluate(analizarEnPagina);
  emit({ tipo: "ANALISIS", ...a, ts_ms: Date.now() });
}

// ------------------------------------------------------------------ apertura y confirmación de cambios
async function abrir() { return conPagina(abrirSinCandado); }

async function abrirSinCandado() {
  abriendo = true;
  try {
    const r = await page.goto(cfg.url, { waitUntil: "load", timeout: 20000 });
    if (r && [401, 403, 429].includes(r.status())) { bloquear(`la página respondió HTTP ${r.status()}`); return; }
    const c = await controlPresente();
    if (c) { bloquear(`la página pide un control de acceso (${c})`); return; }
    await page.waitForSelector(P.zona, { timeout: 15000 });
    await instalarDom();
    await new Promise((r) => setTimeout(r, Math.max(300, estabilidad)));   // que el contenido cargado por JS se asiente
    let { dias, no, muestras, total, horas_del_dia, tz } = await leerDias();
    // E15 · vista previa con «recorrer»: pulsa (solo ratón, sin escribir; observar sigue sin enviar nada) hasta N días
    // DISPONIBLES para leer las horas de cada uno, con pausa entre pulsaciones. Ante un control de acceso se detiene.
    // La observación continua no recorre: solo lee las horas del día que la página tiene elegido.
    const recorridos = [];
    if (cfg.una_vez && P.horario && P.horario.recorrer > 0) {
      const r0 = await page.evaluate(extraerEnPagina, P);
      const objetivo = [...new Map(r0.items.filter((x) => x.estado === "DISPONIBLE" && !x.hora).map((x) => [x.fecha, x])).values()]
        .slice(0, Math.min(10, P.horario.recorrer));
      for (const it of objetivo) {
        if (await controlPresente()) { bloquear("la página pide un control de acceso"); break; }
        try {
          await page.locator(`${P.zona} ${P.elemento}`).nth(it.indice).click({ timeout: 5000 });
          await new Promise((res) => setTimeout(res, Math.max(1500, estabilidad)));
          const r = await leerDias();
          recorridos.push(r.horas_del_dia ? { fecha: r.horas_del_dia.fecha, horas: r.horas_del_dia.horas } : { fecha: it.fecha, horas: null });
          for (const [k, d] of r.dias) {
            const prev = dias.get(k);
            if (prev && d.horas.length) { prev.horas = [...new Set([...prev.horas, ...d.horas])].sort(); prev.estado = "DISPONIBLE"; prev.firma = `${prev.estado}|${prev.libres}|${prev.horas.join(",")}`; }
            else if (prev && d.estado === "AGOTADO" && prev.estado === "SIN_CONSULTAR") { prev.estado = "AGOTADO"; prev.firma = `${prev.estado}|${prev.libres}|`; }
            else if (!prev) dias.set(k, d);
          }
        } catch (e) { recorridos.push({ fecha: it.fecha, horas: null, error: String(e.message || e).split("\n")[0].slice(0, 120) }); }
      }
    }
    confirmados = dias;
    const t = Date.now();
    emit({ tipo: "INICIAL", estrategia: "dom", ts_ms: t, elementos: [...dias.values()].length, no_reconocidos: no,
           celdas: [...dias.values()].map(({ sucursal, fecha, estado, libres, horas, origen: o }) => ({ sucursal, fecha, estado, libres, horas, ...(o ? { origen: o } : {}) })),
           ...(cfg.una_vez ? { muestras, encontrados: total, horas_del_dia, zona_horaria: tz, recorridos,
             // E16: cómo se supo la disponibilidad
             disponibilidad: { api: API ? (API_TOKEN ? "con_credencial" : "sin_credencial") : "no_declarada", ...statsApi,
               aparentes: [...dias.values()].filter((d) => d.estado === "APARENTE").length,
               comprobados_api: [...dias.values()].filter((d) => d.origen === "api").length } } : {}) });
    if (usaVisual) visualPrevio = (await capturaZona(null).catch(() => null) || {}).sha || null;
    estadoVista = null;
    vista("ACTIVA");
  } finally { abriendo = false; }
}

async function instalarDom() {
  await page.evaluate((p) => {
    if (window.__webObsInstalado) return;
    window.__webObsInstalado = true;
    const ign = p.ignorar || [];
    const enRuido = (n) => { const el = n.nodeType === 1 ? n : n.parentElement; return !!(el && ign.some((s) => el.closest(s))); };
    const enZona = (n) => { const el = n.nodeType === 1 ? n : n.parentElement; return !!(el && el.closest && el.closest(p.zona)); };
    const tocaZona = (nodos) => [...nodos].some((n) => n.nodeType === 1 && (n.matches(p.zona) || n.querySelector(p.zona)));
    new MutationObserver((muts) => {
      let relevante = false, ruido = 0;
      for (const m of muts) {
        if (enRuido(m.target)) { ruido++; continue; }
        if (enZona(m.target) || tocaZona(m.addedNodes) || tocaZona(m.removedNodes)) relevante = true;
      }
      window.__webMut({ relevante, ruido, ts: Date.now() });
    }).observe(document.body, { subtree: true, childList: true, attributes: true, characterData: true });
  }, P);
}

let pendiente = null;      // {ts}: primera mutación relevante aún no confirmada
let revisando = false;

async function revisar(origenCambio) {
  if (revisando || abriendo || bloqueado || page.isClosed()) return;
  revisando = true;
  try {
    const ts = pendiente ? pendiente.ts : Date.now();
    await new Promise((r) => setTimeout(r, estabilidad));
    const a = await conPagina(leerDias);
    if (!a.zona) { vista("SESION_CADUCADA", "la zona observada ya no está en la página"); return; }
    if (estabilidad > 0) {             // el cambio tiene que mantenerse: se vuelve a leer tras la ventana
      await new Promise((r) => setTimeout(r, estabilidad));
      const b = await conPagina(leerDias);
      const firma = (m) => [...m.entries()].map(([k, d]) => k + "=" + d.firma).sort().join(";");
      if (firma(a.dias) !== firma(b.dias)) { pendiente = { ts: Date.now() }; setTimeout(() => revisar("inestable"), 0); return; }
    }
    pendiente = null;
    await comparar(a.dias, ts, origenCambio);
  } catch (_) { /* página navegando: se revisará con el siguiente cambio o el sondeo */ }
  finally { revisando = false; }
}

async function comparar(dias, ts, origenCambio) {
  const claves = new Set([...confirmados.keys(), ...dias.keys()]);
  for (const k of [...claves].sort()) {
    const antes = confirmados.get(k), ahora = dias.get(k);
    if (antes && ahora && antes.firma === ahora.firma) continue;
    const d = ahora || { ...antes, estado: "NO_HABILITADO", libres: null, horas: [], html: "" };
    let imagen = null, imagen_sha256 = null;
    if (evid) {
      const c = await capturaZona("cambio").catch((e) => { emit({ tipo: "AVISO", mensaje: "sin captura de evidencia: " + String(e.message || e).split("\n")[0].slice(0, 160), ts_ms: Date.now() }); return null; });
      if (c) { imagen = c.ruta; imagen_sha256 = c.sha; }
    }
    emit({ tipo: "CELDA", estrategia: "dom", sucursal: d.sucursal, fecha: d.fecha, anterior: antes ? antes.estado : null,
           estado: d.estado, libres: d.libres, horas: d.horas, ts_ms: ts, origen: origenCambio,
           evidencia: { html: d.html, sha256: sha(d.html + "|" + d.firma), url: cfg.url, horas: d.horas, imagen, imagen_sha256 } });
  }
  confirmados = dias;
}

// ------------------------------------------------------------------ ciclos
let visualPrevio = null;
async function cicloVisual() {
  while (!salir) {
    await new Promise((r) => setTimeout(r, intervaloVisual));
    if (abriendo || bloqueado || page.isClosed()) continue;
    try {
      const c = await conPagina(() => capturaZona(null));
      if (visualPrevio && c.sha !== visualPrevio) {
        stats.cambios_visuales++;
        emit({ tipo: "CAMBIO_VISUAL", ts_ms: Date.now(), sha256: c.sha });
        if (!pendiente) pendiente = { ts: Date.now() };
        revisar("visual");
      }
      visualPrevio = c.sha;
    } catch (_) { /* */ }
  }
}

async function cicloSondeo() {     // respaldo: relectura periódica por si una mutación se perdió
  while (!salir) {
    await new Promise((r) => setTimeout(r, 3000));
    if (abriendo || bloqueado || page.isClosed()) continue;
    const c = await controlPresente();
    if (c) { bloquear(`la página pide un control de acceso (${c})`); continue; }
    if (P.sesion_perdida) {
      const perdida = await page.$(P.sesion_perdida).catch(() => null);
      if (perdida) { vista("SESION_CADUCADA", "la página indica que la sesión caducó"); continue; }
    }
    if (!page.url().startsWith(origen)) { vista("SESION_CADUCADA", "la página salió del sitio observado"); continue; }
    revisar("sondeo");
  }
}

(async () => {
  browser = await chromium.launch();
  browser.on("disconnected", () => { if (!salir) { emit({ tipo: "ERROR", mensaje: "el navegador se cerró", ts_ms: Date.now() }); process.exit(2); } });
  // E15: el navegador del observador vive en la zona horaria de operación de Monitor (las páginas que pintan las horas
  // en la zona del navegador las pintan así en la de Monitor, no en la del equipo por accidente)
  let tzOk = cfg.zona_operacion || undefined;
  try { if (tzOk) new Intl.DateTimeFormat("en-US", { timeZone: tzOk }); } catch (_) { tzOk = undefined; }
  ctx = await browser.newContext({ viewport: { width: 1000, height: 900 }, deviceScaleFactor: 1, timezoneId: tzOk });
  page = await ctx.newPage();
  // Observar no envía nada: toda navegación que no sea GET (envío de formulario) se aborta.
  await page.route("**/*", (route) => {
    const r = route.request();
    if (r.isNavigationRequest() && r.method() !== "GET") { stats.navegaciones_bloqueadas++; return route.abort(); }
    return route.continue();
  });
  page.on("response", (r) => {
    try {
      if (new URL(r.url()).origin === origen && [401, 403, 429].includes(r.status())) bloquear(`el sitio respondió HTTP ${r.status()}`);
    } catch (_) { /* */ }
  });
  page.on("crash", () => { emit({ tipo: "ERROR", mensaje: "la página se bloqueó", ts_ms: Date.now() }); process.exit(2); });
  await ctx.exposeBinding("__webMut", (_src, m) => {
    stats.mutaciones_ruido += m.ruido;
    if (!m.relevante) return;
    stats.mutaciones_relevantes++;
    if (!pendiente) pendiente = { ts: m.ts };
    revisar("dom");
  });
  if (cfg.analizar) {                 // E15: solo análisis de estructura, una vez, y termina
    try { await analizarPagina(); } catch (e) { emit({ tipo: "ERROR", mensaje: String(e.message || e).slice(0, 200), ts_ms: Date.now() }); }
    salir = true; await browser.close().catch(() => {}); emit({ tipo: "FIN", stats, ts_ms: Date.now() }); process.exit(0);
  }
  try {
    await abrir();
  } catch (e) {
    vista("DESCONECTADO", String(e.message || e));
  }
  if (cfg.una_vez) { salir = true; await browser.close().catch(() => {}); emit({ tipo: "FIN", stats, ts_ms: Date.now() }); process.exit(0); }
  emit({ tipo: "LISTO", estrategia, ts_ms: Date.now() });
  const lat = setInterval(() => emit({ tipo: "LATIDO", ts_ms: Date.now(), stats }), 2000);
  const tareas = [cicloSondeo()];
  if (usaVisual) tareas.push(cicloVisual());
  const rl = readline.createInterface({ input: process.stdin });
  rl.on("line", async (l) => {
    let o; try { o = JSON.parse(l); } catch (_) { return; }
    if (o.cmd === "salir") rl.close();
    if (o.cmd === "reabrir" && !bloqueado) {
      try { await page.evaluate(() => { window.__webObsInstalado = false; }); } catch (_) { /* */ }
      try { await abrir(); emit({ tipo: "REABIERTA", ts_ms: Date.now() }); }
      catch (e) { vista("DESCONECTADO", String(e.message || e)); }
    }
  });
  rl.on("close", async () => {
    salir = true;
    clearInterval(lat);
    await browser.close().catch(() => {});
    emit({ tipo: "FIN", ts_ms: Date.now() });
    process.exit(0);
  });
})().catch((e) => { emit({ tipo: "ERROR", mensaje: String(e.message || e).slice(0, 300), ts_ms: Date.now() }); process.exit(1); });
