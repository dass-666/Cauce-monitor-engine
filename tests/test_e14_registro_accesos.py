"""E14 · hallazgo 10: el registro de accesos no guarda la parte de consulta (búsquedas con nombres de personas)."""
import logging

from monitoreo.app import SinConsulta, proteger_registro_de_accesos


def _registro(ruta: str) -> logging.LogRecord:
    return logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                             ("127.0.0.1:5000", "GET", ruta, "1.1", 200), None)


def test_la_consulta_no_llega_al_registro_y_la_ruta_si():
    r = _registro("/api/requests?q=Persona%20Ficticia&limit=20")
    assert SinConsulta().filter(r) is True
    texto = r.getMessage()
    assert "Persona" not in texto and "q=" not in texto and "/api/requests?" in texto and "200" in texto
    r2 = _registro("/api/health")
    SinConsulta().filter(r2)
    assert "/api/health HTTP" in r2.getMessage()


def test_se_instala_una_sola_vez():
    proteger_registro_de_accesos()
    proteger_registro_de_accesos()
    assert sum(isinstance(f, SinConsulta) for f in logging.getLogger("uvicorn.access").filters) == 1
