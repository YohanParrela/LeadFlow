import http.client
import io
import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from leadflow import config, db, migracoes, prospeccao, relogio
from leadflow.http.painel import Handler
from leadflow.ia import cliente as ia_cliente
from leadflow.leads import classificacao, repositorio
from leadflow.prospeccao import campanhas as mod_campanhas
from leadflow.prospeccao import config as cfg_prosp


class BancoTemporario(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = Path(pasta.name)
        banco = mock.patch.object(config, "DB", self.pasta / "t.db")
        banco.start()
        self.addCleanup(banco.stop)


class TesteMoverDadosDaRaiz(unittest.TestCase):
    def setUp(self):
        self.raiz = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.dados = self.raiz / "dados"
        self.enterContext(mock.patch.object(config, "PASTA", self.raiz))
        self.enterContext(mock.patch.object(config, "DADOS", self.dados))
        self.enterContext(mock.patch("builtins.print"))

    def test_move_banco_audios_e_backups_para_dados(self):
        (self.raiz / "leads.db").write_bytes(b"banco")
        (self.raiz / "audios").mkdir()
        (self.raiz / "audios" / "a.ogg").write_bytes(b"OggS")
        (self.raiz / "backups").mkdir()
        db.mover_dados_da_raiz()
        self.assertEqual((self.dados / "leads.db").read_bytes(), b"banco")
        self.assertTrue((self.dados / "audios" / "a.ogg").is_file())
        self.assertTrue((self.dados / "backups").is_dir())
        self.assertFalse((self.raiz / "leads.db").exists())

    def test_nao_sobrescreve_quando_dados_ja_existe(self):
        (self.raiz / "leads.db").write_bytes(b"antigo")
        self.dados.mkdir()
        (self.dados / "leads.db").write_bytes(b"novo")
        db.mover_dados_da_raiz()
        self.assertEqual((self.raiz / "leads.db").read_bytes(), b"antigo")
        self.assertEqual((self.dados / "leads.db").read_bytes(), b"novo")

    def test_sem_dados_antigos_nao_cria_pasta(self):
        db.mover_dados_da_raiz()
        self.assertFalse(self.dados.exists())


class TesteBackup(BancoTemporario):
    def setUp(self):
        super().setUp()
        hoje = mock.patch.object(db, "date")
        hoje.start().today.return_value = date(2026, 12, 7)
        self.addCleanup(hoje.stop)
        self.backups = self.pasta / "backups"
        self.destino = self.backups / "leads.db.2026-12-07"
        with closing(db.conectar()) as con, con:
            con.execute("INSERT INTO leads (place_id) VALUES ('a')")

    def test_backup_diario_recupera_arquivo_incompleto(self):
        self.backups.mkdir()
        arquivo_sem_tabelas = self.pasta / "sem-tabelas.db"
        with closing(sqlite3.connect(arquivo_sem_tabelas)) as incompleto:
            incompleto.execute(f"PRAGMA user_version={migracoes.VERSAO_BANCO}")
        sem_tabelas = arquivo_sem_tabelas.read_bytes()
        for conteudo in (b"", b"SQLite format 3\x00", sem_tabelas):
            with self.subTest(bytes=len(conteudo)):
                self.destino.write_bytes(conteudo)
                if not conteudo:
                    for sufixo in ("-wal", "-shm", "-journal"):
                        self.destino.with_name(self.destino.name + sufixo).write_bytes(b"resto")
                db.fazer_backup()
                self.assertFalse(self.destino.read_bytes() == conteudo, "backup inválido reaproveitado")
                with closing(sqlite3.connect(self.destino)) as copia:
                    self.assertEqual(
                        copia.execute("SELECT place_id FROM leads").fetchall(), [("a",)])
        self.assertEqual(list(self.backups.iterdir()), [self.destino])

    def test_falha_durante_backup_diario_remove_temporarios_e_permite_tentar_de_novo(self):
        publicado_durante_copia = []
        teste = self

        class ConexaoComFalha(sqlite3.Connection):
            def backup(self, copia):
                teste.addCleanup(copia.close)
                copia.execute("CREATE TABLE parcial (id INTEGER)")
                publicado_durante_copia.append(teste.destino.exists())
                raise sqlite3.OperationalError("disco cheio")

        with closing(sqlite3.connect(config.DB, factory=ConexaoComFalha)) as origem:
            with mock.patch.object(db, "conectar", return_value=origem):
                with self.assertRaisesRegex(sqlite3.OperationalError, "disco cheio"):
                    db.fazer_backup()
            self.assertEqual(publicado_durante_copia, [False])
            self.assertEqual(list(self.backups.iterdir()), [])
            with self.assertRaises(sqlite3.ProgrammingError):
                origem.execute("SELECT 1")

        db.fazer_backup()
        with closing(sqlite3.connect(self.destino)) as copia:
            self.assertEqual(copia.execute("SELECT place_id FROM leads").fetchall(), [("a",)])

    def test_backup_diario_copia_wal_e_preserva_copia_valida_do_dia(self):
        with closing(db.conectar()) as origem:
            with origem:
                origem.execute("INSERT INTO leads (place_id) VALUES ('b')")
            self.assertTrue(config.DB.with_suffix(".db-wal").exists())
            db.fazer_backup()
            with origem:
                origem.execute("INSERT INTO leads (place_id) VALUES ('c')")
            db.fazer_backup()
        self.assertEqual(list(self.backups.iterdir()), [self.destino])
        with closing(sqlite3.connect(self.destino)) as copia:
            self.assertEqual(copia.execute("PRAGMA journal_mode").fetchone()[0], "delete")
            self.assertEqual(copia.execute("PRAGMA quick_check").fetchall(), [("ok",)])
            self.assertEqual(
                copia.execute("SELECT place_id FROM leads ORDER BY place_id").fetchall(), [("a",), ("b",)])

    def test_backup_diario_concorrente_publica_uma_copia(self):
        self.backups.mkdir()
        self.destino.write_bytes(b"incompleto")
        trabalhadores = 8
        inicio = threading.Barrier(trabalhadores, timeout=5)
        copias = []

        class ConexaoComRegistro(sqlite3.Connection):
            def backup(self, copia):
                super().backup(copia)
                copias.append(copia)

        def conectar():
            return sqlite3.connect(config.DB, factory=ConexaoComRegistro)

        def fazer_backup():
            inicio.wait()
            db.fazer_backup()

        with mock.patch.object(db, "conectar", side_effect=conectar):
            with ThreadPoolExecutor(max_workers=trabalhadores) as executor:
                for futuro in [executor.submit(fazer_backup) for _ in range(trabalhadores)]:
                    futuro.result(timeout=10)
        self.assertEqual(len(copias), 1)
        self.assertEqual(list(self.backups.iterdir()), [self.destino])
        with closing(sqlite3.connect(self.destino)) as copia:
            self.assertEqual(copia.execute("SELECT place_id FROM leads").fetchall(), [("a",)])


class TesteMigracao(BancoTemporario):
    def banco_antigo(self):
        with closing(sqlite3.connect(config.DB)) as con, con:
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

    def test_banco_antigo_migra_direto_para_v2(self):
        self.banco_antigo()
        with closing(db.conectar()) as con:
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], migracoes.VERSAO_BANCO)
            self.assertEqual(con.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertEqual(con.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
            self.assertEqual(con.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual([tuple(r) for r in con.execute(
                "SELECT place_id, destinatario FROM leads ORDER BY place_id")],
                [("a", "5514999990000"), ("b", "5514999990000"), ("c", "551433334444")])
            self.assertEqual([tuple(r) for r in con.execute(
                "SELECT telefone, primeira_abordagem_em, contato, audio FROM destinatarios ORDER BY telefone DESC")],
                [("5514999990000", "2026-12-01", "desconhecida", "nao_pedido"),
                 ("551433334444", None, "desconhecida", "nao_pedido")])
            self.assertEqual([tuple(r) for r in con.execute(
                "SELECT id, texto, origem, situacao FROM mensagens ORDER BY id")],
                [(2, "Primeira", "legado", "nao_confirmada"), (5, "Segunda", "legado", "nao_confirmada")])

    def test_migra_v1_para_v2(self):
        with mock.patch.object(migracoes, "VERSAO_BANCO", 1):
            with closing(db.conectar()) as con, con:
                con.execute("INSERT INTO leads (place_id) VALUES ('a')")
                con.execute("""
                    INSERT INTO modelos (id, nome, etapa, texto, criado_em, atualizado_em)
                    VALUES (1, 'Modelo', 'abordagem', 'Oi', '', '')
                """)
                con.execute("""
                    INSERT INTO campanhas (id, nome, modelo_id, criada_em, atualizada_em)
                    VALUES (2, 'Campanha', 1, '', '')
                """)
                con.execute("""
                    INSERT INTO fila (id, campanha_id, place_id, destinatario, ordem, estado, chave, aberto_em)
                    VALUES (3, 2, 'a', '5514999990000', 42, 'aberto', 'chave-v1', '2026-12-03 10:00:00')
                """)
        with closing(db.conectar()) as con, con:
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], migracoes.VERSAO_BANCO)
            self.assertEqual(tuple(con.execute("SELECT modo, pausa_motivo FROM campanhas").fetchone()),
                             ("manual", ""))
            self.assertEqual(tuple(con.execute("""
                SELECT id, campanha_id, place_id, ordem, estado, chave, aberto_em, automatico, texto FROM fila
            """).fetchone()), (3, 2, "a", 42, "aberto", "chave-v1", "2026-12-03 10:00:00", 0, None))
            con.execute("UPDATE fila SET estado='incerto'")
            self.assertEqual(list(con.execute("PRAGMA foreign_key_check")), [])
            self.assertIsNotNone(con.execute("""
                SELECT name FROM sqlite_master WHERE name='idx_fila_campanha_estado'
            """).fetchone())
            con.execute("INSERT INTO mensagens (id_externo) VALUES (NULL), (NULL), ('msg-1')")
            with self.assertRaises(sqlite3.IntegrityError):
                con.execute("INSERT INTO mensagens (id_externo) VALUES ('msg-1')")
        with closing(sqlite3.connect(self.pasta / "backups" / f"leads.db.antes-v{migracoes.VERSAO_BANCO}")) as copia:
            self.assertEqual(copia.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertEqual(copia.execute("SELECT id, estado, chave FROM fila").fetchone(), (3, "aberto", "chave-v1"))

    def test_migracao_v3_cria_decisao_e_solta_tem_site(self):
        with mock.patch.object(migracoes, "VERSAO_BANCO", 2):
            with closing(db.conectar()) as con, con:
                con.execute("INSERT INTO leads (place_id, tipo) VALUES ('a', 'site_ruim')")
                con.execute("""
                    INSERT INTO modelos (id, nome, etapa, texto, criado_em, atualizado_em)
                    VALUES (1, 'Modelo', 'abordagem', 'Oi', '', '')
                """)
                con.execute("""
                    INSERT INTO campanhas (id, nome, modelo_id, criada_em, atualizada_em, modo)
                    VALUES (2, 'Campanha', 1, '', '', 'automatico')
                """)
                con.execute("""
                    INSERT INTO fila (id, campanha_id, place_id, destinatario, ordem, estado, motivo, finalizado_em)
                    VALUES (3, 2, 'a', '5514999990000', 42, 'bloqueado', 'tem_site', '2026-12-04 10:00:00')
                """)
        with closing(db.conectar()) as con:
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], migracoes.VERSAO_BANCO)
            self.assertEqual(con.execute("SELECT site_decisao FROM leads").fetchone()[0], "")
            self.assertEqual(tuple(con.execute("SELECT estado, motivo, finalizado_em FROM fila").fetchone()),
                             ("pendente", "", None))

    def test_config_do_chip_valida(self):
        with closing(db.conectar()) as con:
            self.assertEqual(prospeccao.ler_config(con)["auto_janelas"], "09:00-12:00,14:00-17:00")
            for invalido in (
                {"auto_intervalo_min": 9, "auto_intervalo_max": 8},
                {"auto_intervalo_min": True},
                {"auto_intervalo_max": 121},
                {"auto_janelas": "9h-12h"},
                {"auto_janelas": "12:00-12:00"},
                {"auto_janelas": "23:59-24:00"},
                {"auto_dias": "segunda"},
                {"auto_dias": "7-1"},
                {"auto_limite_diario": 0},
                {"pausar_ao_desconectar": "sim"},
            ):
                with self.subTest(invalido=invalido), self.assertRaises(ValueError):
                    prospeccao.salvar_config(con, invalido)
            dados = {"auto_dias": "1,3,7", "auto_janelas": "10:00-11:00,15:30-17:00",
                     "auto_intervalo_min": 9, "auto_intervalo_max": 12,
                     "auto_limite_diario": 500, "pausar_ao_desconectar": False}
            prospeccao.salvar_config(con, dados)
            for parcial in ({"auto_intervalo_min": 13}, {"auto_intervalo_max": 8}):
                with self.subTest(parcial=parcial), self.assertRaises(ValueError):
                    prospeccao.salvar_config(con, parcial)
        with closing(db.conectar()) as con:
            cfg = prospeccao.ler_config(con)
            self.assertEqual({chave: cfg[chave] for chave in dados}, dados)

    def test_migracao_roda_uma_vez(self):
        self.banco_antigo()
        for _ in range(3):
            with closing(db.conectar()) as con:
                self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], migracoes.VERSAO_BANCO)
                self.assertEqual(con.execute("SELECT COUNT(*) FROM destinatarios").fetchone()[0], 2)

    def test_migracao_v8_preserva_mensagens_e_modelos_legados(self):
        with mock.patch.object(migracoes, "VERSAO_BANCO", 7), closing(db.conectar()) as con, con:
            con.execute("INSERT INTO leads (place_id, proximo_contato) VALUES ('a', '2026-12-15')")
            con.execute("""
                INSERT INTO mensagens (place_id, autor, situacao, texto) VALUES ('a', 'eu', 'enviada', 'Original')
            """)
            con.execute("""
                INSERT INTO modelos (nome, etapa, texto, dias_retorno, criado_em, atualizado_em)
                VALUES ('Antigo', 'retorno', 'Retorno antigo', 7, '', '')
            """)
        with mock.patch.object(migracoes, "VERSAO_BANCO", 8), closing(db.conectar()) as con:
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], 8)
            self.assertEqual(tuple(con.execute("SELECT texto, contexto_followup FROM mensagens").fetchone()),
                             ("Original", None))
            self.assertEqual(tuple(con.execute("SELECT dias_retorno, contexto_retorno FROM modelos").fetchone()),
                             (7, None))
            self.assertEqual(con.execute("SELECT proximo_contato FROM leads").fetchone()[0], "2026-12-15")
            self.assertFalse(con.execute("PRAGMA foreign_key_check").fetchall())
        with closing(sqlite3.connect(self.pasta / "backups" / "leads.db.antes-v8")) as copia:
            self.assertEqual(copia.execute("PRAGMA user_version").fetchone()[0], 7)

    def test_migracao_v9_guarda_o_passo_dos_followups_ja_reservados(self):
        with mock.patch.object(migracoes, "VERSAO_BANCO", 8), closing(db.conectar()) as con, con:
            con.execute("INSERT INTO leads (place_id, destinatario) VALUES ('a', '5511999990000')")
            origem = con.execute("""
                INSERT INTO mensagens (place_id, autor, situacao, texto, destinatario, contexto_followup)
                VALUES ('a', 'eu', 'enviada', 'Proposta', '5511999990000', 'proposta')
            """).lastrowid
            con.execute("""
                INSERT INTO fila (place_id, destinatario, ordem, estado, tipo, automatico, followup_origem_id)
                VALUES ('a', '5511999990000', 0, 'enviado', 'followup', 1, ?)
            """, (origem,))
            con.execute("""
                INSERT INTO modelos (nome, etapa, texto, contexto_retorno, criado_em, atualizado_em)
                VALUES ('Proposta', 'retorno', 'Viu a proposta?', 'proposta', '', '')
            """)
        with mock.patch.object(migracoes, "VERSAO_BANCO", 9), closing(db.conectar()) as con:
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], 9)
            self.assertEqual(con.execute("SELECT dias_retorno FROM fila").fetchone()[0], 3)
            self.assertIsNone(con.execute("SELECT dias_situacao FROM modelos").fetchone()[0])
            with self.assertRaises(sqlite3.IntegrityError), con:
                con.execute("""
                    INSERT INTO fila (place_id, destinatario, ordem, estado, tipo, automatico,
                                      followup_origem_id, dias_retorno)
                    VALUES ('a', '5511999990000', 0, 'aberto', 'followup', 1, ?, 3)
                """, (origem,))
            with self.assertRaises(sqlite3.IntegrityError), con:
                con.execute("UPDATE modelos SET contexto_retorno=NULL, dias_situacao=7")
        self.assertTrue((self.pasta / "backups" / "leads.db.antes-v9").exists())

    def test_backup_antes_da_migracao_inclui_wal_e_nao_sobrescreve(self):
        self.banco_antigo()
        destino = self.pasta / "backups" / f"leads.db.antes-v{migracoes.VERSAO_BANCO}"
        with closing(sqlite3.connect(config.DB)) as antiga:
            antiga.execute("PRAGMA journal_mode=WAL")
            with antiga:
                antiga.execute("UPDATE leads SET nome='Antes' WHERE place_id='a'")
            self.assertTrue(config.DB.with_suffix(".db-wal").exists())
            with mock.patch.object(migracoes, "migrar", side_effect=ValueError("migração interrompida")):
                with self.assertRaisesRegex(ValueError, "migração interrompida"):
                    db.conectar()
            self.assertTrue(destino.is_file())
            with antiga:
                antiga.execute("UPDATE leads SET nome='Depois' WHERE place_id='a'")
            with closing(db.conectar()) as con:
                self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], migracoes.VERSAO_BANCO)
                self.assertEqual(con.execute("SELECT nome FROM leads WHERE place_id='a'").fetchone()[0], "Depois")
        with closing(sqlite3.connect(destino)) as copia:
            self.assertEqual(copia.execute("PRAGMA user_version").fetchone()[0], 0)
            self.assertEqual(copia.execute("SELECT nome FROM leads WHERE place_id='a'").fetchone()[0], "Antes")
            self.assertIsNone(copia.execute("SELECT name FROM sqlite_master WHERE name='buscas'").fetchone())
        db.fazer_backup(manter=1)
        self.assertTrue(destino.is_file())

    def test_banco_novo_e_versao_atual_nao_geram_backup_de_migracao(self):
        for _ in range(2):
            with closing(db.conectar()):
                self.assertFalse((self.pasta / "backups").exists())

    def test_migracao_reverte_se_normalizacao_falhar(self):
        self.banco_antigo()
        with mock.patch.object(classificacao, "whatsapp", side_effect=ValueError("normalização")):
            with self.assertRaisesRegex(ValueError, "normalização"):
                db.conectar()
        with closing(sqlite3.connect(config.DB)) as con:
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], 0)
            self.assertIsNone(con.execute("SELECT name FROM sqlite_master WHERE name='destinatarios'").fetchone())
            self.assertEqual(con.execute("SELECT COUNT(*) FROM mensagens").fetchone()[0], 2)
        with closing(db.conectar()) as con:
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], migracoes.VERSAO_BANCO)

    def test_config_padrao_e_salvar(self):
        with closing(db.conectar()) as con:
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
        with closing(db.conectar()) as con:
            self.assertEqual(prospeccao.ler_config(con), esperado)


