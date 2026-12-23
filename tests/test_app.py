import http.client
import json
import os
import random
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import date, datetime, timedelta
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock
from urllib.parse import urlencode

from leadflow import automacao, config, db, prospeccao, relogio
from leadflow.http.automacao_api import iniciar_servidor_auto
from leadflow.http.base import ESTATICOS, LIMITE_JSON
from leadflow.http.painel import Handler
from leadflow.ia import cliente as ia_cliente
from leadflow.ia import prompts as ia_prompts
from leadflow.leads import busca, classificacao, hoje, repositorio
from leadflow.leads.classificacao import analisar_html, checar_site, classificar, extrair_leads, whatsapp
from leadflow.prospeccao import audios
from tests.test_prospeccao import BancoCampanhas


class Testes(unittest.TestCase):
    def test_classificar(self):
        self.assertEqual(classificar(None), "sem_site")
        self.assertEqual(classificar(""), "sem_site")
        self.assertEqual(classificar("https://www.instagram.com/padaria"), "so_rede_social")
        self.assertEqual(classificar("http://m.facebook.com/x"), "so_rede_social")
        self.assertEqual(classificar("https://wa.me/5511999999999"), "so_rede_social")
        self.assertEqual(classificar("https://linktr.ee/x"), "so_rede_social")
        self.assertEqual(classificar("https://padaria.business.site/"), "so_rede_social")
        self.assertEqual(classificar("instagram.com/x"), "so_rede_social")
        self.assertEqual(classificar("https://www.instagram.com:443/padaria"), "so_rede_social")
        self.assertEqual(classificar("http://fb.me/padaria"), "so_rede_social")
        self.assertEqual(classificar("https://www.padariadoze.com.br"), "tem_site")
        self.assertEqual(classificar("https://notinstagram.com.br"), "tem_site")

    def test_whatsapp(self):
        self.assertEqual(whatsapp("(11) 98765-4321"), "5511987654321")
        self.assertEqual(whatsapp("+55 21 99876-5432"), "5521998765432")
        self.assertEqual(whatsapp("011 98765-4321"), "5511987654321")
        self.assertEqual(whatsapp("(11) 3333-4444"), "551133334444")  # fixo também pode ter WhatsApp
        self.assertIsNone(whatsapp(""))
        self.assertIsNone(whatsapp(None))

    def test_extrair_leads(self):
        resposta = {"places": [
            {"id": "a", "displayName": {"text": "Sem Site"}, "nationalPhoneNumber": "(11) 98765-4321",
             "userRatingCount": 10, "businessStatus": "OPERATIONAL"},
            {"id": "b", "displayName": {"text": "Insta"}, "websiteUri": "https://instagram.com/b"},
            {"id": "c", "displayName": {"text": "Com Site"}, "websiteUri": "https://c.com.br"},
            {"id": "d", "displayName": {"text": "Fechada"}, "businessStatus": "CLOSED_PERMANENTLY"},
        ]}
        leads = extrair_leads(resposta, checar=lambda url: [])
        self.assertEqual([l["place_id"] for l in leads], ["a", "b"])
        self.assertEqual(leads[0]["tipo"], "sem_site")
        self.assertEqual(leads[1]["tipo"], "so_rede_social")
        self.assertEqual(extrair_leads({}), [])
        ruins = extrair_leads(resposta, checar=lambda url: ["fora do ar"])
        self.assertEqual([(l["place_id"], l["tipo"]) for l in ruins],
                         [("a", "sem_site"), ("b", "so_rede_social"), ("c", "site_ruim")])
        self.assertEqual(ruins[2]["problemas"], "fora do ar")

    def test_extrair_leads_continua_apos_url_malformada(self):
        resposta = {"places": [
            {"id": "url_invalida", "websiteUri": "https://[site-invalido"},
            {"id": "sem_site"},
        ]}
        with mock.patch.object(classificacao.urllib.request, "urlopen", side_effect=ValueError("URL inválida")):
            leads = extrair_leads(resposta)
        self.assertEqual([(l["place_id"], l["tipo"]) for l in leads],
                         [("url_invalida", "site_ruim"), ("sem_site", "sem_site")])

    def test_analisar_html(self):
        bom = '<html><head><meta name="viewport" content="width=device-width"></head><footer>© 2026</footer></html>'
        self.assertEqual(analisar_html("https://padaria.com.br/", bom), [])
        self.assertEqual(analisar_html("http://padaria.com.br/", bom), ["sem HTTPS"])
        self.assertEqual(analisar_html("https://padaria.com.br/", "<html><p>oi</p></html>"), ["não funciona bem no celular"])
        velho = bom.replace("© 2026", "Copyright &copy; 2012 - 2018 Padaria")
        self.assertEqual(analisar_html("https://padaria.com.br/", velho), ["desatualizado (© 2018)"])
        self.assertEqual(analisar_html("https://padaria.wixsite.com/inicio", bom), ["site gratuito/amador"])


class TesteChecarSite(unittest.TestCase):
    def test_checar_site(self):
        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                codigo = {"/sumiu": 404, "/robo": 403}.get(self.path, 200)
                self.send_response(codigo)
                self.end_headers()
                self.wfile.write(b'<meta name="viewport" content="x">')

            def log_message(self, *a):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_port}"
        try:
            self.assertEqual(checar_site(base + "/"), ["sem HTTPS"])
            self.assertEqual(checar_site(base + "/sumiu"), ["fora do ar (erro 404)"])
            self.assertEqual(checar_site(base + "/robo"), [])
            self.assertEqual(checar_site("http://127.0.0.1:1/", timeout=3), ["fora do ar"])
        finally:
            srv.shutdown()
            srv.server_close()


    def com_respostas(self, url, respostas):
        """Roda checar_site com uma resposta por tentativa; devolve o resultado e os endereços tentados."""
        ok = ("https://x.com.br/", '<meta name="viewport" content="x">')
        respostas = [ok if r == "ok" else r for r in respostas]
        with mock.patch.object(classificacao, "baixar", side_effect=respostas) as baixar:
            return checar_site(url), [c.args[0] for c in baixar.call_args_list]

    def test_so_diz_fora_do_ar_depois_de_tentar_com_e_sem_www_e_repetir(self):
        erro = OSError("caiu")
        com, sem = "https://www.x.com.br/a?b=1", "https://x.com.br/a?b=1"
        self.assertEqual(self.com_respostas(sem, [erro, "ok"]), ([], [sem, com]))
        self.assertEqual(self.com_respostas(com, [erro, "ok"]), ([], [com, sem]))
        self.assertEqual(self.com_respostas(com, [erro, erro, "ok"]), ([], [com, sem, com]))
        self.assertEqual(self.com_respostas("x.com.br", [erro, erro, erro]),
                         (["fora do ar"], ["http://x.com.br", "http://www.x.com.br", "http://x.com.br"]))
        self.assertEqual(self.com_respostas("http://[ruim", [ValueError("x")] * 3)[0], ["fora do ar"])


    def test_sem_https_so_quando_o_endereco_seguro_nao_abre(self):
        pagina = ("http://x.com.br/", '<meta name="viewport" content="x">')

        def testar(seguro):
            with mock.patch.object(classificacao, "baixar", return_value=pagina), \
                    mock.patch.object(classificacao.urllib.request, "urlopen", **seguro) as abrir:
                problemas = checar_site("http://x.com.br/")
            self.assertEqual(abrir.call_args.args[0].full_url, "https://x.com.br/")
            return problemas

        def resposta(url_final):
            r = mock.MagicMock()
            r.__enter__.return_value.geturl.return_value = url_final
            return {"return_value": r}

        self.assertEqual(testar(resposta("https://x.com.br/")), [])
        self.assertEqual(testar(resposta("http://x.com.br/")), ["sem HTTPS"])  # o seguro devolve para o inseguro
        self.assertEqual(testar({"side_effect": OSError("certificado inválido")}), ["sem HTTPS"])


