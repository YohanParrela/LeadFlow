"""Infraestrutura HTTP compartilhada: allowlist de estáticos, validação de origem, leitura JSON e erros."""
import json
import os
import re
import socket
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from leadflow import vendas

ESTATICOS = {
    "css/base.css": "text/css; charset=utf-8",
    "css/prospeccao.css": "text/css; charset=utf-8",
    "js/core.js": "text/javascript; charset=utf-8",
    "js/leads.js": "text/javascript; charset=utf-8",
    "js/detalhe.js": "text/javascript; charset=utf-8",
    "js/ia.js": "text/javascript; charset=utf-8",
    "js/hoje.js": "text/javascript; charset=utf-8",
    "js/conversas.js": "text/javascript; charset=utf-8",
    "js/vendas.js": "text/javascript; charset=utf-8",
    "js/prospeccao/api.js": "text/javascript; charset=utf-8",
    "js/prospeccao/templates.js": "text/javascript; charset=utf-8",
    "js/prospeccao/biblioteca.js": "text/javascript; charset=utf-8",
    "js/prospeccao/campanhas.js": "text/javascript; charset=utf-8",
    "js/prospeccao/rapida.js": "text/javascript; charset=utf-8",
    "js/prospeccao/config.js": "text/javascript; charset=utf-8",
    "js/init.js": "text/javascript; charset=utf-8",
}
LIMITE_JSON = 1_048_576


def id_sqlite(digitos: str) -> int | None:
    digitos = digitos.lstrip("0") or "0"
    if len(digitos) > 19:
        return None
    valor = int(digitos)
    return valor if valor <= 2**63 - 1 else None


class ErroHTTP(Exception):
    def __init__(self, http: int, codigo: str, texto: str):
        super().__init__(texto)
        self.http = http
        self.codigo = codigo
        self.texto = texto


class ServidorLocal(ThreadingHTTPServer):
    """Servidor HTTP local que impede duas instâncias simultâneas na mesma porta no Windows."""

    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class BaseHandler(BaseHTTPRequestHandler):
    def responder(self, codigo: int, corpo, tipo: str = "application/json; charset=utf-8", extra=None):
        dados = corpo if isinstance(corpo, bytes) else json.dumps(corpo, ensure_ascii=False).encode()
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(dados)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        try:
            self.end_headers()
            self.wfile.write(dados)
        except ConnectionError:
            pass  # o navegador encerrou a conexão

    def erro(self, http: int, codigo: str, texto: str) -> None:
        self.responder(http, {"erro": texto, "codigo": codigo})

    def erro_venda(self, e: vendas.VendaInvalida) -> None:
        if str(e) == "venda_sem_valor":
            return self.erro(400, "venda_sem_valor", "Informe o valor do site para marcar como vendido.")
        return self.erro(400, "venda_invalida", "Valor da venda inválido.")

    def ler_corpo(self, limite: int, erro: ErroHTTP, mensagem_limite: str) -> bytes:
        tamanhos = self.headers.get_all("Content-Length", ["0"])
        if len(tamanhos) != 1 or not re.fullmatch(r"[0-9]+", tamanhos[0]) or self.headers.get("Transfer-Encoding"):
            raise erro
        tamanho = tamanhos[0].lstrip("0") or "0"
        if len(tamanho) > len(str(limite)) or int(tamanho) > limite:
            raise ErroHTTP(413, "grande_demais", mensagem_limite)
        tamanho_int = int(tamanho)
        corpo = self.rfile.read(tamanho_int)
        if len(corpo) != tamanho_int:
            raise erro
        return corpo

    def ler_json(self) -> dict:
        erro = ErroHTTP(400, "json_invalido", "O corpo da requisição deve ser um objeto JSON válido.")
        corpo = self.ler_corpo(LIMITE_JSON, erro, "A requisição excede o limite de 1 MB.")
        try:
            dados = json.loads(corpo.decode("utf-8") if corpo else "{}")
        except (ValueError, RecursionError):
            raise erro from None
        if not isinstance(dados, dict):
            raise erro
        return dados

    def origem_ok(self) -> bool:
        """Só aceita a própria página: barra outros sites abertos no navegador (CSRF e DNS rebinding)."""
        porta = self.server.server_address[1]
        locais = {f"127.0.0.1:{porta}", f"localhost:{porta}"}
        origem = self.headers.get("Origin")
        return self.headers.get("Host") in locais and (origem is None or urllib.parse.urlparse(origem).netloc in locais)

    def do_GET(self):
        self.tratar(self.get)

    def do_POST(self):
        self.tratar(self.post)

    def tratar(self, rota):
        def com_origem():
            if not self.origem_ok():
                raise ErroHTTP(403, "acesso_bloqueado", "Acesso bloqueado.")
            rota()

        self._tratar_rota(com_origem)

    def _tratar_rota(self, rota):
        try:
            rota()
        except ErroHTTP as e:
            self.erro(e.http, e.codigo, e.texto)
        except Exception:
            self.erro(500, "interno", "Não foi possível concluir a operação.")

    def log_message(self, *a):
        pass
