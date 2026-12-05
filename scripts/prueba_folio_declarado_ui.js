// Prueba de navegador (laboratorio, datos FICTICIOS, 127.0.0.1): mensajes de Ventanilla con un folio DECLARADO.
// La lanza tests/test_folio_declarado_ui.py contra un Monitor real (uvicorn) con la operación de Forms ya LISTA en un
// portal sin vía de verificación. Comprueba que «cita confirmada» SOLO aparece cuando la respuesta lo demuestra:
//   1. declarar el folio -> aviso «PENDIENTE DE VERIFICACIÓN», la tarjeta no dice confirmada;
//   2. «Intentar verificar ahora» (sin vía) -> error visible, sigue pendiente, ningún aviso de cita confirmada;
//   3. una respuesta 2xx SIN confirmación (interceptada) -> aviso «sigue PENDIENTE», nunca «cita confirmada»;
//   4. una respuesta con la reservación CONFIRMADA y la constancia VERIFICADA (interceptada) -> «cita confirmada»;
//   5. la regla `citaConfirmadaEn` con respuestas límite.
// Uso: node scripts/prueba_folio_declarado_ui.js <motor> <entrada.json>   Imprime "RESULTADO {json}".
const { chromium } = require("playwright");
const fs = require("fs");
const [base, entradaPath] = process.argv.slice(2);
const E = JSON.parse(fs.readFileSync(entradaPath, "utf-8"));