class TesteBusca(unittest.TestCase):
    def test_erro_ao_abrir_banco_libera_nova_busca(self):
        anterior = busca.progresso.copy()
        self.addCleanup(busca.progresso.update, anterior)
        busca.progresso.update(rodando=True, mensagem="Iniciando...")
        with mock.patch.object(busca.config, "chave", return_value="teste"), mock.patch.object(
            db, "conectar", side_effect=sqlite3.OperationalError("database is locked"),
        ):
            busca.executar_busca(["Padaria"], "SP", ["Bauru"])
        self.assertFalse(busca.progresso["rodando"])
        self.assertIn("database is locked", busca.progresso["mensagem"])

    def test_erro_ao_montar_a_fila_aparece_e_libera_nova_busca(self):
        def falha(con):
            con.execute("SELECT 1")
            raise ValueError("sem mensagem")

        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, "DB", Path(d) / "t.db"), \
             mock.patch.object(busca, "chamar_google", return_value={}), mock.patch.dict(busca.progresso, rodando=True):
            busca.executar_busca(["dentista"], "SP", ["Bauru"], ao_terminar=falha)
            self.assertFalse(busca.progresso["rodando"])
            self.assertEqual(busca.progresso["mensagem"], "Erro ao montar a fila: sem mensagem")
            busca.executar_busca(["dentista"], "SP", ["Bauru"], ao_terminar=lambda con: 3)
            self.assertEqual((busca.progresso["na_fila"], busca.progresso["mensagem"]), (3, "Concluído."))

    def test_busca_nao_bloqueia_gravacao(self):
        def checar_falso(_url):
            with closing(sqlite3.connect(config.DB, timeout=0.2)) as con, con:
                self.assertEqual(db.uso_mes(con), 1)
                con.execute("UPDATE leads SET observacao='x' WHERE place_id='existente'")
            return ["sem HTTPS"]

        resposta = {"places": [{"id": "novo", "websiteUri": "https://exemplo.com",
                               "nationalPhoneNumber": "(14) 99999-0000"}]}
        extrair = partial(classificacao.extrair_leads, checar=checar_falso)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, "DB", Path(d) / "t.db"), \
                mock.patch.object(busca, "chamar_google", return_value=resposta), \
                mock.patch.object(classificacao, "extrair_leads", side_effect=extrair), \
                mock.patch.object(config, "chave", return_value="teste"):
            with closing(db.conectar()) as con, con:
                con.execute("INSERT INTO leads (place_id) VALUES ('existente')")
            busca.executar_busca(["dentista"], "SP", ["Campinas"])
            self.assertEqual(busca.progresso["mensagem"], "Concluído.")
            with closing(db.conectar()) as con:
                self.assertEqual(con.execute("SELECT observacao FROM leads WHERE place_id='existente'").fetchone()[0], "x")
                self.assertEqual(con.execute("SELECT destinatario FROM leads WHERE place_id='novo'").fetchone()[0],
                                 "5514999990000")
                self.assertEqual(con.execute("SELECT telefone FROM destinatarios").fetchone()[0], "5514999990000")
                self.assertEqual(db.uso_mes(con), 1)

    def test_busca_arredonda_nota_so_na_requisicao(self):
        resposta = {"places": [
            {"id": "abaixo", "rating": 4.5}, {"id": "igual", "rating": 4.6}, {"id": "acima", "rating": 4.7},
        ]}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, "DB", Path(d) / "t.db"), \
                mock.patch.object(config, "chave", return_value="teste"), \
                mock.patch.object(busca.urllib.request, "urlopen", mock.mock_open(read_data=json.dumps(resposta))) as abrir:
            busca.executar_busca(["dentista"], "SP", ["Campinas"], nota_min=4.6)
            corpo = json.loads(abrir.call_args.args[0].data)
            self.assertEqual(corpo["minRating"], 4.5)
            with closing(db.conectar()) as con:
                self.assertEqual([r[0] for r in con.execute("SELECT place_id FROM leads")], ["acima"])

    def test_busca_preserva_uso_quando_classificacao_falha(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, "DB", Path(d) / "t.db"), \
                mock.patch.object(config, "chave", return_value="teste"), \
                mock.patch.object(busca, "chamar_google", return_value={}), \
                mock.patch.object(classificacao, "extrair_leads", side_effect=ValueError("Falha de classificação")):
            busca.executar_busca(["dentista"], "SP", ["Campinas"])
            self.assertIn("Falha de classificação", busca.progresso["mensagem"])
            with closing(db.conectar()) as con:
                self.assertEqual(db.uso_mes(con), 1)

    def test_busca_preserva_uso_quando_gravacao_falha(self):
        resposta = {"places": [{"id": "primeiro"}, {"id": "rejeitado"}]}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, "DB", Path(d) / "t.db"), \
                mock.patch.object(config, "chave", return_value="teste"), \
                mock.patch.object(busca, "chamar_google", return_value=resposta):
            with closing(db.conectar()) as con, con:
                con.execute("""
                    CREATE TRIGGER rejeitar_lead BEFORE INSERT ON leads WHEN NEW.place_id = 'rejeitado'
                    BEGIN SELECT RAISE(ABORT, 'Falha de gravação'); END
                """)
            busca.executar_busca(["dentista"], "SP", ["Campinas"])
            self.assertIn("Falha de gravação", busca.progresso["mensagem"])
            with closing(db.conectar()) as con:
                self.assertEqual(db.uso_mes(con), 1)
                self.assertEqual(con.execute("SELECT COUNT(*) FROM leads").fetchone()[0], 0)

    def test_busca_nao_repete_e_respeita_limite(self):
        chamadas = []

        def falso(chave_api, texto, token=None):
            chamadas.append((texto, token))
            if token is None:
                return {"places": [{"id": texto + "1", "displayName": {"text": "A"}}], "nextPageToken": "p2"}
            return {"places": [{"id": texto + "2", "displayName": {"text": "B"}}]}

        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, "DB", Path(d) / "t.db"), \
                mock.patch.object(busca, "chamar_google", falso), mock.patch.dict(os.environ, {"GOOGLE_MAPS_API_KEY": "x"}):
            busca.executar_busca(["dentista"], "SP", ["Campinas"])
            self.assertEqual(len(chamadas), 2)
            busca.executar_busca(["dentista"], "SP", ["Campinas"])
            self.assertEqual(len(chamadas), 2)
            con = db.conectar()
            self.assertEqual(con.execute("SELECT COUNT(*) FROM leads").fetchone()[0], 2)
            self.assertEqual(db.uso_mes(con), 2)
            con.execute("UPDATE leads SET status='vendido'")
            con.commit()
            busca.executar_busca(["dentista"], "SP", ["Campinas"], refazer=True)
            self.assertEqual(len(chamadas), 4)
            self.assertEqual({r[0] for r in con.execute("SELECT status FROM leads")}, {"vendido"})
            con.close()
            with mock.patch.object(config, "LIMITE_MENSAL", 4):
                busca.executar_busca(["advogado"], "SP", ["Campinas"])
            self.assertEqual(len(chamadas), 4)
            self.assertIn("limite", busca.progresso["mensagem"])


