import threading
import unittest
from contextlib import closing
from datetime import date, timedelta
from http.server import ThreadingHTTPServer

from leadflow import db, vendas
from leadflow.http.base import ESTATICOS
from leadflow.http.painel import Handler
from leadflow.leads import repositorio
from tests import test_prospeccao
from tests.test_prospeccao import BancoCampanhas, BancoTemporario

D = date


class TesteMeses(unittest.TestCase):
    def test_conta_a_partir_do_mes_seguinte(self):
        self.assertEqual(vendas.meses_de_mensalidade(D(2026, 12, 5), None, D(2026, 12, 31)), 0)
        self.assertEqual(vendas.meses_de_mensalidade(D(2026, 10, 20), None, D(2026, 12, 1)), 2)

    def test_virada_de_ano(self):
        self.assertEqual(vendas.meses_de_mensalidade(D(2026, 12, 5), None, D(2027, 1, 2)), 1)

    def test_mes_do_encerramento_conta(self):
        self.assertEqual(vendas.meses_de_mensalidade(D(2026, 9, 1), D(2026, 11, 3), D(2026, 12, 5)), 2)

    def test_encerrada_no_mes_da_venda_da_zero(self):
        self.assertEqual(vendas.meses_de_mensalidade(D(2026, 12, 1), D(2026, 12, 2), D(2027, 3, 1)), 0)


class TesteValidar(unittest.TestCase):
    def test_validar(self):
        self.assertEqual(vendas.validar({"valor_site": 100, "lixo": 1}), {"valor_site": 100})
        for ruim in ({}, {"valor_site": 0}, {"valor_site": "100"}, {"valor_site": 1.5}, {"valor_site": True},
                     {"valor_site": 100, "mensalidade": -1}, {"valor_site": 100, "vendido_em": "05/12/2026"},
                     {"valor_site": 100, "mensalidade_fim": "2026-13-01"}, "não é dict"):
            with self.subTest(ruim=ruim), self.assertRaises(vendas.VendaInvalida):
                vendas.validar(ruim)
        self.assertEqual(vendas.validar({"mensalidade_fim": ""}, parcial=True), {"mensalidade_fim": ""})


class TesteMigracaoV4(BancoTemporario):
    def test_cria_tabela_vendas(self):
        with closing(db.conectar()) as con:
            self.assertGreaterEqual(con.execute("PRAGMA user_version").fetchone()[0], 4)
            colunas = [c[1] for c in con.execute("PRAGMA table_info(vendas)")]
            self.assertEqual(colunas, ["id", "place_id", "valor_site", "mensalidade", "vendido_em", "mensalidade_fim"])


