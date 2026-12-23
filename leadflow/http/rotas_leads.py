"""Rotas HTTP (porta 8000) dos domínios Leads, Busca, Hoje, Vendas, IA e Exemplo grátis."""
import csv
import io
import json
import re
import threading
import urllib.error
import urllib.parse
from contextlib import closing

from leadflow import automacao, config, db, relogio, vendas
from leadflow.ia import cliente as ia_cliente
from leadflow.ia import prompts as ia_prompts
from leadflow.leads import busca, classificacao, exemplo, hoje, repositorio
from leadflow.prospeccao import campanhas, erros, fila


def get_leads(handler, url, q: dict) -> bool:
    if url.path == "/api/cidades":
        try:
            handler.responder(200, busca.cidades(q.get("uf", "")))
        except ValueError:
            handler.erro(400, "uf_invalida", "UF inválida.")
        return True
    if url.path == "/api/progresso":
        with closing(db.conectar()) as con:
            dados = busca.progresso | {
                "uso_mes": db.uso_mes(con),
                "limite": config.LIMITE_MENSAL,
                "tem_chave": bool(config.chave("GOOGLE_MAPS_API_KEY")),
                "tem_ia": bool(config.chave("RIVER_API_KEY")),
            }
        handler.responder(200, dados)
        return True
    if url.path == "/api/leads":
        with closing(db.conectar()) as con:
            dados = repositorio.filtrar_leads(con, q)
        handler.responder(200, dados)
        return True
    if url.path == "/api/vendas":
        with closing(db.conectar()) as con:
            handler.responder(200, vendas.resumo(con, relogio.agora().date()))
        return True
    if url.path == "/api/resumo":
        with closing(db.conectar()) as con:
            dados = repositorio.resumo(con)
        handler.responder(200, dados)
        return True
    if url.path == "/api/hoje":
        with closing(db.conectar()) as con:
            dados = hoje.painel_hoje(con)
        handler.responder(200, dados)
        return True
    if url.path == "/api/inicio":
        with closing(db.conectar()) as con:
            dados = automacao.plano_disparo(con, relogio.agora())
        handler.responder(200, dados)
        return True
    if url.path == "/api/followups":
        with closing(db.conectar()) as con:
            dados = hoje.painel_followups(con)
        handler.responder(200, dados)
        return True
    m = re.fullmatch(r"/api/leads/([^/]+)/followup", url.path)
    if m:
        with closing(db.conectar()) as con:
            dados = automacao.previsao_lead(con, urllib.parse.unquote(m.group(1)), relogio.agora())
        if dados is None:
            handler.erro(404, "lead_inexistente", "Lead não encontrado.")
        else:
            handler.responder(200, dados)
        return True
    m = re.fullmatch(r"/api/leads/([^/]+)/mensagens", url.path)
    if m:
        with closing(db.conectar()) as con:
            dados = repositorio.mensagens_do_lead(con, urllib.parse.unquote(m.group(1)))
        handler.responder(200, dados)
        return True
    m = re.fullmatch(r"/exemplo/([^/]+)", url.path)
    if m:
        with closing(db.conectar()) as con:
            lead = con.execute("SELECT * FROM leads WHERE place_id=?", (urllib.parse.unquote(m.group(1)),)).fetchone()
        if not lead:
            handler.erro(404, "lead_inexistente", "Lead não encontrado.")
            return True
        handler.responder(200, exemplo.pagina_exemplo(lead).encode(), "text/html; charset=utf-8")
        return True
    if url.path == "/api/export.csv":
        with closing(db.conectar()) as con:
            linhas = repositorio.filtrar_leads(con, q, limite=None)
        buf = io.StringIO()
        if linhas:
            w = csv.DictWriter(buf, fieldnames=list(linhas[0]), delimiter=";")
            w.writeheader()
            w.writerows(linhas)
        # BOM para o Excel abrir os acentos certo
        handler.responder(
            200,
            ("\ufeff" + buf.getvalue()).encode(),
            "text/csv; charset=utf-8",
            {"Content-Disposition": "attachment; filename=leads.csv"},
        )
        return True
    return False