class TesteHTTP(BancoTemporario):
    def setUp(self):
        super().setUp()
        with closing(db.conectar()) as con, con:
            con.execute("INSERT INTO leads (place_id) VALUES ('p1')")
        servidor = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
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
        with closing(db.conectar()) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM mensagens").fetchone()[0], 0)

    def test_static_lista_fixa(self):
        pasta = self.pasta / "static" / "js"
        pasta.mkdir(parents=True)
        (pasta / "core.js").write_bytes(b"// teste")
        with mock.patch.object(config, "PASTA", self.pasta):
            self.assertEqual(self.pedir("GET", "/static/js/core.js"),
                             (200, "text/javascript; charset=utf-8", b"// teste"))
            for rota in ("/static/../app.py", "/static/%2e%2e/app.py", "/static/x.js", "/static/css/prospeccao.css"):
                with self.subTest(rota=rota):
                    self.assertEqual(self.pedir_json("GET", rota)[0], 404)

    def test_status_grava_evento(self):
        for _ in range(2):
            self.assertEqual(self.pedir_json("POST", "/api/leads/p1", {"status": "respondeu"}), (200, {"ok": True}))
        with closing(db.conectar()) as con:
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
        with mock.patch.object(cfg_prosp, "ler_config", side_effect=RuntimeError("detalhe privado")):
            status, corpo = self.pedir_json("GET", "/api/config")
        self.assertEqual((status, corpo["codigo"]), (500, "interno"))
        self.assertNotIn("detalhe privado", corpo["erro"])

    def test_ia_erros_da_river(self):
        corpo_river = io.BytesIO(b"detalhe privado da River")
        recusou = urllib.error.HTTPError(ia_cliente.IA_URL, 401, "detalhe privado", None, corpo_river)
        sem_resposta = {"codigo": "ia_sem_resposta", "erro": "A IA não respondeu. Tente de novo."}
        casos = (
            (recusou, {"codigo": "ia_recusou",
                       "erro": "A IA recusou o pedido (erro 401). Confira a chave RIVER_API_KEY e o saldo."}),
            (urllib.error.URLError("detalhe privado"), sem_resposta),
            (TimeoutError("detalhe privado"), sem_resposta),
        )
        for falha, esperado in casos:
            with self.subTest(falha=type(falha).__name__), mock.patch.object(config, "chave", return_value="teste"), \
                    mock.patch.object(ia_cliente.urllib.request, "urlopen", side_effect=falha):
                self.assertEqual(self.pedir_json("POST", "/api/ia", {"place_id": "p1", "acao": "mensagem"}),
                                 (502, esperado))
        self.assertTrue(corpo_river.closed)

    def test_ia_formato_invalido_do_exemplo(self):
        esperado = {"codigo": "ia_formato",
                    "erro": "a IA não devolveu os textos do exemplo no formato esperado. Tente de novo."}
        for resposta in ("sem JSON", '{"cartoes": null}', '{"detalhe privado": }'):
            with self.subTest(resposta=resposta), mock.patch.object(config, "chave", return_value="teste"), \
                    mock.patch.object(ia_cliente, "perguntar_ia", return_value=resposta):
                self.assertEqual(self.pedir_json("POST", "/api/ia", {"place_id": "p1", "acao": "exemplo"}),
                                 (502, esperado))

    def test_csv_exporta_todos_os_leads_filtrados(self):
        with closing(db.conectar()) as con, con:
            con.executemany("INSERT INTO leads (place_id, segmento) VALUES (?, 'Padaria')",
                            ((str(i),) for i in range(2001)))
            con.execute("INSERT INTO leads (place_id, segmento) VALUES ('outro', 'Barbearia')")
        status, _, resposta = self.pedir("GET", "/api/export.csv?segmento=Padaria")
        self.assertEqual(status, 200)
        self.assertEqual(len(resposta.decode("utf-8-sig").splitlines()), 2002)

    def test_rotas_modelos(self):
        rota = "/api/modelos"
        dados = {"nome": " Mensagem fixa ", "etapa": "abordagem", "texto": "Olá, {empresa}!"}
        self.assertEqual(self.pedir_json("POST", rota, dados | {"texto": "{xyz}"})[1]["codigo"], "modelo_invalido")
        status, corpo = self.pedir_json("POST", rota, dados)
        self.assertEqual(status, 200)
        modelo_id = corpo["id"]
        self.assertEqual(self.pedir_json("POST", rota, dados | {"nome": "Mensagem fixa"})[0], 409)
        self.assertEqual(self.pedir_json("GET", rota + "?etapa=abordagem"), (200, [{
            "id": modelo_id, "nome": "Mensagem fixa", "etapa": "abordagem", "texto": "Olá, {empresa}!",
            "arquivado": 0, "dias_retorno": None, "usos": 0, "respostas": 0,
        }]))
        self.assertEqual(self.pedir_json("POST", f"{rota}/{modelo_id}", {"etapa": "retorno", "texto": "Tudo bem?"}),
                         (200, {"ok": True}))
        self.assertEqual(self.pedir_json("GET", rota + "?etapa=abordagem"), (200, []))
        self.assertEqual(self.pedir_json("POST", f"{rota}/{modelo_id}", {"arquivado": True}), (200, {"ok": True}))
        self.assertEqual(self.pedir_json("GET", rota), (200, []))
        self.assertEqual(self.pedir_json("GET", rota + "?arquivados=1")[1][0]["texto"], "Tudo bem?")
        self.assertEqual(self.pedir_json("POST", rota, dados)[0], 200)
        self.assertEqual(self.pedir_json("POST", f"{rota}/{modelo_id}", {"arquivado": False})[0], 409)
        self.assertEqual(self.pedir_json("POST", f"{rota}/9999", {"nome": "Outro"})[0], 404)

    def test_campanhas_validam_modelo_audio_e_limite(self):
        rota = "/api/campanhas"
        with closing(db.conectar()) as con:
            retorno = prospeccao.criar_modelo(con, "Retorno", "retorno", "Olá")
            modelo = prospeccao.criar_modelo(con, "Primeira", "abordagem", "Olá")
            with con:
                audio = con.execute("""
                    INSERT INTO audios (nome, arquivo, formato, bytes, sha256, criado_em)
                    VALUES ('Apresentação', 'a.ogg', 'ogg', 1, 'teste', '2026-12-01')
                """).lastrowid
        dados = {"nome": "Campanha", "modelo_id": modelo, "filtros": {"uf": "SP"}, "limite_diario": 5}
        for invalido in ({"modelo_id": retorno}, {"audio_id": 999}, {"limite_diario": True},
                         {"limite_diario": 501}, {"filtros": []}):
            with self.subTest(invalido=invalido):
                self.assertEqual(self.pedir_json("POST", rota, dados | invalido)[0], 400)
        self.assertEqual(self.pedir_json("POST", rota + "/previa", {"filtros": {"uf": "SP"}})[1]["entram"], 0)
        status, resposta = self.pedir_json("POST", rota, dados | {"audio_id": audio})
        self.assertEqual((status, resposta["entram"]), (200, 0))
        campanha, = self.pedir_json("GET", rota)[1]
        self.assertEqual((campanha["modelo"], campanha["audio"], campanha["hoje"], campanha["pendentes"]),
                         ("Primeira", "Apresentação", 0, 0))
        self.assertEqual(self.pedir_json("POST", f'{rota}/{resposta["id"]}', {"estado": "pausada"}),
                         (200, {"ok": True}))
        self.assertEqual(self.pedir_json("POST", f'{rota}/{resposta["id"]}/atualizar-fila'), (200, {"adicionados": 0}))
        self.assertEqual(self.pedir_json("POST", f"{rota}/99999", {"estado": "pausada"})[0], 404)

    def test_rotas_da_fila(self):
        with closing(db.conectar()) as con:
            modelo = prospeccao.criar_modelo(con, "Abordagem", "abordagem", "Oi, {empresa}!")
            with con:
                con.execute("UPDATE leads SET nome='Studio', telefone='5514999990001', destinatario='5514999990001'")
        _, campanha = self.pedir_json("POST", "/api/campanhas", {
            "nome": "Campanha", "modelo_id": modelo, "filtros": {}, "limite_diario": 5,
        })
        rota = f'/api/campanhas/{campanha["id"]}/proximo'
        status, dados = self.pedir_json("GET", rota)
        self.assertEqual((status, dados["texto"], dados["item"]["estado"]), (200, "Oi, Studio!", "pendente"))
        item = f'/api/fila/{dados["item"]["id"]}'
        texto = "Oi, Studio!\n"
        self.assertEqual(self.pedir_json("POST", item + "/abrir", {"texto": " "})[0], 400)
        status, aberta = self.pedir_json("POST", item + "/abrir", {"texto": texto})
        self.assertEqual(status, 200)
        self.assertEqual(self.pedir_json("POST", item + "/desistir"), (200, {"ok": True}))
        status, reaberta = self.pedir_json("POST", item + "/abrir", {"texto": texto})
        self.assertEqual(status, 200)
        self.assertNotEqual(aberta["chave"], reaberta["chave"])
        status, conflito = self.pedir_json("POST", item + "/confirmar", aberta | {"texto": texto})
        self.assertEqual((status, conflito["codigo"]), (409, "chave"))

        def confirmar():
            return self.pedir_json("POST", item + "/confirmar", reaberta | {"texto": texto})

        with ThreadPoolExecutor(max_workers=2) as executor:
            primeira = executor.submit(confirmar)
            segunda = executor.submit(confirmar)
            self.assertEqual(primeira.result(), segunda.result())
            status, confirmada = primeira.result()
        self.assertEqual((status, confirmada["ok"]), (200, True))
        with closing(db.conectar()) as con:
            self.assertEqual(len(repositorio.mensagens_do_lead(con, "p1")), 1)
        self.assertEqual(self.pedir_json("GET", rota), (200, {"fim": True, "motivo": "vazia"}))
        status, conflito = self.pedir_json("POST", item + "/abrir", {"texto": texto})
        self.assertEqual((status, conflito["codigo"]), (409, "item_finalizado"))
        self.assertEqual(self.pedir_json("POST", item + "/pular", {"motivo": "numero_errado"})[0], 409)
        self.assertEqual(self.pedir_json("POST", "/api/fila/999999999999999999999/abrir", {"texto": texto})[0], 404)

    def test_rotas_desfazer_envio(self):
        with closing(db.conectar()) as con:
            modelo = prospeccao.criar_modelo(con, "Abordagem", "abordagem", "Oi, {empresa}!")
            with con:
                con.execute("UPDATE leads SET nome='Studio', telefone='5514999990001', destinatario='5514999990001'")
        _, campanha = self.pedir_json("POST", "/api/campanhas", {
            "nome": "Campanha", "modelo_id": modelo, "filtros": {}, "limite_diario": 5,
        })
        _, dados = self.pedir_json("GET", f'/api/campanhas/{campanha["id"]}/proximo')
        item = f'/api/fila/{dados["item"]["id"]}'
        _, aberta = self.pedir_json("POST", item + "/abrir", {"texto": "Oi"})
        self.assertEqual(self.pedir_json("POST", item + "/confirmar", aberta | {"texto": "Oi"})[0], 200)
        status, enviados = self.pedir_json("GET", f'/api/campanhas/{campanha["id"]}/enviados')
        self.assertEqual((status, [e["chave"] for e in enviados]), (200, [aberta["chave"]]))
        self.assertEqual(self.pedir_json("GET", "/api/campanhas/99/enviados")[0], 404)

        status, desfeito = self.pedir_json("POST", "/api/envios/desfazer", {"chave": aberta["chave"]})
        self.assertEqual((status, desfeito), (200, {"ok": True, "status": "novo", "voltou_para_fila": True}))
        status, erro = self.pedir_json("POST", "/api/envios/desfazer", {"chave": aberta["chave"]})
        self.assertEqual((status, erro["codigo"]), (404, "envio_inexistente"))
        self.assertEqual(self.pedir_json("POST", "/api/envios/desfazer", {})[0], 400)
        self.assertEqual(self.pedir_json("GET", f'/api/campanhas/{campanha["id"]}/enviados'), (200, []))

    def test_rotas_revisar_site(self):
        with closing(db.conectar()) as con:
            modelo = prospeccao.criar_modelo(con, "Abordagem", "abordagem", "Oi, {empresa}!")
            with con:
                con.execute("UPDATE leads SET tipo='site_ruim', telefone='5514999990001', destinatario='5514999990001'")
            pid = con.execute("SELECT place_id FROM leads").fetchone()[0]
        _, campanha = self.pedir_json("POST", "/api/campanhas", {
            "nome": "Auto", "modelo_id": modelo, "filtros": {}, "limite_diario": 5, "modo": "automatico",
        })
        revisar = f'/api/campanhas/{campanha["id"]}/revisar'
        status, lista = self.pedir_json("GET", revisar)
        self.assertEqual((status, [s["place_id"] for s in lista]), (200, [pid]))
        self.assertEqual(self.pedir_json("GET", "/api/campanhas/99/revisar")[0], 404)
        site = f"/api/leads/{pid}/site"
        self.assertEqual(self.pedir_json("POST", site, {"decisao": "talvez"})[1]["codigo"], "decisao_invalida")
        self.assertEqual(self.pedir_json("POST", "/api/leads/zzz/site", {"decisao": "mandar"})[0], 404)
        self.assertEqual(self.pedir_json("POST", site, {"decisao": "mandar"}), (200, {"ok": True}))
        self.assertEqual(self.pedir_json("GET", revisar), (200, []))
        self.assertEqual(self.pedir_json("POST", site, {"decisao": "mandar", "mensagem": "{x}"})[1]["codigo"], "decisao_invalida")
        self.assertEqual(self.pedir_json("POST", site, {"decisao": "mandar", "mensagem": "Oi, vi seu site"})[0], 200)
        with closing(db.conectar()) as con:
            self.assertEqual(con.execute("SELECT site_mensagem FROM leads").fetchone()[0], "Oi, vi seu site")

    def test_rota_excluir_campanha(self):
        with closing(db.conectar()) as con:
            modelo = prospeccao.criar_modelo(con, "Abordagem", "abordagem", "Oi!")
        _, campanha = self.pedir_json("POST", "/api/campanhas", {
            "nome": "Campanha", "modelo_id": modelo, "filtros": {}, "limite_diario": 5,
        })
        rota = f'/api/campanhas/{campanha["id"]}/excluir'
        self.assertEqual(self.pedir_json("POST", rota, {}), (200, {"ok": True}))
        self.assertEqual(self.pedir_json("POST", rota, {})[1]["codigo"], "campanha_inexistente")
        self.assertEqual(self.pedir_json("GET", "/api/campanhas"), (200, []))

    def test_abrir_varios_sem_confirmar_respeita_limite(self):
        with closing(db.conectar()) as con:
            modelo = prospeccao.criar_modelo(con, "Abordagem", "abordagem", "Oi")
            prospeccao.salvar_config(con, {"limite_global": 2})
            with con:
                con.execute("UPDATE leads SET destinatario='5514999990001' WHERE place_id='p1'")
                con.executemany("""
                    INSERT INTO leads (place_id, cidade, telefone, destinatario) VALUES (?, ?, ?, ?)
                """, [("p2", "Bauru", "5514999990002", "5514999990002"), ("p3", "Jaú", "5514999990003", "5514999990003")])
            prospeccao.confirmar_envio(con, "p1", "Oi", "envio-anterior")
            campanhas = [
                prospeccao.criar_campanha(con, cidade, modelo, None, {"cidade": cidade}, 5, repositorio.filtrar_leads)["id"]
                for cidade in ("Bauru", "Jaú")
            ]
            primeiro, segundo = [
                f"/api/fila/{r[0]}" for r in con.execute("SELECT id FROM fila ORDER BY campanha_id")
            ]
            self.assertEqual(prospeccao.abordagens_hoje(con), 1)

        texto = {"texto": "Oi"}
        status, aberta = self.pedir_json("POST", primeiro + "/abrir", texto)
        self.assertEqual(status, 200)
        status, conflito = self.pedir_json("POST", segundo + "/abrir", texto)
        self.assertEqual(status, 409)
        self.assertEqual(conflito["codigo"], "limite")
        self.assertEqual(self.pedir_json("POST", primeiro + "/abrir", texto), (200, aberta))
        self.assertEqual(self.pedir_json("GET", f"/api/campanhas/{campanhas[1]}/proximo"),
                         (200, {"fim": True, "motivo": "limite"}))
        self.assertEqual(self.pedir_json("POST", primeiro + "/confirmar", aberta | texto)[0], 200)
        with closing(db.conectar()) as con:
            self.assertEqual(prospeccao.abordagens_hoje(con), 2)

    def test_enviado_valida_dados_e_celular(self):
        rota = "/api/leads/p1/enviado"
        for chave in (None, 12345678, "curta", "a" * 65, "a b c d e", "ábcdefgh"):
            with self.subTest(chave=chave):
                status, corpo = self.pedir_json("POST", rota, {"chave": chave, "texto": "Olá"})
                self.assertEqual((status, corpo["codigo"]), (400, "chave"))
        status, corpo = self.pedir_json("POST", rota, {"chave": "chave-01", "texto": " "})
        self.assertEqual((status, corpo["codigo"]), (400, "texto_invalido"))
        status, corpo = self.pedir_json("POST", rota, {"chave": "chave-01", "texto": "Olá"})
        self.assertEqual((status, corpo["codigo"]), (409, "sem_celular"))
        status, corpo = self.pedir_json("POST", "/api/leads/ausente/enviado", {"chave": "chave-02", "texto": "Olá"})
        self.assertEqual((status, corpo["codigo"]), (404, "lead_inexistente"))

    def test_enviado_confirma_pela_rota(self):
        with closing(db.conectar()) as con, con:
            con.execute("UPDATE leads SET destinatario='5514999990000' WHERE place_id='p1'")
            con.execute("INSERT INTO destinatarios (telefone) VALUES ('5514999990000')")
        rota = "/api/leads/p1/enviado"
        pedido = {"chave": "chave-01", "texto": "  Olá!\n", "versao": "Curta"}
        with mock.patch.object(relogio, "agora", return_value=datetime(2026, 12, 2, 10)):
            for _ in range(2):
                self.assertEqual(self.pedir_json("POST", rota, pedido),
                                 (200, {"ok": True, "proximo_contato": "2026-12-05"}))
        with closing(db.conectar()) as con:
            mensagens = repositorio.mensagens_do_lead(con, "p1")
        self.assertEqual(len(mensagens), 1)
        self.assertEqual((mensagens[0]["texto"], mensagens[0]["versao"]), ("  Olá!\n", "Curta"))


