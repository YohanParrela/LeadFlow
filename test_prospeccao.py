import http.client
import json
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import app
import prospeccao


class BancoTemporario(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = Path(pasta.name)
        banco = mock.patch.object(app, "DB", self.pasta / "t.db")
        banco.start()
        self.addCleanup(banco.stop)


class TesteMigracao(BancoTemporario):
    def banco_antigo(self):
        with closing(sqlite3.connect(app.DB)) as con, con:
            con.executescript("""
                CREATE TABLE leads (
                    place_id TEXT PRIMARY KEY, nome TEXT, segmento TEXT, cidade TEXT, uf TEXT, endereco TEXT,
                    telefone TEXT, site_atual TEXT, tipo TEXT, nota REAL, avaliacoes INTEGER, maps_url TEXT,
                    status TEXT DEFAULT 'novo', observacao TEXT DEFAULT '', criado_em TEXT,
                    problemas TEXT DEFAULT '', proximo_contato TEXT DEFAULT '', ultimo_contato TEXT DEFAULT '',
                    exemplo TEXT DEFAULT '');
                CREATE TABLE mensagens (
                    id INTEGER PRIMARY KEY, place_id TEXT, quando TEXT, autor TEXT, texto TEXT, versao TEXT DEFAULT '');
                INSERT INTO leads (place_id, telefone, status, ultimo_contato) VALUES
                    ('a', '(14) 99999-0000', 'contatado', '2026-12-01'),
                    ('b', '(14) 99999-0000', 'novo', ''),
                    ('c', '(14) 3333-4444', 'novo', '');
                INSERT INTO mensagens (id, place_id, autor, texto) VALUES
                    (2, 'a', 'eu', 'Primeira'), (5, 'a', 'eu', 'Segunda');
            """)

    def test_migra_banco_antigo(self):
        self.banco_antigo()
        with closing(app.conectar()) as con:
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertEqual(con.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertEqual(con.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
            self.assertEqual(con.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual([tuple(r) for r in con.execute(
                "SELECT place_id, destinatario FROM leads ORDER BY place_id")],
                [("a", "5514999990000"), ("b", "5514999990000"), ("c", "")])
            self.assertEqual([tuple(r) for r in con.execute(
                "SELECT telefone, primeira_abordagem_em, contato, audio FROM destinatarios")],
                [("5514999990000", "2026-12-01", "desconhecida", "nao_pedido")])
            self.assertEqual([tuple(r) for r in con.execute(
                "SELECT id, texto, origem, situacao FROM mensagens ORDER BY id")],
                [(2, "Primeira", "legado", "nao_confirmada"), (5, "Segunda", "legado", "nao_confirmada")])

    def test_migracao_roda_uma_vez(self):
        self.banco_antigo()
        for _ in range(3):
            with closing(app.conectar()) as con:
                self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], 1)
                self.assertEqual(con.execute("SELECT COUNT(*) FROM destinatarios").fetchone()[0], 1)

    def test_migracao_reverte_se_normalizacao_falhar(self):
        self.banco_antigo()
        with mock.patch.object(app, "whatsapp", side_effect=ValueError("normalização")):
            with self.assertRaisesRegex(ValueError, "normalização"):
                app.conectar()
        with closing(sqlite3.connect(app.DB)) as con:
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], 0)
            self.assertIsNone(con.execute("SELECT name FROM sqlite_master WHERE name='destinatarios'").fetchone())
            self.assertEqual(con.execute("SELECT COUNT(*) FROM mensagens").fetchone()[0], 2)
        with closing(app.conectar()) as con:
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], 1)

    def test_config_padrao_e_salvar(self):
        with closing(app.conectar()) as con:
            self.assertEqual(prospeccao.ler_config(con), prospeccao.CONFIG_PADRAO)
            esperado = prospeccao.CONFIG_PADRAO | {"limite_global": 10, "abrir_em": "web"}
            self.assertEqual(prospeccao.salvar_config(con, {"limite_global": 10, "chave_estranha": 1,
                                                          "abrir_em": "web"}), esperado)
            for invalido in (0, 501, True, 1.5, "10"):
                with self.subTest(invalido=invalido), self.assertRaises(ValueError):
                    prospeccao.salvar_config(con, {"limite_global": invalido})
            with self.assertRaises(ValueError):
                prospeccao.salvar_config(con, {"limite_global": 20, "abrir_em": "outro"})
            self.assertIsNone(con.execute("SELECT valor FROM config WHERE chave='chave_estranha'").fetchone())
        with closing(app.conectar()) as con:
            self.assertEqual(prospeccao.ler_config(con), esperado)


