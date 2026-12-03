import unittest

from app import analisar_html, checar_site, classificar, extrair_leads, whatsapp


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
        self.assertEqual(classificar("https://www.padariadoze.com.br"), "tem_site")
        self.assertEqual(classificar("https://notinstagram.com.br"), "tem_site")

    def test_whatsapp(self):
        self.assertEqual(whatsapp("(11) 98765-4321"), "5511987654321")
        self.assertEqual(whatsapp("+55 21 99876-5432"), "5521998765432")
        self.assertEqual(whatsapp("011 98765-4321"), "5511987654321")
        self.assertIsNone(whatsapp("(11) 3333-4444"))  # fixo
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
        self.assertEqual([(l["place_id"], l["tipo"]) for l in ruins], [("a", "sem_site"), ("b", "so_rede_social"), ("c", "site_ruim")])
        self.assertEqual(ruins[2]["problemas"], "fora do ar")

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
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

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


class TesteBusca(unittest.TestCase):
    def test_busca_nao_bloqueia_gravacao(self):
        import sqlite3, tempfile
        from contextlib import closing
        from functools import partial
        from pathlib import Path
        from unittest import mock
        import app

        def checar_site(_url):
            with closing(sqlite3.connect(app.DB, timeout=0.2)) as con, con:
                con.execute("UPDATE leads SET observacao='x' WHERE place_id='existente'")
            return ["sem HTTPS"]

        resposta = {"places": [{"id": "novo", "websiteUri": "https://exemplo.com",
                               "nationalPhoneNumber": "(14) 99999-0000"}]}
        extrair = partial(app.extrair_leads, checar=checar_site)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(app, "DB", Path(d) / "t.db"), \
                mock.patch.object(app, "chamar_google", return_value=resposta), \
                mock.patch.object(app, "extrair_leads", side_effect=extrair), \
                mock.patch.object(app, "chave", return_value="teste"):
            with closing(app.conectar()) as con, con:
                con.execute("INSERT INTO leads (place_id) VALUES ('existente')")
            app.executar_busca(["dentista"], "SP", ["Campinas"])
            self.assertEqual(app.progresso["mensagem"], "Concluído.")
            with closing(app.conectar()) as con:
                self.assertEqual(con.execute("SELECT observacao FROM leads WHERE place_id='existente'").fetchone()[0], "x")
                self.assertEqual(con.execute("SELECT destinatario FROM leads WHERE place_id='novo'").fetchone()[0],
                                 "5514999990000")
                self.assertEqual(con.execute("SELECT telefone FROM destinatarios").fetchone()[0], "5514999990000")
                self.assertEqual(app.uso_mes(con), 1)

    def test_busca_nao_repete_e_respeita_limite(self):
        import os, tempfile
        from pathlib import Path
        from unittest import mock
        import app
        chamadas = []

        def falso(chave, texto, token=None):
            chamadas.append((texto, token))
            if token is None:
                return {"places": [{"id": texto + "1", "displayName": {"text": "A"}}], "nextPageToken": "p2"}
            return {"places": [{"id": texto + "2", "displayName": {"text": "B"}}]}

        with tempfile.TemporaryDirectory() as d, mock.patch.object(app, "DB", Path(d) / "t.db"), \
                mock.patch.object(app, "chamar_google", falso), mock.patch.dict(os.environ, {"GOOGLE_MAPS_API_KEY": "x"}):
            app.executar_busca(["dentista"], "SP", ["Campinas"])
            self.assertEqual(len(chamadas), 2)  # 2 páginas
            app.executar_busca(["dentista"], "SP", ["Campinas"])
            self.assertEqual(len(chamadas), 2)  # repetida: não chama o Google
            con = app.conectar()
            self.assertEqual(con.execute("SELECT COUNT(*) FROM leads").fetchone()[0], 2)
            self.assertEqual(app.uso_mes(con), 2)
            con.execute("UPDATE leads SET status='vendido'")
            con.commit()
            app.executar_busca(["dentista"], "SP", ["Campinas"], refazer=True)
            self.assertEqual(len(chamadas), 4)  # refazer chama o Google de novo
            self.assertEqual({r[0] for r in con.execute("SELECT status FROM leads")}, {"vendido"})  # status mantido
            con.close()
            with mock.patch.object(app, "LIMITE_MENSAL", 4):
                app.executar_busca(["advogado"], "SP", ["Campinas"])
            self.assertEqual(len(chamadas), 4)  # limite já atingido: nem chama
            self.assertIn("limite", app.progresso["mensagem"])