class TesteModelos(BancoTemporario):
    def test_renderizar(self):
        lead = {"nome": "Barbearia X", "nota": 4.8, "segmento": "BARBEARIA", "avaliacoes": 0}
        self.assertEqual(prospeccao.renderizar("Oi {empresa}, {nota}", lead), ("Oi Barbearia X, 4,8", []))
        self.assertEqual(prospeccao.renderizar("{nome} ({segmento}, {avaliacoes})", lead),
                         ("Barbearia X (barbearia, 0)", []))
        self.assertEqual(prospeccao.renderizar("{nota} {cidade} {nota}", lead | {"nota": None}),
                         ("  ", ["nota", "cidade"]))

    def test_variavel_desconhecida_e_tamanho(self):
        with self.assertRaisesRegex(ValueError, r"\{xyz\}"):
            prospeccao.validar_modelo("Oi {xyz}")
        for texto in (" ", "a" * 4001, None):
            with self.subTest(texto=texto), self.assertRaises(ValueError):
                prospeccao.validar_modelo(texto)

    def test_metricas_contam_envios_e_destinatarios_que_responderam_depois(self):
        with closing(db.conectar()) as con:
            modelo = prospeccao.criar_modelo(con, "Abertura", "abordagem", "Olá")
            with con:
                con.executemany("INSERT INTO leads (place_id, destinatario) VALUES (?, ?)",
                                [("a", "5514999990001"), ("b", "5514999990001"), ("c", "5514999990002")])
                con.executemany(
                    "INSERT INTO mensagens (place_id, modelo_id, quando, situacao) VALUES (?, ?, ?, ?)",
                    [(pid, modelo, "2026-12-02", situacao)
                     for pid, situacao in (("a", "enviada"), ("b", "enviada"), ("c", "enviada"),
                                           ("c", "nao_confirmada"))],
                )
                con.executemany("INSERT INTO eventos (quando, destinatario, tipo) VALUES (?, ?, 'respondeu')",
                                [("2026-12-03", "5514999990001"), ("2026-12-04", "5514999990001"),
                                 ("2026-12-01", "5514999990002")])
            dados, = prospeccao.listar_modelos(con)
            self.assertEqual((dados["usos"], dados["respostas"]), (3, 1))