def _post_buscar(handler) -> None:
    d = handler.ler_json()
    segmentos = d.get("segmentos", [])
    if not isinstance(segmentos, list) or not all(isinstance(s, str) for s in segmentos):
        return handler.erro(400, "busca_invalida", "Informe os segmentos da busca.")
    segmentos = [s.strip() for s in segmentos if s.strip()]
    uf = str(d.get("uf", "")).upper()
    if not config.chave("GOOGLE_MAPS_API_KEY"):
        return handler.erro(400, "google_sem_chave", "Configure a variável GOOGLE_MAPS_API_KEY (veja o README).")
    try:
        todas = busca.cidades(uf)
    except ValueError:
        return handler.erro(400, "uf_invalida", "UF inválida.")
    lista = todas if d.get("cidade") == "*" else [c for c in todas if c == d.get("cidade")]
    if not segmentos or not lista:
        return handler.erro(400, "busca_invalida", "Escolha ao menos um segmento e uma cidade.")
    nota_min = d.get("nota_min")
    avaliacoes_min = d.get("avaliacoes_min", 0)
    if nota_min is not None and nota_min != "":
        if type(nota_min) not in (int, float) or not 0 <= float(nota_min) <= 5:
            return handler.erro(400, "busca_invalida", "Informe uma nota mínima entre 0 e 5.")
        nota_min = float(nota_min)
    else:
        nota_min = None
    if avaliacoes_min is None or avaliacoes_min == "":
        avaliacoes_min = 0
    elif type(avaliacoes_min) is not int or not 0 <= avaliacoes_min <= 100000:
        return handler.erro(400, "busca_invalida", "Informe um mínimo de avaliações entre 0 e 100000.")
    with busca.trava:
        if busca.progresso["rodando"]:
            return handler.erro(409, "busca_em_andamento", "Já tem uma busca rodando.")
        busca.progresso.update(
            rodando=True, feitas=0, total=len(segmentos) * len(lista), novos=0, pulados=0, na_fila=0,
            mensagem="Iniciando..."
        )
    threading.Thread(
        target=busca.executar_busca,
        args=(segmentos, uf, lista, bool(d.get("refazer")), nota_min, avaliacoes_min,
              lambda con: campanhas.enfileirar_novos(con, repositorio.filtrar_leads)),
        daemon=True,
    ).start()
    handler.responder(200, {"ok": True})


def _post_ia(handler) -> None:
    d = handler.ler_json()
    if not config.chave("RIVER_API_KEY"):
        return handler.erro(400, "ia_sem_chave", "Configure a variável RIVER_API_KEY (veja o README).")
    acao = d.get("acao")
    if acao not in ("mensagem", "analise", "resposta", "followup", "exemplo"):
        return handler.erro(400, "acao_invalida", "Ação inválida.")
    place_id = str(d.get("place_id"))
    with closing(db.conectar()) as con:
        lead = con.execute("SELECT * FROM leads WHERE place_id=?", (place_id,)).fetchone()
        historico = repositorio.mensagens_do_lead(con, place_id, 10) if lead else []
    if not lead:
        return handler.erro(404, "lead_inexistente", "Lead não encontrado.")
    if acao == "analise":
        if not lead["site_atual"]:
            return handler.erro(400, "sem_site", "Essa empresa não tem site para analisar.")
        extra = classificacao.texto_do_site(lead["site_atual"])
    else:
        extra = str(d.get("texto", ""))[:2000].strip()
        if acao == "resposta" and not extra:
            return handler.erro(400, "sem_resposta", "Cole a mensagem que o cliente mandou.")
    site = d.get("site_exemplo")
    site = site.strip()[:300] if isinstance(site, str) else None
    prompt = ia_prompts.montar_prompt(lead, acao, extra, str(d.get("vendedor", ""))[:600], historico, site)
    try:
        texto = ia_cliente.perguntar_ia(prompt)
    except urllib.error.HTTPError as e:
        e.close()
        return handler.erro(
            502, "ia_recusou",
            f"A IA recusou o pedido (erro {e.code}). Confira a chave RIVER_API_KEY e o saldo.",
        )
    except (urllib.error.URLError, TimeoutError):
        return handler.erro(502, "ia_sem_resposta", "A IA não respondeu. Tente de novo.")
    if acao == "exemplo":  # guarda por lead: cada print do exemplo não gasta chamada nova
        try:
            dados = ia_cliente.textos_exemplo(texto)
        except ValueError as e:
            return handler.erro(502, "ia_formato", str(e))
        with closing(db.conectar()) as con, con:
            con.execute(
                "UPDATE leads SET exemplo=? WHERE place_id=?",
                (json.dumps(dados, ensure_ascii=False), lead["place_id"]),
            )
        return handler.responder(200, {"exemplo": dados})
    if acao == "analise":
        return handler.responder(200, {"texto": texto})
    versoes = ia_cliente.separar_versoes(texto)
    handler.responder(200, {"texto": versoes[0], "versoes": versoes})


