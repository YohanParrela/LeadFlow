import unittest
from contextlib import closing
from datetime import date

import app
import vendas
from test_prospeccao import BancoCampanhas, BancoTemporario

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
        with closing(app.conectar()) as con:
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], 4)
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


if __name__ == "__main__":
    unittest.main()