class BancoCampanhas(BancoTemporario):
    def setUp(self):
        super().setUp()
        self.con = db.conectar()
        self.addCleanup(self.con.close)
        self.modelo = prospeccao.criar_modelo(self.con, "Primeira", "abordagem", "Olá, {empresa}! Nota {nota}.")

    def lead(self, pid, numero, nota=4.8, avaliacoes=60, cidade="Bauru", status="novo"):
        telefone = f"551499999{numero:04d}" if numero is not None else ""
        with self.con:
            self.con.execute("""
                INSERT INTO leads (place_id, nome, telefone, destinatario, segmento, cidade, uf, status,
                                   tipo, nota, avaliacoes)
                VALUES (?, ?, ?, ?, 'barbearia', ?, 'SP', ?, 'sem_site', ?, ?)
            """, (pid, pid.upper(), telefone, telefone, cidade, status, nota, avaliacoes))
            if telefone:
                self.con.execute("INSERT OR IGNORE INTO destinatarios (telefone) VALUES (?)", (telefone,))
        return telefone

    def campanha(self, nome="Campanha", filtros=None, limite=30):
        return prospeccao.criar_campanha(
            self.con, nome, self.modelo, None, filtros or {}, limite, repositorio.filtrar_leads
        )["id"]


class TesteCampanhas(BancoCampanhas):
    def test_previa_conta_cada_motivo(self):
        self.lead("outra", 1, cidade="Outra cidade")
        campanha = self.campanha("Outra", {"cidade": "Outra cidade"})
        prospeccao.editar_campanha(self.con, campanha, {"estado": "pausada"})
        self.lead("na_outra", 1)
        negado = self.lead("negado", 2)
        abordado = self.lead("abordado", 3)
        self.lead("sem_celular", None)
        self.lead("repetido_a", 4)
        self.lead("repetido_b", 4)
        self.lead("status", 5, status="interessado")
        with self.con:
            self.con.execute("UPDATE destinatarios SET contato='negada' WHERE telefone=?", (negado,))
            self.con.execute("UPDATE destinatarios SET primeira_abordagem_em='2026-12-01' WHERE telefone=?",
                             (abordado,))
        previa = prospeccao.previa_campanha(self.con, {"cidade": "Bauru"}, repositorio.filtrar_leads)
        self.assertEqual(previa["entram"], 1)
        self.assertEqual(previa["exemplo_lead"]["place_id"], "repetido_a")
        self.assertEqual(previa["ficam_fora"], {
            "descadastrado": 1, "ja_abordado": 1, "sem_celular": 1, "repetido": 1, "em_outra_campanha": 1, "status": 1,
        })

    def test_criar_campanha_monta_fila_ordenada_e_atualiza_sem_repetir(self):
        self.lead("baixo", 1, avaliacoes=1)
        self.lead("alto", 2, avaliacoes=300)
        self.lead("repetido", 2, avaliacoes=3)
        campanha = self.campanha(filtros={"nota_alta": True})
        self.lead("novo", 3, avaliacoes=100)
        self.lead("fora", 4, nota=4.5)
        self.assertEqual(prospeccao.atualizar_fila(self.con, campanha, repositorio.filtrar_leads), 1)
        self.assertEqual(prospeccao.atualizar_fila(self.con, campanha, repositorio.filtrar_leads), 0)
        fila = self.con.execute("SELECT place_id, ordem FROM fila ORDER BY ordem DESC").fetchall()
        self.assertEqual([item["place_id"] for item in fila], ["alto", "novo", "baixo"])
        self.assertEqual(fila[0]["ordem"], repositorio.prioridade(repositorio.filtrar_leads(self.con, {"texto": "alto"})[0]))

    def test_encerrar_bloqueia_pendentes_e_libera_destinatario_para_outra_campanha(self):
        self.lead("aberto", 1)
        self.lead("pendente", 2)
        campanha = self.campanha()
        with self.con:
            self.con.execute("UPDATE fila SET estado='aberto' WHERE place_id='aberto'")
        self.assertTrue(prospeccao.editar_campanha(self.con, campanha, {"estado": "encerrada"}))
        fila = self.con.execute("SELECT estado, motivo FROM fila ORDER BY place_id").fetchall()
        self.assertEqual([tuple(item) for item in fila], [("aberto", ""), ("bloqueado", "encerrada")])
        self.assertEqual(prospeccao.previa_campanha(self.con, {}, repositorio.filtrar_leads)["entram"], 2)

    def test_campanha_aceita_multiplos_segmentos(self):
        for i, (pid, seg) in enumerate((("est", "clínica estética"), ("har", "harmonização"), ("bar", "barbearia")), 1):
            self.lead(pid, i)
            self.con.execute("UPDATE leads SET segmento=? WHERE place_id=?", (seg, pid))
        self.con.commit()
        prev = prospeccao.previa_campanha(
            self.con, {"segmento": ["clínica estética", "harmonização", "clínica estética"]}, repositorio.filtrar_leads
        )
        self.assertEqual(prev["entram"], 2)
        cid = self.campanha(filtros={"segmento": ["clínica estética", "harmonização"]})
        fila = {r[0] for r in self.con.execute("SELECT place_id FROM fila WHERE campanha_id=?", (cid,))}
        self.assertEqual(fila, {"est", "har"})
        salvo = [c for c in prospeccao.listar_campanhas(self.con) if c["id"] == cid][0]["filtros"]
        self.assertEqual(salvo["segmento"], ["clínica estética", "harmonização"])
        self.assertEqual(mod_campanhas._filtros_campanha({"segmento": ["barbearia"]}), {"segmento": "barbearia"})
        self.assertEqual(mod_campanhas._filtros_campanha({"segmento": ["", "  "]}), {})
        with self.assertRaises(ValueError):
            mod_campanhas._filtros_campanha({"segmento": ["barbearia", 123]})


