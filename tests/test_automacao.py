import base64
import json
import random
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from leadflow import automacao, config, db, prospeccao, relogio
from leadflow.automacao import estado
from leadflow.http import automacao_api
from leadflow.leads import classificacao, repositorio
from leadflow.prospeccao import audios
from tests.test_prospeccao import BancoCampanhas


class TesteVersoes(unittest.TestCase):
    def test_versoes_modelo_separa_por_tracos(self):
        self.assertEqual(prospeccao.versoes_modelo(" a --- a\n --- \nb\n---\n"), ["a --- a", "b"])
        self.assertEqual(prospeccao.escolher_versao("a\n---\nb", random.Random(1)), "a")


class TestePlano(BancoCampanhas):
    """O que a tela Início promete tem que ser o que o disparo faz."""

    def setUp(self):
        super().setUp()
        with self.con:
            automacao.gravar_estado(self.con, "conexao_estado", "open")
        prospeccao.salvar_config(self.con, {"auto_janelas": "08:00-18:00", "auto_limite_diario": 40, "limite_global": 40})

    def criar(self, pausada=True, limite=40):
        return prospeccao.criar_campanha(self.con, "Teste", self.modelo, None, {}, limite, repositorio.filtrar_leads,
                                         modo="automatico", pausada=pausada)["id"]

    def plano(self, *quando):
        instante = datetime(*quando)
        with mock.patch.object(relogio, "agora", return_value=instante):
            return automacao.plano_disparo(self.con, instante)

    def test_fila_criada_pausada_nao_envia(self):
        self.lead("a", 1)
        campanha = self.criar()
        self.assertEqual(automacao.reservar(self.con, datetime(2026, 12, 7, 10), random.Random(1))["motivo"], "sem_campanha")
        automacao.iniciar_campanha(self.con, campanha)
        self.assertIn("item", automacao.reservar(self.con, datetime(2026, 12, 7, 10), random.Random(1)))

    def test_conta_so_quem_pode_receber(self):
        for i in range(3):
            self.lead(f"ok{i}", i)
        self.lead("nota_baixa", 10, nota=3.0)
        self.lead("sem_revisao", 11)
        self.lead("recusado", 12)
        with self.con:
            self.con.execute("UPDATE leads SET tipo='site_ruim' WHERE place_id IN ('sem_revisao', 'recusado')")
            self.con.execute("UPDATE leads SET site_decisao='nao_mandar' WHERE place_id='recusado'")
        self.criar()
        p = self.plano(2026, 12, 7, 10)
        self.assertEqual((p["prontos"], p["quantas"], p["agora"], p["rodando"], p["fim"]), (3, 3, True, False, "18:00"))

    def test_limite_e_tempo_que_falta(self):
        for i in range(60):
            self.lead(f"l{i}", i)
        self.criar(pausada=False)
        self.assertEqual(self.plano(2026, 12, 7, 8)["quantas"], 40)
        # 11 minutos com 5,5 em média: agora, +5,5 e +11
        self.assertEqual(self.plano(2026, 12, 7, 17, 49)["quantas"], 3)
        prospeccao.salvar_config(self.con, {"auto_limite_diario": 10})
        self.assertEqual(self.plano(2026, 12, 7, 8)["quantas"], 10)

    def test_pula_feriado_e_fim_de_semana(self):
        self.lead("a", 1)
        self.criar()
        p = self.plano(2026, 12, 24, 19)  # quinta à noite; sexta é Natal
        self.assertEqual((p["data"], p["inicio"], p["agora"]), ("2026-12-28", "08:00", False))

    def test_previsao_do_retorno_pula_feriado_e_fim_de_semana(self):
        prospeccao.criar_modelo(self.con, "Retorno", "retorno", "Oi de novo", dias_retorno=3)
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True})
        telefone = self.lead("a", 1, status="contatado")
        with self.con:
            self.con.execute("UPDATE leads SET ultimo_contato='2026-12-22', proximo_contato='2026-12-25' WHERE place_id='a'")
            self.con.execute("UPDATE destinatarios SET primeira_abordagem_em='2026-12-22 10:00:00' WHERE telefone=?", (telefone,))
            self.con.execute("""
                INSERT INTO mensagens (place_id, destinatario, autor, texto, quando, canal, situacao, etapa)
                VALUES ('a', ?, 'eu', 'Oi', '2026-12-22 10:00:00', 'evolution', 'enviada', 'abordagem')
            """, (telefone,))
        for agora in (datetime(2026, 12, 23, 10), datetime(2026, 12, 25, 10)):  # 25 é Natal, sexta
            previsto = automacao.painel_followups(self.con, agora)["proximos"][0]
            self.assertEqual(previsto["data"], "2026-12-28")
            self.assertIn("em 28/12", previsto["texto"])

    def test_limite_de_hoje_gasto_passa_para_o_proximo_dia(self):
        self.lead("a", 1)
        self.lead("b", 2)
        self.criar(pausada=False)
        prospeccao.salvar_config(self.con, {"auto_limite_diario": 1})
        self.assertIn("item", automacao.reservar(self.con, datetime(2026, 12, 7, 10), random.Random(1)))
        p = self.plano(2026, 12, 7, 11)
        self.assertEqual((p["data"], p["quantas"], p["enviadas_hoje"]), ("2026-12-08", 1, 1))

    def test_sem_campanha(self):
        p = self.plano(2026, 12, 7, 10)
        self.assertEqual((p["automaticas"], p["quantas"], p["rodando"]), ([], 0, False))

    def test_nao_promete_quem_o_disparo_bloquearia(self):
        self.lead("a", 1)
        parou = self.lead("parou", 2)
        self.criar()
        with self.con:
            self.con.execute("UPDATE destinatarios SET contato='negada' WHERE telefone=?", (parou,))
        self.assertEqual(self.plano(2026, 12, 7, 10)["proximos"], ["A"])

    def enfileirar(self):
        return prospeccao.enfileirar_novos(self.con, repositorio.filtrar_leads)

    def filas(self):
        return [tuple(r) for r in self.con.execute("""
            SELECT c.estado, COUNT(f.id) FROM campanhas c LEFT JOIN fila f ON f.campanha_id=c.id GROUP BY c.id ORDER BY c.id
        """)]

    def test_leads_da_busca_entram_na_fila_sem_comecar_a_enviar(self):
        self.lead("a", 1)
        self.assertEqual(self.enfileirar(), 1)
        self.assertEqual(self.filas(), [("pausada", 1)])
        self.lead("b", 2)
        self.assertEqual(self.enfileirar(), 1)
        self.assertEqual(self.enfileirar(), 0)
        self.assertEqual(self.filas(), [("pausada", 2)])

    def test_nicho_novo_entra_mesmo_com_campanha_de_outro_nicho(self):
        self.lead("a", 1)
        prospeccao.criar_campanha(self.con, "Bauru", self.modelo, None, {"cidade": "Bauru"}, 40,
                                  repositorio.filtrar_leads, modo="automatico")
        self.lead("b", 2)
        self.lead("c", 3, cidade="Jaú")
        self.assertEqual(self.enfileirar(), 2)
        self.assertEqual(self.filas(), [("ativa", 2), ("ativa", 1)])  # você já tinha clicado em Iniciar

    def test_campanha_pausada_por_voce_nao_e_ligada_por_uma_busca(self):
        self.lead("a", 1)
        campanha = self.criar(pausada=False)
        automacao.pausar_campanha(self.con, campanha)
        self.lead("b", 2)
        self.enfileirar()
        self.assertEqual(self.filas(), [("pausada", 2)])

    def test_sem_mensagem_cadastrada_nao_monta_fila(self):
        self.lead("a", 1)
        prospeccao.editar_modelo(self.con, self.modelo, {"arquivado": True})
        with self.assertRaises(ValueError):
            self.enfileirar()


