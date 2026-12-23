"""Prévia com link por lead e telefone fixo com WhatsApp."""
import unittest
from contextlib import closing
from unittest import mock
from urllib.parse import unquote_plus

from leadflow import config, db, migracoes, prospeccao
from leadflow.leads import classificacao
from leadflow.prospeccao import fila, previa
from tests.test_prospeccao import BancoTemporario

BASE = "https://exemplo.test/previa/"
LEAD = {"nome": "Marcenaria São José & Filhos | Móveis sob medida", "segmento": "marcenaria", "cidade": "Botucatu",
        "telefone": "(14) 99999-0001", "nota": 4.8, "avaliacoes": 120}


class TesteLink(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(config, "chave", side_effect=lambda n: {"LEADFLOW_PREVIA": BASE}.get(n)))

    def test_link_leva_os_dados_depois_do_jogo_da_velha(self):
        base, dados = previa.link(LEAD).split("#")
        self.assertEqual(base, BASE)
        self.assertEqual([unquote_plus(p) for p in dados.split("/")],
                         ["Marcenaria São José & Filhos", "marcenaria", "Botucatu", "14999990001", "4.8", "120"])
        self.assertRegex(dados, r"^[\w%+./-]+$")

    def test_barra_no_nome_nao_desloca_os_campos(self):
        dados = previa.link(LEAD | {"nome": "Auto/Moto Silva"}).split("#")[1].split("/")
        self.assertEqual((len(dados), unquote_plus(dados[0])), (6, "Auto/Moto Silva"))

    def test_variavel_no_modelo_e_dados_vazios(self):
        texto, faltando = prospeccao.renderizar("Veja: {previa}", LEAD)
        self.assertEqual((texto, faltando), ("Veja: " + previa.link(LEAD), []))
        self.assertTrue(previa.link({"nome": "Só nome"}).startswith(BASE + "#S"))
        self.assertEqual(previa.link({"nome": ""}), "")
        prospeccao.validar_modelo("{previa}")

    def test_sem_endereco_configurado_a_variavel_falta(self):
        with mock.patch.object(config, "chave", return_value=None):
            self.assertEqual(prospeccao.renderizar("Veja: {previa}", LEAD), ("Veja: ", ["previa"]))


class TesteTelefoneFixo(BancoTemporario):
    def test_fixo_vale_como_whatsapp_mas_celular_vem_antes(self):
        self.assertEqual(classificacao.whatsapp("(14) 3333-4444"), "551433334444")
        self.assertEqual(classificacao.whatsapp("+55 14 3333-4444"), "551433334444")
        for ruim in ("0800 123 4567", "(14) 8888-7777", "4004-1234", "(14) 1333-4444"):
            self.assertIsNone(classificacao.whatsapp(ruim), ruim)
        lead = {"avaliacoes": 0, "nota": None, "tipo": "sem_site"}
        fixo, celular = (fila.ficha_lead(lead | {"telefone": t}, classificacao.whatsapp)["prioridade"]
                         for t in ("(14) 3333-4444", "(14) 99999-0001"))
        self.assertLess(fixo, celular)

    def test_banco_antigo_ganha_os_fixos_sem_reabrir_quem_ja_foi_contatado(self):
        with mock.patch.object(migracoes, "VERSAO_BANCO", 10), closing(db.conectar()) as con, con:
            con.executemany("INSERT INTO leads (place_id, telefone, ultimo_contato, destinatario) VALUES (?, ?, ?, ?)", [
                ("novo", "(14) 3333-0001", "", ""), ("antigo", "(14) 3333-0002", "2026-12-01", ""),
                ("sem", "", "", ""), ("celular", "(14) 99999-0001", "", "5514999990001")])
        with closing(db.conectar()) as con:
            self.assertEqual(dict(map(tuple, con.execute("SELECT place_id, destinatario FROM leads"))), {
                "novo": "551433330001", "antigo": "551433330002", "sem": "", "celular": "5514999990001"})
            self.assertEqual(dict(map(tuple, con.execute("SELECT telefone, primeira_abordagem_em FROM destinatarios"))),
                             {"551433330001": None, "551433330002": "2026-12-01"})