class TesteFila(BancoCampanhas):
    def proximo(self, campanha):
        return prospeccao.proximo_item(self.con, campanha, classificacao.whatsapp)

    def test_fluxo_basico(self):
        self.lead("a", 1, avaliacoes=300)
        self.lead("b", 2, nota=None)
        campanha = self.campanha()
        dados = self.proximo(campanha)
        ficha = repositorio.filtrar_leads(self.con, {"texto": "A"})[0]
        self.assertEqual(dados["lead"], ficha | {"contato": "desconhecida", "audio": "nao_pedido"})
        self.assertEqual((dados["texto"], dados["faltando"], dados["restantes"]), ("Olá, A! Nota 4,8.", [], 2))
        item_id = dados["item"]["id"]
        texto = "  Olá, ajustei o texto!\n"
        chave = prospeccao.abrir_item(self.con, item_id, texto)["chave"]
        self.assertEqual(prospeccao.abordagens_hoje(self.con), 0)
        prospeccao.confirmar_item(self.con, item_id, chave, texto)
        mensagem, = repositorio.mensagens_do_lead(self.con, "a")
        self.assertEqual((mensagem["texto"], mensagem["campanha_id"], mensagem["modelo_id"]),
                         (texto, campanha, self.modelo))
        dados = self.proximo(campanha)
        self.assertEqual((dados["lead"]["place_id"], dados["faltando"]), ("b", ["nota"]))
        campanha_listada, = prospeccao.listar_campanhas(self.con)
        self.assertEqual((campanha_listada["hoje"], campanha_listada["funil"]["abordados"]), (1, 1))

    def test_reabrir_devolve_mesma_chave_e_confirmar_duas_vezes(self):
        self.lead("a", 1)
        campanha = self.campanha()
        item = self.proximo(campanha)["item"]["id"]
        primeira = prospeccao.abrir_item(self.con, item, "Olá")
        self.assertEqual(prospeccao.abrir_item(self.con, item, "Olá"), primeira)
        for _ in range(2):
            self.assertTrue(prospeccao.confirmar_item(self.con, item, primeira["chave"], "Olá")["ok"])
        self.assertEqual(len(repositorio.mensagens_do_lead(self.con, "a")), 1)
        self.assertEqual(prospeccao.abordagens_hoje(self.con), 1)

    def test_aberto_volta_primeiro_depois_de_reiniciar_e_alcancar_limite(self):
        self.lead("a", 1)
        self.lead("b", 2)
        campanha = self.campanha(limite=1)
        itens = {pid: item for item, pid in self.con.execute("SELECT id, place_id FROM fila")}
        aberta = prospeccao.abrir_item(self.con, itens["b"], "Olá B")
        with self.assertRaises(prospeccao.ConflitoProspeccao) as erro:
            prospeccao.abrir_item(self.con, itens["a"], "Olá A")
        self.assertEqual(erro.exception.codigo, "limite")
        self.con.close()
        with closing(db.conectar()) as con:
            dados = prospeccao.proximo_item(con, campanha, classificacao.whatsapp)
            self.assertEqual(dados["item"], {"id": itens["b"], "estado": "aberto"})
            self.assertEqual(dados["hoje"], 0)
            self.assertEqual(prospeccao.abrir_item(con, itens["b"], "Olá B"), aberta)

    def test_campanha_encerrada_ainda_permite_resolver_item_aberto(self):
        for numero, acao in enumerate(("confirmar", "desistir"), 1):
            with self.subTest(acao=acao):
                self.lead(acao, numero, cidade=acao)
                campanha = self.campanha(filtros={"cidade": acao})
                item_id = self.proximo(campanha)["item"]["id"]
                aberta = prospeccao.abrir_item(self.con, item_id, "Oi")
                prospeccao.editar_campanha(self.con, campanha, {"estado": "encerrada"})
                self.assertEqual(self.proximo(campanha)["item"], {"id": item_id, "estado": "aberto"})
                if acao == "confirmar":
                    self.assertTrue(prospeccao.confirmar_item(self.con, item_id, aberta["chave"], "Oi")["ok"])
                else:
                    prospeccao.desistir_item(self.con, item_id)
                self.assertEqual(self.proximo(campanha), {"fim": True, "motivo": "encerrada"})
        self.assertEqual(prospeccao.abordagens_hoje(self.con), 1)

    def test_limite_campanha_e_global(self):
        for numero in range(1, 5):
            self.lead(str(numero), numero, cidade="Jaú" if numero == 1 else "Bauru")
        primeira = self.campanha("Jaú", {"cidade": "Jaú"}, limite=1)
        segunda = self.campanha("Bauru", {"cidade": "Bauru"}, limite=5)
        prospeccao.salvar_config(self.con, {"limite_global": 2})
        for campanha in (primeira, segunda):
            dados = self.proximo(campanha)
            self.assertEqual(dados["limite"], 1)
            item = dados["item"]["id"]
            chave = prospeccao.abrir_item(self.con, item, "Oi")["chave"]
            prospeccao.confirmar_item(self.con, item, chave, "Oi")
            self.assertEqual(self.proximo(campanha), {"fim": True, "motivo": "limite"})
        pendente = self.con.execute("SELECT id FROM fila WHERE estado='pendente'").fetchone()[0]
        with self.assertRaises(prospeccao.ConflitoProspeccao) as erro:
            prospeccao.abrir_item(self.con, pendente, "Oi")
        self.assertEqual(erro.exception.codigo, "limite")

    def test_descadastro_entre_abrir_e_confirmar(self):
        telefone = self.lead("a", 1)
        campanha = self.campanha()
        item = self.proximo(campanha)["item"]["id"]
        chave = prospeccao.abrir_item(self.con, item, "Oi")["chave"]
        with self.con:
            self.con.execute("UPDATE destinatarios SET contato='negada' WHERE telefone=?", (telefone,))
            self.con.execute("UPDATE fila SET estado='bloqueado', motivo='descadastrado' WHERE id=?", (item,))
        with self.assertRaises(prospeccao.ConflitoProspeccao) as erro:
            prospeccao.abrir_item(self.con, item, "Oi")
        self.assertEqual(erro.exception.codigo, "descadastrado")
        for _ in range(2):
            self.assertEqual(prospeccao.confirmar_item(self.con, item, chave, "Oi")["aviso"], "descadastrado")
        self.assertEqual(len(repositorio.mensagens_do_lead(self.con, "a")), 1)

    def test_mesmo_numero_em_duas_campanhas(self):
        telefone = self.lead("a", 1)
        self.lead("b", 1, cidade="Jaú")
        primeira = self.campanha("Bauru", {"cidade": "Bauru"})
        segunda = self.campanha("Jaú", {"cidade": "Jaú"})
        with self.con:
            self.con.execute("INSERT INTO fila (campanha_id, place_id, destinatario, ordem) VALUES (?, 'b', ?, 100)",
                             (segunda, telefone))
        item = self.proximo(primeira)["item"]["id"]
        chave = prospeccao.abrir_item(self.con, item, "Oi")["chave"]
        prospeccao.confirmar_item(self.con, item, chave, "Oi")
        outro = self.con.execute("SELECT estado, motivo FROM fila WHERE campanha_id=?", (segunda,)).fetchone()
        self.assertEqual(tuple(outro), ("bloqueado", "ja_abordado"))
        self.assertEqual(self.proximo(segunda), {"fim": True, "motivo": "vazia"})

    def test_proximo_bloqueia_pendente_que_perdeu_elegibilidade(self):
        telefone = self.lead("a", 1)
        self.lead("b", 2)
        campanha = self.campanha()
        with self.con:
            self.con.execute("UPDATE destinatarios SET contato='negada' WHERE telefone=?", (telefone,))
        self.assertEqual(self.proximo(campanha)["lead"]["place_id"], "b")
        bloqueado = self.con.execute("SELECT estado, motivo FROM fila WHERE place_id='a'").fetchone()
        self.assertEqual(tuple(bloqueado), ("bloqueado", "descadastrado"))

    def test_confirmar_usa_numero_original_se_o_lead_mudou_de_telefone(self):
        original = self.lead("a", 1)
        campanha = self.campanha()
        item = self.proximo(campanha)["item"]["id"]
        chave = prospeccao.abrir_item(self.con, item, "Oi")["chave"]
        novo = "5514999990099"
        with self.con:
            self.con.execute("UPDATE leads SET telefone=?, destinatario=? WHERE place_id='a'", (novo, novo))
        self.assertEqual(self.proximo(campanha)["lead"]["whatsapp"], original)
        prospeccao.confirmar_item(self.con, item, chave, "Oi")
        abordado = self.con.execute("SELECT destinatario FROM eventos WHERE tipo='abordado'").fetchone()
        self.assertEqual(abordado[0], original)
        with self.con:
            self.con.execute("INSERT INTO eventos (quando, destinatario, tipo) VALUES ('9999-01-01', ?, 'respondeu')",
                             (original,))
        self.assertEqual(prospeccao.listar_modelos(self.con)[0]["respostas"], 1)

    def test_pular_depois_vai_para_o_fim(self):
        self.lead("a", 1)
        self.lead("b", 2)
        campanha = self.campanha()
        primeiro = self.proximo(campanha)["item"]["id"]
        prospeccao.pular_item(self.con, primeiro, "depois")
        segundo = self.proximo(campanha)["item"]["id"]
        self.assertNotEqual(segundo, primeiro)
        prospeccao.pular_item(self.con, segundo, "fora_do_perfil")
        self.assertEqual(self.proximo(campanha)["item"]["id"], primeiro)
        self.assertEqual(tuple(self.con.execute("SELECT tipo, detalhe FROM eventos").fetchone()),
                         ("pulado", '{"motivo": "fora_do_perfil"}'))

    def test_abrir_item_pulado_retorna_item_finalizado(self):
        self.lead("a", 1)
        campanha = self.campanha()
        item = self.proximo(campanha)["item"]["id"]
        prospeccao.pular_item(self.con, item, "fora_do_perfil")
        with self.con:
            self.con.execute("UPDATE leads SET status='contatado' WHERE place_id='a'")
        with self.assertRaises(prospeccao.ConflitoProspeccao) as erro:
            prospeccao.abrir_item(self.con, item, "Oi")
        self.assertEqual(erro.exception.codigo, "item_finalizado")