class TesteAutomacao(BancoCampanhas):
    def setUp(self):
        super().setUp()
        self.auto = automacao
        self.instante = datetime(2026, 12, 7, 10)
        self.rng = random.Random(1)
        patch_relogio = mock.patch.object(relogio, "agora", side_effect=lambda: self.instante)
        patch_relogio.start()
        self.addCleanup(patch_relogio.stop)
        with self.con:
            automacao.gravar_estado(self.con, "conexao_estado", "open")

    def campanha(self, nome="Campanha", filtros=None, limite=30, modo="automatico"):
        return prospeccao.criar_campanha(
            self.con, nome, self.modelo, None, filtros or {}, limite, repositorio.filtrar_leads, modo=modo
        )["id"]

    def avancar(self, minutos=8):
        self.instante += timedelta(minutes=minutos)

    def reservar(self):
        return self.auto.reservar(self.con, self.instante, self.rng)

    def item(self, reserva):
        return self.con.execute("SELECT * FROM fila WHERE id=?", (reserva["item"]["id"],)).fetchone()

    def confirmar(self, reserva, id_externo="msg-1"):
        return self.auto.confirmar(
            self.con, reserva["item"]["id"], reserva["item"]["chave"], reserva["texto"], id_externo
        )

    def falhou(self, reserva, motivo):
        return self.auto.falhou(self.con, reserva["item"]["id"], reserva["item"]["chave"], motivo)

    def campanha_com_audio(self):
        pasta = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(mock.patch.object(audios, "PASTA_AUDIOS", pasta))
        self.arquivo_audio = pasta / "oferta.ogg"
        self.arquivo_audio.write_bytes(b"OggS" + bytes(range(32)))
        audio_id = prospeccao.cadastrar_audio(self.con, "Oferta", "oferta.ogg")
        modelo = prospeccao.criar_modelo(self.con, "Pedir áudio", "pedido_audio", "Posso enviar um áudio?")
        campanha = prospeccao.criar_campanha(
            self.con, "Com áudio", modelo, audio_id, {}, 30, repositorio.filtrar_leads, modo="automatico"
        )["id"]
        return campanha, audio_id

    def responder(self, telefone, texto, id_externo):
        return self.auto.registrar_resposta(
            self.con, telefone, texto, id_externo, normalizar=classificacao.whatsapp, instante=self.instante
        )

    def preparar_audio(self, reserva):
        return self.auto.preparar_audio(self.con, reserva["item"]["id"], reserva["item"]["chave"])

    def estado_audio(self, telefone):
        return self.con.execute("SELECT audio FROM destinatarios WHERE telefone=?", (telefone,)).fetchone()[0]

    def modelo_contextual(self, contexto):
        prospeccao.criar_modelo(self.con, contexto, "retorno", f"Retorno de {contexto} para {{empresa}}",
                               contexto_retorno=contexto)

    def test_followup_contextual_usa_o_ultimo_envio_e_so_uma_vez(self):
        telefone = self.lead("a", 1)
        for contexto in ("abordagem", "audio", "previa", "proposta"):
            self.modelo_contextual(contexto)
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True, "auto_dias": "1-7"})
        prospeccao.confirmar_envio(self.con, "a", "Olá!", "abordagem-a")
        self.instante += timedelta(days=2)
        self.assertTrue(self.reservar()["nada"])
        self.instante += timedelta(days=1)
        retorno = self.reservar()
        self.assertIn("Retorno de abordagem", retorno["texto"])
        item = retorno["item"]
        self.assertEqual(self.auto.revalidar_followup(self.con, item["id"], item["chave"], self.instante),
                         {"enviar": True})
        self.assertEqual(self.auto.revalidar_followup(self.con, item["id"], item["chave"], self.instante),
                         {"enviar": False})
        self.confirmar(retorno, "fu-abordagem")
        self.instante += timedelta(days=1)
        self.responder(telefone, "Pode mandar o áudio", "cliente-a")
        prospeccao.confirmar_envio(self.con, "a", "Áudio", "audio-a", etapa="pos_audio")
        self.instante += timedelta(days=3)
        retorno = self.reservar()
        self.assertIn("Retorno de audio", retorno["texto"])
        item = retorno["item"]
        self.assertEqual(self.auto.revalidar_followup(self.con, item["id"], item["chave"], self.instante),
                         {"enviar": True})
        self.assertEqual(self.auto.revalidar_followup(self.con, item["id"], item["chave"], self.instante),
                         {"enviar": False})
        self.confirmar(retorno, "fu-audio")
        self.instante += timedelta(days=1)
        self.responder(telefone, "Quero a prévia", "cliente-b")
        prospeccao.confirmar_envio(self.con, "a", "Prévia enviada", "previa-a", etapa="previa_enviada")
        self.instante += timedelta(days=3)
        retorno = self.reservar()
        self.assertIn("Retorno de previa", retorno["texto"])
        item = retorno["item"]
        self.assertEqual(self.auto.revalidar_followup(self.con, item["id"], item["chave"], self.instante),
                         {"enviar": True})
        self.assertEqual(self.auto.revalidar_followup(self.con, item["id"], item["chave"], self.instante),
                         {"enviar": False})
        self.confirmar(retorno, "fu-previa")
        self.instante += timedelta(days=1)
        self.responder(telefone, "Quanto fica?", "cliente-c")
        prospeccao.confirmar_envio(self.con, "a", "Proposta enviada", "proposta-a", etapa="proposta_enviada")
        self.instante += timedelta(days=3)
        retorno = self.reservar()
        self.assertIn("Retorno de proposta", retorno["texto"])
        item = retorno["item"]
        self.assertEqual(self.auto.revalidar_followup(self.con, item["id"], item["chave"], self.instante),
                         {"enviar": True})
        self.assertEqual(self.auto.revalidar_followup(self.con, item["id"], item["chave"], self.instante),
                         {"enviar": False})
        self.confirmar(retorno, "fu-proposta")
        self.instante += timedelta(days=5)
        self.assertTrue(self.reservar()["nada"])

    def test_followup_contextual_respeita_resposta_etapa_nova_e_modelo_ausente(self):
        telefone = self.lead("a", 1)
        self.modelo_contextual("previa")
        prospeccao.criar_modelo(self.con, "Legado", "retorno", "Retorno genérico", 3)
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True, "auto_dias": "1-7"})
        prospeccao.confirmar_envio(self.con, "a", "Olá!", "abordagem-a")
        self.instante += timedelta(days=3)
        # Sem modelo da situação "abordagem", o lead segue o retorno por dia em vez de ficar sem follow-up.
        legado = self.reservar()
        self.assertEqual(legado["texto"], "Retorno genérico")
        self.confirmar(legado, "fu-legado")
        self.responder(telefone, "Quero a prévia", "cliente-a")
        prospeccao.confirmar_envio(self.con, "a", "Prévia enviada", "previa-a", etapa="previa_enviada")
        self.instante += timedelta(days=2)
        prospeccao.confirmar_envio(self.con, "a", "Proposta enviada", "proposta-a", etapa="proposta_enviada")
        self.instante += timedelta(days=1)
        self.assertTrue(self.reservar()["nada"])
        self.modelo_contextual("proposta")
        self.instante += timedelta(days=2)
        retorno = self.reservar()
        self.assertIn("Retorno de proposta", retorno["texto"])
        self.responder(telefone, "Vou fechar", "cliente-b")
        self.assertEqual(self.auto.revalidar_followup(self.con, retorno["item"]["id"], retorno["item"]["chave"],
                                                     self.instante), {"enviar": False})
        self.assertEqual(self.item(retorno)["estado"], "pulado")

    def test_feriado_nacional_nao_dispara_mas_a_ia_responde(self):
        self.lead("a", 1)
        self.campanha()
        self.instante = datetime(2026, 12, 25, 10)
        self.assertEqual(self.reservar()["motivo"], "fora_da_janela")
        self.assertTrue(estado.ia_pode_responder(prospeccao.ler_config(self.con), self.instante))
        self.instante = datetime(2026, 12, 28, 10)
        self.assertEqual(self.item(self.reservar())["place_id"], "a")

    def test_retorno_atrasado_mantem_a_distancia_do_proximo(self):
        self.lead("a", 1)
        for dia in (3, 7):
            prospeccao.criar_modelo(self.con, f"Dia {dia}", "retorno", f"Retorno do dia {dia}",
                                    contexto_retorno="abordagem", dias_situacao=dia)
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True, "auto_dias": "1-7"})
        prospeccao.confirmar_envio(self.con, "a", "Olá!", "abordagem-a")
        self.instante += timedelta(days=8)
        self.enviar_followup(self.reservar(), "fu-3")
        for _ in range(3):
            self.instante += timedelta(days=1)
            self.assertTrue(self.reservar().get("nada"))
        self.instante += timedelta(days=1)
        self.assertEqual(self.reservar()["texto"], "Retorno do dia 7")

    def test_retorno_conta_uma_vez_no_limite_do_chip(self):
        self.lead("a", 1)
        self.modelo_contextual("abordagem")
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True, "auto_dias": "1-7"})
        prospeccao.confirmar_envio(self.con, "a", "Olá!", "abordagem-a")
        self.instante += timedelta(days=3)
        self.enviar_followup(self.reservar(), "fu-1")
        self.assertEqual(estado._envios_do_chip_hoje(self.con, self.instante), 1)

    def previsao(self, place_id="a"):
        return automacao.previsao_lead(self.con, place_id, self.instante)

    def enviar_followup(self, reserva, id_externo):
        item = reserva["item"]
        self.assertEqual(self.auto.revalidar_followup(self.con, item["id"], item["chave"], self.instante),
                         {"enviar": True})
        self.confirmar(reserva, id_externo)

    def test_situacao_com_varios_passos_envia_cada_um_no_seu_dia(self):
        self.lead("a", 1)
        for dias in (3, 7):
            prospeccao.criar_modelo(self.con, f"Proposta {dias}d", "retorno", f"Proposta {dias}d para {{empresa}}",
                                   contexto_retorno="proposta", dias_situacao=dias)
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True, "auto_dias": "1-7"})
        prospeccao.confirmar_envio(self.con, "a", "Proposta enviada", "proposta-a", etapa="proposta_enviada")
        previsto = self.previsao()
        self.assertEqual((previsto["estado"], previsto["data"], previsto["indice"], previsto["total"]),
                         ("agendado", "2026-12-10", 1, 2))
        self.assertIn("Vai receber o 1º follow-up de 2 em 10/12", previsto["texto"])
        self.instante += timedelta(days=3)
        self.assertEqual(self.previsao()["estado"], "pronto")
        primeiro = self.reservar()
        self.assertEqual((primeiro["texto"], primeiro["dias_retorno"]), ("Proposta 3d para A", 3))
        self.enviar_followup(primeiro, "fu-3")
        self.assertEqual(self.con.execute("SELECT proximo_contato FROM leads").fetchone()[0], "2026-12-14")
        self.assertEqual(self.previsao()["data"], "2026-12-14")
        self.instante += timedelta(days=3)
        self.assertTrue(self.reservar()["nada"])
        self.instante += timedelta(days=1)
        segundo = self.reservar()
        self.assertEqual(segundo["texto"], "Proposta 7d para A")
        self.enviar_followup(segundo, "fu-7")
        self.assertEqual(self.con.execute("SELECT proximo_contato FROM leads").fetchone()[0], "")
        self.assertEqual(self.previsao()["estado"], "concluido")
        self.instante += timedelta(days=10)
        self.assertTrue(self.reservar()["nada"])

    def test_mudanca_manual_de_status_encerra_o_followup_da_primeira_mensagem(self):
        self.lead("a", 1)
        self.modelo_contextual("abordagem")
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True, "auto_dias": "1-7"})
        prospeccao.confirmar_envio(self.con, "a", "Olá!", "abordagem-a")
        repositorio.atualizar_lead(self.con, "a", {"status": "interessado"})
        self.instante += timedelta(days=3)
        self.assertTrue(self.reservar()["nada"])
        previsto = self.previsao()
        self.assertEqual((previsto["estado"], previsto["motivo"]), ("bloqueado", "status"))
        self.assertIn("o status é Interessado", previsto["texto"])

    def test_arquivar_o_modelo_da_situacao_devolve_o_lead_ao_retorno_por_dia(self):
        self.lead("a", 1)
        prospeccao.criar_modelo(self.con, "Por dia", "retorno", "Retorno de 5 dias", 5)
        modelo = prospeccao.criar_modelo(self.con, "Abordagem", "retorno", "Retorno da abordagem",
                                         contexto_retorno="abordagem")
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True, "auto_dias": "1-7"})
        prospeccao.confirmar_envio(self.con, "a", "Olá!", "abordagem-a")
        prospeccao.editar_modelo(self.con, modelo, {"arquivado": 1})
        self.instante += timedelta(days=3)
        self.assertTrue(self.reservar()["nada"])
        previsto = self.previsao()
        self.assertEqual((previsto["sistema"], previsto["data"], previsto["passo"]), ("marcos", "2026-12-12", 5))
        self.instante += timedelta(days=2)
        self.assertEqual(self.reservar()["texto"], "Retorno de 5 dias")

    def test_modelo_com_dado_faltando_aparece_como_problema_e_nao_conta_como_pronto(self):
        self.lead("a", 1, cidade="")
        prospeccao.criar_modelo(self.con, "Abordagem", "retorno", "Oi, aí em {cidade}?", contexto_retorno="abordagem")
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True, "auto_dias": "1-7"})
        prospeccao.confirmar_envio(self.con, "a", "Olá!", "abordagem-a")
        self.instante += timedelta(days=3)
        self.assertEqual(automacao.contar_elegiveis_followup(self.con, self.instante), 0)
        self.assertTrue(self.reservar()["nada"])
        painel = automacao.painel_followups(self.con, self.instante)
        self.assertEqual(painel["proximos"], [])
        self.assertEqual([(p["place_id"], p["motivo"], p["faltando"]) for p in painel["atencao"]],
                         [("a", "campo_faltando", ["cidade"])])
        self.assertIn("{cidade}", painel["atencao"][0]["texto"])

    def test_previsao_bate_com_o_que_o_disparo_reserva_a_cada_dia(self):
        telefones = {pid: self.lead(pid, n) for n, pid in enumerate(("a", "b", "c"), 1)}
        prospeccao.criar_modelo(self.con, "Dia 4", "retorno", "Retorno 4d", 4)
        prospeccao.criar_modelo(self.con, "Dia 9", "retorno", "Retorno 9d", 9)
        for dias in (2, 6):
            prospeccao.criar_modelo(self.con, f"Prévia {dias}d", "retorno", f"Prévia {dias}d",
                                   contexto_retorno="previa", dias_situacao=dias)
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True, "auto_dias": "1-7",
                                            "auto_intervalo_min": 1, "auto_intervalo_max": 1})
        for pid in telefones:
            prospeccao.confirmar_envio(self.con, pid, "Olá!", f"abordagem-{pid}")
        self.instante += timedelta(days=1)
        self.responder(telefones["b"], "Quero ver", "cliente-b")
        prospeccao.confirmar_envio(self.con, "b", "Prévia", "previa-b", etapa="previa_enviada")
        n = 0
        for _ in range(14):
            self.instante += timedelta(days=1)
            previstos = {pid for pid in telefones if self.previsao(pid)["estado"] == "pronto"}
            reservados = set()
            while not (reserva := self.reservar()).get("nada"):
                reservados.add(reserva["telefone"])
                if reserva.get("contexto_retorno"):
                    self.enviar_followup(reserva, f"fu-{n}")
                else:
                    self.confirmar(reserva, f"fu-{n}")
                n += 1
                self.avancar(2)
            with self.subTest(dia=self.instante.date().isoformat()):
                self.assertEqual({telefones[pid] for pid in previstos}, reservados)
        self.assertEqual(n, 6)  # a e c: dias 4 e 9; b: prévia nos dias 2 e 6

    def acompanhar_dias(self, dias, pids=("a",)):
        """Dia a dia, o que a tela diz que sai hoje é o que o disparo reserva. Devolve os textos enviados."""
        enviados = []
        for _ in range(dias):
            self.instante += timedelta(days=1)
            previstos = {pid for pid in pids if self.previsao(pid)["estado"] == "pronto"}
            reservados = set()
            while not (reserva := self.reservar()).get("nada"):
                reservados.add(self.item(reserva)["place_id"])
                if reserva.get("contexto_retorno"):
                    self.enviar_followup(reserva, f"fu-{len(enviados)}")
                else:
                    self.confirmar(reserva, f"fu-{len(enviados)}")
                enviados.append((self.instante.date().isoformat(), reserva["texto"]))
                self.avancar(2)
            with self.subTest(dia=self.instante.date().isoformat()):
                self.assertEqual(previstos, reservados)
        return enviados

    def test_sem_interesse_depois_da_primeira_mensagem_recebe_o_retorno_frio(self):
        telefone = self.lead("a", 1)
        self.modelo_contextual("abordagem")
        prospeccao.criar_modelo(self.con, "Dia 30", "retorno", "Retorno 30d", 30)
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True, "auto_dias": "1-7"})
        prospeccao.confirmar_envio(self.con, "a", "Olá!", "abordagem-a")
        self.instante += timedelta(days=1)
        self.responder(telefone, "Não tenho interesse", "cliente-a")
        repositorio.atualizar_lead(self.con, "a", {"status": "sem interesse"})
        previsto = self.previsao()
        self.assertEqual((previsto["sistema"], previsto["passo"], previsto["data"]), ("marcos", 30, "2027-01-06"))
        self.assertEqual(self.acompanhar_dias(32), [("2027-01-06", "Retorno 30d")])

    def test_sem_interesse_marcado_na_mao_sai_da_situacao_e_recebe_o_retorno_frio(self):
        self.lead("a", 1)
        self.modelo_contextual("abordagem")
        prospeccao.criar_modelo(self.con, "Dia 30", "retorno", "Retorno 30d", 30)
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True, "auto_dias": "1-7"})
        prospeccao.confirmar_envio(self.con, "a", "Olá!", "abordagem-a")
        repositorio.atualizar_lead(self.con, "a", {"status": "sem interesse"})
        self.assertEqual(self.previsao()["sistema"], "marcos")
        self.assertEqual(self.acompanhar_dias(32), [("2027-01-06", "Retorno 30d")])

    def test_mensagem_manual_encerra_a_situacao_e_o_lead_segue_o_retorno_por_dia(self):
        self.lead("a", 1)
        self.modelo_contextual("abordagem")
        prospeccao.criar_modelo(self.con, "Dia 10", "retorno", "Retorno 10d", 10)
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True, "auto_dias": "1-7"})
        prospeccao.confirmar_envio(self.con, "a", "Olá!", "abordagem-a")
        self.instante += timedelta(days=1)
        prospeccao.confirmar_envio(self.con, "a", "Oi de novo", "manual-a")
        previsto = self.previsao()
        self.assertEqual((previsto["sistema"], previsto["passo"], previsto["data"]), ("marcos", 10, "2026-12-17"))
        self.assertNotIn("respondeu", previsto["texto"])
        self.assertEqual(self.acompanhar_dias(12), [("2026-12-17", "Retorno 10d")])

    def test_sem_retorno_por_dia_a_mensagem_manual_explica_o_que_falta(self):
        self.lead("a", 1)
        self.modelo_contextual("abordagem")
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True, "auto_dias": "1-7"})
        prospeccao.confirmar_envio(self.con, "a", "Olá!", "abordagem-a")
        self.instante += timedelta(days=1)
        prospeccao.confirmar_envio(self.con, "a", "Oi de novo", "manual-a")
        previsto = self.previsao()
        self.assertEqual(previsto["motivo"], "sem_cadencia")
        self.assertIn("Crie um follow-up da primeira mensagem", previsto["texto"])

    def test_previsao_de_marcos_atrasados_mostra_o_marco_que_vai_sair(self):
        self.lead("a", 1)
        prospeccao.criar_modelo(self.con, "Dia 3", "retorno", "Retorno 3d", 3)
        prospeccao.criar_modelo(self.con, "Dia 7", "retorno", "Retorno 7d", 7)
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True, "auto_dias": "1-7"})
        prospeccao.confirmar_envio(self.con, "a", "Olá!", "abordagem-a")
        repositorio.atualizar_lead(self.con, "a", {"proximo_contato": "2026-12-16"})
        previsto = self.previsao()
        self.assertEqual((previsto["passo"], previsto["data"]), (7, "2026-12-16"))
        self.assertEqual(self.acompanhar_dias(10), [("2026-12-16", "Retorno 7d")])

    def test_sem_interesse_sem_retorno_longo_explica_o_minimo(self):
        self.lead("a", 1)
        prospeccao.criar_modelo(self.con, "Dia 3", "retorno", "Retorno 3d", 3)
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True, "auto_dias": "1-7"})
        prospeccao.confirmar_envio(self.con, "a", "Olá!", "abordagem-a")
        repositorio.atualizar_lead(self.con, "a", {"status": "sem interesse"})
        previsto = self.previsao()
        self.assertEqual(previsto["motivo"], "sem_marco_frio")
        self.assertIn("a partir de 30 dias", previsto["texto"])

    def test_lead_descartado_nao_recebe_e_a_tela_diz_por_que(self):
        self.lead("a", 1)
        self.modelo_contextual("abordagem")
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True, "auto_dias": "1-7"})
        prospeccao.confirmar_envio(self.con, "a", "Olá!", "abordagem-a")
        repositorio.atualizar_lead(self.con, "a", {"status": "descartado"})
        previsto = self.previsao()
        self.assertEqual((previsto["motivo"], previsto["texto"]),
                         ("descartado", "Descartado: não recebe follow-up automático."))
        self.assertEqual(self.acompanhar_dias(5), [])

    def test_desfazer_marcacao_restaura_o_retorno_anterior(self):
        self.lead("a", 1)
        self.modelo_contextual("abordagem")
        self.modelo_contextual("previa")
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True, "auto_dias": "1-7"})
        prospeccao.confirmar_envio(self.con, "a", "Olá!", "abordagem-a")
        self.instante += timedelta(days=1)
        prospeccao.confirmar_envio(self.con, "a", "Prévia enviada", "previa-a", etapa="previa_enviada")
        desfeito = prospeccao.desfazer_envio(self.con, "previa-a")
        self.assertEqual(desfeito["proximo_contato"], "2026-12-10")
        self.instante += timedelta(days=2)
        self.assertIn("Retorno de abordagem", self.reservar()["texto"])

    def test_confirmacao_tardia_depois_de_descadastro_deixa_sem_retorno(self):
        telefone = self.lead("a", 1)
        self.campanha()
        reserva = self.reservar()
        self.responder(telefone, "Pare", "descadastro")
        self.confirmar(reserva)
        lead = self.con.execute("SELECT proximo_contato FROM leads WHERE place_id='a'").fetchone()
        self.assertEqual(lead["proximo_contato"], "")

    def test_resposta_antes_da_confirmacao_do_audio_encerra_o_followup(self):
        telefone = self.lead("a", 1)
        self.modelo_contextual("audio")
        self.campanha_com_audio()
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True})
        self.confirmar(self.reservar())
        self.avancar()
        self.responder(telefone, "Pode mandar o áudio", "aceite")
        self.avancar()
        audio = self.reservar()
        self.preparar_audio(audio)
        self.avancar(minutos=1)
        self.responder(telefone, "Recebi e quero a prévia", "ouviu")
        self.confirmar(audio, "audio-1")
        self.instante += timedelta(days=3)
        self.assertTrue(self.reservar()["nada"])

    def test_confirmacao_tardia_do_audio_preserva_a_proposta_enviada_depois(self):
        telefone = self.lead("a", 1)
        for contexto in ("audio", "proposta"):
            self.modelo_contextual(contexto)
        self.campanha_com_audio()
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True})
        self.confirmar(self.reservar())
        self.avancar()
        self.responder(telefone, "Pode mandar o áudio", "aceite")
        self.avancar()
        audio = self.reservar()
        self.preparar_audio(audio)
        self.avancar(minutos=1)
        prospeccao.confirmar_envio(self.con, "a", "Proposta enviada", "proposta-a", etapa="proposta_enviada")
        self.confirmar(audio, "audio-1")
        self.instante += timedelta(days=3)
        self.assertIn("Retorno de proposta", self.reservar()["texto"])

    def test_resposta_ao_followup_da_abordagem_dispara_o_audio_da_campanha(self):
        telefone = self.lead("a", 1)
        self.modelo_contextual("abordagem")
        campanha, _ = self.campanha_com_audio()
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True})
        self.confirmar(self.reservar())
        self.instante += timedelta(days=3)
        retorno = self.reservar()
        item = retorno["item"]
        self.assertEqual(self.auto.revalidar_followup(self.con, item["id"], item["chave"], self.instante),
                         {"enviar": True})
        self.confirmar(retorno, "lembrete")
        self.responder(telefone, "Pode mandar o áudio", "aceite")
        self.avancar()
        proximo = self.reservar()
        self.assertEqual((proximo["tipo"], proximo["campanha_id"]), ("audio", campanha))

    def test_followup_incerto_aguarda_resolucao_antes_de_nova_reserva(self):
        self.lead("a", 1)
        self.modelo_contextual("previa")
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True})
        prospeccao.confirmar_envio(self.con, "a", "Prévia enviada", "previa-a", etapa="previa_enviada")
        self.instante += timedelta(days=3)
        retorno = self.reservar()
        self.avancar(minutos=11)
        self.assertTrue(self.reservar()["nada"])
        self.assertEqual(self.item(retorno)["estado"], "incerto")
        self.auto.resolver_incerto(self.con, retorno["item"]["id"], False)
        nova = self.reservar()
        self.assertEqual(nova["texto"], retorno["texto"])
        self.assertNotEqual(nova["item"]["chave"], retorno["item"]["chave"])
        item = nova["item"]
        self.assertEqual(self.auto.revalidar_followup(self.con, item["id"], item["chave"], self.instante),
                         {"enviar": True})
        self.falhou(nova, "erro_envio")
        self.avancar()
        self.assertIn("Retorno de previa", self.reservar()["texto"])

    def test_aceite_anterior_a_reserva_no_mesmo_segundo_nao_cancela_followup(self):
        telefone = self.lead("a", 1)
        self.modelo_contextual("audio")
        self.campanha_com_audio()
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True})
        self.confirmar(self.reservar())
        self.avancar()
        self.responder(telefone, "Pode mandar o áudio", "aceite")
        audio = self.reservar()
        self.preparar_audio(audio)
        self.confirmar(audio, "audio-1")
        self.instante += timedelta(days=3)
        self.assertIn("Retorno de audio", self.reservar()["texto"])

    def test_modelo_alterado_apos_reserva_precisa_de_novo_texto(self):
        self.lead("a", 1)
        modelo = prospeccao.criar_modelo(self.con, "Prévia", "retorno", "Texto anterior", contexto_retorno="previa")
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True})
        prospeccao.confirmar_envio(self.con, "a", "Prévia enviada", "previa-a", etapa="previa_enviada")
        self.instante += timedelta(days=3)
        retorno = self.reservar()["item"]
        prospeccao.editar_modelo(self.con, modelo, {"texto": "Texto atualizado"})
        self.assertEqual(self.auto.revalidar_followup(self.con, retorno["id"], retorno["chave"], self.instante),
                         {"enviar": False})
        self.avancar()
        self.assertEqual(self.reservar()["texto"], "Texto atualizado")

    def test_recusa_de_audio_em_frase_composta(self):
        telefone = self.lead("a", 1)
        self.campanha_com_audio()
        self.confirmar(self.reservar())
        self.avancar()
        self.responder(telefone, "Não, prefiro só texto. Obrigado!", "recusa")
        self.assertEqual(self.estado_audio(telefone), "recusado")
        self.assertTrue(self.reservar()["nada"])

    def test_resposta_sem_legenda_interrompe_followup_sem_aceitar_audio(self):
        telefone = self.lead("a", 1)
        self.modelo_contextual("abordagem")
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True})
        self.campanha_com_audio()
        self.confirmar(self.reservar())
        self.avancar()
        resultado = self.auto.registrar_resposta(
            self.con, telefone, "", "voz", tipo="audio",
            normalizar=classificacao.whatsapp, instante=self.instante,
        )
        self.assertTrue(resultado["encontrado"])
        self.assertEqual(self.estado_audio(telefone), "pedido")
        self.assertEqual(self.con.execute("SELECT tipo FROM mensagens WHERE id_externo='voz'").fetchone()[0], "audio")
        self.instante += timedelta(days=3)
        self.assertTrue(self.reservar()["nada"])

    def test_workflow_revalida_followup_antes_do_envio(self):
        fluxo = json.loads((config.PASTA / "n8n" / "disparo.json").read_text(encoding="utf-8"))
        nos = {no["name"]: no for no in fluxo["nodes"]}
        conexoes = fluxo["connections"]
        self.assertIn("followup_contextual: true", nos["Pedir lead ao LeadFlow"]["parameters"]["jsonBody"])
        self.assertEqual(conexoes["É áudio?"]["main"][1][0]["node"], "É follow-up por situação?")
        self.assertEqual(conexoes["É follow-up por situação?"]["main"][0][0]["node"], "Revalidar follow-up")
        self.assertEqual(conexoes["Revalidar follow-up"]["main"][0][0]["node"], "Ainda deve enviar?")
        self.assertEqual(conexoes["Ainda deve enviar?"]["main"][0][0]["node"], "Enviar mensagem")
        self.assertEqual(conexoes["Ainda deve enviar?"]["main"][1], [])

    def test_audio_envia_em_qualquer_resposta_e_avanca_apos_confirmacao(self):
        telefone = self.lead("a", 1)
        campanha, audio_id = self.campanha_com_audio()
        pedido = self.reservar()
        self.assertNotIn("audio", pedido)
        self.responder(telefone, "Oi", "sem-pedido-confirmado")
        self.assertEqual(self.estado_audio(telefone), "nao_pedido")
        self.confirmar(pedido)
        self.assertEqual(self.estado_audio(telefone), "pedido")
        self.avancar()
        self.responder(telefone, "Qual o assunto?", "duvida")
        self.assertTrue(self.responder(telefone, "Qual o assunto?", "duvida")["repetida"])
        self.assertEqual(self.estado_audio(telefone), "aceito")
        self.responder(telefone, "Oi, pode falar!", "segunda-msg")
        reserva = self.reservar()
        self.assertEqual((reserva["tipo"], reserva["campanha_id"], reserva["telefone"]), ("audio", campanha, telefone))
        self.assertEqual(base64.b64decode(self.preparar_audio(reserva)["audio"]), self.arquivo_audio.read_bytes())
        with self.assertRaises(prospeccao.ConflitoProspeccao):
            self.preparar_audio(reserva)
        sql = "SELECT tipo, etapa, audio_id FROM mensagens WHERE autor='eu' ORDER BY id"
        self.assertEqual(list(map(tuple, self.con.execute(sql))), [("texto", "pedido_audio", None)])
        for _ in range(2):
            self.assertEqual(self.confirmar(reserva, "voz-1"), {"ok": True})
        self.assertEqual(
            list(map(tuple, self.con.execute(sql))),
            [("texto", "pedido_audio", None), ("audio", "pos_audio", audio_id)],
        )
        self.assertEqual(self.reservar()["motivo"], "intervalo")
        self.avancar()
        self.responder(telefone, "Pode mandar", "mais-uma")
        self.assertEqual(self.reservar()["motivo"], "vazia")

    def test_audio_sai_mesmo_apos_atingir_limite_de_primeiras_mensagens_e_para_abordagem_anterior(self):
        telefone = self.lead("a", 1)
        pasta = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(mock.patch.object(audios, "PASTA_AUDIOS", pasta))
        (pasta / "oferta.ogg").write_bytes(b"OggS-teste")
        audio_id = prospeccao.cadastrar_audio(self.con, "Oferta", "oferta.ogg")
        campanha = self.campanha("Limite 1", limite=1)
        prospeccao.salvar_config(self.con, {"auto_limite_diario": 1})
        primeiro = self.reservar()
        self.assertNotIn("Posso enviar um áudio?", primeiro["texto"])
        self.confirmar(primeiro)
        prospeccao.editar_campanha(self.con, campanha, {"audio_id": audio_id})
        self.avancar()
        self.responder(telefone, "Oi, bom dia!", "resp-1")
        reserva = self.reservar()
        self.assertEqual((reserva["tipo"], reserva["telefone"]), ("audio", telefone))

    def test_audio_aberto_impede_outro_envio_e_falha_segura_permite_nova_reserva(self):
        telefone_a = self.lead("a", 1, cidade="Bauru")
        self.campanha_com_audio()
        self.confirmar(self.reservar())
        self.responder(telefone_a, "Pode enviar", "sim-a")
        self.avancar()
        reserva = self.reservar()
        self.preparar_audio(reserva)
        self.lead("b", 2, cidade="Jaú")
        self.campanha("Outra", {"cidade": "Jaú"})
        self.avancar()
        self.assertEqual(self.reservar()["motivo"], "envio_em_andamento")
        self.falhou(reserva, "erro_envio")
        self.assertIsNone(self.con.execute("SELECT 1 FROM mensagens WHERE etapa='pos_audio'").fetchone())
        nova = self.reservar()
        self.assertNotEqual(nova["item"]["chave"], reserva["item"]["chave"])
        self.assertIn("audio", self.preparar_audio(nova))

    def test_recusa_impede_audio_ja_reservado(self):
        telefone = self.lead("a", 1)
        self.campanha_com_audio()
        self.confirmar(self.reservar())
        self.responder(telefone, "Pode mandar", "aceite")
        self.avancar()
        reserva = self.reservar()
        self.responder(telefone, "Não, obrigado", "recusa")
        self.assertEqual(self.estado_audio(telefone), "recusado")
        with self.assertRaises(prospeccao.ConflitoProspeccao):
            self.preparar_audio(reserva)
        self.assertEqual(self.item(reserva)["estado"], "bloqueado")

    def test_descadastro_cancela_audio_aceito(self):
        telefone = self.lead("a", 1)
        self.campanha_com_audio()
        self.confirmar(self.reservar())
        self.responder(telefone, "Sim", "aceite")
        self.assertTrue(self.responder(telefone, "Pare", "descadastro")["descadastro"])
        self.avancar()
        self.assertEqual(self.reservar()["motivo"], "vazia")
        self.assertEqual(self.con.execute("SELECT motivo FROM fila WHERE tipo='audio'").fetchone()[0], "descadastrado")

    def test_audio_alterado_pausa_campanha_ate_restaurar_o_arquivo(self):
        telefone = self.lead("a", 1)
        campanha, _ = self.campanha_com_audio()
        self.confirmar(self.reservar())
        self.responder(telefone, "Sim", "aceite")
        self.avancar()
        reserva = self.reservar()
        original = self.arquivo_audio.read_bytes()
        self.arquivo_audio.write_bytes(b"outro")
        with self.assertRaises(prospeccao.ConflitoProspeccao):
            self.preparar_audio(reserva)
        self.assertEqual(self.item(reserva)["estado"], "pendente")
        self.assertEqual(
            tuple(self.con.execute("SELECT estado, pausa_motivo FROM campanhas WHERE id=?", (campanha,)).fetchone()),
            ("pausada", "arquivo_audio"),
        )
        self.arquivo_audio.write_bytes(original)
        self.auto.iniciar_campanha(self.con, campanha)
        self.avancar()
        self.assertEqual(base64.b64decode(self.preparar_audio(self.reservar())["audio"]), original)

    def test_remover_audio_da_campanha_cancela_a_reserva_ainda_nao_preparada(self):
        telefone = self.lead("a", 1)
        campanha, _ = self.campanha_com_audio()
        self.confirmar(self.reservar())
        self.responder(telefone, "Sim", "aceite")
        self.avancar()
        reserva = self.reservar()
        self.assertTrue(prospeccao.editar_campanha(self.con, campanha, {"audio_id": None}))
        item = self.item(reserva)
        self.assertEqual((item["estado"], item["motivo"]), ("bloqueado", "audio_alterado"))
        with self.assertRaises(prospeccao.ConflitoProspeccao):
            self.preparar_audio(reserva)

    def test_audio_prioritario_espera_outro_texto_em_andamento(self):
        self.lead("a", 1, cidade="Bauru")
        self.lead("b", 2, cidade="Jaú")
        self.lead("c", 3, cidade="Bauru")
        self.campanha_com_audio()
        primeiro = self.reservar()
        telefone = primeiro["telefone"]
        self.confirmar(primeiro)
        self.avancar()
        segundo = self.reservar()
        self.responder(telefone, "Sim", "aceite")
        self.avancar()
        self.assertEqual(self.reservar()["motivo"], "envio_em_andamento")
        self.confirmar(segundo, "msg-2")
        self.assertEqual(self.reservar()["tipo"], "audio")

    def test_audio_sem_confirmacao_fica_incerto_sem_reenviar(self):
        telefone = self.lead("a", 1)
        self.campanha_com_audio()
        self.confirmar(self.reservar())
        self.responder(telefone, "Sim", "aceite")
        self.avancar()
        reserva = self.reservar()
        self.preparar_audio(reserva)
        self.avancar(11)
        self.assertEqual(self.reservar()["motivo"], "vazia")
        self.assertEqual(self.item(reserva)["estado"], "incerto")
        self.assertIsNone(self.con.execute("SELECT 1 FROM mensagens WHERE etapa='pos_audio'").fetchone())
        self.auto.resolver_incerto(self.con, reserva["item"]["id"], saiu=True)
        self.assertEqual(self.con.execute("SELECT etapa FROM mensagens ORDER BY id DESC").fetchone()[0], "pos_audio")

    def test_audio_expirado_antes_de_preparar_volta_a_fila_com_nova_chave(self):
        telefone = self.lead("a", 1)
        self.campanha_com_audio()
        self.confirmar(self.reservar())
        self.responder(telefone, "Sim", "aceite")
        self.avancar()
        reserva = self.reservar()
        self.avancar(11)
        nova = self.reservar()
        self.assertEqual(nova["item"]["id"], reserva["item"]["id"])
        self.assertNotEqual(nova["item"]["chave"], reserva["item"]["chave"])
        with self.assertRaises(prospeccao.ConflitoProspeccao):
            self.preparar_audio(reserva)

    def test_fluxo_n8n_so_envia_audio_depois_de_preparar_a_reserva(self):
        fluxo = json.loads((config.PASTA / "n8n" / "disparo.json").read_text(encoding="utf-8"))
        nos = {no["name"]: no for no in fluxo["nodes"]}
        conexoes = fluxo["connections"]

        def proximo(no, saida=0):
            return conexoes[no]["main"][saida][0]["node"]

        ramificacao = proximo("Reserva ainda vale?")
        self.assertEqual(proximo(ramificacao), "Preparar áudio")
        self.assertEqual(proximo(proximo(ramificacao, 1), 1), "Enviar mensagem")
        self.assertIn("/api/auto/preparar-audio", nos["Preparar áudio"]["parameters"]["url"])
        voz = proximo("Preparar áudio")
        self.assertIn("/message/sendWhatsAppAudio/", nos[voz]["parameters"]["url"])
        self.assertIn("audio: $json.audio", nos[voz]["parameters"]["jsonBody"])
        self.assertIn("delay: 2000", nos[voz]["parameters"]["jsonBody"])
        self.assertIn("encoding: true", nos[voz]["parameters"]["jsonBody"])
        self.assertFalse(nos[voz]["retryOnFail"])
        self.assertEqual(proximo(voz), "Confirmar envio")
        self.assertEqual(proximo(voz, 1), "Erro foi antes de sair?")

    def test_descadastro_reconhece_pedidos_para_sair(self):
        for texto in (
            "Já fechei com outra empresa.\nPor favor que nos tire do seu crm.\nBons negócios", "Não me chame mais",
            "nao me chama mais nao", "Não quero receber mensagens", "Não queremos mais receber contato de vocês",
            "não desejo receber esse tipo de mensagem", "Me exclui", "exclua meu número", "Remove meu contato",
            "Retire nosso telefone, por favor", "Tire-me dessa lista", "me tira dessa lista", "me remove do cadastro",
            "Não entra mais em contato", "Não mandem mais nada", "Não autorizo contato", "vou denunciar",
            "Vou te bloquear", "me deixa em paz",
        ):
            with self.subTest(texto=texto):
                self.assertTrue(self.auto.eh_descadastro(texto))

    def test_descadastro_nao_confunde_conversa_comum(self):
        for texto in (
            "Agradecemos seu contato! Como podemos ajudar?", "Digite 1 se quero um orçamento",
            "Se não entrar em contato em 24h, ligue", "Não me chame por aqui, me liga no outro número",
            "Não quero receber áudio, manda por texto", "Não quero receber mensagem de voz", "Me tira uma dúvida",
            "Muito obrigado, não quero", "Não tenho interesse", "Já tenho site", "Remove a foto antiga do site?",
            "Vocês não me chamaram ontem", "Pode retirar o móvel amanhã?", "Me manda seu contato",
        ):
            with self.subTest(texto=texto):
                self.assertFalse(self.auto.eh_descadastro(texto))

    def test_workflow_devolve_o_lead_se_a_conferencia_do_numero_falhar(self):
        fluxo = json.loads((config.PASTA / "n8n" / "disparo.json").read_text(encoding="utf-8"))
        no = next(n for n in fluxo["nodes"] if n["name"] == "Número tem WhatsApp?")
        # nada foi enviado ainda: o lead volta para a fila em vez de virar "Não sei se saiu"
        self.assertEqual(no.get("onError"), "continueErrorOutput")
        saidas = fluxo["connections"]["Número tem WhatsApp?"]["main"]
        self.assertEqual([[c["node"] for c in s] for s in saidas], [["Existe?"], ["Falhou: erro de envio"]])

    def test_janela_fecha_no_minuto_final(self):
        cfg = prospeccao.ler_config(self.con)
        for dia, hora, minuto, espera in (
            (7, 8, 59, False), (7, 9, 0, True), (7, 11, 59, True),
            (7, 12, 0, False), (7, 13, 59, False), (7, 14, 0, True),
            (12, 10, 0, False),
        ):
            with self.subTest(dia=dia, hora=hora, minuto=minuto):
                instante = self.instante.replace(day=dia, hour=hora, minute=minuto)
                self.assertEqual(self.auto.dentro_da_janela(cfg, instante), espera)

    def test_reservar_devolve_texto_e_telefone(self):
        telefone = self.lead("a", 1)
        prospeccao.editar_modelo(self.con, self.modelo, {"texto": "Oi, {empresa}!\n---\nOlá, {empresa}!"})
        campanha = self.campanha()
        reserva = self.reservar()
        item = self.item(reserva)
        self.assertEqual((reserva["telefone"], reserva["texto"], reserva["campanha_id"]), (telefone, "Oi, A!", campanha))
        self.assertEqual((item["estado"], item["automatico"], item["texto"]), ("aberto", 1, "Oi, A!"))
        self.assertEqual(item["chave"], reserva["item"]["chave"])
        self.assertTrue(item["chave"])
        self.assertNotIn("proximo_envio_em", prospeccao.ler_config(self.con))

    def test_reservar_respeita_intervalo(self):
        self.lead("a", 1)
        self.lead("b", 2)
        self.campanha()
        self.assertIn("item", self.reservar())
        self.assertEqual(self.reservar(), {"nada": True, "motivo": "intervalo"})
        self.avancar()
        self.assertIn("item", self.reservar())

    def test_reservar_nao_entrega_item_aberto(self):
        self.lead("a", 1)
        self.campanha()

        def reservar(_):
            with closing(db.conectar()) as con:
                return self.auto.reservar(con, self.instante, random.Random(1))

        with ThreadPoolExecutor(max_workers=2) as pool:
            resultados = list(pool.map(reservar, range(2)))
        self.assertEqual(sum("item" in resultado for resultado in resultados), 1)
        self.avancar()
        self.assertEqual(self.reservar(), {"nada": True, "motivo": "vazia"})

    def test_compara_versoes_sem_contar_resposta_automatica(self):
        prospeccao.editar_modelo(self.con, self.modelo, {"texto": "Oi, {empresa}?\n---\nFaço sites, {empresa}."})
        telefones = [self.lead(p, i) for i, p in enumerate("abc", 1)]
        self.campanha()
        escolhas = iter(["Oi, {empresa}?", "Faço sites, {empresa}.", "Faço sites, {empresa}."])
        with mock.patch.object(prospeccao.modelos, "escolher_versao", side_effect=lambda *_: next(escolhas)):
            enviados = []
            for i in range(3):
                reserva = self.reservar()
                self.confirmar(reserva, f"msg-{i}")
                enviados.append(reserva["telefone"])
                self.instante += timedelta(seconds=5 if i == 1 else 60)
                self.responder(reserva["telefone"], "Olá! Já vamos te atender.", f"resp-{i}")
                self.avancar(20)
        self.assertCountEqual(enviados, telefones)
        self.assertEqual(repositorio.resultado_versoes(self.con), {
            "Oi, {empresa}?": {"enviadas": 1, "respostas": 1, "interessados": 0},
            "Faço sites, {empresa}.": {"enviadas": 2, "respostas": 1, "interessados": 0},
        })
        self.responder(enviados[1], "Aqui é o dono, pode falar", "resp-tarde")
        self.assertEqual(repositorio.resultado_versoes(self.con)["Faço sites, {empresa}."]["respostas"], 2)
        self.assertEqual(prospeccao.modelos.versao_enviada(self.con, self.modelo, "a", "Texto editado"), "")

    def test_reservar_alterna_campanhas(self):
        for numero, cidade in enumerate(("Bauru", "Bauru", "Jaú", "Jaú"), 1):
            self.lead(str(numero), numero, cidade=cidade)
        primeira = self.campanha(filtros={"cidade": "Bauru"})
        segunda = self.campanha(filtros={"cidade": "Jaú"})
        for campanha in (primeira, segunda, primeira, segunda):
            self.assertEqual(self.reservar()["campanha_id"], campanha)
            self.avancar()

    def test_limite_do_chip_e_da_campanha(self):
        for numero in range(1, 5):
            self.lead(str(numero), numero, cidade="Bauru" if numero < 3 else "Jaú")
        primeira = self.campanha(filtros={"cidade": "Bauru"}, limite=1)
        segunda = self.campanha(filtros={"cidade": "Jaú"})
        prospeccao.salvar_config(self.con, {"auto_limite_diario": 2})
        for campanha in (primeira, segunda):
            self.assertEqual(self.reservar()["campanha_id"], campanha)
            self.avancar()
        self.assertEqual(self.reservar(), {"nada": True, "motivo": "limite"})

    def test_limite_do_chip_zera_no_dia_seguinte(self):
        self.lead("a", 1)
        self.lead("b", 2)
        self.campanha()
        prospeccao.salvar_config(self.con, {"auto_limite_diario": 1})
        self.confirmar(self.reservar())
        self.avancar()
        self.assertEqual(self.reservar()["motivo"], "limite")
        self.avancar(24 * 60)
        self.assertIn("item", self.reservar())

    def test_limite_global_inclui_abordagem_manual_confirmada(self):
        self.lead("manual", 1, cidade="Jaú")
        self.lead("auto", 2)
        self.campanha()
        prospeccao.salvar_config(self.con, {"limite_global": 1})
        prospeccao.confirmar_envio(self.con, "manual", "Oi", "manual")
        self.assertEqual(self.reservar()["motivo"], "limite")

    def test_excluir_campanha_nao_devolve_cota_do_chip(self):
        self.lead("a", 1)
        campanha = self.campanha()
        prospeccao.salvar_config(self.con, {"auto_limite_diario": 1})
        self.confirmar(self.reservar())
        prospeccao.excluir_campanha(self.con, campanha)
        self.lead("b", 2)
        self.campanha()
        self.avancar()
        self.assertEqual(self.reservar()["motivo"], "limite")

    def fila_com_site(self, decisao="", com_rede=True):
        """Lead com site na frente da fila e, atrás dele, um lead só com rede social."""
        self.lead("com_site", 1)
        if com_rede:
            self.lead("rede", 2)
        with self.con:
            self.con.execute("UPDATE leads SET tipo='site_ruim', site_decisao=? WHERE place_id='com_site'", (decisao,))
            self.con.execute("UPDATE leads SET tipo='so_rede_social' WHERE place_id='rede'")
        self.campanha()
        with self.con:
            self.con.execute("UPDATE fila SET ordem=99 WHERE place_id='com_site'")

    def estado_com_site(self):
        return tuple(self.con.execute("SELECT estado, motivo FROM fila WHERE place_id='com_site'").fetchone())

    def test_site_ruim_sem_decisao_e_pulado(self):
        self.fila_com_site()
        self.assertEqual(self.item(self.reservar())["place_id"], "rede")
        self.assertEqual(self.estado_com_site(), ("pendente", ""))

    def test_site_ruim_aprovado_sai(self):
        self.fila_com_site("mandar")
        self.assertEqual(self.item(self.reservar())["place_id"], "com_site")

    def falar_do_site(self, problemas, texto="Oi, vi o site da {empresa}"):
        self.fila_com_site()
        with self.con:
            self.con.execute("UPDATE leads SET problemas=?, site_atual='http://x.com.br' WHERE place_id='com_site'", (problemas,))
        prospeccao.decidir_site(self.con, "com_site", "mandar", texto)

    def test_mensagem_do_site_substitui_a_da_campanha(self):
        self.falar_do_site("sem HTTPS")
        reserva = self.reservar()
        self.assertEqual((self.item(reserva)["place_id"], reserva["texto"]), ("com_site", "Oi, vi o site da COM_SITE"))
        self.confirmar(reserva)
        self.assertEqual(self.con.execute("SELECT versao FROM mensagens WHERE place_id='com_site'").fetchone()[0], "")

    def test_fora_do_ar_espera_a_conferencia_do_dia(self):
        self.falar_do_site("fora do ar")
        self.assertEqual(self.item(self.reservar())["place_id"], "rede")
        self.assertEqual(self.estado_com_site(), ("pendente", ""))
        conferir = lambda: [s["place_id"] for s in prospeccao.sites_para_conferir(self.con, self.instante)]
        self.assertEqual(conferir(), ["com_site"])
        prospeccao.registrar_conferencia(self.con, "com_site", ["fora do ar (erro 404)"], self.instante)
        self.assertEqual(conferir(), [])
        self.avancar(24 * 60 + 1)
        self.assertEqual(conferir(), ["com_site"])
        self.avancar(-24 * 60 + 10)
        self.assertEqual(self.item(self.reservar())["place_id"], "com_site")

    def test_site_que_voltou_retorna_para_a_revisao(self):
        self.falar_do_site("fora do ar")
        prospeccao.registrar_conferencia(self.con, "com_site", ["sem HTTPS"], self.instante)
        lead = self.con.execute("SELECT site_decisao, site_mensagem, problemas FROM leads WHERE place_id='com_site'").fetchone()
        self.assertEqual(tuple(lead), ("", "", "sem HTTPS"))
        self.assertEqual(self.item(self.reservar())["place_id"], "rede")

    def test_conferencia_nao_desfaz_decisao_trocada_no_meio(self):
        self.falar_do_site("fora do ar")
        prospeccao.decidir_site(self.con, "com_site", "nao_mandar")
        prospeccao.registrar_conferencia(self.con, "com_site", [], self.instante)
        lead = self.con.execute("SELECT site_decisao, problemas FROM leads WHERE place_id='com_site'").fetchone()
        self.assertEqual(tuple(lead), ("nao_mandar", "fora do ar"))

    def test_conferencia_so_olha_campanha_ativa_e_mensagem_do_site(self):
        self.falar_do_site("fora do ar")
        with self.con:
            self.con.execute("UPDATE campanhas SET estado='pausada'")
        self.assertEqual(prospeccao.sites_para_conferir(self.con, self.instante), [])
        with self.con:
            self.con.execute("UPDATE campanhas SET estado='ativa'")
        prospeccao.decidir_site(self.con, "com_site", "mandar")
        self.assertEqual(prospeccao.sites_para_conferir(self.con, self.instante), [])

    def test_conferir_sites_consulta_a_internet_e_grava(self):
        self.falar_do_site("fora do ar")
        with mock.patch.object(classificacao, "checar_site", return_value=["fora do ar"]) as checar:
            automacao_api.conferir_sites()
        checar.assert_called_once_with("http://x.com.br")
        self.assertEqual(self.item(self.reservar())["place_id"], "com_site")

    def test_site_ruim_recusado_bloqueia(self):
        self.fila_com_site("nao_mandar")
        self.assertEqual(self.item(self.reservar())["place_id"], "rede")
        self.assertEqual(self.estado_com_site(), ("bloqueado", "site_recusado"))

    def test_so_site_para_revisar_responde_revisar(self):
        self.fila_com_site(com_rede=False)
        self.assertEqual(self.reservar(), {"nada": True, "motivo": "revisar"})
        self.assertEqual(self.estado_com_site(), ("pendente", ""))

    def test_campanha_manual_nao_e_reservada(self):
        self.lead("a", 1)
        campanha = self.campanha(modo="manual")
        self.assertEqual(self.reservar(), {"nada": True, "motivo": "sem_campanha"})
        prospeccao.editar_campanha(self.con, campanha, {"modo": "automatico"})
        self.assertEqual(self.reservar()["campanha_id"], campanha)

    def test_campanha_automatica_fora_da_prospeccao_rapida(self):
        self.lead("a", 1)
        campanha = self.campanha()
        self.assertEqual(prospeccao.proximo_item(self.con, campanha, classificacao.whatsapp),
                         {"fim": True, "motivo": "automatica"})
        item_id, = self.con.execute("SELECT id FROM fila").fetchone()
        with self.assertRaises(prospeccao.ConflitoProspeccao) as erro:
            prospeccao.abrir_item(self.con, item_id, "Oi")
        self.assertEqual(erro.exception.codigo, "campanha_automatica")

    def test_descadastrado_e_ja_abordado_nao_saem(self):
        prospeccao.salvar_config(self.con, {"min_nota": 0, "min_avaliacoes": 0})
        negado = self.lead("negado", 1)
        abordado = self.lead("abordado", 2)
        incompleto = self.lead("incompleto", 3, nota=None)
        elegivel = self.lead("elegivel", 4, avaliacoes=0)
        self.campanha()
        with self.con:
            self.con.execute("UPDATE destinatarios SET contato='negada' WHERE telefone=?", (negado,))
            self.con.execute("UPDATE destinatarios SET primeira_abordagem_em='2026-12-01' WHERE telefone=?", (abordado,))
            self.con.execute("UPDATE fila SET ordem=100 WHERE destinatario=?", (incompleto,))
        self.assertEqual(self.reservar()["telefone"], elegivel)
        self.assertEqual(dict(self.con.execute("SELECT destinatario, motivo FROM fila WHERE estado='bloqueado'")),
                         {negado: "descadastrado", abordado: "ja_abordado", incompleto: "dados_incompletos"})

    def test_confirmar_grava_envio_evolution(self):
        telefone = self.lead("a", 1)
        campanha = self.campanha()
        outra = self.campanha("Outra")
        with self.con:
            self.con.execute("INSERT INTO fila (campanha_id, place_id, destinatario, ordem) VALUES (?, 'a', ?, 1)",
                             (outra, telefone))
        reserva = self.reservar()
        self.assertEqual(self.confirmar(reserva), {"ok": True})
        self.assertEqual(tuple(self.con.execute("""
            SELECT canal, origem, id_externo, campanha_id, texto FROM mensagens
        """).fetchone()), ("evolution", "automatico", "msg-1", campanha, reserva["texto"]))
        self.assertEqual(self.con.execute("SELECT status FROM leads").fetchone()[0], "contatado")
        self.assertEqual(self.con.execute("SELECT tipo FROM eventos").fetchone()[0], "abordado")
        self.assertEqual(self.item(reserva)["estado"], "enviado")
        self.assertEqual(tuple(self.con.execute("SELECT estado, motivo FROM fila WHERE campanha_id=?", (outra,)).fetchone()),
                         ("bloqueado", "ja_abordado"))
        with self.assertRaises(prospeccao.EnvioInexistente):
            prospeccao.desfazer_envio(self.con, reserva["item"]["chave"])

    def test_confirmar_idempotente(self):
        self.lead("a", 1)
        self.campanha()
        reserva = self.reservar()
        self.assertEqual(self.confirmar(reserva), {"ok": True})
        self.assertEqual(self.confirmar(reserva), {"ok": True})
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM mensagens").fetchone()[0], 1)

    def test_confirmar_chave_errada_409(self):
        self.lead("a", 1)
        self.campanha()
        reserva = self.reservar()
        with self.assertRaises(prospeccao.ConflitoProspeccao) as erro:
            self.auto.confirmar(self.con, reserva["item"]["id"], "errada", reserva["texto"], "msg-1")
        self.assertEqual(erro.exception.codigo, "chave")
        self.assertEqual(self.item(reserva)["estado"], "aberto")

    def test_confirmar_rejeita_id_externo_de_outro_envio(self):
        self.lead("a", 1)
        self.lead("b", 2)
        self.campanha()
        self.confirmar(self.reservar())
        self.avancar()
        reserva = self.reservar()
        with self.assertRaises(prospeccao.ConflitoProspeccao):
            self.confirmar(reserva)
        self.assertEqual(self.item(reserva)["estado"], "aberto")
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM mensagens").fetchone()[0], 1)

    def test_falhou_sem_whatsapp_bloqueia_e_nao_conta(self):
        self.lead("a", 1)
        self.lead("b", 2)
        self.campanha()
        prospeccao.salvar_config(self.con, {"auto_limite_diario": 1})
        reserva = self.reservar()
        self.assertEqual(self.falhou(reserva, "sem_whatsapp"), {"ok": True, "pausou": []})
        item = self.item(reserva)
        self.assertEqual((item["estado"], item["motivo"]), ("bloqueado", "sem_whatsapp"))
        self.avancar()
        self.assertIn("item", self.reservar())

    def test_falhou_erro_envio_volta_para_pendente(self):
        self.lead("a", 1)
        self.campanha()
        reserva = self.reservar()
        self.assertEqual(self.falhou(reserva, "erro_envio"), {"ok": True, "pausou": []})
        item = self.item(reserva)
        self.assertEqual((item["estado"], item["chave"], item["aberto_em"], item["texto"]), ("pendente", None, None, None))
        self.avancar()
        novo = self.reservar()
        self.assertEqual(novo["item"]["id"], reserva["item"]["id"])
        self.assertNotEqual(novo["item"]["chave"], reserva["item"]["chave"])
        with self.assertRaises(prospeccao.ConflitoProspeccao):
            self.falhou(reserva, "erro_envio")
        self.assertEqual(self.item(novo)["estado"], "aberto")

    def test_tres_erros_seguidos_pausam_automaticas(self):
        self.lead("a", 1)
        self.lead("b", 2)
        campanha = self.campanha()
        manual = self.campanha("Manual", modo="manual")
        self.falhou(self.reservar(), "erro_envio")
        self.avancar()
        confirmado = self.reservar()
        self.confirmar(confirmado)
        for tentativa in range(1, 4):
            self.avancar()
            resultado = self.falhou(self.reservar(), "erro_envio")
            self.assertEqual(resultado["pausou"], [campanha] if tentativa == 3 else [])
            self.confirmar(confirmado)
        self.assertEqual([tuple(row) for row in self.con.execute("""
            SELECT id, estado, pausa_motivo FROM campanhas ORDER BY id
        """)], [(campanha, "pausada", "erros"), (manual, "ativa", "")])

    def test_aberto_vira_incerto_e_nao_volta_para_fila(self):
        self.lead("a", 1)
        self.campanha()
        prospeccao.salvar_config(self.con, {"auto_limite_diario": 1})
        reserva = self.reservar()
        self.avancar(10)
        self.reservar()
        self.assertEqual(self.item(reserva)["estado"], "aberto")
        self.avancar(1)
        self.assertEqual(self.reservar()["motivo"], "limite")
        self.assertEqual(self.item(reserva)["estado"], "incerto")

    def test_incerto_protege_numero_ao_encerrar_campanha(self):
        self.lead("a", 1)
        campanha = self.campanha()
        reserva = self.reservar()
        self.avancar(11)
        self.auto.marcar_incertos(self.con, self.instante)
        prospeccao.editar_campanha(self.con, campanha, {"estado": "encerrada"})
        with self.assertRaises(prospeccao.ConflitoProspeccao):
            prospeccao.excluir_campanha(self.con, campanha)
        outra = self.campanha("Nova")
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM fila WHERE campanha_id=?", (outra,)).fetchone()[0], 0)
        self.assertEqual(self.item(reserva)["estado"], "incerto")

    def test_reserva_nao_libera_numero_duplicado_em_outra_fila(self):
        telefone = self.lead("a", 1)
        self.campanha()
        outra = self.campanha("Outra")
        with self.con:
            self.con.execute("INSERT INTO fila (campanha_id, place_id, destinatario, ordem) VALUES (?, 'a', ?, 1)",
                             (outra, telefone))
        reserva = self.reservar()
        for func in (
            lambda: prospeccao.desistir_item(self.con, reserva["item"]["id"]),
            lambda: prospeccao.pular_item(self.con, reserva["item"]["id"], "depois"),
            lambda: prospeccao.confirmar_item(self.con, reserva["item"]["id"], reserva["item"]["chave"], reserva["texto"]),
        ):
            with self.assertRaises(prospeccao.ConflitoProspeccao):
                func()
        self.avancar(11)
        self.assertEqual(self.reservar(), {"nada": True, "motivo": "vazia"})
        self.assertEqual(self.item(reserva)["estado"], "incerto")

    def test_confirmar_tarde_aceita_incerto(self):
        self.lead("a", 1)
        self.campanha()
        reserva = self.reservar()
        self.avancar(11)
        self.assertEqual(self.auto.marcar_incertos(self.con, self.instante), 1)
        self.con.commit()
        self.confirmar(reserva)
        self.assertEqual(self.item(reserva)["estado"], "enviado")

    def test_resolver_incerto(self):
        self.lead("a", 1)
        self.lead("b", 2)
        self.campanha()
        saiu = self.reservar()
        self.avancar()
        nao_saiu = self.reservar()
        self.avancar(11)
        self.reservar()
        self.auto.resolver_incerto(self.con, saiu["item"]["id"], True)
        self.auto.resolver_incerto(self.con, nao_saiu["item"]["id"], False)
        self.assertEqual(self.item(saiu)["estado"], "enviado")
        mensagem = self.con.execute("SELECT texto, canal FROM mensagens").fetchone()
        self.assertEqual(tuple(mensagem), (saiu["texto"], "evolution"))
        self.assertEqual(self.item(nao_saiu)["estado"], "pendente")
        self.assertIsNone(self.item(nao_saiu)["chave"])

    def test_sem_estado_de_conexao_nao_reserva(self):
        self.lead("a", 1)
        self.campanha()
        with self.con:
            self.con.execute("DELETE FROM config WHERE chave='conexao_estado'")
        self.assertEqual(self.reservar(), {"nada": True, "motivo": "desconectado"})

    def test_close_pausa_na_hora(self):
        auto = self.campanha()
        manual = self.campanha("Manual", modo="manual")
        self.assertEqual(self.auto.registrar_conexao(self.con, "close", self.instante), {"ok": True, "pausou": [auto]})
        self.assertEqual([tuple(row) for row in self.con.execute("""
            SELECT id, estado, pausa_motivo FROM campanhas ORDER BY id
        """)], [(auto, "pausada", "desconectado"), (manual, "ativa", "")])
        self.assertEqual(self.reservar()["motivo"], "desconectado")

    def test_connecting_pausa_so_depois_de_5_min(self):
        campanha = self.campanha()
        self.auto.registrar_conexao(self.con, "connecting", self.instante)
        self.avancar(4)
        self.assertEqual(self.auto.registrar_conexao(self.con, "connecting", self.instante)["pausou"], [])
        self.assertEqual(self.reservar()["motivo"], "conectando")
        self.assertEqual(self.con.execute("SELECT estado FROM campanhas WHERE id=?", (campanha,)).fetchone()[0], "ativa")
        self.avancar(1)
        self.assertEqual(self.reservar()["motivo"], "desconectado")
        self.assertEqual(
            tuple(self.con.execute("SELECT estado, pausa_motivo FROM campanhas WHERE id=?", (campanha,)).fetchone()),
            ("pausada", "desconectado"),
        )

    def test_volta_da_conexao_nao_reativa(self):
        self.lead("a", 1)
        campanha = self.campanha()
        self.auto.registrar_conexao(self.con, "close", self.instante)
        self.avancar()
        self.assertEqual(self.auto.registrar_conexao(self.con, "open", self.instante)["pausou"], [])
        self.assertEqual(self.reservar()["motivo"], "sem_campanha")
        self.assertEqual(self.con.execute("SELECT estado FROM campanhas WHERE id=?", (campanha,)).fetchone()[0], "pausada")

    def test_pausar_ao_desconectar_desligado(self):
        self.campanha()
        prospeccao.salvar_config(self.con, {"pausar_ao_desconectar": False})
        for estado in ("close", "connecting"):
            with self.subTest(estado=estado):
                self.assertEqual(self.auto.registrar_conexao(self.con, estado, self.instante)["pausou"], [])
                self.avancar(5)
                self.assertEqual(self.reservar()["motivo"], "desconectado")
                self.assertEqual(self.con.execute("SELECT estado FROM campanhas").fetchone()[0], "ativa")

    def test_iniciar_exige_conexao_e_limpa_motivo(self):
        campanha = self.campanha()
        self.auto.pausar_campanha(self.con, campanha)
        self.assertEqual(tuple(self.con.execute("SELECT estado, pausa_motivo FROM campanhas").fetchone()),
                         ("pausada", "manual"))
        self.auto.registrar_conexao(self.con, "close", self.instante)
        with self.assertRaises(prospeccao.ConflitoProspeccao) as erro:
            self.auto.iniciar_campanha(self.con, campanha)
        self.assertEqual(erro.exception.codigo, "desconectado")
        with self.assertRaises(prospeccao.ConflitoProspeccao):
            prospeccao.editar_campanha(self.con, campanha, {"estado": "ativa"})
        self.auto.registrar_conexao(self.con, "open", self.instante)
        self.auto.iniciar_campanha(self.con, campanha)
        self.assertEqual(tuple(self.con.execute("SELECT estado, pausa_motivo FROM campanhas").fetchone()), ("ativa", ""))

    def test_campanha_encerrada_nao_reinicia_por_iniciar_ou_pausar(self):
        campanha = self.campanha()
        prospeccao.editar_campanha(self.con, campanha, {"estado": "encerrada"})
        for acao in (self.auto.iniciar_campanha, self.auto.pausar_campanha):
            with self.assertRaises(prospeccao.ConflitoProspeccao) as erro:
                acao(self.con, campanha)
            self.assertEqual(erro.exception.codigo, "encerrada")
        self.assertEqual(self.con.execute("SELECT estado FROM campanhas").fetchone()[0], "encerrada")

    def test_estado_automacao_lista_incertos(self):
        telefone = self.lead("a", 1)
        self.campanha()
        self.auto.registrar_conexao(self.con, "close", self.instante)
        self.auto.registrar_conexao(self.con, "open", self.instante)
        campanha, = self.con.execute("SELECT id FROM campanhas").fetchone()
        self.auto.iniciar_campanha(self.con, campanha)
        reserva = self.reservar()
        self.avancar(11)
        estado = self.auto.estado_automacao(self.con, self.instante)
        self.assertEqual((estado["conexao"], estado["conexao_em"], estado["hoje"], estado["limite"]),
                         ("open", "2026-12-07 10:00:00", 1, 20))
        self.assertTrue(estado["dentro_da_janela"])
        self.assertLess(datetime.fromisoformat(estado["proximo_envio_em"]), self.instante)
        self.assertEqual(estado["incertos"], [{
            "item_id": reserva["item"]["id"], "empresa": "A", "telefone": telefone,
            "texto": reserva["texto"], "aberto_em": "2026-12-07 10:00:00", "campanha": "Campanha",
        }])
        self.assertEqual(self.item(reserva)["estado"], "incerto")


