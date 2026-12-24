import json
import random
import sqlite3
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from unittest import mock

from leadflow import automacao, config, db, migracoes, prospeccao, relogio
from leadflow.automacao import conversa
from leadflow.http import automacao_api, telegram
from leadflow.ia import cliente as ia_cliente
from leadflow.leads import repositorio
from leadflow.ia.prompts import prompt_conversa
from tests.test_automacao import TesteClassificacaoIA
from tests.test_prospeccao import BancoCampanhas, BancoTemporario

CHAVES = {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "42", "RIVER_API_KEY": "r"}


def ia(situacao, texto="", resumo=""):
    return json.dumps({"situacao": situacao, "texto": texto, "resumo": resumo})


class TesteConversa(BancoCampanhas):
    campanha = TesteClassificacaoIA.campanha
    avancar = TesteClassificacaoIA.avancar
    reservar = TesteClassificacaoIA.reservar
    confirmar = TesteClassificacaoIA.confirmar
    responder = TesteClassificacaoIA.responder
    respondeu = TesteClassificacaoIA.respondeu
    status = TesteClassificacaoIA.status

    def setUp(self):
        super().setUp()
        self.auto = automacao
        self.instante = datetime(2026, 12, 7, 10)
        self.rng = random.Random(1)
        self.enterContext(mock.patch.object(relogio, "agora", side_effect=lambda: self.instante))
        with self.con:
            automacao.gravar_estado(self.con, "conexao_estado", "open")
        prospeccao.salvar_config(self.con, {"ia_conversa": True})
        self.enterContext(mock.patch.object(config, "chave", side_effect=CHAVES.get))
        self.enterContext(mock.patch.object(automacao_api, "ESPERA_NOVA_TENTATIVA", 0))
        self.telegram = []
        self.enterContext(mock.patch.object(telegram, "chamar", side_effect=self._telegram))

    def _telegram(self, metodo, espera=15, **dados):
        self.telegram.append((metodo, dados))
        return {"message_id": 1000 + len(self.telegram)}

    def continuar(self, resposta, saida):
        efeito = {"side_effect": saida} if isinstance(saida, Exception) else {"return_value": saida}
        with mock.patch.object(ia_cliente, "perguntar_ia", **efeito) as self.pedido, mock.patch("builtins.print"):
            return automacao_api.continuar_conversa(resposta["place_id"], resposta["mensagem_id"])

    def rascunho(self, id):
        return self.con.execute("SELECT * FROM rascunhos WHERE id=?", (id,)).fetchone()

    def tocar(self, acao, id, usuario=42):
        telegram.tratar(self.con, {"callback_query": {"id": "c", "from": {"id": usuario}, "data": f"{acao}:{id}"}})

    def test_sugestao_so_sai_depois_de_aprovada_e_uma_vez(self):
        id = self.continuar(self.respondeu("Sou eu"), ia("dono", "Posso mandar um exemplo de página?"))
        self.assertEqual(self.rascunho(id)["estado"], "aguardando")
        self.assertNotIn("item", self.reservar())
        telegram.avisar_pendentes(self.con)
        telegram.avisar_pendentes(self.con)
        self.assertEqual(len(self.telegram), 1)
        self.assertIn("Posso mandar um exemplo", self.telegram[0][1]["text"])
        self.tocar("enviar", id)
        self.tocar("enviar", id)
        reserva = self.reservar()
        self.assertEqual((reserva["tipo"], reserva["texto"]), ("resposta", "Posso mandar um exemplo de página?"))
        self.confirmar(reserva, "ia-1")
        msg = self.con.execute("SELECT etapa, texto FROM mensagens WHERE id_externo='ia-1'").fetchone()
        self.assertEqual(tuple(msg), ("resposta_ia", "Posso mandar um exemplo de página?"))
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM fila WHERE rascunho_id=?", (id,)).fetchone()[0], 1)
        self.avancar()
        self.assertNotIn("item", self.reservar())

    def test_resposta_nao_gasta_limite_e_sai_com_campanha_pausada_mas_so_na_janela(self):
        id = self.continuar(self.respondeu("Sou eu"), ia("dono", "Posso mandar um exemplo?"))
        conversa.aprovar(self.con, id, self.instante)
        with self.con:
            self.con.execute("UPDATE campanhas SET estado='pausada'")
        antes = automacao.estado_automacao(self.con, self.instante)["hoje"]
        agora = self.instante
        self.instante = datetime(2026, 12, 7, 22)
        self.assertNotIn("item", self.reservar())
        self.instante = agora
        self.assertEqual(self.reservar()["tipo"], "resposta")
        self.assertEqual(automacao.estado_automacao(self.con, self.instante)["hoje"], antes)

    def test_so_o_dono_do_bot_decide(self):
        id = self.continuar(self.respondeu("Sou eu"), ia("dono", "Posso mandar um exemplo?"))
        self.tocar("enviar", id, usuario=7)
        telegram.tratar(self.con, {"callback_query": {"id": "c", "from": {"id": 42}, "data": "enviar:1 OR 1"}})
        telegram.tratar(self.con, {"channel_post": {"text": "oi"}})
        self.assertEqual(self.rascunho(id)["estado"], "aguardando")
        self.assertEqual(self.telegram, [])

    def test_corrigir_envia_o_texto_do_usuario(self):
        id = self.continuar(self.respondeu("Sou eu"), ia("dono", "Posso mandar um exemplo?"))
        telegram.avisar_pendentes(self.con)
        self.tocar("corrigir", id)
        pedido = self.rascunho(id)["telegram_id"]
        telegram.tratar(self.con, {"message": {"from": {"id": 42}, "text": "Texto meu, R$ 500",
                                               "reply_to_message": {"message_id": pedido}}})
        self.assertEqual(self.reservar()["texto"], "Texto meu, R$ 500")

    def test_preco_chama_o_usuario_e_a_ia_sai_da_conversa(self):
        id = self.continuar(self.respondeu("Quanto custa?"), ia("preco", "Custa R$ 500", "Quer saber o valor"))
        r = self.rascunho(id)
        self.assertEqual((r["estado"], r["texto"], self.status()["status"]), ("chamou", None, "interessado"))
        telegram.avisar_pendentes(self.con)
        self.assertNotIn("reply_markup", self.telegram[0][1])
        id2 = self.continuar(self.responder("5514999990001", "Oi?", "resp-2"), ia("dono", "Olá"))
        self.pedido.assert_not_called()
        self.assertEqual(self.rascunho(id2)["estado"], "chamou")

    def test_texto_fora_das_regras_ou_ia_fora_do_ar_vira_aviso(self):
        for ruim in ("Fica R$ 300", "Entrego em 5 dias", "Veja https://x.com", "Garanto mais clientes",
                     "Já montei um exemplo", "Posso ligar depois das 14h?", "Prefere que eu ligue?", "Sou assistente do [nome]", "Dou desconto", "x" * 551, "  "):
            self.assertFalse(conversa.texto_permitido(ruim), ruim)
            self.assertEqual(conversa.interpretar({"situacao": "dono", "texto": ruim})["acao"], "chamar")
        self.assertTrue(conversa.texto_permitido("Não acha e vai ligar para outra oficina."))
        self.assertTrue(conversa.texto_permitido("Quer ver os projetos que vocês já fizeram."))
        self.assertTrue(conversa.texto_permitido("Obrigado! Qual o melhor horário para falar com o responsável?"))
        self.assertEqual(conversa.interpretar({"situacao": "inventada", "texto": "Oi"})["acao"], "chamar")
        id = self.continuar(self.respondeu("Sou eu"), OSError("sem rede"))
        self.assertEqual(self.rascunho(id)["estado"], "chamou")
        self.assertIsNone(ia_cliente.decisao_conversa("não sei"))
        self.assertIsNone(ia_cliente.decisao_conversa('{"texto": "oi"}'))
        self.assertEqual(ia_cliente.decisao_conversa('{"situacao": "dono", "texto": "a\n\nb"}')["texto"], "a\n\nb")

    def test_nunca_nega_ser_robo(self):
        for situacao, texto in (("dono", "Não sou um robô. Posso mandar?"), ("quem_e", "Sou humano, pode falar.")):
            self.assertEqual(conversa.interpretar({"situacao": situacao, "texto": texto})["acao"], "chamar", texto)
        for texto in ("Não é robô, não. Sou o Yohan.", "Sou o assistente virtual, mas é ele que fala com você.", ""):
            self.assertEqual(conversa.interpretar({"situacao": "robo", "texto": texto})["texto"], conversa.SOU_ROBO)
        self.assertTrue(conversa.texto_permitido(conversa.SOU_ROBO))

    def test_ia_recebe_nota_e_problemas_para_falar_da_dor(self):
        lead = {"nome": "Barbearia", "segmento": "barbearia", "cidade": "Bauru", "tipo": "site_ruim",
                "nota": 4.7, "avaliacoes": 96, "problemas": "sem HTTPS"}
        pedido = prompt_conversa(lead, [{"autor": "cliente", "texto": "sou eu"}])[1]["content"]
        self.assertIn("4,7 (96 avaliações)", pedido)
        self.assertIn("Problemas encontrados no site: sem HTTPS", pedido)

    def test_recusa_agradece_e_marca_sem_interesse(self):
        id = self.continuar(self.respondeu("Não tenho interesse"), ia("recusa", "Sem problema, obrigado pelo retorno."))
        self.assertEqual(self.status()["status"], "sem interesse")
        proximo = self.status()["proximo_contato"]
        conversa.aprovar(self.con, id, self.instante)
        self.confirmar(self.reservar(), "ia-1")
        self.assertEqual(tuple(self.status()), ("sem interesse", proximo))

    def test_insiste_uma_vez_e_no_segundo_nao_encerra(self):
        insistencia = "Tranquilo. Posso só te explicar como seria, sem compromisso?"
        id = self.continuar(self.respondeu("Não tenho interesse"), ia("insistir", insistencia))
        self.assertIn("Já insistiu: não", self.pedido.call_args.args[0][1]["content"])
        self.assertEqual((self.status()["status"], self.rascunho(id)["texto"]), ("respondeu", insistencia))
        conversa.aprovar(self.con, id, self.instante)
        self.confirmar(self.reservar(), "ia-1")
        id = self.continuar(self.responder("5514999990001", "Não, valeu", "r2"), ia("insistir", insistencia))
        self.assertIn("Já insistiu: sim", self.pedido.call_args.args[0][1]["content"])
        self.assertEqual((self.status()["status"], self.rascunho(id)["texto"]), ("sem interesse", conversa.ENCERRAMENTO))

    def test_apresentacao_sai_uma_vez_so(self):
        conversa.aprovar(self.con, self.continuar(self.respondeu("Sou eu"), ia("dono", "Imagina...")), self.instante)
        self.confirmar(self.reservar(), "ia-1")
        id = self.continuar(self.responder("5514999990001", "Como funciona?", "r2"), ia("dono", "Imagina de novo"))
        self.assertIn("Já apresentou: sim", self.pedido.call_args.args[0][1]["content"])
        self.assertEqual((self.rascunho(id)["estado"], self.rascunho(id)["texto"]), ("chamou", None))

    def test_explica_uma_vez_depois_da_apresentacao(self):
        conversa.aprovar(self.con, self.continuar(self.respondeu("Sou eu"), ia("dono", "Imagina...")), self.instante)
        self.confirmar(self.reservar(), "ia-1")
        texto = "Eu faço sites para barbearias. Quer saber como seria para vocês?"
        id = self.continuar(self.responder("5514999990001", "Mas você faz o quê?", "r2"), ia("quem_e", texto))
        self.assertIn("Já explicou: não", self.pedido.call_args.args[0][1]["content"])
        self.assertEqual((self.rascunho(id)["situacao"], self.rascunho(id)["texto"]), ("explicar", texto))
        conversa.aprovar(self.con, id, self.instante)
        self.confirmar(self.reservar(), "ia-2")
        id = self.continuar(self.responder("5514999990001", "Não entendi", "r3"), ia("explicar", texto))
        self.assertIn("Já explicou: sim", self.pedido.call_args.args[0][1]["content"])
        self.assertEqual(self.rascunho(id)["estado"], "chamou")
        self.assertEqual(conversa.interpretar({"situacao": "explicar", "texto": texto})["situacao"], "quem_e")

    def test_conversa_antiga_ou_fora_do_disparo_fica_com_o_usuario(self):
        r = self.respondeu("Sou eu")
        self.assertIn("historico", conversa.preparar(self.con, "a", r["mensagem_id"]))
        for sql in ("UPDATE config SET valor='\"2026-12-08 00:00:00\"' WHERE chave='ia_desde'",
                    "DELETE FROM config WHERE chave='ia_desde'"):
            with self.con:
                self.con.execute(sql)
            self.assertTrue(conversa.preparar(self.con, "a", r["mensagem_id"])["antiga"])
        automacao.gravar_estado(self.con, "ia_desde", "2026-12-01 00:00:00")
        with self.con:
            self.con.execute("UPDATE mensagens SET canal='whatsapp_manual' WHERE autor='eu'")
        prospeccao.salvar_config(self.con, {"ia_sozinha": True, "ia_classificar_respostas": True})
        id = self.continuar(r, '{"classe": "interessado"}')
        self.assertEqual((self.rascunho(id)["estado"], self.status()["status"]), ("chamou", "interessado"))
        self.assertTrue(self.reservar()["nada"])

    def test_ligar_a_ia_guarda_a_data_e_salvar_de_novo_nao_muda(self):
        antes = automacao.ler_estado(self.con, "ia_desde")
        self.avancar()
        prospeccao.salvar_config(self.con, {"ia_conversa": True, "ia_sozinha": True})
        self.assertEqual(automacao.ler_estado(self.con, "ia_desde"), antes)
        prospeccao.salvar_config(self.con, {"ia_conversa": False})
        prospeccao.salvar_config(self.con, {"ia_conversa": True})
        self.assertGreater(automacao.ler_estado(self.con, "ia_desde"), antes)

    def test_cena_nao_repete_a_apresentacao(self):
        texto = "Aqui é o Yohan, eu faço sites para barbearias. Imagina um cara..."
        d = {"situacao": "dono", "texto": texto}
        self.assertEqual(conversa.interpretar(d)["texto"], texto)
        self.assertEqual(conversa.interpretar(d, ja_disse=True)["texto"], "Imagina um cara...")

    def test_primeira_mensagem_que_ja_se_apresenta_nao_repete(self):
        prospeccao.editar_modelo(self.con, self.modelo, {"texto": "Oi! Aqui é o Yohan, eu faço sites. Falo com o responsável?"})
        id = self.continuar(self.respondeu("Sou eu"), ia("dono", "Aqui é o Yohan, eu faço sites para barbearias. Imagina um cara..."))
        self.assertIn("Já disse o que faz: sim", self.pedido.call_args.args[0][1]["content"])
        self.assertEqual(self.rascunho(id)["texto"], "Imagina um cara...")

    def test_so_cumprimento_depois_de_se_apresentar_pergunta_pelo_dono(self):
        for texto, sim in (("Bom dia, tudo bem? 😊", True), ("Olá! Em que posso ajudar?", True), ("Oi", True),
                           ("Sim", False), ("Oi, quem é?", False), ("Sobre o que seria?", False), ("😊", False)):
            with self.subTest(texto=texto):
                self.assertEqual(conversa._so_cumprimento(texto), sim)
        prospeccao.editar_modelo(self.con, self.modelo, {"texto": "Oi! Aqui é o Yohan, eu faço sites. Falo com o responsável?"})
        id = self.continuar(self.respondeu("Bom dia"), ia("explicar", "Bom dia! Aqui é o Yohan, eu faço sites."))
        self.assertEqual((self.rascunho(id)["situacao"], self.rascunho(id)["texto"]), ("quem_e", conversa.CONFIRMAR_DONO))
        conversa.aprovar(self.con, id, self.instante)
        self.confirmar(self.reservar(), "ia-1")
        id = self.continuar(self.responder("5514999990001", "Como funciona?", "r2"), ia("explicar", "É uma página de vocês."))
        self.assertEqual((self.rascunho(id)["situacao"], self.rascunho(id)["estado"]), ("explicar", "aguardando"))

    def test_quem_e_repetido_vira_explicacao(self):
        id = self.continuar(self.respondeu("Quem é?"), ia("quem_e", "Eu faço sites."))
        self.assertEqual(self.rascunho(id)["situacao"], "quem_e")
        conversa.aprovar(self.con, id, self.instante)
        self.confirmar(self.reservar(), "ia-1")
        id = self.continuar(self.responder("5514999990001", "Mas faz o quê?", "r2"), ia("quem_e", "Eu faço sites."))
        self.assertIn("Já disse o que faz: sim", self.pedido.call_args.args[0][1]["content"])
        self.assertEqual((self.rascunho(id)["situacao"], self.rascunho(id)["estado"]), ("explicar", "aguardando"))

    def test_recusa_nunca_leva_pergunta(self):
        d = conversa.interpretar({"situacao": "recusa", "texto": "Tem certeza? Posso mandar?"})
        self.assertEqual((d["texto"], d["classe"]), (conversa.ENCERRAMENTO, "sem_interesse"))

    def test_insistencia_nao_enviada_nao_conta(self):
        self.continuar(self.respondeu("Não quero"), ia("insistir", "Posso só explicar como seria?"))
        r = self.responder("5514999990001", "Não tenho interesse", "r2")
        self.assertFalse(conversa.preparar(self.con, "a", r["mensagem_id"])["ja_insistiu"])

    def test_mensagem_nova_vence_a_sugestao_e_a_aprovada_nao_sai(self):
        primeira = self.respondeu("Oi")
        id = self.continuar(primeira, ia("dono", "Posso mandar um exemplo?"))
        conversa.aprovar(self.con, id, self.instante)
        nova = self.responder("5514999990001", "Não sou o dono", "resp-2")
        self.assertNotIn("item", self.reservar())
        telegram.avisar_pendentes(self.con)
        telegram.avisar_pendentes(self.con)
        self.assertEqual(len(self.telegram), 1)
        self.assertIn("a conversa mudou", self.telegram[0][1]["text"])
        self.assertIsNone(self.continuar(primeira, ia("dono", "Oi")))
        id2 = self.continuar(nova, ia("atendente", "Qual o melhor horário para falar com o responsável?"))
        self.continuar(self.responder("5514999990001", "Ele chega às 14h", "resp-3"), ia("atendente", "Obrigado!"))
        self.assertEqual(self.rascunho(id2)["estado"], "vencido")
        self.tocar("enviar", id2)
        self.assertIn("perdeu a validade", self.telegram[-1][1]["text"])

    def test_descadastro_depois_de_aprovar_cancela(self):
        id = self.continuar(self.respondeu("Oi"), ia("dono", "Posso mandar um exemplo?"))
        conversa.aprovar(self.con, id, self.instante)
        saida = self.responder("5514999990001", "sair", "resp-2")
        self.assertNotIn("item", self.reservar())
        self.assertIsNone(self.continuar(saida, ia("recusa", "Ok")))

    def com_retornos(self):
        for dia in (3, 7):
            prospeccao.criar_modelo(self.con, f"Dia {dia}", "retorno", f"Retorno {dia}d", dia)
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True, "auto_dias": "1-7"})

    def retornos_ate_o_dia(self, dias):
        """Um dia por vez: o que a tela prevê para hoje é o que o disparo reserva."""
        saiu = []
        for dia in range(1, dias + 1):
            self.instante += timedelta(days=1)
            pronto = automacao.previsao_lead(self.con, "a", self.instante)["estado"] == "pronto"
            reserva = self.reservar()
            self.assertEqual(pronto, "item" in reserva)
            if pronto:
                self.confirmar(reserva, f"ret-{dia}")
                saiu.append((dia, reserva["texto"]))
        return saiu

    def test_saudacao_automatica_nao_tira_o_lead_dos_retornos(self):
        self.com_retornos()
        self.continuar(self.respondeu("Olá! Já vamos te atender."), ia("automatica"))
        self.assertEqual(tuple(self.status()), ("contatado", "2026-12-10"))
        self.assertEqual(self.retornos_ate_o_dia(9), [(3, "Retorno 3d"), (7, "Retorno 7d")])

    def test_saudacao_automatica_repetida_no_retorno(self):
        self.com_retornos()
        self.continuar(self.respondeu("Olá! Já vamos te atender."), ia("automatica"))
        self.instante += timedelta(days=3)
        self.confirmar(self.reservar(), "ret-3")
        self.continuar(self.responder("5514999990001", "Olá! Já vamos te atender.", "resp-2"), ia("automatica"))
        self.assertEqual(self.retornos_ate_o_dia(6), [(4, "Retorno 7d")])

    def test_saudacao_automatica_com_followup_por_situacao(self):
        for dia in (3, 7):
            prospeccao.criar_modelo(self.con, f"Situação {dia}", "retorno", f"Retorno {dia}d",
                                    contexto_retorno="abordagem", dias_situacao=dia)
        prospeccao.salvar_config(self.con, {"auto_followup_ativo": True, "auto_dias": "1-7"})
        self.continuar(self.respondeu("Olá! Já vamos te atender."), ia("automatica"))
        enviados = []
        for dia in range(1, 10):
            self.instante += timedelta(days=1)
            reserva = self.reservar()
            if "item" in reserva:
                item = reserva["item"]
                self.assertEqual(automacao.revalidar_followup(self.con, item["id"], item["chave"], self.instante),
                                 {"enviar": True})
                self.confirmar(reserva, f"sit-{dia}")
                enviados.append((dia, reserva["texto"]))
        self.assertEqual(enviados, [(3, "Retorno 3d"), (7, "Retorno 7d")])
        self.assertEqual(self.status()["proximo_contato"], "")

    def test_pessoa_depois_da_saudacao_encerra_os_retornos(self):
        self.com_retornos()
        self.continuar(self.respondeu("Olá! Já vamos te atender."), ia("automatica"))
        r = self.responder("5514999990001", "Oi, quem é?", "resp-2")
        self.assertEqual(self.status()["status"], "respondeu")
        self.continuar(r, ia("outro"))
        self.assertEqual(self.retornos_ate_o_dia(9), [])

    def test_automatica_depois_de_conversa_com_pessoa_nao_volta_aos_retornos(self):
        self.com_retornos()
        id = self.continuar(self.respondeu("Oi, quem é?"), ia("quem_e", "Aqui é o Yohan, falo com o responsável?"))
        conversa.aprovar(self.con, id, self.instante)
        self.confirmar(self.reservar(), "ia-1")
        self.continuar(self.responder("5514999990001", "Estamos fechados.", "resp-2"), ia("automatica"))
        self.assertEqual(self.status()["status"], "respondeu")
        self.assertEqual(self.retornos_ate_o_dia(9), [])

    def test_automatica_nao_desfaz_status_marcado_na_mao(self):
        r = self.respondeu("Olá! Já vamos te atender.")
        repositorio.atualizar_lead(self.con, "a", {"status": "sem interesse"})
        repositorio.atualizar_lead(self.con, "a", {"status": "respondeu"})
        self.continuar(r, ia("automatica"))
        self.assertEqual(self.status()["status"], "respondeu")

    def test_automatica_audio_mensagem_manual_e_limite(self):
        r = self.respondeu("Olá! Já vamos te atender.")
        self.assertIsNone(self.continuar(r, ia("automatica")))
        for n in range(conversa.MAX_RESPOSTAS_IA):
            r = self.responder("5514999990001", f"Oi {n}", f"r{n}")
            conversa.aprovar(self.con, self.continuar(r, ia("atendente", "Qual o melhor horário?")), self.instante)
            self.confirmar(self.reservar(), f"ia-{n}")
        r = self.responder("5514999990001", "Oi", "fim")
        self.assertIn("já mandou 4", conversa.preparar(self.con, "a", r["mensagem_id"])["chamar"])
        prospeccao.confirmar_envio(self.con, "a", "Oi, sou eu mesmo", "manual-1")
        r = self.responder("5514999990001", "Certo", "fim2")
        self.assertIn("já entrou", conversa.preparar(self.con, "a", r["mensagem_id"])["chamar"])
        r = automacao.registrar_resposta(self.con, "5514999990001", "", "aud", tipo="audio",
                                         normalizar=lambda t: t, instante=self.instante)
        self.assertIn("chamar", conversa.preparar(self.con, "a", r["mensagem_id"]))
        repositorio.atualizar_lead(self.con, "a", {"status": "negociando"})
        self.assertIn("já está com você", conversa.preparar(self.con, "a", r["mensagem_id"])["chamar"])

    def test_assumir_e_falha_de_envio(self):
        id = self.continuar(self.respondeu("Sou eu"), ia("dono", "Posso mandar um exemplo?"))
        self.tocar("assumir", id)
        r = self.responder("5514999990001", "Oi", "r2")
        self.assertIn("chamar", conversa.preparar(self.con, "a", r["mensagem_id"]))
        with self.con:
            self.con.execute("DELETE FROM rascunhos")
        conversa.aprovar(self.con, self.continuar(r, ia("dono", "Posso mandar um exemplo?")), self.instante)
        reserva = self.reservar()
        automacao.falhou(self.con, reserva["item"]["id"], reserva["item"]["chave"], "erro_envio")
        self.assertNotIn("item", self.reservar())
        self.telegram.clear()
        telegram.avisar_pendentes(self.con)
        self.assertIn("não confirmada", self.telegram[0][1]["text"])

    def test_rota_so_liga_com_opcao_e_chaves(self):
        self.respondeu("Oi")
        prospeccao.salvar_config(self.con, {"ia_conversa": False})
        dados = {"telefone": "5514999990001", "texto": "Oi"}
        rota = automacao_api.HandlerAuto._executar_disparo
        with mock.patch.object(automacao_api, "iniciar_conversa") as iniciar:
            rota(self.con, "/api/auto/resposta", dados | {"id_externo": "r3"})
            prospeccao.salvar_config(self.con, {"ia_conversa": True})
            with mock.patch.dict(CHAVES, {"TELEGRAM_CHAT_ID": ""}):
                rota(self.con, "/api/auto/resposta", dados | {"id_externo": "r4"})
            iniciar.assert_not_called()
            rota(self.con, "/api/auto/resposta", dados | {"id_externo": "r5"})
            iniciar.assert_called_once()
            rota(self.con, "/api/auto/resposta", dados | {"texto": "sair", "id_externo": "r6"})
            iniciar.assert_called_once()


    def sozinha(self, ligada=True):
        prospeccao.salvar_config(self.con, {"ia_conversa": ligada, "ia_sozinha": ligada})

    def propria(self, texto, id, /, **extra):
        return automacao_api.HandlerAuto._executar_disparo(self.con, "/api/auto/resposta", {
            "telefone": "5514999990001", "texto": texto, "id_externo": id, "propria": True} | extra)["registrada"]

    def na_tela(self):
        return conversa.situacao_na_tela(self.con, "5514999990001")

    def test_sozinha_responde_sem_telegram(self):
        self.sozinha()
        r = self.respondeu("Sou eu")
        with mock.patch.dict(CHAVES, {"TELEGRAM_CHAT_ID": ""}), mock.patch.object(automacao_api, "iniciar_conversa") as iniciar:
            automacao_api.HandlerAuto._executar_disparo(
                self.con, "/api/auto/resposta", {"telefone": "5514999990001", "texto": "Pode falar", "id_externo": "r2"})
            iniciar.assert_called_once()
            r["mensagem_id"] = iniciar.call_args.args[1]
        self.continuar(r, ia("dono", "Posso explicar como seria?"))
        self.assertFalse(self.na_tela()["com_voce"])
        reserva = self.reservar()
        self.assertEqual(reserva["texto"], "Posso explicar como seria?")
        self.confirmar(reserva, "ia-1")
        self.assertEqual(self.telegram, [])
        self.continuar(self.responder("5514999990001", "Quanto custa?", "r3"), ia("preco", resumo="Quer o preço."))
        self.assertEqual(self.na_tela(), {"com_voce": True, "texto": "Quer o preço."})
        self.assertNotIn("item", self.reservar())

    def test_sozinha_cancelada_pela_mensagem_nova_ainda_se_apresenta(self):
        self.sozinha()
        self.continuar(self.respondeu("Sou eu"), ia("dono", "Imagina..."))
        r = self.responder("5514999990001", "Pode falar", "r2")
        self.assertNotIn("item", self.reservar())
        self.continuar(r, ia("dono", "Imagina outra vez..."))
        self.assertEqual(self.reservar()["texto"], "Imagina outra vez...")

    def test_falha_passageira_da_ia_tenta_de_novo(self):
        r = self.respondeu("Sou eu")
        with mock.patch.object(ia_cliente, "perguntar_ia", side_effect=[OSError("429"), ia("dono", "Imagina...")]), \
                mock.patch("builtins.print"):
            id = automacao_api.continuar_conversa(r["place_id"], r["mensagem_id"])
        self.assertEqual(self.rascunho(id)["texto"], "Imagina...")

    def test_sozinha_se_despede_uma_vez(self):
        self.sozinha()
        self.continuar(self.respondeu("Não quero"), ia("recusa", "Tudo bem, obrigado."))
        self.confirmar(self.reservar(), "ia-1")
        r = self.responder("5514999990001", "ok", "r2")
        self.assertIn("se despediu", conversa.preparar(self.con, "a", r["mensagem_id"])["chamar"])

    def test_desligar_cancela_o_que_nao_saiu(self):
        self.sozinha()
        r = self.respondeu("Sou eu")
        self.continuar(r, ia("dono", "Imagina..."))
        self.sozinha(False)
        self.assertNotIn("item", self.reservar())
        self.sozinha()
        self.assertNotIn("item", self.reservar())
        automacao.gravar_estado(self.con, "ia_desde", "2026-12-01 00:00:00")
        # Desligada enquanto a IA pensava: a sugestão não vira envio.
        r = self.responder("5514999990001", "Oi?", "r2")
        self.sozinha(False)
        self.assertEqual(self.rascunho(self.continuar(r, ia("dono", "Imagina...")))["estado"], "aguardando")

    def test_escrever_no_celular_para_a_ia(self):
        self.sozinha()
        r = self.respondeu("Sou eu")
        self.continuar(r, ia("dono", "Imagina..."))
        self.assertTrue(self.propria("Oi, aqui é o Yohan", "cel-1"))
        self.assertFalse(self.propria("Oi, aqui é o Yohan", "cel-1"))
        self.assertNotIn("item", self.reservar())
        r = self.responder("5514999990001", "Oi", "r2")
        self.assertIn("já entrou", conversa.preparar(self.con, "a", r["mensagem_id"])["chamar"])

    def test_eco_do_proprio_envio_nao_para_a_ia(self):
        self.sozinha()
        self.continuar(self.respondeu("Sou eu"), ia("atendente", "Qual o melhor horário?"))
        reserva = self.reservar()
        self.assertFalse(self.propria("Qual o melhor horário?", "ia-1"))  # antes de o n8n confirmar
        self.confirmar(reserva, "ia-1")
        self.assertFalse(self.propria("Qual o melhor horário?", "ia-1"))  # depois
        r = self.responder("5514999990001", "14h", "r2")
        self.assertIn("historico", conversa.preparar(self.con, "a", r["mensagem_id"]))

    def test_celular_so_conta_em_conversa_respondida(self):
        self.assertFalse(self.propria("Oi", "cel-1"))
        self.assertFalse(self.propria("Oi", "cel-2", telefone="5511988887777"))
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM mensagens WHERE canal='whatsapp_manual'").fetchone()[0], 0)

    def test_quem_aceita_saber_mais_vira_interessado_e_fica_com_o_usuario(self):
        self.sozinha()
        self.continuar(self.respondeu("Pode mandar"), ia("pediu_exemplo", "Vou montar", "Quer saber mais."))
        self.assertEqual(self.status()["status"], "interessado")
        self.assertNotIn("item", self.reservar())
        self.assertTrue(self.na_tela()["com_voce"])

    def test_oferece_a_previa_mas_nao_diz_que_esta_pronta(self):
        self.assertTrue(conversa.texto_permitido("Posso montar uma prévia do site de vocês e te mandar?"))
        self.assertFalse(conversa.texto_permitido("Já montei uma prévia do site de vocês."))

    def test_interessado_por_outro_motivo_nao_solta_resposta_velha(self):
        id = self.continuar(self.respondeu("Sou eu"), ia("dono", "Imagina..."))
        conversa.aprovar(self.con, id, self.instante)
        with self.con:
            self.con.execute("UPDATE leads SET status='interessado'")
        self.assertNotIn("item", self.reservar())

    def test_ia_responde_depois_do_horario_de_envio_ate_a_hora_marcada(self):
        prospeccao.salvar_config(self.con, {"auto_janelas": "09:00-12:00,14:00-17:00", "ia_ate": "20:00"})
        self.sozinha()
        r = self.respondeu("Sou eu")
        self.continuar(r, ia("dono", "Imagina..."))
        for hora, sai in ((8, False), (20, False), (19, True)):
            self.instante = datetime(2026, 12, 7, hora)
            self.assertEqual("item" in self.reservar(), sai, hora)
        for ruim in ("20h", "24:00", 20):
            with self.assertRaises(ValueError):
                prospeccao.salvar_config(self.con, {"ia_ate": ruim})

    def test_fixo_recebe_resposta_e_descadastro(self):
        self.lead("a", 1)
        with self.con:
            self.con.execute("UPDATE leads SET telefone='(14) 3333-4444', destinatario='551433334444' WHERE place_id='a'")
            self.con.execute("INSERT OR IGNORE INTO destinatarios (telefone) VALUES ('551433334444')")
        self.assertTrue(self.responder("551433334444@s.whatsapp.net", "sair", "r9")["descadastro"])
        self.assertEqual(self.con.execute("SELECT contato FROM destinatarios WHERE telefone='551433334444'").fetchone()[0], "negada")

    def test_resposta_automatica_nao_conta_no_modelo(self):
        r = self.respondeu("Agradecemos seu contato")
        with self.con:
            self.con.execute("UPDATE eventos SET quando=(SELECT quando FROM mensagens WHERE autor='eu') WHERE tipo='respondeu'")
        self.assertEqual(prospeccao.listar_modelos(self.con)[0]["respostas"], 0)
        self.avancar()
        self.responder("5514999990001", "Oi, sou eu", "r2")
        self.assertEqual(prospeccao.listar_modelos(self.con)[0]["respostas"], 1)
        for ruim in ({"id_externo": None}, {"texto": ""}, {"tipo": "x"}):
            with self.assertRaises(ValueError):
                self.propria("Oi", "cel-3", **ruim)

    def test_fluxo_do_n8n_avisa_mensagem_propria(self):
        nos = {n["name"]: n for n in json.loads((config.PASTA / "n8n" / "respostas.json").read_text(encoding="utf-8"))["nodes"]}
        self.assertNotIn("fromMe", json.dumps(nos["É mensagem de conversa?"]))
        self.assertIn("fromMe === true", json.dumps(nos["Extrair dados"]))
        self.assertIn("propria: $json.propria === true", nos["Avisar resposta ao LeadFlow"]["parameters"]["jsonBody"])