class TesteConfirmacao(BancoTemporario):
    def setUp(self):
        super().setUp()
        self.con = db.conectar()
        self.addCleanup(self.con.close)
        with self.con:
            self.con.execute("INSERT INTO destinatarios (telefone) VALUES ('5514999990000')")
            self.con.executemany(
                "INSERT INTO leads (place_id, destinatario, status) VALUES (?, ?, ?)",
                [("a", "5514999990000", "novo"), ("b", "5514999990000", "novo"), ("c", "", "vendido")],
            )
        patch_relogio = mock.patch.object(relogio, "agora", return_value=datetime(2026, 12, 2, 10))
        patch_relogio.start()
        self.addCleanup(patch_relogio.stop)

    def test_confirmar_idempotente(self):
        primeira = prospeccao.confirmar_envio(self.con, "a", "Olá", "chave-01", versao="Curta")
        segunda = prospeccao.confirmar_envio(self.con, "a", "Olá", "chave-01", versao="Curta")
        self.assertEqual(primeira, {"ok": True, "proximo_contato": "2026-12-05", "aviso": None, "repetida": False})
        self.assertEqual(segunda, primeira | {"repetida": True})
        self.assertEqual([tuple(r) for r in self.con.execute(
            "SELECT autor, texto, versao, origem, situacao, canal, tipo FROM mensagens")],
            [("eu", "Olá", "Curta", "assistente", "enviada", "whatsapp_manual", "texto")])
        self.assertEqual([r[0] for r in self.con.execute("SELECT tipo FROM eventos")], ["abordado"])
        self.assertEqual(prospeccao.abordagens_hoje(self.con), 1)

    def test_mesmo_celular_dois_leads(self):
        prospeccao.confirmar_envio(self.con, "a", "Olá", "chave-01")
        self.assertEqual(prospeccao.motivo_bloqueio(self.con, "b"), "ja_abordado")
        prospeccao.confirmar_envio(self.con, "a", "Olá", "chave-02")
        self.assertEqual([r[0] for r in self.con.execute("SELECT tipo FROM eventos ORDER BY id")], ["abordado", "retorno"])
        self.assertEqual(prospeccao.abordagens_hoje(self.con), 1)

    def test_copiar_nao_conta(self):
        repositorio.atualizar_lead(self.con, "a", {"contatou": True, "mensagens": [{"autor": "eu", "texto": "Olá"}]})
        lead = self.con.execute("SELECT status, ultimo_contato, proximo_contato FROM leads WHERE place_id='a'").fetchone()
        self.assertEqual(tuple(lead), ("novo", "", ""))
        self.assertEqual(prospeccao.abordagens_hoje(self.con), 0)
        self.assertEqual(self.con.execute("SELECT situacao FROM mensagens").fetchone()[0], "nao_confirmada")

    def test_confirmar_descadastrado_grava_com_aviso(self):
        with self.con:
            self.con.execute("UPDATE destinatarios SET contato='negada'")
        resultado = prospeccao.confirmar_envio(self.con, "a", "Olá", "chave-01")
        self.assertEqual(resultado["aviso"], "descadastrado")
        self.assertEqual(prospeccao.motivo_bloqueio(self.con, "a"), "descadastrado")
        self.assertEqual(self.con.execute("SELECT situacao FROM mensagens").fetchone()[0], "enviada")
        self.assertEqual(self.con.execute("SELECT contato FROM destinatarios").fetchone()[0], "negada")

    def test_motivos_em_ordem(self):
        self.assertEqual(prospeccao.motivo_bloqueio(self.con, "ausente"), "lead_inexistente")
        self.assertEqual(prospeccao.motivo_bloqueio(self.con, "c"), "sem_celular")
        self.assertIsNone(prospeccao.motivo_bloqueio(self.con, "a"))
        with self.con:
            self.con.execute("UPDATE leads SET status='vendido' WHERE place_id='a'")
        self.assertEqual(prospeccao.motivo_bloqueio(self.con, "a"), "status")
        with self.con:
            self.con.execute("UPDATE destinatarios SET primeira_abordagem_em='2026-12-01'")
        self.assertEqual(prospeccao.motivo_bloqueio(self.con, "a"), "ja_abordado")
        with self.con:
            self.con.execute("UPDATE destinatarios SET contato='negada'")
        self.assertEqual(prospeccao.motivo_bloqueio(self.con, "a"), "descadastrado")

    def test_confirmar_preserva_retorno_futuro_e_reverte_falha(self):
        with self.con:
            self.con.execute("UPDATE leads SET proximo_contato='2026-12-10' WHERE place_id='a'")
        with mock.patch.object(cfg_prosp, "registrar_evento", side_effect=RuntimeError("falha")):
            with self.assertRaisesRegex(RuntimeError, "falha"):
                prospeccao.confirmar_envio(self.con, "a", "Olá", "chave-01")
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM mensagens").fetchone()[0], 0)
        self.assertIsNone(self.con.execute("SELECT primeira_abordagem_em FROM destinatarios").fetchone()[0])
        resultado = prospeccao.confirmar_envio(self.con, "a", "Olá", "chave-01")
        self.assertEqual(resultado["proximo_contato"], "2026-12-10")


