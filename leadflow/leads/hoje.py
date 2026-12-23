"""Agregação da tela Hoje (central de ação do dia): quentes, retornos, pendências e resumo."""
from datetime import timedelta

from leadflow import automacao, config, relogio, vendas
from leadflow.leads import classificacao
from leadflow.prospeccao import config as cfg_prosp
from leadflow.prospeccao import fila, modelos


def painel_hoje(con) -> dict:
    """Central de ação do dia: leads quentes, retornos de hoje/atrasados, sem interesse e pendências do sistema."""
    hoje = relogio.agora().date()
    hoje_iso = hoje.isoformat()
    amanha_iso = (hoje + timedelta(days=1)).isoformat()
    ordem_quente = {s: i for i, s in enumerate(config.STATUS_QUENTES)}
    cfg = cfg_prosp.ler_config(con)
    toques = cfg_prosp.mapa_toques(con)
    marcos = modelos.marcos_retorno(con)
    min_dias_frio = int(cfg.get("auto_followup_sem_interesse_min_dias") or 0)
    marcos_frio = [m for m in marcos if m >= min_dias_frio]
    com_info = lambda r: (
        fila.ficha_lead(r, classificacao.whatsapp)
        | {"toques": toques.get(r["place_id"], 0)}
        | {"ia": automacao.conversa.situacao_na_tela(con, r["destinatario"] or "")}
        | modelos.info_retorno_lead(
            con, r["place_id"], r["destinatario"] or "", hoje,
            marcos_frio if r["status"] == "sem interesse" else marcos,
        )
    )

    permite_contato = """
        AND NOT EXISTS (SELECT 1 FROM destinatarios d WHERE d.telefone=leads.destinatario AND d.contato='negada')
    """
    quentes = [com_info(r) for r in con.execute(
        "SELECT * FROM leads WHERE status IN ('respondeu','interessado','negociando')" + permite_contato
    )]
    quentes.sort(key=lambda l: (
        0 if l["proximo_contato"] and l["proximo_contato"] <= hoje_iso else 1,
        ordem_quente.get(l["status"], 9),
        l["proximo_contato"] or "9999-99-99",
        -l["prioridade"],
    ))

    retornos = [com_info(r) for r in con.execute(
        "SELECT * FROM leads WHERE " + config.PARA_HOJE
        + " AND status NOT IN ('respondeu','interessado','negociando','sem interesse')" + permite_contato,
        (hoje_iso,),
    )]
    retornos.sort(key=lambda l: (l["proximo_contato"], -l["prioridade"], l["nome"] or ""))

    sem_interesse = [com_info(r) for r in con.execute(
        "SELECT * FROM leads WHERE " + config.PARA_HOJE + " AND status='sem interesse'" + permite_contato,
        (hoje_iso,),
    )]
    sem_interesse.sort(key=lambda l: (l["proximo_contato"], -l["prioridade"], l["nome"] or ""))

    cadencia = cfg_prosp.cadencia_config(cfg["cadencia_followup"])
    agora_inst = relogio.agora()
    auto = automacao.estado_automacao(con, agora_inst)
    followup_elegiveis = automacao.contar_elegiveis_followup(con, agora_inst)
    sites_revisar_total = con.execute(
        "SELECT COUNT(*) FROM leads WHERE tipo='site_ruim' AND site_decisao='' "
        f"AND status NOT IN {('vendido', *config.FORA_DA_LISTA)}"
    ).fetchone()[0]
    campanhas_auto = con.execute("""
        SELECT id, nome, estado, pausa_motivo FROM campanhas
        WHERE modo='automatico' AND estado IN ('ativa', 'pausada') ORDER BY id
    """).fetchall()
    ativas_auto = [c for c in campanhas_auto if c["estado"] == "ativa"]
    pausadas_problema = [
        {"id": c["id"], "nome": c["nome"], "motivo": c["pausa_motivo"]}
        for c in campanhas_auto if c["estado"] == "pausada" and c["pausa_motivo"] not in ("", "manual")
    ]
    followup_pausa = automacao.ler_estado(con, "auto_followup_pausa", "")
    sites_revisar = [{"campanha_id": r["id"], "campanha": r["nome"], "qtd": r["qtd"]} for r in con.execute(f"""
        SELECT c.id, c.nome, COUNT(*) AS qtd
        FROM fila f JOIN leads l ON l.place_id=f.place_id JOIN campanhas c ON c.id=f.campanha_id
        WHERE c.estado IN ('ativa', 'pausada') AND f.estado='pendente' AND {cfg_prosp.AGUARDA_REVISAO}
        GROUP BY c.id ORDER BY c.id
    """)]
    pendentes_auto = con.execute("""
        SELECT COUNT(*) FROM fila f JOIN campanhas c ON c.id=f.campanha_id
        WHERE c.modo='automatico' AND c.estado='ativa' AND f.estado='pendente'
    """).fetchone()[0]
    novos_linhas = con.execute("""
        SELECT nota, avaliacoes FROM leads
        WHERE status='novo' AND destinatario<>''
          AND destinatario NOT IN (SELECT destinatario FROM leads WHERE status<>'novo' AND destinatario<>'')
    """).fetchall()
    novos_com_zap = len(novos_linhas)
    novos_qualificados = sum(1 for r in novos_linhas if cfg_prosp.atende_minimo(r, cfg))
    amanha = con.execute(
        "SELECT COUNT(*) FROM leads WHERE proximo_contato=? AND status<>'vendido'",
        (amanha_iso,),
    ).fetchone()[0]
    ganho = vendas.resumo(con, hoje)
    return {
        "data": hoje_iso,
        "cadencia": cadencia,
        "marcos_retorno": marcos,
        "quentes": quentes,
        "retornos": retornos,
        "sem_interesse": sem_interesse,
        "pendencias": {
            "chip_desconectado": bool((ativas_auto or cfg.get("auto_followup_ativo")) and auto["conexao"] != "open"),
            "campanhas_pausadas": pausadas_problema,
            "auto_followup_pausa": followup_pausa if not cfg.get("auto_followup_ativo") else "",
            "incertos": len(auto["incertos"]),
            "sites_revisar": sites_revisar,
            "vendas_sem_valor": len(ganho["sem_valor"]),
        },
        "resumo": {
            "novos_com_zap": novos_com_zap,
            "novos_qualificados": novos_qualificados,
            "min_nota": cfg["min_nota"],
            "min_avaliacoes": cfg["min_avaliacoes"],
            "sites_revisar_total": sites_revisar_total,
            "amanha": amanha,
            "ganho_mes": ganho["mes"]["total"],
            "qtd_sites_mes": ganho["mes"]["qtd_sites"],
            "mensalidades_ativas": ganho["ativas"]["valor"],
            "disparo": {
                "campanhas_ativas": len(ativas_auto),
                "auto_followup_ativo": bool(cfg.get("auto_followup_ativo")),
                "auto_followup_sem_interesse": bool(cfg.get("auto_followup_sem_interesse", True)),
                "auto_followup_elegiveis": followup_elegiveis,
                "marcos_retorno": marcos,
                "situacoes": {contexto: modelos.passos_situacao(lista)
                              for contexto, lista in modelos.modelos_retorno_contextuais(con).items()},
                "enviados_hoje": auto["hoje"],
                "limite_hoje": auto["limite"],
                "pendentes": pendentes_auto,
                "conexao": auto["conexao"],
                "dentro_da_janela": auto["dentro_da_janela"],
            },
        },
    }


def painel_followups(con) -> dict:
    """Próximos follow-ups automáticos e problemas, com a ficha de cada lead para abrir o detalhe."""
    painel = automacao.painel_followups(con, relogio.agora())
    toques = cfg_prosp.mapa_toques(con)
    ids = [p["place_id"] for p in painel["proximos"] + painel["atencao"]]
    fichas = {}
    for inicio in range(0, len(ids), 500):
        parte = ids[inicio:inicio + 500]
        for r in con.execute(f"SELECT * FROM leads WHERE place_id IN ({','.join('?' * len(parte))})", parte):
            fichas[r["place_id"]] = fila.ficha_lead(r, classificacao.whatsapp) | {"toques": toques.get(r["place_id"], 0)}
    for p in painel["proximos"] + painel["atencao"]:
        p["lead"] = fichas.get(p["place_id"])
    return painel