class TesteHTTP(BancoTemporario):
    def setUp(self):
        super().setUp()
        with closing(app.conectar()) as con, con:
            con.execute("INSERT INTO leads (place_id) VALUES ('p1')")
        servidor = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        self.porta = servidor.server_port
        self.addCleanup(servidor.server_close)
        thread = threading.Thread(target=servidor.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(servidor.shutdown)

    def pedir(self, metodo, caminho, corpo=None, **cabecalhos):
        with closing(http.client.HTTPConnection("127.0.0.1", self.porta, timeout=5)) as cliente:
            cliente.request(metodo, caminho, body=corpo, headers=cabecalhos)
            resposta = cliente.getresponse()
            return resposta.status, resposta.getheader("Content-Type"), resposta.read()

    def pedir_json(self, metodo, caminho, corpo=None, **cabecalhos):
        if isinstance(corpo, dict):
            corpo = json.dumps(corpo, ensure_ascii=False).encode("utf-8")
        status, _, dados = self.pedir(metodo, caminho, corpo, **cabecalhos)
        return status, json.loads(dados)

    def test_json_grande_e_invalido(self):
        rota = "/api/leads/p1"
        status, corpo = self.pedir_json("POST", rota, b"", **{"Content-Length": "1048577"})
        self.assertEqual((status, corpo["codigo"]), (413, "grande_demais"))
        for invalido in (b"{x", b"[]", b"{\xff}"):
            with self.subTest(corpo=invalido):
                status, corpo = self.pedir_json("POST", rota, invalido)
                self.assertEqual((status, corpo["codigo"]), (400, "json_invalido"))

    def test_lead_inexistente_404(self):
        status, corpo = self.pedir_json("POST", "/api/leads/nao-existe", {
            "status": "vendido", "mensagens": [{"autor": "eu", "texto": "Não pode ficar órfã"}],
        })
        self.assertEqual((status, corpo["codigo"]), (404, "lead_inexistente"))
        with closing(app.conectar()) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM mensagens").fetchone()[0], 0)

    def test_static_lista_fixa(self):
        pasta = self.pasta / "static"
        pasta.mkdir()
        (pasta / "prospeccao.js").write_bytes(b"// teste")
        with mock.patch.object(app, "PASTA", self.pasta):
            self.assertEqual(self.pedir("GET", "/static/prospeccao.js"),
                             (200, "text/javascript; charset=utf-8", b"// teste"))
            for rota in ("/static/../app.py", "/static/%2e%2e/app.py", "/static/x.js", "/static/prospeccao.css"):
                with self.subTest(rota=rota):
                    self.assertEqual(self.pedir_json("GET", rota)[0], 404)

    def test_status_grava_evento(self):
        for _ in range(2):
            self.assertEqual(self.pedir_json("POST", "/api/leads/p1", {"status": "respondeu"}), (200, {"ok": True}))
        with closing(app.conectar()) as con:
            eventos = con.execute("SELECT tipo, place_id, detalhe FROM eventos").fetchall()
        self.assertEqual(len(eventos), 1)
        self.assertEqual(tuple(eventos[0])[:2], ("status", "p1"))
        self.assertEqual(json.loads(eventos[0]["detalhe"]), {"de": "novo", "para": "respondeu"})

    def test_config_rotas(self):
        rota = "/api/config"
        self.assertEqual(self.pedir_json("GET", rota), (200, prospeccao.CONFIG_PADRAO))
        status, corpo = self.pedir_json("POST", rota, {"limite_global": 0})
        self.assertEqual((status, corpo["codigo"]), (400, "config_invalida"))
        esperado = prospeccao.CONFIG_PADRAO | {"limite_global": 10}
        self.assertEqual(self.pedir_json("POST", rota, {"limite_global": 10}), (200, esperado))
        self.assertEqual(self.pedir_json("GET", rota), (200, esperado))
        status, corpo = self.pedir_json("POST", rota, {"limite_global": 20}, Origin="https://outro.example")
        self.assertEqual((status, corpo["codigo"]), (403, "acesso_bloqueado"))

    def test_erro_interno_sem_detalhes(self):
        with mock.patch.object(prospeccao, "ler_config", side_effect=RuntimeError("detalhe privado")):
            status, corpo = self.pedir_json("GET", "/api/config")
        self.assertEqual((status, corpo["codigo"]), (500, "interno"))
        self.assertNotIn("detalhe privado", corpo["erro"])