class TesteResumo(BancoCampanhas):
    def test_resumo(self):
        for pid, n in (("a", 1), ("b", 2), ("c", 3), ("d", 4)):
            self.lead(pid, n, status="vendido")
        self.lead("e", 5, status="negociando")
        hoje = D(2026, 12, 5)
        with self.con:
            vendas.gravar(self.con, "a", {"valor_site": 120000, "mensalidade": 8000, "vendido_em": "2026-12-02"}, hoje)
            vendas.gravar(self.con, "b", {"valor_site": 90000, "mensalidade": 5000, "vendido_em": "2026-10-10"}, hoje)
            vendas.gravar(self.con, "c", {"valor_site": 70000, "mensalidade": 6000, "vendido_em": "2026-09-01",
                                          "mensalidade_fim": "2026-11-15"}, hoje)
            vendas.gravar(self.con, "e", {"valor_site": 50000}, hoje)  # lead não está vendido: não conta
        r = vendas.resumo(self.con, hoje)
        self.assertEqual(r["mes"], {"total": 125000, "sites": 120000, "mensalidades": 5000, "qtd_sites": 1})
        # sites 280000 + b: 2 meses x 5000 + c: 2 meses x 6000
        self.assertEqual(r["total"], 280000 + 10000 + 12000)
        self.assertEqual(r["ativas"], {"valor": 13000, "clientes": 2})  # a e b; c encerrada
        self.assertEqual([v["place_id"] for v in r["vendas"]], ["a", "b", "c"])
        self.assertEqual(r["vendas"][0]["nome"], "A")
        self.assertEqual([v["place_id"] for v in r["sem_valor"]], ["d"])

    def test_encerrada_este_mes_conta_no_mes_mas_nao_esta_ativa(self):
        self.lead("a", 1, status="vendido")
        hoje = D(2026, 12, 5)
        with self.con:
            vendas.gravar(self.con, "a", {"valor_site": 100000, "mensalidade": 5000, "vendido_em": "2026-10-10",
                                          "mensalidade_fim": "2026-12-05"}, hoje)
        r = vendas.resumo(self.con, hoje)
        self.assertEqual(r["mes"]["mensalidades"], 5000)
        self.assertEqual(r["ativas"], {"valor": 0, "clientes": 0})

    def test_venda_futura_legada_so_entra_no_resumo_na_data_da_venda(self):
        self.lead("a", 1, status="vendido")
        with self.con:
            self.con.execute(
                "INSERT INTO vendas (place_id, valor_site, mensalidade, vendido_em) VALUES (?, ?, ?, ?)",
                ("a", 100000, 5000, "2026-12-06"),
            )
        antes = vendas.resumo(self.con, D(2026, 12, 5))
        self.assertEqual(antes["total"], 0)
        self.assertEqual(antes["mes"], {"total": 0, "sites": 0, "mensalidades": 0, "qtd_sites": 0})
        self.assertEqual(antes["ativas"], {"valor": 0, "clientes": 0})
        self.assertEqual([v["place_id"] for v in antes["vendas"]], ["a"])
        na_data = vendas.resumo(self.con, D(2026, 12, 6))
        self.assertEqual(na_data["total"], 100000)
        self.assertEqual(na_data["mes"], {"total": 100000, "sites": 100000, "mensalidades": 0, "qtd_sites": 1})
        self.assertEqual(na_data["ativas"], {"valor": 5000, "clientes": 1})

    def test_gravar_novo_usa_hoje_e_edicao_e_parcial(self):
        self.lead("a", 1, status="vendido")
        with self.con:
            vendas.gravar(self.con, "a", {"valor_site": 100000}, D(2026, 12, 5))
            self.assertTrue(vendas.existe(self.con, "a"))
            vendas.gravar(self.con, "a", {"mensalidade": 3000}, D(2027, 1, 9))
        v = vendas.resumo(self.con, D(2026, 12, 5))["vendas"][0]
        self.assertEqual((v["valor_site"], v["mensalidade"], v["vendido_em"], v["mensalidade_fim"]),
                         (100000, 3000, "2026-12-05", ""))
        self.assertFalse(vendas.existe(self.con, "x"))

    def test_gravar_novo_sem_valor_recusa(self):
        self.lead("a", 1, status="vendido")
        with self.assertRaises(vendas.VendaInvalida):
            vendas.gravar(self.con, "a", {"mensalidade": 3000}, D(2026, 12, 5))