class TesteRevisarSite(BancoCampanhas):
    """Lead com site próprio só entra no disparo automático depois de aprovado na revisão."""

    def com_site(self, pid, numero, decisao=""):
        self.lead(pid, numero)
        with self.con:
            self.con.execute(
                "UPDATE leads SET tipo='site_ruim', site_atual='http://x.com.br', problemas='sem HTTPS', "
                "site_decisao=? WHERE place_id=?",
                (decisao, pid),
            )

    def automatica(self, nome="Auto", filtros=None):
        return prospeccao.criar_campanha(
            self.con, nome, self.modelo, None, filtros or {}, 30, repositorio.filtrar_leads, modo="automatico"
        )["id"]

    def revisar(self, campanha):
        return [s["place_id"] for s in prospeccao.sites_para_revisar(self.con, campanha)]

    def test_lista_so_sites_sem_decisao(self):
        self.lead("sem", 1)
        self.com_site("a", 2)
        self.com_site("b", 3, "mandar")
        campanha = self.automatica()
        site, = prospeccao.sites_para_revisar(self.con, campanha)
        self.assertEqual({k: site[k] for k in ("place_id", "nome", "site_atual", "problemas")},
                         {"place_id": "a", "nome": "A", "site_atual": "http://x.com.br", "problemas": "sem HTTPS"})
        para_revisar = {c["id"]: c["para_revisar"] for c in prospeccao.listar_campanhas(self.con)}
        self.assertEqual(para_revisar[campanha], 1)

    def test_decidir_tira_da_lista_e_desfazer_devolve(self):
        self.com_site("a", 1)
        campanha = self.automatica()
        self.assertTrue(prospeccao.decidir_site(self.con, "a", "nao_mandar"))
        self.assertEqual(self.revisar(campanha), [])
        self.assertTrue(prospeccao.decidir_site(self.con, "a", ""))
        self.assertEqual(self.revisar(campanha), ["a"])

    def test_decisao_vale_em_outra_campanha(self):
        self.com_site("a", 1)
        primeira = self.automatica("Um")
        prospeccao.decidir_site(self.con, "a", "mandar")
        prospeccao.excluir_campanha(self.con, primeira)
        segunda = self.automatica("Dois")
        self.assertEqual(self.revisar(segunda), [])

    def test_mensagem_sugerida_segue_o_problema_e_o_perfil(self):
        prospeccao.salvar_config(self.con, {"vendedor": "Meu nome é Ana e faço sites."})
        for problemas, trecho in (("fora do ar (erro 404)", "não carregou"),
                                  ("sem HTTPS, não funciona bem no celular", "no celular"),
                                  ("sem HTTPS, desatualizado (© 2019)", "não é seguro"),
                                  ("site gratuito/amador", "mais atual"), ("", "mais atual")):
            texto = prospeccao.mensagem_do_site(self.con, problemas)
            self.assertIn(trecho, texto)
            self.assertTrue(texto.startswith("Oi, tudo bem? Meu nome é Ana e faço sites. "), texto)
            prospeccao.validar_modelo(texto)
        prospeccao.salvar_config(self.con, {"vendedor": "perfil longo " * 20})
        self.assertIn("Eu faço sites.", prospeccao.mensagem_do_site(self.con, ""))
        self.com_site("a", 1)
        site, = prospeccao.sites_para_revisar(self.con, self.automatica())
        self.assertIn("não é seguro", site["mensagem_site"])
        geral, = prospeccao.todos_sites_para_revisar(self.con, lambda t: t)
        self.assertEqual(geral["mensagem_site"], site["mensagem_site"])

    def test_decisao_guarda_a_mensagem_e_desfazer_apaga(self):
        self.com_site("a", 1)
        ler = lambda: tuple(self.con.execute("SELECT site_decisao, site_mensagem FROM leads WHERE place_id='a'").fetchone())
        prospeccao.decidir_site(self.con, "a", "mandar", "  Oi, vi o site da {empresa}  ")
        self.assertEqual(ler(), ("mandar", "Oi, vi o site da {empresa}"))
        for ruim in ("Oi {inventada}", "   ", "x" * 4001, 5):
            with self.assertRaises(ValueError):
                prospeccao.decidir_site(self.con, "a", "mandar", ruim)
        with self.assertRaises(ValueError):
            prospeccao.decidir_site(self.con, "a", "nao_mandar", "Oi")
        self.assertEqual(ler(), ("mandar", "Oi, vi o site da {empresa}"))
        prospeccao.decidir_site(self.con, "a", "")
        self.assertEqual(ler(), ("", ""))

    def test_decisao_invalida_e_lead_inexistente(self):
        self.com_site("a", 1)
        with self.assertRaises(ValueError):
            prospeccao.decidir_site(self.con, "a", "talvez")
        self.assertFalse(prospeccao.decidir_site(self.con, "zzz", "mandar"))
        with self.assertRaises(prospeccao.CampanhaInexistente):
            prospeccao.sites_para_revisar(self.con, 99)