def post_leads(handler, url) -> bool:
    if url.path == "/api/buscar":
        _post_buscar(handler)
        return True
    m = re.fullmatch(r"/api/leads/([^/]+)/site", url.path)
    if m:
        d = handler.ler_json()
        try:
            with closing(db.conectar()) as con:
                if not campanhas.decidir_site(con, urllib.parse.unquote(m.group(1)), d.get("decisao"),
                                              d.get("mensagem")):
                    handler.erro(404, "lead_inexistente", "Lead não encontrado.")
                    return True
        except ValueError as e:
            handler.erro(400, "decisao_invalida", str(e))
            return True
        handler.responder(200, {"ok": True})
        return True
    if url.path == "/api/arquivar-leads":
        try:
            with closing(db.conectar()) as con:
                total = repositorio.arquivar_todos(con)
        except erros.ConflitoProspeccao as e:
            handler.erro(409, e.codigo, str(e))
            return True
        handler.responder(200, {"ok": True, "arquivados": total})
        return True
    m = re.fullmatch(r"/api/leads/([^/]+)/enviado", url.path)
    if m:
        d = handler.ler_json()
        chave_envio, texto, versao = d.get("chave"), d.get("texto"), d.get("versao", "")
        modelo_id = d.get("modelo_id")
        etapa = d.get("etapa")
        if etapa is not None:
            if etapa not in ("previa_enviada", "proposta_enviada"):
                handler.erro(400, "etapa_invalida", "Escolha prévia ou proposta.")
                return True
            texto = "Prévia enviada (vídeo e link)" if etapa == "previa_enviada" else "Proposta enviada"
            versao, modelo_id = "", None
        if not isinstance(chave_envio, str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", chave_envio):
            handler.erro(400, "chave", "A chave de confirmação é inválida.")
            return True
        if not isinstance(texto, str) or not texto.strip():
            handler.erro(400, "texto_invalido", "Informe o texto enviado.")
            return True
        if not isinstance(versao, str):
            handler.erro(400, "versao_invalida", "A versão da mensagem deve ser um texto.")
            return True
        if modelo_id is not None and (type(modelo_id) is not int or not 1 <= modelo_id < 2**63):
            handler.erro(400, "modelo_invalido", "Identificador do modelo inválido.")
            return True
        place_id = urllib.parse.unquote(m.group(1))
        try:
            with closing(db.conectar()) as con:
                if modelo_id is not None and not con.execute(
                    "SELECT 1 FROM modelos WHERE id=?", (modelo_id,)
                ).fetchone():
                    modelo_id = None
                resultado = fila.confirmar_envio(
                    con, place_id, texto, chave_envio, modelo_id=modelo_id, versao=versao, etapa=etapa
                )
        except erros.EnvioInvalido as e:
            if str(e) == "lead_inexistente":
                handler.erro(404, "lead_inexistente", "Lead não encontrado.")
            else:
                handler.erro(409, "sem_celular", "Esse lead não tem um telefone válido.")
            return True
        resposta = {"ok": resultado["ok"], "proximo_contato": resultado["proximo_contato"]}
        if resultado["aviso"]:
            resposta["aviso"] = resultado["aviso"]
        handler.responder(200, resposta)
        return True
    m = re.fullmatch(r"/api/leads/([^/]+)", url.path)
    if m:
        d = handler.ler_json()
        place_id = urllib.parse.unquote(m.group(1))
        try:
            with closing(db.conectar()) as con:
                if not repositorio.atualizar_lead(con, place_id, d):
                    handler.erro(404, "lead_inexistente", "Lead não encontrado.")
                    return True
        except repositorio.ProximoContatoInvalido:
            handler.erro(400, "proximo_contato_invalido", "Informe uma data válida para o próximo contato.")
            return True
        except vendas.VendaInvalida as e:
            handler.erro_venda(e)
            return True
        handler.responder(200, {"ok": True})
        return True
    m = re.fullmatch(r"/api/vendas/([^/]+)", url.path)
    if m:
        d = handler.ler_json()
        place_id = urllib.parse.unquote(m.group(1))
        try:
            with closing(db.conectar()) as con, con:
                con.execute("BEGIN IMMEDIATE")
                if con.execute("SELECT 1 FROM leads WHERE place_id=?", (place_id,)).fetchone() is None:
                    handler.erro(404, "lead_inexistente", "Lead não encontrado.")
                    return True
                vendas.gravar(con, place_id, d, relogio.agora().date())
        except vendas.VendaInvalida as e:
            handler.erro_venda(e)
            return True
        handler.responder(200, {"ok": True})
        return True
    if url.path == "/api/ia":
        _post_ia(handler)
        return True
    return False