class TesteVendasApp(BancoCampanhas):
    def status(self):
        return self.con.execute("SELECT status FROM leads WHERE place_id='a'").fetchone()[0]

    def test_vendido_exige_valor(self):
        self.lead("a", 1, status="negociando")
        with self.assertRaises(vendas.VendaInvalida):
            repositorio.atualizar_lead(self.con, "a", {"status": "vendido", "observacao": "não grava"})
        self.assertEqual(self.status(), "negociando")
        self.assertEqual(self.con.execute("SELECT observacao FROM leads").fetchone()[0], "")

    def test_vendido_com_valor_grava_junto(self):
        self.lead("a", 1, status="negociando")
        repositorio.atualizar_lead(self.con, "a", {"status": "vendido", "venda": {"valor_site": 100000, "mensalidade": 5000}})
        self.assertEqual(self.status(), "vendido")
        self.assertEqual(vendas.resumo(self.con, date.today())["mes"]["sites"], 100000)

    def test_venda_invalida_nao_muda_status(self):
        self.lead("a", 1, status="negociando")
        with self.assertRaises(vendas.VendaInvalida):
            repositorio.atualizar_lead(self.con, "a", {"status": "vendido", "venda": {"valor_site": "mil"}})
        self.assertEqual(self.status(), "negociando")

    def test_volta_a_vendido_sem_mandar_valor_de_novo(self):
        self.lead("a", 1, status="negociando")
        repositorio.atualizar_lead(self.con, "a", {"status": "vendido", "venda": {"valor_site": 100000}})
        repositorio.atualizar_lead(self.con, "a", {"status": "negociando"})
        self.assertEqual(vendas.resumo(self.con, date.today())["total"], 0)  # saiu da conta
        repositorio.atualizar_lead(self.con, "a", {"status": "vendido"})  # linha guardada: aceita
        self.assertEqual(vendas.resumo(self.con, date.today())["total"], 100000)

    def test_vendido_antigo_sem_valor_continua_editavel(self):
        self.lead("a", 1, status="vendido")
        self.assertTrue(repositorio.atualizar_lead(self.con, "a", {"observacao": "pagou", "status": "vendido"}))
        self.assertEqual(vendas.resumo(self.con, date.today())["sem_valor"][0]["place_id"], "a")

    def test_resumo_traz_ganho(self):
        self.lead("a", 1, status="negociando")
        repositorio.atualizar_lead(self.con, "a", {"status": "vendido", "venda": {"valor_site": 100000, "mensalidade": 5000}})
        self.assertEqual(repositorio.resumo(self.con)["ganho"], {"mes": 100000, "qtd_sites": 1, "ativas": 5000, "sem_valor": 0})
        self.lead("b", 2, status="vendido")  # vendido antigo, sem valor
        self.assertEqual(repositorio.resumo(self.con)["ganho"]["sem_valor"], 1)