class TesteFollowupPrioridadeIA(unittest.TestCase):
    def lead(self, **kw):
        base = {"nome": "Barbearia X", "segmento": "barbearia", "cidade": "Bauru", "uf": "SP", "nota": 4.8,
                "avaliacoes": 300, "telefone": "(14) 99999-0000", "tipo": "so_rede_social",
                "site_atual": "https://instagram.com/x", "problemas": "", "observacao": ""}
        return base | kw

    def test_prioridade(self):
        self.assertEqual(repositorio.prioridade(self.lead()), 100)
        self.assertEqual(repositorio.prioridade(self.lead(avaliacoes=0, nota=None, telefone="(14) 3333-4444", tipo="sem_site")), 10)
        self.assertGreater(repositorio.prioridade(self.lead()), repositorio.prioridade(self.lead(avaliacoes=5)))

    def test_followup_e_migracao(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, "DB", Path(d) / "t.db"):
            velho = sqlite3.connect(config.DB)
            velho.execute("CREATE TABLE leads (place_id TEXT PRIMARY KEY, nome TEXT, segmento TEXT, cidade TEXT, uf TEXT,"
                          " endereco TEXT, telefone TEXT, site_atual TEXT, tipo TEXT, nota REAL, avaliacoes INTEGER,"
                          " maps_url TEXT, status TEXT DEFAULT 'novo', observacao TEXT DEFAULT '', criado_em TEXT)")
            velho.execute("INSERT INTO leads (place_id, nome, segmento, tipo, avaliacoes, telefone) "
                          "VALUES ('a','A','x','sem_site',3,'(14) 99999-0000')")
            velho.commit()
            velho.close()
            con = db.conectar()
            self.assertEqual(repositorio.resumo(con)["hoje"], 0)
            repositorio.atualizar_lead(con, "a", {"contatou": True})
            l = con.execute("SELECT * FROM leads").fetchone()
            self.assertEqual(l["status"], "novo")
            self.assertEqual(l["ultimo_contato"], "")
            self.assertEqual(l["proximo_contato"], "")
            prospeccao.confirmar_envio(con, "a", "Olá", "chave-01")
            l = con.execute("SELECT * FROM leads").fetchone()
            self.assertEqual(l["status"], "contatado")
            self.assertEqual(l["ultimo_contato"], date.today().isoformat())
            self.assertEqual(l["proximo_contato"], (date.today() + timedelta(days=prospeccao.DIAS_FOLLOWUP)).isoformat())
            repositorio.atualizar_lead(con, "a", {"proximo_contato": date.today().isoformat()})
            self.assertEqual(repositorio.resumo(con)["hoje"], 1)
            self.assertEqual(len(repositorio.filtrar_leads(con, {"hoje": "1"})), 1)
            with self.assertRaises(repositorio.ProximoContatoInvalido):
                repositorio.atualizar_lead(con, "a", {"proximo_contato": "amanhã"})
            repositorio.atualizar_lead(con, "a", {"status": "vendido", "venda": {"valor_site": 100000}})
            self.assertEqual(repositorio.resumo(con)["hoje"], 0)
            con.close()

    def test_followup_sem_interesse(self):
        hoje_dt = date.today()
        em_3_dias = (hoje_dt + timedelta(days=prospeccao.DIAS_FOLLOWUP)).isoformat()
        em_10_dias = (hoje_dt + timedelta(days=10)).isoformat()
        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, "DB", Path(d) / "t.db"):
            con = db.conectar()
            for pid in ("a", "b", "c"):
                con.execute("INSERT INTO leads (place_id, nome, segmento, tipo) VALUES (?, ?, 'barbearia', 'sem_site')",
                            (pid, pid.upper()))
            con.commit()

            repositorio.atualizar_lead(con, "a", {"status": "sem interesse"})
            self.assertEqual(con.execute("SELECT proximo_contato FROM leads WHERE place_id='a'").fetchone()[0], em_3_dias)
            self.assertEqual(repositorio.resumo(con)["hoje"], 0)

            repositorio.atualizar_lead(con, "a", {"proximo_contato": hoje_dt.isoformat()})
            repositorio.atualizar_lead(con, "b", {"status": "contatado", "proximo_contato": hoje_dt.isoformat()})
            r = repositorio.resumo(con)
            self.assertEqual(r["hoje"], 2)
            self.assertEqual(r["hoje_sem_interesse"], 1)
            self.assertEqual({l["place_id"] for l in repositorio.filtrar_leads(con, {"hoje": "1"})}, {"a", "b"})

            repositorio.atualizar_lead(con, "c", {"proximo_contato": em_10_dias})
            repositorio.atualizar_lead(con, "c", {"status": "sem interesse"})
            self.assertEqual(con.execute("SELECT proximo_contato FROM leads WHERE place_id='c'").fetchone()[0], em_10_dias)

            repositorio.atualizar_lead(con, "a", {"proximo_contato": ""})
            r = repositorio.resumo(con)
            self.assertEqual(r["hoje"], 1)
            self.assertEqual(r["hoje_sem_interesse"], 0)

            repositorio.atualizar_lead(con, "b", {"status": "sem interesse", "proximo_contato": ""})
            self.assertEqual(con.execute("SELECT proximo_contato FROM leads WHERE place_id='b'").fetchone()[0], "")
            self.assertEqual(repositorio.resumo(con)["hoje"], 0)
            con.close()

    def test_painel_hoje_e_filtro_quentes(self):
        hoje_dt = date.today()
        ontem = (hoje_dt - timedelta(days=1)).isoformat()
        amanha = (hoje_dt + timedelta(days=1)).isoformat()
        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, "DB", Path(d) / "t.db"):
            con = db.conectar()
            leads = [
                ("q1", "Neg Atrasado", "negociando", ontem, "(14) 99999-0001"),
                ("q2", "Int Amanha", "interessado", amanha, "(14) 99999-0002"),
                ("q3", "Resp Sem Data", "respondeu", "", "(14) 99999-0003"),
                ("r1", "Contatado Hoje", "contatado", hoje_dt.isoformat(), "(14) 99999-0004"),
                ("f1", "Sem Interesse", "sem interesse", ontem, "(14) 99999-0005"),
                ("n1", "Novo Zap", "novo", "", "(14) 99999-0006"),
                ("v1", "Vendido Sem Valor", "vendido", ontem, "(14) 99999-0007"),
            ]
            for pid, nome, st, prox, tel in leads:
                con.execute(
                    "INSERT INTO leads (place_id, nome, segmento, tipo, status, proximo_contato, telefone, destinatario) "
                    "VALUES (?, ?, 'barbearia', 'sem_site', ?, ?, ?, ?)",
                    (pid, nome, st, prox, tel, whatsapp(tel) or ""),
                )
            con.commit()

            self.assertEqual({l["place_id"] for l in repositorio.filtrar_leads(con, {"status": "quentes"})}, {"q1", "q2", "q3"})
            p = hoje.painel_hoje(con)
            self.assertEqual([l["place_id"] for l in p["quentes"]], ["q1", "q2", "q3"])
            self.assertEqual([l["place_id"] for l in p["retornos"]], ["r1"])
            self.assertEqual([l["place_id"] for l in p["sem_interesse"]], ["f1"])
            self.assertEqual(p["pendencias"]["vendas_sem_valor"], 1)
            self.assertEqual(p["resumo"]["novos_com_zap"], 1)
            self.assertEqual(p["resumo"]["amanha"], 1)
            self.assertEqual(p["cadencia"], [3, 7, 15, 30])
            con.close()

    def test_cadencia_progressiva_e_toques(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, "DB", Path(d) / "t.db"):
            con = db.conectar()
            con.execute("INSERT INTO leads (place_id, nome, segmento, tipo, telefone, destinatario) "
                        "VALUES ('a', 'A', 'barbearia', 'sem_site', '(14) 99999-0001', '5514999990001')")
            con.commit()
            with mock.patch.object(relogio, "agora", return_value=datetime(2026, 12, 1, 10, 0)):
                r1 = prospeccao.confirmar_envio(con, "a", "Oi 1", "chave-001")
                self.assertEqual(r1["proximo_contato"], "2026-12-04")
            with mock.patch.object(relogio, "agora", return_value=datetime(2026, 12, 4, 10, 0)):
                r2 = prospeccao.confirmar_envio(con, "a", "Oi 2", "chave-002")
                self.assertEqual(r2["proximo_contato"], "2026-12-11")
            with mock.patch.object(relogio, "agora", return_value=datetime(2026, 12, 11, 10, 0)):
                r3 = prospeccao.confirmar_envio(con, "a", "Oi 3", "chave-003")
                self.assertEqual(r3["proximo_contato"], "2026-12-26")
            self.assertEqual(repositorio.filtrar_leads(con, {})[0]["toques"], 3)
            with self.assertRaises(ValueError):
                prospeccao.salvar_config(con, {"cadencia_followup": "0,5"})
            cfg = prospeccao.salvar_config(con, {"cadencia_followup": "2, 5, 10"})
            self.assertEqual(cfg["cadencia_followup"], "2,5,10")
            con.close()

    def test_prompt_followup_e_filtro_whatsapp_e_sites_globais(self):
        hist = [{"autor": "eu", "texto": "Oi, tudo bem?"}]
        p_ativo = ia_prompts.montar_prompt(self.lead(status="contatado", ultimo_contato="2026-12-01"), "followup", "", "", hist)[1]["content"]
        self.assertIn("follow-up curto e natural", p_ativo)
        self.assertIn("Profissional: Oi, tudo bem?", p_ativo)
        p_frio = ia_prompts.montar_prompt(self.lead(status="sem interesse", ultimo_contato="2026-12-01"), "followup", "falar do print", "", hist)[1]["content"]
        self.assertIn("sem interesse", p_frio)
        self.assertIn("falar do print", p_frio)

        self.assertIn("js/hoje.js", ESTATICOS)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, "DB", Path(d) / "t.db"):
            con = db.conectar()
            con.execute("INSERT INTO leads (place_id, nome, segmento, tipo, telefone, destinatario, site_atual) "
                        "VALUES ('z1', 'Com Zap', 'barbearia', 'site_ruim', '(14) 99999-0001', '5514999990001', 'https://a.com')")
            con.execute("INSERT INTO leads (place_id, nome, segmento, tipo, telefone, destinatario, site_atual, site_decisao) "
                        "VALUES ('z2', 'Fixo', 'barbearia', 'site_ruim', '(14) 3333-4444', '', 'https://b.com', 'mandar')")
            con.commit()
            self.assertEqual([l["place_id"] for l in repositorio.filtrar_leads(con, {"com_whatsapp": "1"})], ["z1"])
            self.assertEqual([s["place_id"] for s in prospeccao.todos_sites_para_revisar(con, whatsapp)], ["z1"])
            con.close()

    def test_webhook_resposta_descadastro_e_followup_automatico(self):
        t0 = datetime(2026, 12, 1, 10, 0)
        t1 = datetime(2026, 12, 7, 10, 0)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, "DB", Path(d) / "t.db"):
            con = db.conectar()
            for i, pid in enumerate(("a", "b", "c", "d"), 1):
                tel = f"(14) 99999-000{i}"
                con.execute("INSERT INTO leads (place_id, nome, segmento, cidade, tipo, nota, avaliacoes, telefone, destinatario) "
                            "VALUES (?, ?, 'barbearia', 'Bauru', 'sem_site', 4.8, 80, ?, ?)",
                            (pid, f"Empresa {pid.upper()}", tel, whatsapp(tel)))
            con.commit()
            m_ret = prospeccao.criar_modelo(con, "Retorno 1", "retorno", "Oi {empresa}, conseguiu ver?")
            with mock.patch.object(relogio, "agora", return_value=t0):
                for i, pid in enumerate(("a", "b", "c", "d"), 1):
                    prospeccao.confirmar_envio(con, pid, "Primeira msg", f"init-000{i}")

            with self.assertRaises(ValueError):
                prospeccao.salvar_config(con, {"auto_followup_ativo": True})
            prospeccao.salvar_config(con, {"auto_followup_ativo": True, "auto_followup_modelo_id": m_ret,
                                           "auto_followup_max_toques": 2, "auto_followup_dias": 3})

            res = automacao.registrar_resposta(con, "551499990001@s.whatsapp.net", "Oi, quanto custa?",
                                               "wamid-1", normalizar=whatsapp, instante=t1)
            self.assertEqual((res["encontrado"], res["repetida"], res["status"], res["descadastro"]),
                             (True, False, "respondeu", False))
            dup = automacao.registrar_resposta(con, "551499990001@s.whatsapp.net", "Oi, quanto custa?",
                                               "wamid-1", normalizar=whatsapp, instante=t1)
            self.assertTrue(dup["repetida"])
            desc = automacao.registrar_resposta(con, "5514988887777@s.whatsapp.net", "Oi",
                                                "wamid-x", normalizar=whatsapp, instante=t1)
            self.assertFalse(desc["encontrado"])

            with mock.patch.object(relogio, "agora", return_value=t1):
                opt = automacao.registrar_resposta(con, "5514999990002", "Por favor, pare de mandar mensagens",
                                                   "wamid-2", normalizar=whatsapp, instante=t1)
            self.assertTrue(opt["descadastro"])
            self.assertEqual(con.execute("SELECT status, proximo_contato FROM leads WHERE place_id='b'").fetchone()[:],
                             ("sem interesse", ""))
            self.assertEqual(con.execute("SELECT contato FROM destinatarios WHERE telefone='5514999990002'").fetchone()[0], "negada")

            automacao.registrar_conexao(con, "open", t1)
            rsv = automacao.reservar(con, t1, random.Random(0))
            self.assertEqual(rsv["tipo"], "followup")
            self.assertEqual(rsv["telefone"], "5514999990003")
            self.assertIn("Empresa C", rsv["texto"])
            with mock.patch.object(relogio, "agora", return_value=t1):
                automacao.confirmar(con, rsv["item"]["id"], rsv["item"]["chave"], rsv["texto"], "evo-fu-1")
            self.assertEqual(prospeccao.contar_toques(con, "c"), 2)
            self.assertEqual(con.execute("SELECT proximo_contato FROM leads WHERE place_id='c'").fetchone()[0], "2026-12-14")

            with mock.patch.object(relogio, "agora", return_value=t1):
                automacao.registrar_resposta(con, "5514999990003", "Me tire da lista", "wamid-3",
                                             normalizar=whatsapp, instante=t1)
                automacao.registrar_resposta(con, "5514999990004", "STOP", "wamid-4",
                                             normalizar=whatsapp, instante=t1)
            self.assertFalse(prospeccao.ler_config(con)["auto_followup_ativo"])
            self.assertEqual(automacao.ler_estado(con, "auto_followup_pausa"), "descadastros")

            self.assertTrue(automacao.eh_descadastro("Pode me tirar da lista, por favor"))
            self.assertTrue(automacao.eh_descadastro("Pode remover meu número"))
            self.assertTrue(automacao.eh_descadastro("Para de me mandar mensagem"))
            self.assertFalse(automacao.eh_descadastro("Tô sem tempo agora"))
            self.assertTrue(automacao.eh_descadastro("Favor me remover da lista"))
            self.assertFalse(automacao.eh_descadastro("Agora não tenho interesse"))
            con.execute("INSERT INTO leads (place_id, nome, segmento, cidade, tipo, nota, avaliacoes, telefone, destinatario, status) "
                        "VALUES ('e', 'Empresa E', 'barbearia', 'Bauru', 'sem_site', 4.8, 80, '(14) 91000-0000', '5514910000000', 'contatado')")
            con.commit()
            res_91 = automacao.registrar_resposta(con, "551410000000@s.whatsapp.net", "Opa, agora tenho interesse!",
                                                  "wamid-91", normalizar=whatsapp, instante=t1)
            self.assertEqual((res_91["encontrado"], res_91["place_id"], res_91["status"], res_91["descadastro"]),
                             (True, "e", "respondeu", False))
            opt_91 = automacao.registrar_resposta(con, "551410000000@s.whatsapp.net", "Pode me tirar da lista, por favor",
                                                  "wamid-91-opt", normalizar=whatsapp, instante=t1)
            self.assertEqual((opt_91["descadastro"], opt_91["status"]), (True, "sem interesse"))
            self.assertEqual(con.execute("SELECT status, proximo_contato FROM leads WHERE place_id='e'").fetchone()[:],
                             ("sem interesse", ""))
            con.close()

    def test_minimo_nota_e_avaliacoes_busca_filtro_e_disparo(self):
        chamadas = []

        def google_falso(_chave, texto, token=None, *, min_rating=None):
            chamadas.append((texto, min_rating))
            return {"places": [
                {"id": "ok", "displayName": {"text": "Top"}, "rating": 4.6, "userRatingCount": 50,
                 "nationalPhoneNumber": "(14) 99999-1001", "businessStatus": "OPERATIONAL"},
                {"id": "nota45", "displayName": {"text": "Justo 4.5"}, "rating": 4.5, "userRatingCount": 120,
                 "nationalPhoneNumber": "(14) 99999-1002", "businessStatus": "OPERATIONAL"},
                {"id": "poucas", "displayName": {"text": "Poucas"}, "rating": 4.9, "userRatingCount": 49,
                 "nationalPhoneNumber": "(14) 99999-1003", "businessStatus": "OPERATIONAL"},
                {"id": "semnota", "displayName": {"text": "Sem Nota"}, "userRatingCount": 80,
                 "nationalPhoneNumber": "(14) 99999-1004", "businessStatus": "OPERATIONAL"},
            ]}

        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, "DB", Path(d) / "t.db"), \
                mock.patch.object(busca, "chamar_google", google_falso), \
                mock.patch.dict(os.environ, {"GOOGLE_MAPS_API_KEY": "x"}):
            busca.executar_busca(["barbearia"], "SP", ["Bauru"], nota_min=4.5, avaliacoes_min=50)
            self.assertEqual(chamadas, [("barbearia em Bauru - SP", 4.5)])
            con = db.conectar()
            self.assertEqual([r[0] for r in con.execute("SELECT place_id FROM leads")], ["ok"])
            self.assertIn("3 fora do mínimo", busca.progresso["mensagem"])

            for pid, nota, aval, tel in (
                ("b1", 4.5, 200, "5514999992001"),
                ("b2", 4.9, 49, "5514999992002"),
                ("b3", None, 100, "5514999992003"),
            ):
                con.execute(
                    "INSERT INTO leads (place_id, nome, segmento, cidade, tipo, nota, avaliacoes, telefone, destinatario) "
                    "VALUES (?, ?, 'barbearia', 'Bauru', 'sem_site', ?, ?, ?, ?)",
                    (pid, pid, nota, aval, tel, tel),
                )
            con.commit()
            self.assertEqual([l["place_id"] for l in repositorio.filtrar_leads(con, {"nota_alta": "1", "min_avaliacoes": "50"})], ["ok"])

            m = prospeccao.criar_modelo(con, "Abord", "abordagem", "Oi {empresa}")
            camp = prospeccao.criar_campanha(con, "Antiga", m, None, {}, 20, partial(repositorio.filtrar_leads, limite=None), modo="automatico")
            self.assertEqual(camp["entram"], 4)
            t = datetime(2026, 12, 7, 10, 0)
            automacao.registrar_conexao(con, "open", t)
            rsv = automacao.reservar(con, t, random.Random(0))
            self.assertEqual(rsv["telefone"], "5514999991001")
            estados = dict(con.execute("SELECT place_id, estado FROM fila WHERE place_id IN ('b1','b2','b3')"))
            self.assertEqual(estados, {"b1": "pendente", "b2": "pendente", "b3": "pendente"})

            prev = prospeccao.previa_campanha(con, {"nota_alta": 1, "min_avaliacoes": 50}, partial(repositorio.filtrar_leads, limite=None))
            self.assertEqual(prev["entram"], 0)
            con.close()

    def test_retorno_por_dia_3_5_7_15_30_e_sem_interesse(self):
        base = datetime(2026, 12, 1, 10, 0)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, "DB", Path(d) / "t.db"):
            con = db.conectar()
            with self.assertRaises(ValueError):
                prospeccao.criar_modelo(con, "Invalido", "retorno", "Oi", dias_retorno=0)
            with self.assertRaises(ValueError):
                prospeccao.criar_modelo(con, "Invalido2", "retorno", "Oi", dias_retorno=400)
            mid_temp = prospeccao.criar_modelo(con, "Temp", "retorno", "Oi", dias_retorno=7)
            prospeccao.editar_modelo(con, mid_temp, {"etapa": "abordagem"})
            self.assertIsNone(con.execute("SELECT dias_retorno FROM modelos WHERE id=?", (mid_temp,)).fetchone()[0])
            prospeccao.editar_modelo(con, mid_temp, {"arquivado": 1})

            for dia in (3, 5, 7, 15, 30):
                prospeccao.criar_modelo(con, f"Retorno {dia}d", "retorno", f"Msg de {dia} dias para {{empresa}}", dias_retorno=dia)

            cfg = prospeccao.salvar_config(con, {"auto_followup_ativo": True})
            self.assertTrue(cfg["auto_followup_ativo"])
            self.assertTrue(cfg["auto_followup_sem_interesse"])
            self.assertEqual(prospeccao.marcos_retorno(con), [3, 5, 7, 15, 30])

            con.execute(
                "INSERT INTO leads (place_id, nome, segmento, cidade, tipo, nota, avaliacoes, telefone, destinatario) "
                "VALUES ('p1', 'Barbearia Alpha', 'barbearia', 'Bauru', 'sem_site', 4.8, 90, '5514999993001', '5514999993001')"
            )
            con.commit()
            with mock.patch.object(relogio, "agora", return_value=base):
                r0 = prospeccao.confirmar_envio(con, "p1", "1a abordagem", "k-init-1")
            self.assertEqual(r0["proximo_contato"], "2026-12-04")

            prospeccao.salvar_config(con, {"auto_dias": "1-7"})

            def rodar_dia(offset, esperado_marco, esperado_prox):
                inst = base + timedelta(days=offset)
                automacao.registrar_conexao(con, "open", inst)
                rsv = automacao.reservar(con, inst, random.Random(0))
                if esperado_marco is None:
                    self.assertTrue(rsv.get("nada"), f"dia {offset} não devia disparar: {rsv}")
                    return
                self.assertEqual(rsv["tipo"], "followup")
                self.assertEqual(rsv["dias_retorno"], esperado_marco)
                self.assertIn(f"Msg de {esperado_marco} dias para Barbearia Alpha", rsv["texto"])
                with mock.patch.object(relogio, "agora", return_value=inst):
                    automacao.confirmar(con, rsv["item"]["id"], rsv["item"]["chave"], rsv["texto"], f"evo-d{offset}")
                prox = con.execute("SELECT proximo_contato FROM leads WHERE place_id='p1'").fetchone()[0]
                self.assertEqual(prox, esperado_prox)

            rodar_dia(2, None, None)
            rodar_dia(3, 3, "2026-12-06")
            rodar_dia(4, None, None)
            rodar_dia(5, 5, "2026-12-08")
            rodar_dia(7, 7, "2026-12-16")
            rodar_dia(15, 15, "2026-12-31")
            rodar_dia(30, 30, "")
            rodar_dia(40, None, None)

            for pid, tel, nota, aval, st, prox in (
                ("ct_vazio", "5514999994000", 4.8, 80, "contatado", ""),
                ("si_ok", "5514999994001", 4.7, 70, "sem interesse", "2026-12-04"),
                ("si_vazio", "5514999994002", 4.7, 70, "sem interesse", ""),
                ("si_neg", "5514999994003", 4.7, 70, "sem interesse", "2026-12-04"),
                ("si_baixo", "5514999994004", 4.9, 25, "sem interesse", "2026-12-04"),
            ):
                con.execute(
                    "INSERT INTO leads (place_id, nome, segmento, cidade, tipo, nota, avaliacoes, telefone, destinatario) "
                    "VALUES (?, ?, 'barbearia', 'Bauru', 'sem_site', ?, ?, ?, ?)",
                    (pid, pid, nota, aval, tel, tel),
                )
                with mock.patch.object(relogio, "agora", return_value=base):
                    prospeccao.confirmar_envio(con, pid, "Oi", f"k-{pid}")
                con.execute("UPDATE leads SET status=?, proximo_contato=? WHERE place_id=?", (st, prox, pid))
            con.execute(
                "INSERT INTO mensagens (place_id, quando, autor, texto, origem, situacao) "
                "VALUES ('si_ok', '2026-12-02 10:00:00', 'cliente', 'Agora não, obrigado', 'evolution', 'recebida')"
            )
            con.execute("UPDATE destinatarios SET contato='negada' WHERE telefone='5514999994003'")
            con.commit()

            automacao.gravar_estado(con, "proximo_envio_em", None)
            dia10 = base + timedelta(days=10)
            automacao.registrar_conexao(con, "open", dia10)
            self.assertEqual(prospeccao.ler_config(con)["auto_followup_sem_interesse_min_dias"], 30)
            self.assertTrue(automacao.reservar(con, dia10, random.Random(0)).get("nada"))

            prospeccao.salvar_config(con, {"auto_followup_sem_interesse_min_dias": 0})
            r_catch = automacao.reservar(con, dia10, random.Random(0))
            self.assertEqual((r_catch["telefone"], r_catch["dias_retorno"]), ("5514999994001", 7))
            with mock.patch.object(relogio, "agora", return_value=dia10):
                automacao.confirmar(con, r_catch["item"]["id"], r_catch["item"]["chave"], r_catch["texto"], "evo-si-1")
            self.assertTrue(automacao.reservar(con, dia10 + timedelta(minutes=30), random.Random(0)).get("nada"))

            prospeccao.salvar_config(con, {"auto_followup_sem_interesse_min_dias": 30})
            dia15 = base + timedelta(days=15)
            automacao.registrar_conexao(con, "open", dia15)
            self.assertTrue(automacao.reservar(con, dia15, random.Random(0)).get("nada"))
            dia30 = base + timedelta(days=30)
            automacao.registrar_conexao(con, "open", dia30)
            r_30 = automacao.reservar(con, dia30, random.Random(0))
            self.assertEqual((r_30["telefone"], r_30["dias_retorno"]), ("5514999994001", 30))

            prospeccao.salvar_config(con, {"auto_followup_sem_interesse": False})
            automacao.gravar_estado(con, "proximo_envio_em", None)
            con.execute("DELETE FROM fila WHERE place_id='si_ok'")
            con.commit()
            self.assertTrue(automacao.reservar(con, dia30, random.Random(0)).get("nada"))
            con.close()

    def test_filtro_nota_alta(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, "DB", Path(d) / "t.db"):
            con = db.conectar()
            for pid, nota in (("a", 4.6), ("b", 4.5), ("c", None)):
                con.execute("INSERT INTO leads (place_id, nome, nota) VALUES (?,?,?)", (pid, pid, nota))
            self.assertEqual([l["place_id"] for l in repositorio.filtrar_leads(con, {"nota_alta": "1"})], ["a"])
            self.assertEqual(len(repositorio.filtrar_leads(con, {})), 3)
            con.close()

    def test_montar_prompt(self):
        m = ia_prompts.montar_prompt(self.lead(observacao="dono se chama Zé"), "resposta", "quanto custa?")
        self.assertEqual(m[0]["role"], "system")
        self.assertIn("Barbearia X", m[1]["content"])
        self.assertIn("quanto custa?", m[1]["content"])
        self.assertIn("dono se chama Zé", m[1]["content"])
        self.assertIn("Perfil do profissional: não informado", m[1]["content"])
        self.assertIn("Perfil do profissional: Sou o Lucas", ia_prompts.montar_prompt(self.lead(), "mensagem", "", " Sou o Lucas ")[1]["content"])
        self.assertIn("Texto do site:\nolá", ia_prompts.montar_prompt(self.lead(tipo="site_ruim"), "analise", "olá")[1]["content"])
        self.assertIn("três versões", ia_prompts.montar_prompt(self.lead(), "mensagem")[1]["content"])
        self.assertNotIn("três versões", ia_prompts.montar_prompt(self.lead(tipo="site_ruim"), "analise", "olá")[1]["content"])

    def test_prompt_com_site_exemplo(self):
        pedir = lambda acao, **kw: ia_prompts.montar_prompt(self.lead(), acao, "quanto custa?", **kw)[1]["content"]
        self.assertNotIn("JÁ MONTOU", pedir("mensagem"))
        self.assertIn("Não diga que o rascunho já existe", pedir("mensagem"))
        com_link = pedir("mensagem", site_exemplo="https://ex.com/x")
        self.assertIn("Link: https://ex.com/x", com_link)
        self.assertIn("envie o link", com_link)
        self.assertIn("pergunte se pode mandar o print", pedir("mensagem", site_exemplo=""))
        self.assertIn("JÁ MONTOU", pedir("resposta", site_exemplo=""))
        self.assertNotIn("JÁ MONTOU", pedir("analise", site_exemplo="https://ex.com/x"))

    def test_historico_versoes_e_backup(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, "DB", Path(d) / "t.db"):
            con = db.conectar()
            for i, pid in enumerate("abc", 1):
                con.execute("INSERT INTO leads (place_id, nome, status, destinatario) VALUES (?, ?, 'novo', ?)",
                            (pid, pid.upper(), f"551499999000{i}"))
            con.commit()
            eu = lambda t, v="": {"autor": "eu", "texto": t, "versao": v}
            repositorio.atualizar_lead(con, "a", {"contatou": True, "mensagens": [eu("Olá A", "Curta e direta")]})
            repositorio.atualizar_lead(con, "a", {"mensagens": [eu("Olá A", "Curta e direta")]})
            repositorio.atualizar_lead(con, "b", {"mensagens": [eu("Olá B", "Curta e direta")]})
            self.assertEqual(repositorio.resultado_versoes(con), {})
            prospeccao.confirmar_envio(con, "a", "Olá A", "chave-01", versao="Curta e direta")
            prospeccao.confirmar_envio(con, "b", "Olá B", "chave-02", versao="Curta e direta")
            repositorio.atualizar_lead(con, "a", {"mensagens": [{"autor": "cliente", "texto": "quanto custa?"}, eu("R$ 600", "Resposta"),
                                                                {"autor": "robô", "texto": "x"}, "lixo", eu("  ")]})
            repositorio.atualizar_lead(con, "c", {"mensagens": [{"autor": "cliente", "texto": "oi"}]})
            historico = repositorio.mensagens_do_lead(con, "a")
            self.assertEqual([(m["texto"], m["origem"], m["situacao"]) for m in historico],
                             [("Olá A", "assistente", "nao_confirmada"), ("Olá A", "assistente", "enviada"),
                              ("quanto custa?", "cliente", "recebida"), ("R$ 600", "assistente", "nao_confirmada")])
            self.assertEqual(repositorio.resultado_versoes(con), {"Curta e direta": {"enviadas": 2, "respostas": 1, "interessados": 0}})
            repositorio.atualizar_lead(con, "b", {"status": "negociando"})
            self.assertEqual(repositorio.resumo(con)["versoes"]["Curta e direta"],
                             {"enviadas": 2, "respostas": 2, "interessados": 1})
            repositorio.atualizar_lead(con, "b", {"status": "arquivado"})
            self.assertEqual(repositorio.resumo(con)["versoes"]["Curta e direta"]["interessados"], 1)
            montar = ia_prompts.montar_prompt(self.lead(), "resposta", "e o prazo?", "", repositorio.mensagens_do_lead(con, "a"))
            self.assertIn("Cliente: quanto custa?\nProfissional: R$ 600", montar[1]["content"])
            self.assertNotIn("Conversa até agora", ia_prompts.montar_prompt(self.lead(), "mensagem", "", "", [eu("x")])[1]["content"])
            con.close()

            pasta = Path(d) / "backups"
            pasta.mkdir()
            for dia in ("2026-01-01", "2026-01-02", "2026-01-03"):
                (pasta / f"leads.db.{dia}").write_text("velho")
            db.fazer_backup(manter=2)
            db.fazer_backup(manter=2)
            arquivos = sorted(f.name for f in pasta.iterdir())
            self.assertEqual(len(arquivos), 2)
            self.assertEqual(arquivos[0], "leads.db.2026-01-03")
            copia = sqlite3.connect(pasta / arquivos[1])
            self.assertEqual(copia.execute("SELECT COUNT(*) FROM mensagens").fetchone()[0], 7)
            copia.close()

    def test_servidor_bloqueia_outros_sites_e_mostra_exemplo(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, "DB", Path(d) / "t.db"):
            con = db.conectar()
            con.execute("INSERT INTO leads (place_id, nome, segmento, cidade, uf, telefone, nota, avaliacoes, endereco) "
                        "VALUES ('p1', 'Studio <b>Ana</b>', 'manicure', 'Bauru', 'SP', '(14) 99999-0000', 4.7, 32, 'Rua A, 1')")
            con.commit()
            con.close()
            srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            porta = srv.server_port

            def pedir(metodo, caminho, corpo=None, **cab):
                c = http.client.HTTPConnection("127.0.0.1", porta, timeout=5)
                c.request(metodo, caminho, body=corpo, headers={"Host": f"127.0.0.1:{porta}"} | cab)
                r = c.getresponse()
                dados = r.read().decode()
                c.close()
                return r.status, dados

            try:
                corpo = json.dumps({"status": "vendido", "venda": {"valor_site": 100000}})
                self.assertEqual(pedir("POST", "/api/leads/p1", corpo, Origin="https://site-malicioso.com")[0], 403)
                self.assertEqual(pedir("POST", "/api/leads/p1", corpo, Origin="null")[0], 403)
                self.assertEqual(pedir("GET", "/api/leads", Host="malicioso.com")[0], 403)
                self.assertEqual(pedir("POST", "/api/leads/p1", corpo, Origin=f"http://localhost:{porta}")[0], 200)
                status, leads = pedir("GET", "/api/leads")
                self.assertEqual(json.loads(leads)[0]["status"], "vendido")
                status, pagina = pedir("GET", "/exemplo/p1")
                self.assertEqual(status, 200)
                self.assertIn("Studio &lt;b&gt;Ana&lt;/b&gt;", pagina)
                self.assertNotIn("<b>Ana</b>", pagina)
                self.assertIn("https://wa.me/5514999990000", pagina)
                self.assertIn("4,7 no Google", pagina)
                self.assertIn("Agende pelo WhatsApp", pagina)
                self.assertEqual(pedir("GET", "/exemplo/nao-existe")[0], 404)
                status, previsao = pedir("GET", "/api/leads/p1/followup")
                self.assertEqual((status, json.loads(previsao)["motivo"]), (200, "vendido"))
                self.assertEqual(pedir("GET", "/api/leads/nao-existe/followup")[0], 404)
                status, painel = pedir("GET", "/api/followups")
                self.assertEqual(status, 200)
                self.assertEqual({k: json.loads(painel)[k] for k in ("proximos", "atencao", "ativo")},
                                 {"proximos": [], "atencao": [], "ativo": False})

                resposta = ('```json\n{"chamada": "Unhas <script>x</script> lindas", "cartoes": ['
                            '{"titulo": "Marque fácil", "texto": "Chame no WhatsApp."}, {"titulo": "B", "texto": "b"}, '
                            '{"titulo": "C", "texto": "c"}]}\n```')
                with mock.patch.object(ia_cliente, "perguntar_ia", lambda m: resposta), \
                        mock.patch.dict(os.environ, {"RIVER_API_KEY": "x"}):
                    status, d = pedir("POST", "/api/ia", json.dumps({"place_id": "p1", "acao": "exemplo"}))
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(d)["exemplo"]["cartoes"][0]["titulo"], "Marque fácil")
                pagina = pedir("GET", "/exemplo/p1")[1]
                self.assertIn("Unhas &lt;script&gt;x&lt;/script&gt; lindas", pagina)
                self.assertIn("<b>Marque fácil</b>Chame no WhatsApp.", pagina)
                self.assertNotIn("Agende pelo WhatsApp", pagina)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_textos_exemplo(self):
        bom = '{"chamada": "' + "x" * 300 + '", "cartoes": [{"titulo": "a", "texto": "b"}, {"titulo": "c", "texto": "d"}, ' \
              '{"titulo": "e", "texto": "f"}, {"titulo": "g", "texto": "h"}]}'
        d = ia_cliente.textos_exemplo("Aqui está:\n" + bom)
        self.assertEqual(len(d["chamada"]), 120)
        self.assertEqual(len(d["cartoes"]), 3)
        for ruim in ("sem json", '{"chamada": "oi", "cartoes": []}', '{"chamada": "", "cartoes": "abc"}', "[1, 2]"):
            with self.assertRaises(ValueError):
                ia_cliente.textos_exemplo(ruim)

    def test_separar_versoes(self):
        self.assertEqual(
            ia_cliente.separar_versoes("Versão 1 - natural\nOlá A\n---\nOlá B\n\n---\n**Opção 3:**\nOlá C"),
            ["Olá A", "Olá B", "Olá C"],
        )
        self.assertEqual(ia_cliente.separar_versoes("só uma"), ["só uma"])

    def test_perguntar_ia(self):
        recebido = {}

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                recebido["auth"] = self.headers["Authorization"]
                recebido["corpo"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                resp = json.dumps({"choices": [{"message": {"content": "<think>pensando</think>\nOlá, tudo bem?"}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)

            def log_message(self, *a):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with mock.patch.object(ia_cliente, "IA_URL", f"http://127.0.0.1:{srv.server_port}/v1/chat/completions"), \
                    mock.patch.dict(os.environ, {"RIVER_API_KEY": "chave-teste"}):
                self.assertEqual(ia_cliente.perguntar_ia([{"role": "user", "content": "oi"}]), "Olá, tudo bem?")
            self.assertEqual(recebido["auth"], "Bearer chave-teste")
            self.assertEqual(recebido["corpo"]["model"], ia_cliente.IA_MODELO)
        finally:
            srv.shutdown()
            srv.server_close()


class TesteAutomacaoHTTP(BancoCampanhas):
    TOKEN = "token-de-teste-para-o-leadflow-001"

    def setUp(self):
        super().setUp()
        self.agora = datetime(2026, 12, 7, 10)
        patch_relogio = mock.patch.object(relogio, "agora", side_effect=lambda: self.agora)
        patch_relogio.start()
        self.addCleanup(patch_relogio.stop)
        ambiente = mock.patch.dict(os.environ, {"LEADFLOW_AUTO_HOST": "127.0.0.1", "LEADFLOW_AUTO_PORTA": "0"})
        ambiente.start()
        self.addCleanup(ambiente.stop)
        os.environ.pop("LEADFLOW_TOKEN", None)

    def servidor_auto(self):
        with mock.patch.dict(os.environ, {"LEADFLOW_TOKEN": self.TOKEN}):
            servidor = iniciar_servidor_auto()
        self.assertIsNotNone(servidor)
        self.addCleanup(servidor.server_close)
        self.addCleanup(servidor.shutdown)
        return servidor.server_port

    def servidor_navegador(self):
        servidor = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=servidor.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(servidor.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(servidor.shutdown)
        return servidor.server_port

    def pedir(self, porta, metodo, caminho, dados=None, **cabecalhos):
        corpo = dados if isinstance(dados, bytes) else json.dumps(dados).encode("utf-8") if dados is not None else None
        with closing(http.client.HTTPConnection("127.0.0.1", porta, timeout=5)) as cliente:
            cliente.request(metodo, caminho, body=corpo, headers=cabecalhos)
            resposta = cliente.getresponse()
            return resposta.status, json.loads(resposta.read())

    def auto(self, porta, rota, dados=None):
        return self.pedir(porta, "POST", "/api/auto/" + rota, dados, **{"X-LeadFlow-Token": self.TOKEN})

    def campanha_auto(self):
        return prospeccao.criar_campanha(
            self.con, "Auto", self.modelo, None, {}, 30, repositorio.filtrar_leads, modo="automatico"
        )["id"]

    def test_auto_sem_token_401_e_token_errado_401(self):
        porta = self.servidor_auto()
        for cabecalhos in ({}, {"X-LeadFlow-Token": "inválido"}):
            with self.subTest(cabecalhos=cabecalhos):
                status, dados = self.pedir(porta, "POST", "/api/auto/reservar", **cabecalhos)
                self.assertEqual((status, dados["codigo"]), (401, "token"))
                self.assertEqual(set(dados), {"erro", "codigo"})

    def test_auto_nao_existe_sem_variavel(self):
        self.assertIsNone(iniciar_servidor_auto())
        with mock.patch.dict("os.environ", {"LEADFLOW_TOKEN": "curto"}), mock.patch("builtins.print") as saida:
            self.assertIsNone(iniciar_servidor_auto())
        self.assertIn("32", str(saida.call_args.args[0]))

    def test_auto_nao_responde_na_porta_do_navegador(self):
        navegador, auto = self.servidor_navegador(), self.servidor_auto()
        self.assertEqual(self.auto(navegador, "reservar")[0], 404)
        for metodo, rota in (("GET", "/api/auto/reservar"), ("GET", "/api/leads"), ("POST", "/api/auto/mensagem"),
                             ("POST", "/api/config"), ("OPTIONS", "/api/auto/conexao")):
            with self.subTest(metodo=metodo, rota=rota):
                status, dados = self.pedir(auto, metodo, rota, **{"X-LeadFlow-Token": self.TOKEN})
                self.assertEqual((status, dados["codigo"]), (404, "nao_encontrado"))

    def test_descadastro_identificado_no_painel_de_leads(self):
        telefone = self.lead("a", 1)
        navegador, auto = self.servidor_navegador(), self.servidor_auto()
        self.assertEqual(self.auto(auto, "resposta", {"telefone": telefone, "texto": "Pare"})[0], 200)
        status, leads = self.pedir(navegador, "GET", "/api/leads")
        self.assertEqual(status, 200)
        self.assertTrue(leads[0]["descadastrado"])

    def test_descartar_lead_tira_da_lista_e_da_fila_e_pode_voltar(self):
        self.lead("a", 1)
        navegador = self.servidor_navegador()
        self.assertEqual(self.pedir(navegador, "POST", "/api/leads/a", {"proximo_contato": "2026-12-09"})[0], 200)
        self.assertEqual(self.pedir(navegador, "POST", "/api/leads/a", {"status": "descartado"})[0], 200)
        self.assertEqual(self.pedir(navegador, "GET", "/api/leads")[1], [])
        self.assertEqual(self.pedir(navegador, "GET", "/api/leads?status=descartado")[1][0]["proximo_contato"], "")
        resumo = self.pedir(navegador, "GET", "/api/resumo")[1]
        self.assertEqual((resumo["total"], resumo["hoje"], resumo["status"]), (0, 0, {"descartado": 1}))
        with closing(db.conectar()) as con:
            self.assertEqual(prospeccao.fila.motivo_bloqueio(con, "a"), "status")
        self.assertEqual(self.pedir(navegador, "POST", "/api/leads/a", {"status": "novo"})[0], 200)
        self.assertEqual(len(self.pedir(navegador, "GET", "/api/leads")[1]), 1)

    def test_arquivar_todos_zera_a_lista_sem_liberar_quem_ja_foi_abordado(self):
        abordado, novo = self.lead("a", 1), self.lead("b", 2)
        self.lead("v", 3)
        navegador, auto = self.servidor_navegador(), self.servidor_auto()
        self.assertEqual(self.pedir(navegador, "POST", "/api/leads/a/enviado",
                                    {"chave": "chave-abordagem", "texto": "Oi"})[0], 200)
        with closing(db.conectar()) as con, con:
            con.execute("UPDATE leads SET status='vendido' WHERE place_id='v'")
            con.execute("INSERT INTO buscas VALUES ('dentista','Campinas','SP','2026-12-09',2)")
            modelo = con.execute("INSERT INTO modelos (nome,etapa,texto,criado_em,atualizado_em) "
                                 "VALUES ('M','abordagem','Oi','x','x')").lastrowid
            campanha = con.execute("INSERT INTO campanhas (nome,modelo_id,estado,criada_em,atualizada_em) "
                                   "VALUES ('C',?,'pausada','x','x')", (modelo,)).lastrowid
            con.execute("INSERT INTO fila (campanha_id,place_id,destinatario,ordem,estado) VALUES (?,'b',?,1,'aberto')",
                        (campanha, novo))
        status, erro = self.pedir(navegador, "POST", "/api/arquivar-leads", {})
        self.assertEqual((status, erro["codigo"]), (409, "item_aberto"))
        with closing(db.conectar()) as con, con:
            con.execute("UPDATE fila SET estado='pendente'")
        self.assertEqual(self.pedir(navegador, "POST", "/api/arquivar-leads", {}), (200, {"ok": True, "arquivados": 2}))
        self.assertEqual([l["place_id"] for l in self.pedir(navegador, "GET", "/api/leads")[1]], ["v"])
        self.assertEqual(len(self.pedir(navegador, "GET", "/api/leads?status=arquivado")[1]), 2)
        resumo = self.pedir(navegador, "GET", "/api/resumo")[1]
        self.assertEqual((resumo["total"], resumo["hoje"], resumo["status"]), (1, 0, {"vendido": 1, "arquivado": 2}))
        with closing(db.conectar()) as con:
            self.assertEqual(con.execute("SELECT estado FROM campanhas").fetchone()[0], "encerrada")
            self.assertEqual(con.execute("SELECT estado FROM fila").fetchone()[0], "bloqueado")
            self.assertEqual(con.execute("SELECT COUNT(*) FROM buscas").fetchone()[0], 0)
        # busca nova: só quem nunca foi abordado volta
        resposta = {"places": [{"id": "a"}, {"id": "b"}]}
        anterior = busca.progresso.copy()
        self.addCleanup(busca.progresso.update, anterior)
        with mock.patch.object(busca, "chamar_google", return_value=resposta), \
                mock.patch.object(config, "chave", return_value="teste"):
            busca.executar_busca(["dentista"], "SP", ["Campinas"])
        with closing(db.conectar()) as con:
            self.assertEqual(dict(con.execute("SELECT place_id, status FROM leads").fetchall()),
                             {"a": "arquivado", "b": "novo", "v": "vendido"})
            self.assertEqual(prospeccao.fila.motivo_bloqueio(con, "a"), "ja_abordado")
            self.assertIsNone(prospeccao.fila.motivo_bloqueio(con, "b"))
        # cliente arquivado que escreve volta para a lista
        self.assertEqual(self.auto(auto, "resposta", {"telefone": abordado, "texto": "Oi, ainda faz site?"})[0], 200)
        self.assertEqual([l["place_id"] for l in self.pedir(navegador, "GET", "/api/leads?status=respondeu")[1]], ["a"])

    def test_followup_contextual_pelas_rotas_http(self):
        telefone = self.lead("a", 1)
        navegador, auto = self.servidor_navegador(), self.servidor_auto()
        self.assertEqual(self.pedir(navegador, "POST", "/api/modelos", {
            "nome": "Depois da prévia", "etapa": "retorno", "texto": "Chegou a ver o vídeo?",
            "contexto_retorno": "previa",
        })[0], 200)
        self.assertEqual(self.pedir(navegador, "POST", "/api/config", {"auto_followup_ativo": True})[0], 200)
        self.assertEqual(self.auto(auto, "conexao", {"estado": "open"})[0], 200)
        marcar = {"chave": "chave-previa", "etapa": "previa_enviada"}
        for _ in range(2):
            self.assertEqual(self.pedir(navegador, "POST", "/api/leads/a/enviado", marcar),
                             (200, {"ok": True, "proximo_contato": "2026-12-10"}))
        status, historico = self.pedir(navegador, "GET", "/api/leads/a/mensagens")
        self.assertEqual((status, len(historico), historico[0]["etapa"]), (200, 1, "previa_enviada"))
        self.agora += timedelta(days=3)
        self.assertTrue(self.auto(auto, "reservar", {})[1]["nada"])
        status, reserva = self.auto(auto, "reservar", {"followup_contextual": True})
        self.assertEqual((status, reserva["telefone"], reserva["contexto_retorno"]), (200, telefone, "previa"))
        credencial = {"item_id": reserva["item"]["id"], "chave": reserva["item"]["chave"]}
        dados_confirmacao = credencial | {"texto": reserva["texto"], "id_externo": "mensagem-previa"}
        self.assertEqual(self.auto(auto, "confirmar", dados_confirmacao)[0], 409)
        self.assertEqual(self.auto(auto, "reservar", credencial), (200, {"enviar": True}))
        self.assertEqual(self.auto(auto, "confirmar", dados_confirmacao), (200, {"ok": True}))
        self.agora += timedelta(days=4)
        self.assertTrue(self.auto(auto, "reservar", {"followup_contextual": True})[1]["nada"])

    def test_auto_fluxo_completo(self):
        telefone = self.lead("a", 1)
        campanha = self.campanha_auto()
        porta = self.servidor_auto()
        status, conexao = self.pedir(porta, "POST", "/api/auto/conexao", {"estado": "open"},
                                     Host="host.docker.internal:8001", **{"X-LeadFlow-Token": self.TOKEN})
        self.assertEqual((status, conexao), (200, {"ok": True, "pausou": [], "avisar": False}))
        status, reserva = self.auto(porta, "reservar")
        self.assertEqual(status, 200)
        self.assertEqual(set(reserva), {"item", "telefone", "texto", "campanha_id"})
        self.assertEqual(set(reserva["item"]), {"id", "chave"})
        self.assertEqual((reserva["telefone"], reserva["campanha_id"]), (telefone, campanha))
        envio = {"item_id": reserva["item"]["id"], "chave": reserva["item"]["chave"],
                 "texto": reserva["texto"], "id_externo": "evolution-1"}
        for _ in range(2):
            self.assertEqual(self.auto(porta, "confirmar", envio), (200, {"ok": True}))
        self.assertEqual(self.con.execute("SELECT status FROM leads WHERE place_id='a'").fetchone()[0], "contatado")
        self.assertEqual([tuple(row) for row in self.con.execute("SELECT canal, id_externo FROM mensagens")],
                         [("evolution", "evolution-1")])

    def test_auto_fluxo_de_voz_pelas_rotas_http(self):
        arquivo = "oferta.ogg"
        pasta = Path(self.enterContext(TemporaryDirectory()))
        (pasta / arquivo).write_bytes(b"OggS")
        self.enterContext(mock.patch.object(audios, "PASTA_AUDIOS", pasta))
        navegador, auto = self.servidor_navegador(), self.servidor_auto()
        telefone = self.lead("a", 1)
        campanha = self.campanha_auto()
        self.assertEqual(self.pedir(navegador, "POST", "/api/audios", {"nome": "Fora", "arquivo": "../a.ogg"})[0], 400)
        status, audio = self.pedir(navegador, "POST", "/api/audios", {"nome": "Oferta", "arquivo": arquivo})
        self.assertEqual(status, 200)
        self.assertEqual(self.pedir(navegador, "POST", f"/api/campanhas/{campanha}", {"audio_id": audio["id"]})[0], 200)
        self.auto(auto, "conexao", {"estado": "open"})
        _, pedido = self.auto(auto, "reservar")
        self.assertNotIn("Posso enviar um áudio?", pedido["texto"])
        self.assertEqual(self.auto(auto, "confirmar", {
            "item_id": pedido["item"]["id"], "chave": pedido["item"]["chave"],
            "texto": pedido["texto"], "id_externo": "pedido-1",
        })[0], 200)
        self.assertEqual(self.auto(auto, "resposta", {
            "telefone": telefone, "texto": "Oi, quem é?", "id_externo": "aceite-1",
        })[0], 200)
        self.agora += timedelta(minutes=8)
        _, reserva = self.auto(auto, "reservar")
        dados = {"item_id": reserva["item"]["id"], "chave": reserva["item"]["chave"]}
        confirmacao = dados | {"id_externo": "audio-1"}
        self.assertEqual(self.auto(auto, "confirmar", confirmacao)[0], 409)
        self.assertEqual(self.pedir(auto, "POST", "/api/auto/preparar-audio", dados)[0], 401)
        self.assertEqual(self.auto(auto, "preparar-audio", dados), (200, {"audio": "T2dnUw=="}))
        self.assertEqual(self.auto(auto, "confirmar", confirmacao), (200, {"ok": True}))
        self.assertEqual(tuple(self.con.execute(
            "SELECT etapa, audio_id FROM mensagens WHERE id_externo='audio-1'"
        ).fetchone()), ("pos_audio", audio["id"]))

    def test_upload_lista_audios_ativos_e_permite_vincular_campanha(self):
        pasta = Path(self.enterContext(TemporaryDirectory())) / "audios"
        self.enterContext(mock.patch.object(audios, "PASTA_AUDIOS", pasta))
        navegador = self.servidor_navegador()
        self.assertEqual(self.pedir(navegador, "GET", "/api/audios"), (200, []))
        caminho = "/api/audios?" + urlencode({"arquivo": "Apresentação.OGG"})
        cabecalhos = {"Content-Type": "application/octet-stream"}
        conteudo = b"OggS" + b"\x00" * LIMITE_JSON
        status, audio = self.pedir(navegador, "POST", caminho, conteudo, **cabecalhos)
        self.assertEqual(status, 200)
        self.assertEqual(audio["nome"], "Apresentação")
        self.assertEqual(self.pedir(navegador, "GET", "/api/audios"), (200, [audio]))
        arquivos = list(pasta.iterdir())
        self.assertEqual(len(arquivos), 1)
        self.assertEqual(arquivos[0].suffix, ".ogg")
        self.assertEqual(arquivos[0].read_bytes(), conteudo)
        with self.con:
            self.con.execute("UPDATE audios SET arquivado=1 WHERE id=?", (audio["id"],))
        self.assertEqual(self.pedir(navegador, "GET", "/api/audios"), (200, []))
        status, outro = self.pedir(navegador, "POST", caminho, b"OggS novo", **cabecalhos)
        self.assertEqual(status, 200)
        self.assertNotEqual(audio["id"], outro["id"])
        self.assertEqual(arquivos[0].read_bytes(), conteudo)
        self.lead("a", 1)
        status, campanha = self.pedir(navegador, "POST", "/api/campanhas", {
            "nome": "Com voz", "modo": "automatico", "modelo_id": self.modelo, "limite_diario": 30,
            "audio_id": outro["id"],
        })
        self.assertEqual(status, 200)
        _, lista = self.pedir(navegador, "GET", "/api/campanhas")
        self.assertEqual(lista[0]["audio_id"], outro["id"])
        self.assertEqual(self.pedir(navegador, "POST", f'/api/campanhas/{campanha["id"]}', {"audio_id": None})[0], 200)
        _, lista = self.pedir(navegador, "GET", "/api/campanhas")
        self.assertIsNone(lista[0]["audio_id"])

    def test_upload_rejeita_arquivo_vazio_formato_invalido_e_limite(self):
        pasta = Path(self.enterContext(TemporaryDirectory())) / "audios"
        self.enterContext(mock.patch.object(audios, "PASTA_AUDIOS", pasta))
        self.enterContext(mock.patch.object(audios, "LIMITE_AUDIO", 8))
        navegador = self.servidor_navegador()
        for arquivo, corpo, esperado in (
            ("voz.wav", b"", 400), ("voz.exe", b"teste", 400), ("..%2Fvoz.ogg", b"OggS", 400),
            ("voz.ogg", b"texto", 400), ("voz.m4a", b"123456789", 413),
        ):
            with self.subTest(arquivo=arquivo, status=esperado):
                status, _ = self.pedir(navegador, "POST", "/api/audios?arquivo=" + arquivo, corpo,
                                       **{"Content-Type": "application/octet-stream"})
                self.assertEqual(status, esperado)
        self.assertEqual(self.pedir(navegador, "GET", "/api/audios"), (200, []))
        self.assertFalse(pasta.exists())

    def test_audio_player_renomear_arquivar_e_no_cache(self):
        pasta = Path(self.enterContext(TemporaryDirectory())) / "audios"
        self.enterContext(mock.patch.object(audios, "PASTA_AUDIOS", pasta))
        navegador = self.servidor_navegador()
        conteudo = b"OggS-audio-teste"
        status, audio = self.pedir(navegador, "POST", "/api/audios?arquivo=oferta.ogg", conteudo,
                                   **{"Content-Type": "application/octet-stream"})
        self.assertEqual(status, 200)
        self.assertEqual(audio["formato"], "ogg")
        self.assertEqual(audio["bytes"], len(conteudo))
        with closing(http.client.HTTPConnection("127.0.0.1", navegador, timeout=5)) as c:
            c.request("GET", f'/api/audios/{audio["id"]}/arquivo')
            r = c.getresponse()
            self.assertEqual(r.status, 200)
            self.assertEqual(r.getheader("Content-Type"), "audio/ogg")
            self.assertEqual(r.read(), conteudo)
            c.request("GET", "/static/js/prospeccao/campanhas.js")
            js = c.getresponse()
            self.assertEqual(js.status, 200)
            self.assertEqual(js.getheader("Cache-Control"), "no-store")
            js.read()
        self.assertEqual(self.pedir(navegador, "POST", f'/api/audios/{audio["id"]}', {"nome": "Pitch novo"})[0], 200)
        self.assertEqual(self.pedir(navegador, "POST", f'/api/audios/{audio["id"]}', {"nome": "   "})[0], 400)
        self.assertEqual(self.pedir(navegador, "POST", f'/api/audios/{audio["id"]}', {"arquivado": True})[0], 200)
        self.assertEqual(self.pedir(navegador, "GET", "/api/audios"), (200, []))
        status, arqs = self.pedir(navegador, "GET", "/api/audios?arquivados=1")
        self.assertEqual(status, 200)
        self.assertEqual([a["nome"] for a in arqs], ["Pitch novo"])
        self.assertEqual(self.pedir(navegador, "POST", "/api/audios/99999", {"nome": "Nada"})[0], 404)
        self.assertEqual(self.pedir(navegador, "GET", "/api/audios/99999/arquivo")[0], 404)

    def test_auto_falhou_e_conexao_validam_entrada(self):
        self.lead("a", 1)
        self.campanha_auto()
        porta = self.servidor_auto()
        self.assertEqual(self.auto(porta, "conexao", {"estado": "incorreto"})[0], 400)
        self.auto(porta, "conexao", {"estado": "open"})
        _, reserva = self.auto(porta, "reservar")
        falha = {"item_id": reserva["item"]["id"], "chave": reserva["item"]["chave"], "motivo": "incorreto"}
        self.assertEqual(self.auto(porta, "falhou", falha)[0], 400)
        falha["motivo"] = "sem_whatsapp"
        for item_id in (True, "1", 2**63):
            with self.subTest(item_id=item_id):
                self.assertEqual(self.auto(porta, "falhou", falha | {"item_id": item_id})[0], 400)
        self.assertEqual(self.auto(porta, "falhou", falha), (200, {"ok": True}))

    def test_auto_preserva_contrato_ao_conectar_e_pausar(self):
        campanha = self.campanha_auto()
        porta = self.servidor_auto()
        self.auto(porta, "conexao", {"estado": "connecting"})
        self.assertEqual(self.auto(porta, "reservar"), (200, {"nada": True, "motivo": "desconectado"}))
        self.assertEqual(self.auto(porta, "conexao", {"estado": "close"}),
                         (200, {"ok": True, "pausou": [campanha], "avisar": True}))

    def test_auto_falha_tardia_mantem_item_incerto(self):
        self.lead("a", 1)
        self.campanha_auto()
        porta = self.servidor_auto()
        self.auto(porta, "conexao", {"estado": "open"})
        _, reserva = self.auto(porta, "reservar")
        self.agora += timedelta(minutes=11)
        falha = {"item_id": reserva["item"]["id"], "chave": reserva["item"]["chave"], "motivo": "erro_envio"}
        self.assertEqual(self.auto(porta, "falhou", falha)[0], 409)
        self.assertEqual(self.con.execute("SELECT estado FROM fila").fetchone()[0], "incerto")
        self.assertEqual(self.auto(porta, "reservar"), (200, {"nada": True, "motivo": "vazia"}))

    def test_rotas_iniciar_pausar_e_incerto(self):
        self.lead("a", 1)
        campanha = self.campanha_auto()
        navegador, auto = self.servidor_navegador(), self.servidor_auto()
        caminho = f"/api/campanhas/{campanha}"
        status, dados = self.pedir(navegador, "POST", caminho + "/iniciar")
        self.assertEqual((status, dados["codigo"]), (409, "desconectado"))
        self.auto(auto, "conexao", {"estado": "open"})
        self.assertEqual(self.pedir(navegador, "POST", caminho + "/iniciar"), (200, {"ok": True}))
        _, reserva = self.auto(auto, "reservar")
        self.assertEqual(self.pedir(navegador, "POST", caminho + "/pausar", Origin="https://outro.exemplo")[0], 403)
        self.assertEqual(self.pedir(navegador, "POST", caminho + "/pausar"), (200, {"ok": True}))
        self.agora += timedelta(minutes=11)
        status, estado = self.pedir(navegador, "GET", "/api/automacao")
        self.assertEqual(status, 200)
        self.assertEqual((estado["hoje"], estado["incertos"][0]["item_id"]), (1, reserva["item"]["id"]))
        item = f"/api/fila/{reserva['item']['id']}/incerto"
        self.assertEqual(self.pedir(navegador, "POST", item, {"saiu": "sim"})[0], 400)
        self.assertEqual(self.pedir(navegador, "POST", item, {"saiu": True}), (200, {"ok": True}))
        self.assertEqual(self.pedir(navegador, "GET", "/api/automacao")[1]["incertos"], [])
        envio = {"item_id": reserva["item"]["id"], "chave": reserva["item"]["chave"],
                 "texto": reserva["texto"], "id_externo": "evolution-atrasado"}
        self.assertEqual(self.auto(auto, "confirmar", envio), (200, {"ok": True}))
        self.assertEqual([row[0] for row in self.con.execute("SELECT id_externo FROM mensagens")],
                         ["evolution-atrasado"])

    def test_campanha_aceita_modo(self):
        porta = self.servidor_navegador()
        caminho = "/api/campanhas"
        corpo = {"nome": "Campanha", "modelo_id": self.modelo, "limite_diario": 20, "modo": "automatico"}
        self.assertEqual(self.pedir(porta, "POST", caminho, corpo | {"modo": "outro"})[0], 400)
        status, campanha = self.pedir(porta, "POST", caminho, corpo)
        self.assertEqual(status, 200)
        _, campanhas = self.pedir(porta, "GET", caminho)
        self.assertEqual((campanhas[0]["modo"], campanhas[0]["pausa_motivo"]), ("automatico", ""))
        editar = f"{caminho}/{campanha['id']}"
        self.assertEqual(self.pedir(porta, "POST", editar, {"modo": "manual"}), (200, {"ok": True}))
        self.assertEqual(self.pedir(porta, "POST", editar, {"modo": "outro"})[0], 400)
        self.assertEqual(self.pedir(porta, "GET", caminho)[1][0]["modo"], "manual")


if __name__ == "__main__":
    unittest.main()