class TesteDesfazerEnvio(BancoCampanhas):
    """Um 'Sim, enviei' clicado por engano pode ser desfeito."""

    def proximo(self, campanha):
        return prospeccao.proximo_item(self.con, campanha, classificacao.whatsapp)

    def confirmar_pela_fila(self, campanha):
        item = self.proximo(campanha)["item"]["id"]
        chave = prospeccao.abrir_item(self.con, item, "Oi")["chave"]
        prospeccao.confirmar_item(self.con, item, chave, "Oi")
        return item, chave

    def test_funil_conta_interessados_e_vendas_da_campanha(self):
        for i, pid in enumerate("abcd", 1):
            self.lead(pid, i)
        campanha = self.campanha()
        for _ in range(3):
            self.confirmar_pela_fila(campanha)
        funil = lambda: prospeccao.listar_campanhas(self.con)[0]["funil"]
        self.assertEqual((funil()["interessados"], funil()["vendas"]), (0, 0))
        a, b, c = (e["place_id"] for e in reversed(prospeccao.enviados_campanha(self.con, campanha)))
        repositorio.atualizar_lead(self.con, a, {"status": "interessado"})
        repositorio.atualizar_lead(self.con, a, {"status": "arquivado"})
        repositorio.atualizar_lead(self.con, b, {"status": "vendido", "venda": {"valor_site": 60000}})
        repositorio.atualizar_lead(self.con, c, {"status": "sem interesse"})
        # fora da campanha: não entra no funil dela
        fora, = {"a", "b", "c", "d"} - {a, b, c}
        repositorio.atualizar_lead(self.con, fora, {"status": "interessado"})
        self.assertEqual((funil()["abordados"], funil()["interessados"], funil()["vendas"]), (3, 2, 1))

    def test_desfazer_envio_da_fila_devolve_lead_e_item(self):
        telefone = self.lead("a", 1)
        campanha = self.campanha()
        item, chave = self.confirmar_pela_fila(campanha)
        self.assertEqual(prospeccao.abordagens_hoje(self.con), 1)
        self.assertEqual([e["place_id"] for e in prospeccao.enviados_campanha(self.con, campanha)], ["a"])

        resultado = prospeccao.desfazer_envio(self.con, chave)

        self.assertEqual(resultado, {"ok": True, "status": "novo", "voltou_para_fila": True})
        lead = self.con.execute("SELECT status, ultimo_contato, proximo_contato FROM leads").fetchone()
        self.assertEqual(tuple(lead), ("novo", "", ""))
        fila = self.con.execute("SELECT estado, motivo, chave FROM fila WHERE id=?", (item,)).fetchone()
        self.assertEqual(tuple(fila), ("pendente", "", None))
        destino = self.con.execute("SELECT primeira_abordagem_em, ultimo_envio_em FROM destinatarios WHERE telefone=?",
                                   (telefone,)).fetchone()
        self.assertEqual(tuple(destino), (None, None))
        self.assertEqual(prospeccao.abordagens_hoje(self.con), 0)
        self.assertEqual(prospeccao.listar_campanhas(self.con)[0]["funil"]["abordados"], 0)
        self.assertEqual(prospeccao.enviados_campanha(self.con, campanha), [])
        self.assertEqual(repositorio.mensagens_do_lead(self.con, "a"), [])
        self.assertEqual(self.proximo(campanha)["item"], {"id": item, "estado": "pendente"})
        with self.assertRaises(prospeccao.EnvioInexistente):
            prospeccao.desfazer_envio(self.con, chave)

    def test_desfazer_envio_manual_devolve_item_bloqueado_na_fila(self):
        self.lead("a", 1)
        campanha = self.campanha()
        prospeccao.confirmar_envio(self.con, "a", "Oi", "manual-1")
        self.assertEqual(self.proximo(campanha), {"fim": True, "motivo": "vazia"})

        resultado = prospeccao.desfazer_envio(self.con, "manual-1")

        self.assertEqual(resultado, {"ok": True, "status": "novo", "voltou_para_fila": False})
        self.assertEqual(self.proximo(campanha)["item"]["estado"], "pendente")

    def test_desfazer_preserva_abordagem_antiga_e_outros_envios(self):
        telefone = self.lead("a", 1, status="contatado")
        with self.con:
            self.con.execute("UPDATE destinatarios SET primeira_abordagem_em='2026-11-01 10:00:00' WHERE telefone=?",
                             (telefone,))
        prospeccao.confirmar_envio(self.con, "a", "Retorno", "retorno-1")
        self.assertEqual(self.con.execute("SELECT tipo FROM eventos").fetchone()[0], "retorno")

        resultado = prospeccao.desfazer_envio(self.con, "retorno-1")

        self.assertEqual(resultado["status"], "contatado")
        primeira = self.con.execute("SELECT primeira_abordagem_em FROM destinatarios").fetchone()[0]
        self.assertEqual(primeira, "2026-11-01 10:00:00")
        tipos = [r[0] for r in self.con.execute("SELECT tipo FROM eventos ORDER BY id")]
        self.assertEqual(tipos, ["envio_desfeito"])

    def test_chave_invalida(self):
        with self.assertRaises(ValueError):
            prospeccao.desfazer_envio(self.con, "")
        with self.assertRaises(prospeccao.EnvioInexistente):
            prospeccao.desfazer_envio(self.con, "nao-existe")
        with self.assertRaises(prospeccao.CampanhaInexistente):
            prospeccao.enviados_campanha(self.con, 99)

    def test_desfazer_envio_antigo_sem_chave_no_evento(self):
        self.lead("a", 1)
        campanha = self.campanha()
        _, chave = self.confirmar_pela_fila(campanha)
        with self.con:
            self.con.execute("UPDATE eventos SET detalhe='{}'")
        prospeccao.desfazer_envio(self.con, chave)
        self.assertEqual(prospeccao.abordagens_hoje(self.con), 0)
        self.assertEqual(prospeccao.listar_campanhas(self.con)[0]["hoje"], 0)

    def test_desfazer_em_campanha_encerrada_nao_volta_para_a_fila(self):
        self.lead("a", 1)
        campanha = self.campanha()
        item, chave = self.confirmar_pela_fila(campanha)
        prospeccao.editar_campanha(self.con, campanha, {"estado": "encerrada"})
        resultado = prospeccao.desfazer_envio(self.con, chave)
        self.assertEqual(resultado, {"ok": True, "status": "novo", "voltou_para_fila": False})
        fila = self.con.execute("SELECT estado, motivo FROM fila WHERE id=?", (item,)).fetchone()
        self.assertEqual(tuple(fila), ("bloqueado", "encerrada"))
        self.assertEqual(prospeccao.previa_campanha(self.con, {}, repositorio.filtrar_leads)["entram"], 1)


class TesteExcluirCampanha(BancoCampanhas):
    def test_excluir_apaga_fila_e_mantem_envios_dos_leads(self):
        telefone = self.lead("a", 1)
        self.lead("b", 2)
        campanha = self.campanha()
        item = prospeccao.proximo_item(self.con, campanha, classificacao.whatsapp)["item"]["id"]
        chave = prospeccao.abrir_item(self.con, item, "Oi")["chave"]
        prospeccao.confirmar_item(self.con, item, chave, "Oi")

        self.assertTrue(prospeccao.excluir_campanha(self.con, campanha))

        self.assertEqual(prospeccao.listar_campanhas(self.con), [])
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM fila").fetchone()[0], 0)
        envio = self.con.execute("SELECT situacao, campanha_id FROM mensagens").fetchone()
        self.assertEqual(tuple(envio), ("enviada", None))
        self.assertEqual(prospeccao.abordagens_hoje(self.con), 1)
        self.assertIsNotNone(self.con.execute("SELECT primeira_abordagem_em FROM destinatarios WHERE telefone=?",
                                              (telefone,)).fetchone()[0])
        self.assertEqual(prospeccao.previa_campanha(self.con, {}, repositorio.filtrar_leads)["entram"], 1)
        self.assertEqual(prospeccao.desfazer_envio(self.con, chave)["status"], "novo")
        self.assertFalse(prospeccao.excluir_campanha(self.con, campanha))

    def test_nao_exclui_com_item_aberto(self):
        self.lead("a", 1)
        campanha = self.campanha()
        item = prospeccao.proximo_item(self.con, campanha, classificacao.whatsapp)["item"]["id"]
        prospeccao.abrir_item(self.con, item, "Oi")
        with self.assertRaises(prospeccao.ConflitoProspeccao) as erro:
            prospeccao.excluir_campanha(self.con, campanha)
        self.assertEqual(erro.exception.codigo, "item_aberto")
        prospeccao.desistir_item(self.con, item)
        self.assertTrue(prospeccao.excluir_campanha(self.con, campanha))


class MensagemDoBotaoWhatsApp(BancoCampanhas):
    def test_precisa_ser_primeira_mensagem_ativa(self):
        abordagem = prospeccao.criar_modelo(self.con, "Oi", "abordagem", "Oi, {empresa}!")
        retorno = prospeccao.criar_modelo(self.con, "Volta", "retorno", "Viu?", 3)
        self.assertIsNone(prospeccao.ler_config(self.con)["modelo_whatsapp_id"])
        config = prospeccao.salvar_config(self.con, {"modelo_whatsapp_id": abordagem})
        self.assertEqual(config["modelo_whatsapp_id"], abordagem)
        for invalido in (retorno, 999, True, "1"):
            with self.assertRaises(ValueError):
                prospeccao.salvar_config(self.con, {"modelo_whatsapp_id": invalido})
        self.assertEqual(prospeccao.ler_config(self.con)["modelo_whatsapp_id"], abordagem)