class TesteFollowupPrioridadeIA(unittest.TestCase):
    def lead(self, **kw):
        base = {"nome": "Barbearia X", "segmento": "barbearia", "cidade": "Bauru", "uf": "SP", "nota": 4.8,
                "avaliacoes": 300, "telefone": "(14) 99999-0000", "tipo": "so_rede_social",
                "site_atual": "https://instagram.com/x", "problemas": "", "observacao": ""}
        return base | kw

    def test_prioridade(self):
        from app import prioridade
        self.assertEqual(prioridade(self.lead()), 100)
        self.assertEqual(prioridade(self.lead(avaliacoes=0, nota=None, telefone="(14) 3333-4444", tipo="sem_site")), 10)
        self.assertGreater(prioridade(self.lead()), prioridade(self.lead(avaliacoes=5)))

    def test_followup_e_migracao(self):
        import sqlite3, tempfile
        from datetime import date, timedelta
        from pathlib import Path
        from unittest import mock
        import app
        import prospeccao
        with tempfile.TemporaryDirectory() as d, mock.patch.object(app, "DB", Path(d) / "t.db"):
            velho = sqlite3.connect(app.DB)  # banco no formato antigo, sem as colunas novas
            velho.execute("CREATE TABLE leads (place_id TEXT PRIMARY KEY, nome TEXT, segmento TEXT, cidade TEXT, uf TEXT,"
                          " endereco TEXT, telefone TEXT, site_atual TEXT, tipo TEXT, nota REAL, avaliacoes INTEGER,"
                          " maps_url TEXT, status TEXT DEFAULT 'novo', observacao TEXT DEFAULT '', criado_em TEXT)")
            velho.execute("INSERT INTO leads (place_id, nome, segmento, tipo, avaliacoes, telefone) "
                          "VALUES ('a','A','x','sem_site',3,'(14) 99999-0000')")
            velho.commit()
            velho.close()
            con = app.conectar()
            self.assertEqual(app.resumo(con)["hoje"], 0)
            app.atualizar_lead(con, "a", {"contatou": True})
            l = con.execute("SELECT * FROM leads").fetchone()
            self.assertEqual(l["status"], "novo")
            self.assertEqual(l["ultimo_contato"], "")
            self.assertEqual(l["proximo_contato"], "")
            prospeccao.confirmar_envio(con, "a", "Olá", "chave-01")
            l = con.execute("SELECT * FROM leads").fetchone()
            self.assertEqual(l["status"], "contatado")
            self.assertEqual(l["ultimo_contato"], date.today().isoformat())
            self.assertEqual(l["proximo_contato"], (date.today() + timedelta(days=app.DIAS_FOLLOWUP)).isoformat())
            app.atualizar_lead(con, "a", {"proximo_contato": date.today().isoformat()})
            self.assertEqual(app.resumo(con)["hoje"], 1)
            self.assertEqual(len(app.filtrar_leads(con, {"hoje": "1"})), 1)
            app.atualizar_lead(con, "a", {"proximo_contato": "amanhã"})  # inválido: ignorado
            app.atualizar_lead(con, "a", {"status": "vendido"})
            self.assertEqual(app.resumo(con)["hoje"], 0)  # vendido sai do follow-up
            con.close()

    def test_filtro_nota_alta(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        import app
        with tempfile.TemporaryDirectory() as d, mock.patch.object(app, "DB", Path(d) / "t.db"):
            con = app.conectar()
            for pid, nota in (("a", 4.6), ("b", 4.5), ("c", None)):
                con.execute("INSERT INTO leads (place_id, nome, nota) VALUES (?,?,?)", (pid, pid, nota))
            self.assertEqual([l["place_id"] for l in app.filtrar_leads(con, {"nota_alta": "1"})], ["a"])
            self.assertEqual(len(app.filtrar_leads(con, {})), 3)  # filtro desligado mostra todas
            con.close()

    def test_montar_prompt(self):
        from app import montar_prompt
        m = montar_prompt(self.lead(observacao="dono se chama Zé"), "resposta", "quanto custa?")
        self.assertEqual(m[0]["role"], "system")
        self.assertIn("Barbearia X", m[1]["content"])
        self.assertIn("quanto custa?", m[1]["content"])
        self.assertIn("dono se chama Zé", m[1]["content"])
        self.assertIn("Perfil do profissional: não informado", m[1]["content"])
        self.assertIn("Perfil do profissional: Sou o Lucas", montar_prompt(self.lead(), "mensagem", "", " Sou o Lucas ")[1]["content"])
        self.assertIn("Texto do site:\nolá", montar_prompt(self.lead(tipo="site_ruim"), "analise", "olá")[1]["content"])
        self.assertIn("três versões", montar_prompt(self.lead(), "mensagem")[1]["content"])
        self.assertNotIn("três versões", montar_prompt(self.lead(tipo="site_ruim"), "analise", "olá")[1]["content"])

    def test_prompt_com_site_exemplo(self):
        from app import montar_prompt
        pedir = lambda acao, **kw: montar_prompt(self.lead(), acao, "quanto custa?", **kw)[1]["content"]
        self.assertNotIn("JÁ MONTOU", pedir("mensagem"))
        self.assertIn("Não diga que o rascunho já existe", pedir("mensagem"))
        com_link = pedir("mensagem", site_exemplo="https://ex.com/x")
        self.assertIn("Link: https://ex.com/x", com_link)
        self.assertIn("envie o link", com_link)
        self.assertIn("pergunte se pode mandar o print", pedir("mensagem", site_exemplo=""))
        self.assertIn("JÁ MONTOU", pedir("resposta", site_exemplo=""))
        self.assertNotIn("JÁ MONTOU", pedir("analise", site_exemplo="https://ex.com/x"))

    def test_historico_versoes_e_backup(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        import app
        import prospeccao
        with tempfile.TemporaryDirectory() as d, mock.patch.object(app, "DB", Path(d) / "t.db"):
            con = app.conectar()
            for i, pid in enumerate("abc", 1):
                con.execute("INSERT INTO leads (place_id, nome, status, destinatario) VALUES (?, ?, 'novo', ?)",
                            (pid, pid.upper(), f"551499999000{i}"))
            con.commit()
            eu = lambda t, v="": {"autor": "eu", "texto": t, "versao": v}
            app.atualizar_lead(con, "a", {"contatou": True, "mensagens": [eu("Olá A", "Curta e direta")]})
            app.atualizar_lead(con, "a", {"mensagens": [eu("Olá A", "Curta e direta")]})  # repetido: ignorado
            app.atualizar_lead(con, "b", {"mensagens": [eu("Olá B", "Curta e direta")]})
            self.assertEqual(app.resultado_versoes(con), {})
            prospeccao.confirmar_envio(con, "a", "Olá A", "chave-01", versao="Curta e direta")
            prospeccao.confirmar_envio(con, "b", "Olá B", "chave-02", versao="Curta e direta")
            app.atualizar_lead(con, "a", {"mensagens": [{"autor": "cliente", "texto": "quanto custa?"}, eu("R$ 600", "Resposta"),
                                                        {"autor": "robô", "texto": "x"}, "lixo", eu("  ")]})
            app.atualizar_lead(con, "c", {"mensagens": [{"autor": "cliente", "texto": "oi"}]})  # contato antes do histórico
            historico = app.mensagens_do_lead(con, "a")
            self.assertEqual([(m["texto"], m["origem"], m["situacao"]) for m in historico],
                             [("Olá A", "assistente", "nao_confirmada"), ("Olá A", "assistente", "enviada"),
                              ("quanto custa?", "cliente", "recebida"), ("R$ 600", "assistente", "nao_confirmada")])
            self.assertEqual(app.resultado_versoes(con), {"Curta e direta": {"enviadas": 2, "respostas": 1}})
            app.atualizar_lead(con, "b", {"status": "negociando"})  # avançou sem colar resposta: conta também
            self.assertEqual(app.resumo(con)["versoes"]["Curta e direta"]["respostas"], 2)
            montar = app.montar_prompt(self.lead(), "resposta", "e o prazo?", "", app.mensagens_do_lead(con, "a"))
            self.assertIn("Cliente: quanto custa?\nProfissional: R$ 600", montar[1]["content"])
            self.assertNotIn("Conversa até agora", app.montar_prompt(self.lead(), "mensagem", "", "", [eu("x")])[1]["content"])
            con.close()

            pasta = Path(d) / "backups"
            pasta.mkdir()
            for dia in ("2026-01-01", "2026-01-02", "2026-01-03"):
                (pasta / f"leads.db.{dia}").write_text("velho")
            app.fazer_backup(manter=2)
            app.fazer_backup(manter=2)  # mesmo dia: não copia de novo
            arquivos = sorted(f.name for f in pasta.iterdir())
            self.assertEqual(len(arquivos), 2)
            self.assertEqual(arquivos[0], "leads.db.2026-01-03")
            import sqlite3
            copia = sqlite3.connect(pasta / arquivos[1])
            self.assertEqual(copia.execute("SELECT COUNT(*) FROM mensagens").fetchone()[0], 7)
            copia.close()

    def test_servidor_bloqueia_outros_sites_e_mostra_exemplo(self):
        import http.client, json, os, tempfile, threading
        from http.server import ThreadingHTTPServer
        from pathlib import Path
        from unittest import mock
        import app
        with tempfile.TemporaryDirectory() as d, mock.patch.object(app, "DB", Path(d) / "t.db"):
            con = app.conectar()
            con.execute("INSERT INTO leads (place_id, nome, segmento, cidade, uf, telefone, nota, avaliacoes, endereco) "
                        "VALUES ('p1', 'Studio <b>Ana</b>', 'manicure', 'Bauru', 'SP', '(14) 99999-0000', 4.7, 32, 'Rua A, 1')")
            con.commit()
            con.close()
            srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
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
                corpo = json.dumps({"status": "vendido"})
                self.assertEqual(pedir("POST", "/api/leads/p1", corpo, Origin="https://site-malicioso.com")[0], 403)
                self.assertEqual(pedir("POST", "/api/leads/p1", corpo, Origin="null")[0], 403)
                self.assertEqual(pedir("GET", "/api/leads", Host="malicioso.com")[0], 403)  # DNS rebinding
                self.assertEqual(pedir("POST", "/api/leads/p1", corpo, Origin=f"http://localhost:{porta}")[0], 200)
                status, leads = pedir("GET", "/api/leads")
                self.assertEqual(json.loads(leads)[0]["status"], "vendido")
                status, pagina = pedir("GET", "/exemplo/p1")
                self.assertEqual(status, 200)
                self.assertIn("Studio &lt;b&gt;Ana&lt;/b&gt;", pagina)
                self.assertNotIn("<b>Ana</b>", pagina)
                self.assertIn("https://wa.me/5514999990000", pagina)
                self.assertIn("4,7 no Google", pagina)
                self.assertIn("Agende pelo WhatsApp", pagina)  # cartões padrão antes da IA
                self.assertEqual(pedir("GET", "/exemplo/nao-existe")[0], 404)

                resposta = ('```json\n{"chamada": "Unhas <script>x</script> lindas", "cartoes": ['
                            '{"titulo": "Marque fácil", "texto": "Chame no WhatsApp."}, {"titulo": "B", "texto": "b"}, '
                            '{"titulo": "C", "texto": "c"}]}\n```')
                with mock.patch.object(app, "perguntar_ia", lambda m: resposta), \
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
        from app import textos_exemplo
        bom = '{"chamada": "' + "x" * 300 + '", "cartoes": [{"titulo": "a", "texto": "b"}, {"titulo": "c", "texto": "d"}, ' \
              '{"titulo": "e", "texto": "f"}, {"titulo": "g", "texto": "h"}]}'
        d = textos_exemplo("Aqui está:\n" + bom)
        self.assertEqual(len(d["chamada"]), 120)
        self.assertEqual(len(d["cartoes"]), 3)
        for ruim in ("sem json", '{"chamada": "oi", "cartoes": []}', '{"chamada": "", "cartoes": "abc"}', "[1, 2]"):
            with self.assertRaises(ValueError):
                textos_exemplo(ruim)

    def test_separar_versoes(self):
        from app import separar_versoes
        self.assertEqual(separar_versoes("Versão 1 - natural\nOlá A\n---\nOlá B\n\n---\n**Opção 3:**\nOlá C"), ["Olá A", "Olá B", "Olá C"])
        self.assertEqual(separar_versoes("só uma"), ["só uma"])

    def test_perguntar_ia(self):
        import json, os, threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from unittest import mock
        import app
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
            with mock.patch.object(app, "IA_URL", f"http://127.0.0.1:{srv.server_port}/v1/chat/completions"), \
                    mock.patch.dict(os.environ, {"RIVER_API_KEY": "chave-teste"}):
                self.assertEqual(app.perguntar_ia([{"role": "user", "content": "oi"}]), "Olá, tudo bem?")
            self.assertEqual(recebido["auth"], "Bearer chave-teste")
            self.assertEqual(recebido["corpo"]["model"], app.IA_MODELO)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