class TesteVendasHTTP(BancoTemporario):
    pedir, pedir_json = test_prospeccao.TesteHTTP.pedir, test_prospeccao.TesteHTTP.pedir_json

    def setUp(self):
        super().setUp()
        with closing(db.conectar()) as con, con:
            con.execute("INSERT INTO leads (place_id, nome, status) VALUES ('a', 'A', 'negociando')")
        servidor = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.porta = servidor.server_port
        self.addCleanup(servidor.server_close)
        thread = threading.Thread(target=servidor.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(servidor.shutdown)

    def test_rotas(self):
        status, corpo = self.pedir_json("POST", "/api/leads/a", {"status": "vendido"})
        self.assertEqual((status, corpo["codigo"]), (400, "venda_sem_valor"))
        status, corpo = self.pedir_json("POST", "/api/leads/a", {"status": "vendido", "venda": {"valor_site": -1}})
        self.assertEqual((status, corpo["codigo"]), (400, "venda_invalida"))
        status, _ = self.pedir_json("POST", "/api/leads/a",
                                    {"status": "vendido", "venda": {"valor_site": 120000, "mensalidade": 8000}})
        self.assertEqual(status, 200)

        status, corpo = self.pedir_json("GET", "/api/vendas")
        self.assertEqual(status, 200)
        self.assertEqual(set(corpo), {"mes", "total", "ativas", "vendas", "sem_valor"})
        self.assertEqual(corpo["vendas"][0]["valor_site"], 120000)

        hoje = date.today().isoformat()
        status, _ = self.pedir_json("POST", "/api/vendas/a", {"mensalidade_fim": hoje})
        self.assertEqual(status, 200)
        self.assertEqual(self.pedir_json("GET", "/api/vendas")[1]["vendas"][0]["mensalidade_fim"], hoje)

        status, corpo = self.pedir_json("POST", "/api/vendas/x", {"valor_site": 1})
        self.assertEqual((status, corpo["codigo"]), (404, "lead_inexistente"))
        status, corpo = self.pedir_json("POST", "/api/vendas/a", {"valor_site": "abc"})
        self.assertEqual((status, corpo["codigo"]), (400, "venda_invalida"))

    def test_preencher_venda_antiga_pela_rota(self):
        with closing(db.conectar()) as con, con:
            con.execute("UPDATE leads SET status='vendido'")
        status, corpo = self.pedir_json("POST", "/api/vendas/a", {"mensalidade": 100})
        self.assertEqual((status, corpo["codigo"]), (400, "venda_sem_valor"))
        ontem = (date.today() - timedelta(days=1)).isoformat()
        status, _ = self.pedir_json("POST", "/api/vendas/a", {"valor_site": 50000, "vendido_em": ontem})
        self.assertEqual(status, 200)
        self.assertEqual(self.pedir_json("GET", "/api/vendas")[1]["sem_valor"], [])

    def test_venda_futura_nao_marca_lead_como_vendido(self):
        amanha = (date.today() + timedelta(days=1)).isoformat()
        status, corpo = self.pedir_json("POST", "/api/leads/a", {
            "status": "vendido", "venda": {"valor_site": 120000, "vendido_em": amanha},
        })
        self.assertEqual((status, corpo.get("codigo")), (400, "venda_invalida"))
        with closing(db.conectar()) as con:
            self.assertEqual(con.execute("SELECT status FROM leads WHERE place_id='a'").fetchone()[0], "negociando")
            self.assertFalse(vendas.existe(con, "a"))

    def test_edicao_da_venda_recusa_data_futura(self):
        hoje = date.today()
        status, _ = self.pedir_json("POST", "/api/leads/a", {
            "status": "vendido", "venda": {"valor_site": 120000, "vendido_em": hoje.isoformat()},
        })
        self.assertEqual(status, 200)
        status, corpo = self.pedir_json("POST", "/api/vendas/a", {
            "valor_site": 125000, "vendido_em": (hoje + timedelta(days=1)).isoformat(),
        })
        self.assertEqual((status, corpo.get("codigo")), (400, "venda_invalida"))
        registro = self.pedir_json("GET", "/api/vendas")[1]["vendas"][0]
        self.assertEqual((registro["valor_site"], registro["vendido_em"]), (120000, hoje.isoformat()))

    def test_proximo_contato_invalido_nao_altera_lead(self):
        rota = "/api/leads/a"
        data_valida = "2028-02-29"
        status, _ = self.pedir_json("POST", rota, {"proximo_contato": data_valida})
        self.assertEqual(status, 200)
        for invalido in ("2027-02-29", "2026-04-31", "2026-13-01", "20280229", 20280229, None):
            with self.subTest(proximo_contato=invalido):
                status, corpo = self.pedir_json("POST", rota, {
                    "proximo_contato": invalido, "status": "interessado", "observacao": "não grava",
                })
                self.assertEqual((status, corpo.get("codigo")), (400, "proximo_contato_invalido"))
        with closing(db.conectar()) as con:
            linha = con.execute("SELECT status, observacao, proximo_contato FROM leads WHERE place_id='a'").fetchone()
            self.assertEqual(tuple(linha), ("negociando", "", data_valida))

    def test_proximo_contato_vazio_cancela_retorno(self):
        rota = "/api/leads/a"
        status, _ = self.pedir_json("POST", rota, {"proximo_contato": "2028-02-29"})
        self.assertEqual(status, 200)
        status, _ = self.pedir_json("POST", rota, {"status": "sem interesse", "proximo_contato": ""})
        self.assertEqual(status, 200)
        with closing(db.conectar()) as con:
            linha = con.execute("SELECT status, proximo_contato FROM leads WHERE place_id='a'").fetchone()
            self.assertEqual(tuple(linha), ("sem interesse", ""))

    def test_vendas_js_servido(self):
        self.assertIn("js/vendas.js", ESTATICOS)


if __name__ == "__main__":
    unittest.main()