class TesteMigracaoV10(BancoTemporario):
    def test_preserva_a_fila_e_permite_um_envio_por_rascunho(self):
        with mock.patch.object(migracoes, "VERSAO_BANCO", 9), closing(db.conectar()) as con, con:
            con.execute("INSERT INTO leads (place_id, destinatario) VALUES ('a', '5511999990000')")
            con.execute("""INSERT INTO fila (place_id, destinatario, ordem, estado, tipo)
                           VALUES ('a', '5511999990000', 0, 'enviado', 'followup')""")
        with closing(db.conectar()) as con:
            self.assertEqual(tuple(con.execute("SELECT estado, rascunho_id FROM fila").fetchone()), ("enviado", None))
            with con:
                con.execute("INSERT INTO mensagens (id, place_id) VALUES (1, 'a')")
                con.execute("""INSERT INTO rascunhos (id, place_id, destinatario, mensagem_id, estado, criado_em)
                               VALUES (1, 'a', '5511999990000', 1, 'aprovado', '')""")
            sql = "INSERT INTO fila (place_id, destinatario, ordem, rascunho_id) VALUES ('a', '5511999990000', 0, 1)"
            with con:
                con.execute(sql)
            with self.assertRaises(sqlite3.IntegrityError), con:
                con.execute(sql)
            self.assertFalse(con.execute("PRAGMA foreign_key_check").fetchall())


if __name__ == "__main__":
    unittest.main()
