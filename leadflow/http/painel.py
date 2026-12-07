"""Handler HTTP do painel do navegador (porta 8000): SPA, estáticos e despacho de rotas /api/*."""
import urllib.parse

from leadflow import config
from leadflow.http import rotas_leads, rotas_prospeccao
from leadflow.http.base import ESTATICOS, BaseHandler


class Handler(BaseHandler):
    def get(self):
        url = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        if url.path == "/":
            return self.responder(
                200,
                (config.PASTA / "index.html").read_bytes(),
                "text/html; charset=utf-8",
                {"Cache-Control": "no-store"},
            )
        if url.path.startswith("/static/"):
            nome = url.path.removeprefix("/static/")
            tipo = ESTATICOS.get(nome)
            if tipo is None:
                return self.erro(404, "nao_encontrado", "Arquivo não encontrado.")
            try:
                arquivo = (config.PASTA / "static" / nome).read_bytes()
            except (FileNotFoundError, IsADirectoryError):
                return self.erro(404, "nao_encontrado", "Arquivo não encontrado.")
            return self.responder(200, arquivo, tipo, {"Cache-Control": "no-store"})
        if rotas_prospeccao.get_prospeccao(self, url, q):
            return
        if rotas_leads.get_leads(self, url, q):
            return
        self.erro(404, "nao_encontrado", "Página não encontrada.")

    def post(self):
        url = urllib.parse.urlparse(self.path)
        if rotas_prospeccao.post_prospeccao(self, url):
            return
        if rotas_leads.post_leads(self, url):
            return
        self.erro(404, "nao_encontrado", "Página não encontrada.")
