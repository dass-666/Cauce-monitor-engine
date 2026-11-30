"""E15 · Lectura pública por el proxy del puesto aislado: la MISMA regla que Monitor (https + robots.txt) para que Forms
analice una página pública no registrada. El permiso es temporal, de una sola sesión y nunca abre IP, puertos ni destinos
privados. Sin internet: DNS simulado, destino = eco local, robots.txt simulado."""
from __future__ import annotations

import base64
import json
import socket
import socketserver
import threading
from urllib.parse import quote

import pytest

from monitoreo import proxy_salida as PX
from monitoreo.proxy_salida import ProxySalida


class Eco(socketserver.BaseRequestHandler):
    def handle(self):
        b = self.request.recv(4096)
        if b:
            self.request.sendall(b"ECO:" + b)


DNS = {"validator.w3.org": ["93.184.216.30"], "autorizado.test": ["93.184.216.10"], "interno.test": ["10.0.0.5"]}
ROBOTS = {"https://validator.w3.org/": True, "https://validator.w3.org/nu/": False, "https://interno.test/": True}


@pytest.fixture
def proxy():
    eco = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Eco)
    eco.daemon_threads = True
    threading.Thread(target=eco.serve_forever, daemon=True).start()
    pedidas = []

    def comprobar(url):
        pedidas.append(url)
        return (True, "robots.txt admite") if ROBOTS.get(url) else (False, "no admite lectura automática (robots.txt)")

    p = ProxySalida(["autorizado.test"], resolver=lambda h, _p: DNS[h], comprobar_lectura=comprobar,
                    conectar=lambda ip, pu: socket.create_connection(("127.0.0.1", eco.server_address[1]), timeout=5)).iniciar()
    p.pedidas = pedidas
    yield p
    p.detener()
    eco.shutdown()
    eco.server_close()


def _cab(clave):
    return "Proxy-Authorization: Basic " + base64.b64encode(f"cauce:{clave}".encode()).decode() + "\r\n"


def lectura(p, clave, url, conceder=True):
    s = socket.create_connection(("127.0.0.1", p.puerto), timeout=5)
    destino = f"http://{PX.LECTURA_HOST}/comprobar?url={quote(url, safe='')}&conceder={'1' if conceder else '0'}"
    s.sendall(f"GET {destino} HTTP/1.1\r\nHost: {PX.LECTURA_HOST}\r\n{_cab(clave) if clave else ''}\r\n".encode())
    datos = b""
    while True:
        b = s.recv(4096)
        if not b:
            break
        datos += b
    cab, _, cuerpo = datos.partition(b"\r\n\r\n")
    return int(cab.split(b" ")[1]), (json.loads(cuerpo) if cuerpo else None)


def connect(p, clave, host):
    s = socket.create_connection(("127.0.0.1", p.puerto), timeout=5)
    s.sendall(f"CONNECT {host}:443 HTTP/1.1\r\nHost: {host}:443\r\n{_cab(clave)}\r\n".encode())
    return int(s.recv(4096).split(b"\r\n", 1)[0].split(b" ")[1])


def test_lectura_publica_concede_tunel_temporal_solo_a_esa_sesion(proxy):
    _, a = proxy.nueva_sesion()
    _, b = proxy.nueva_sesion()
    assert connect(proxy, a, "validator.w3.org") == 403                       # sin registro ni lectura: no
    assert lectura(proxy, None, "https://validator.w3.org/")[0] == 407         # sin credencial: nada
    cod, d = lectura(proxy, a, "https://validator.w3.org/", conceder=False)
    assert cod == 200 and d["admite"] is True and connect(proxy, a, "validator.w3.org") == 403   # comprobar no concede
    cod, d = lectura(proxy, a, "https://validator.w3.org/")
    assert d == {"admite": True, "motivo": "robots.txt admite", "registrado": False}
    assert connect(proxy, a, "validator.w3.org") == 200                       # esa sesión, ese host
    assert connect(proxy, b, "validator.w3.org") == 403                       # otra sesión, no
    assert connect(proxy, a, "autorizado.test") == 200                         # el registro sigue igual


def test_robots_que_no_admite_no_abre_nada(proxy):
    _, a = proxy.nueva_sesion()
    cod, d = lectura(proxy, a, "https://validator.w3.org/nu/")
    assert cod == 200 and d["admite"] is False and "robots.txt" in d["motivo"]
    assert connect(proxy, a, "validator.w3.org") == 403


def test_sin_https_ip_o_destino_privado_no_hay_lectura(proxy):
    _, a = proxy.nueva_sesion()
    assert lectura(proxy, a, "http://validator.w3.org/")[1]["admite"] is False
    assert lectura(proxy, a, "https://93.184.216.30/")[1]["admite"] is False
    assert proxy.pedidas == []                                                # ni se pregunta a robots.txt
    assert lectura(proxy, a, "https://interno.test/")[1]["admite"] is True     # robots lo admite…
    assert connect(proxy, a, "interno.test") == 403                            # …pero un destino privado sigue cerrado


def test_vence_y_se_revoca(proxy, monkeypatch):
    sid, a = proxy.nueva_sesion()
    lectura(proxy, a, "https://validator.w3.org/")
    assert connect(proxy, a, "validator.w3.org") == 200
    monkeypatch.setattr(PX, "LECTURA_S", 0)
    proxy._sesiones[sid].lecturas["validator.w3.org"] = 0                     # vencida
    assert connect(proxy, a, "validator.w3.org") == 403


def test_sin_comprobador_no_hay_lectura_publica():
    p = ProxySalida([], resolver=lambda h, _p: DNS[h]).iniciar()
    try:
        _, a = p.nueva_sesion()
        assert lectura(p, a, "https://validator.w3.org/")[1]["admite"] is False
    finally:
        p.detener()


def test_comprobacion_de_monitor_es_la_de_sus_fuentes(monkeypatch):
    from monitoreo.planificador import fuentes_web as FW
    monkeypatch.setattr(FW, "_robots_permite", lambda url, timeout_s=10.0: url.endswith("/"))
    assert FW.comprobar_lectura_publica("https://validator.w3.org/")[0] is True
    assert FW.comprobar_lectura_publica("https://validator.w3.org/nu")[0] is False
    assert FW.comprobar_lectura_publica("http://validator.w3.org/")[0] is False
    assert FW.comprobar_lectura_publica("https://127.0.0.1/")[0] is False
