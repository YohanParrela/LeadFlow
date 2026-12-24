"""Telefone fixo com WhatsApp."""
import unittest
from contextlib import closing
from unittest import mock

from leadflow import db, migracoes
from leadflow.leads import classificacao
from leadflow.prospeccao import fila
from tests.test_prospeccao import BancoTemporario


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