class TesteClassificacaoIA(BancoCampanhas):
    def setUp(self):
        super().setUp()
        self.auto = automacao
        self.instante = datetime(2026, 12, 7, 10)
        self.rng = random.Random(1)
        self.enterContext(mock.patch.object(relogio, "agora", side_effect=lambda: self.instante))
        with self.con:
            automacao.gravar_estado(self.con, "conexao_estado", "open")

    campanha = TesteAutomacao.campanha
    avancar = TesteAutomacao.avancar
    reservar = TesteAutomacao.reservar
    confirmar = TesteAutomacao.confirmar
    responder = TesteAutomacao.responder

    def respondeu(self, texto="Quanto custa?"):
        telefone = self.lead("a", 1)
        self.campanha()
        self.confirmar(self.reservar())
        self.avancar()
        return self.responder(telefone, texto, "resp-1")

    def status(self):
        return self.con.execute("SELECT status, proximo_contato FROM leads WHERE place_id='a'").fetchone()

    def classificar(self, resposta, classe_ia):
        from leadflow.ia import cliente as ia_cliente
        from leadflow.http import automacao_api
        with mock.patch.object(ia_cliente, "perguntar_ia", return_value=classe_ia) as pedido:
            res = automacao_api.classificar_resposta(resposta["place_id"], resposta["mensagem_id"])
        return res, pedido

    def test_interessado_e_sem_interesse_mudam_status(self):
        res, pedido = self.classificar(self.respondeu(), '```json\n{"classe": "interessado"}\n```')
        self.assertEqual(res, "interessado")
        self.assertEqual(self.status()["status"], "interessado")
        conversa = pedido.call_args[0][0][1]["content"]
        self.assertIn("Cliente: Quanto custa?", conversa)
        evento = self.con.execute("SELECT detalhe FROM eventos WHERE tipo='status' ORDER BY id DESC").fetchone()
        self.assertEqual(json.loads(evento[0])["origem"], "ia")

    def test_sem_interesse_agenda_retorno_como_a_marcacao_manual(self):
        self.classificar(self.respondeu("Não tenho interesse, obrigado"), '{"classe": "sem_interesse"}')
        status, proximo = self.status()
        self.assertEqual(status, "sem interesse")
        self.assertGreater(proximo, self.instante.date().isoformat())

    def test_neutro_ou_formato_errado_nao_muda_nada(self):
        resposta = self.respondeu("Quem é?")
        for classe in ('{"classe": "neutro"}', "talvez", '{"classe": "vendido"}'):
            self.assertIsNone(self.classificar(resposta, classe)[0])
        self.assertEqual(self.status()["status"], "respondeu")

    def test_nao_muda_se_a_conversa_andou_ou_status_foi_alterado(self):
        resposta = self.respondeu()
        self.responder("5514999990001", "Pode mandar o exemplo", "resp-2")
        self.assertIsNone(self.classificar(resposta, '{"classe": "sem_interesse"}')[0])
        self.assertEqual(self.status()["status"], "respondeu")
        repositorio.atualizar_lead(self.con, "a", {"status": "negociando"})
        nova = self.con.execute("SELECT MAX(id) FROM mensagens WHERE autor='cliente'").fetchone()[0]
        self.assertIsNone(self.classificar({"place_id": "a", "mensagem_id": nova}, '{"classe": "interessado"}')[0])
        self.assertEqual(self.status()["status"], "negociando")

    def test_falha_da_ia_nao_quebra_e_rota_so_classifica_quando_ligada(self):
        from leadflow.ia import cliente as ia_cliente
        from leadflow.http import automacao_api
        resposta = self.respondeu()
        with mock.patch.object(ia_cliente, "perguntar_ia", side_effect=OSError("sem rede")):
            self.assertIsNone(automacao_api.classificar_resposta(resposta["place_id"], resposta["mensagem_id"]))
        dados = {"telefone": "5514999990001", "texto": "Oi"}
        with mock.patch.object(automacao_api, "iniciar_classificacao") as iniciar, \
                mock.patch.object(config, "chave", return_value="x"):
            automacao_api.HandlerAuto._executar_disparo(self.con, "/api/auto/resposta", dados | {"id_externo": "r3"})
            iniciar.assert_not_called()
            prospeccao.salvar_config(self.con, {"ia_classificar_respostas": True})
            automacao_api.HandlerAuto._executar_disparo(self.con, "/api/auto/resposta", dados | {"id_externo": "r4"})
            iniciar.assert_called_once()
