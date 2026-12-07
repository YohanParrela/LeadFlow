import random
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
from unittest import mock

import app
import prospeccao
from test_prospeccao import BancoCampanhas


class TesteVersoes(unittest.TestCase):
    def test_versoes_modelo_separa_por_tracos(self):
        self.assertEqual(prospeccao.versoes_modelo(" a --- a\n --- \nb\n---\n"), ["a --- a", "b"])
        self.assertEqual(prospeccao.escolher_versao("a\n---\nb", random.Random(1)), "a")


class TesteAutomacao(BancoCampanhas):
    def setUp(self):
        super().setUp()
        import automacao
        self.auto = automacao
        self.instante = datetime(2026, 12, 7, 10)
        self.rng = random.Random(1)
        relogio = mock.patch.object(prospeccao, "agora", side_effect=lambda: self.instante)
        relogio.start()
        self.addCleanup(relogio.stop)
        with self.con:
            automacao.gravar_estado(self.con, "conexao_estado", "open")

    def campanha(self, nome="Campanha", filtros=None, limite=30, modo="automatico"):
        return prospeccao.criar_campanha(self.con, nome, self.modelo, None, filtros or {},
                                         limite, app.filtrar_leads, modo=modo)["id"]

    def avancar(self, minutos=8):
        self.instante += timedelta(minutes=minutos)

    def reservar(self):
        return self.auto.reservar(self.con, self.instante, self.rng)

    def item(self, reserva):
        return self.con.execute("SELECT * FROM fila WHERE id=?", (reserva["item"]["id"],)).fetchone()

    def confirmar(self, reserva, id_externo="msg-1"):
        return self.auto.confirmar(self.con, reserva["item"]["id"], reserva["item"]["chave"],
                                    reserva["texto"], id_externo)

    def falhou(self, reserva, motivo):
        return self.auto.falhou(self.con, reserva["item"]["id"], reserva["item"]["chave"], motivo)

    def test_janela_fecha_no_minuto_final(self):
        config = prospeccao.ler_config(self.con)
        for dia, hora, minuto, espera in ((7, 8, 59, False), (7, 9, 0, True), (7, 11, 59, True),
                                           (7, 12, 0, False), (7, 13, 59, False), (7, 14, 0, True),
                                           (12, 10, 0, False)):
            with self.subTest(dia=dia, hora=hora, minuto=minuto):
                instante = self.instante.replace(day=dia, hour=hora, minute=minuto)
                self.assertEqual(self.auto.dentro_da_janela(config, instante), espera)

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
            with closing(app.conectar()) as con:
                return self.auto.reservar(con, self.instante, random.Random(1))

        with ThreadPoolExecutor(max_workers=2) as pool:
            resultados = list(pool.map(reservar, range(2)))
        self.assertEqual(sum("item" in resultado for resultado in resultados), 1)
        self.avancar()
        self.assertEqual(self.reservar(), {"nada": True, "motivo": "vazia"})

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
        self.assertEqual(prospeccao.proximo_item(self.con, campanha, app.whatsapp),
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
            self.confirmar(confirmado)  # uma repetição antiga não zera a sequência atual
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
        self.assertEqual(self.auto.registrar_conexao(self.con, "close", self.instante),
                         {"ok": True, "pausou": [auto]})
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
        self.assertEqual(tuple(self.con.execute("""
            SELECT estado, pausa_motivo FROM campanhas WHERE id=?
        """, (campanha,)).fetchone()), ("pausada", "desconectado"))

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
        self.assertEqual(estado["incertos"], [{"item_id": reserva["item"]["id"], "empresa": "A",
                                              "telefone": telefone, "texto": reserva["texto"],
                                              "aberto_em": "2026-12-07 10:00:00", "campanha": "Campanha"}])
        self.assertEqual(self.item(reserva)["estado"], "incerto")