(async () => {
  const browser = await chromium.launch(process.env.RECORRIDO_CHROMIUM ? { executablePath: process.env.RECORRIDO_CHROMIUM } : {});
  const res = { pasos: [], errores_js: [] };
  const O = await (await browser.newContext({ viewport: { width: 1366, height: 900 } })).newPage();
  O.on("pageerror", (e) => res.errores_js.push(e.message));
  const paso = (k, ok, detalle) => { res.pasos.push({ paso: k, ok: !!ok, detalle }); if (!ok) throw new Error(`paso ${k} falló: ${JSON.stringify(detalle)}`); };
  // todos los avisos (toast) que muestra la pantalla, en orden
  const avisos = () => O.evaluate(() => window.__avisos.slice());
  const esperarAviso = async (n) => { await O.waitForFunction((k) => window.__avisos.length > k, n, { timeout: 15000 }); return avisos(); };
  // «cita confirmada» afirmativo: cualquier aparición que no sea «no es una cita confirmada»
  const afirmaCita = (t) => /cita confirmada/i.test(t.replace(/no es una cita confirmada/gi, ""));
  try {
    await O.goto(base + "/");
    await O.fill("input[name=username]", E.operador[0]); await O.fill("input[name=password]", E.operador[1]);
    await O.click("button[type=submit]");
    await O.waitForSelector("#nav a");
    await O.evaluate(() => {
      window.__avisos = [];
      new MutationObserver(() => { const t = document.getElementById("toast").textContent; if (t) window.__avisos.push(t); })
        .observe(document.getElementById("toast"), { childList: true, characterData: true, subtree: true });
    });
    await O.goto(base + "/#ventanilla");
    const retomar = `.trabajo-item[data-atencion="${E.atencion}"] button:has-text('Retomar')`;
    await O.waitForSelector(retomar, { timeout: 15000 });
    await O.click(retomar);
    await O.waitForSelector("#folio-declarado-caja", { timeout: 15000 });

    // 1. declarar
    await O.fill("#folio-declarado-1", E.folio); await O.fill("#folio-declarado-2", E.folio);
    await O.check("#folio-declarado-visto");
    await O.click("#btn-folio-declarado");
    let a = await esperarAviso(0);
    await O.waitForSelector("#folio-declarado[data-estado=PENDIENTE_DE_VERIFICACION]", { timeout: 15000 });
    const tarjeta = await O.textContent("#autorrelleno");
    paso("1_declarar_avisa_pendiente_y_no_cita", a[0].includes("PENDIENTE DE VERIFICACIÓN") && !afirmaCita(a[0])
      && (await O.getAttribute("#autorrelleno-coincidencia", "data-confirmada")) === "no"
      && tarjeta.includes("NO es una cita confirmada"), { aviso: a[0] });

    // 2. verificar sin vía: error visible, sin aviso de cita
    let n = a.length;
    await O.click("#btn-verificar-declarado");
    a = await esperarAviso(n);
    const err = a[n];
    await O.waitForSelector("#folio-declarado[data-estado=PENDIENTE_DE_VERIFICACION]", { timeout: 15000 });
    paso("2_verificar_sin_via_sigue_pendiente", err.startsWith("⚠") && err.includes("PENDIENTE") && !a.some(afirmaCita)
      && !!(await O.$("#folio-declarado[data-estado=PENDIENTE_DE_VERIFICACION]")), { error: err, avisos: a });

    // 3. un 2xx que NO demuestra confirmación (p. ej. una versión anterior del servidor): nunca «cita confirmada»
    const ruta = `**/api/autorrelleno/reservaciones/${E.reservacion}/folio-declarado/verificar`;
    await O.route(ruta, (r) => r.fulfill({ status: 200, contentType: "application/json",
      body: JSON.stringify({ declarado: { folio: E.folio, estado: "PENDIENTE_DE_VERIFICACION" } }) }));
    n = a.length;
    await O.waitForSelector("#btn-verificar-declarado:not([disabled])", { timeout: 15000 });
    await O.click("#btn-verificar-declarado");
    a = await esperarAviso(n);
    paso("3_respuesta_2xx_sin_confirmacion_no_dice_cita", a[n].includes("sigue PENDIENTE") && !afirmaCita(a[n]), { aviso: a[n] });
    await O.unroute(ruta);

    // 4. confirmación demostrada en la respuesta: sí
    await O.route(ruta, (r) => r.fulfill({ status: 200, contentType: "application/json",
      body: JSON.stringify({ reservacion: { estado: "CONFIRMADA", folio: E.folio }, declarado: { folio: E.folio, estado: "VERIFICADA" } }) }));
    n = a.length;
    await O.waitForSelector("#btn-verificar-declarado:not([disabled])", { timeout: 15000 });
    await O.click("#btn-verificar-declarado");
    a = await esperarAviso(n);
    paso("4_confirmacion_demostrada_si_dice_cita", afirmaCita(a[n]) && a[n].includes(E.folio), { aviso: a[n] });
    await O.unroute(ruta);

    // 5. la regla con respuestas límite
    res.regla = await O.evaluate(() => ({
      vacia: citaConfirmadaEn(null) || citaConfirmadaEn({}),
      preparada: citaConfirmadaEn({ reservacion: { estado: "PREPARADA", folio: "X-1" } }),
      sin_folio: citaConfirmadaEn({ reservacion: { estado: "CONFIRMADA" } }),
      declarado_pendiente: citaConfirmadaEn({ reservacion: { estado: "CONFIRMADA", folio: "X-1" }, declarado: { folio: "X-1", estado: "PENDIENTE_DE_VERIFICACION" } }),
      declarado_otro_folio: citaConfirmadaEn({ reservacion: { estado: "CONFIRMADA", folio: "X-1" }, declarado: { folio: "Y-2", estado: "VERIFICADA" } }),
      confirmada: citaConfirmadaEn({ reservacion: { estado: "CONFIRMADA", folio: "X-1" } }),
      declarado_verificado: citaConfirmadaEn({ reservacion: { estado: "CONFIRMADA", folio: "X-1" }, declarado: { folio: "X-1", estado: "VERIFICADA" } }),
    }));
    const r = res.regla;
    paso("5_regla_solo_con_confirmacion_explicita", !r.vacia && !r.preparada && !r.sin_folio && !r.declarado_pendiente
      && !r.declarado_otro_folio && r.confirmada && r.declarado_verificado, r);
    paso("sin_errores_js", res.errores_js.length === 0, res.errores_js);
  } catch (e) {
    res.fallo = String(e && e.message || e).slice(0, 600);
  }
  await browser.close();
  console.log("RESULTADO " + JSON.stringify(res));
})();
