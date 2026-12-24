"""Follow-up automático: quem recebe, quando e por quê.

Três cadências convivem, nesta ordem de preferência:
- por situação (abordagem, áudio, prévia, proposta): passos em dias depois do envio que abriu a situação
  (ex.: 3, 7 e 15 dias depois da proposta), um modelo por passo;
- marcos por dia (modelos de Retorno com `dias_retorno`), contados da 1ª abordagem;
- modelo padrão (`auto_followup_modelo_id`), para quem não configurou nenhuma das duas.

Uma situação só segue a cadência por situação enquanto está em andamento: tem modelo ativo, o lead está
num status que ela atende e nenhuma mensagem nova (sua ou do cliente) a encerrou. Fora disso o lead volta
para os marcos por dia ou para o modelo padrão (inclusive o retorno frio de quem ficou Sem interesse), em vez
de ficar sem follow-up nenhum.

A mesma avaliação decide a reserva do disparo (`disparo.reservar`), a revalidação antes do envio e a
previsão mostrada na tela (`previsao_lead`, `painel_followups`), para nunca divergirem.
"""
from datetime import date, datetime, timedelta

from leadflow.prospeccao import config as cfg_prosp
from leadflow.prospeccao import modelos

# Depois da primeira mensagem, só quem continua calado recebe o follow-up: uma mudança manual de status
# (ex.: o cliente ligou e você marcou Interessado) encerra a espera. Depois do áudio o cliente já tinha
# respondido pedindo o áudio; prévia e proposta seguem valendo durante a negociação.
STATUS_POR_SITUACAO = {
    "abordagem": ("contatado",),
    "audio": ("contatado", "respondeu"),
    "previa": ("contatado", "respondeu", "interessado", "negociando"),
    "proposta": ("contatado", "respondeu", "interessado", "negociando"),
}
NOME_SITUACAO = {
    "abordagem": "da primeira mensagem",
    "audio": "do áudio",
    "previa": "da prévia",
    "proposta": "da proposta",
}
ENVIO_SITUACAO = {
    "abordagem": "da primeira mensagem, enviada em",
    "audio": "do áudio, enviado em",
    "previa": "da prévia, enviada em",
    "proposta": "da proposta, enviada em",
}
NOME_STATUS = {
    "novo": "Novo", "contatado": "Contatado", "respondeu": "Respondeu", "interessado": "Interessado",
    "negociando": "Negociando", "vendido": "Vendido", "sem interesse": "Sem interesse", "descartado": "Descartado", "arquivado": "Arquivado",
}
# Bloqueios que significam "devia receber, mas não vai": aparecem em destaque na tela.
BLOQUEIOS_ATENCAO = ("sem_modelo", "campo_faltando")
STATUS_ACOMPANHADOS = ("contatado", "respondeu", "interessado", "negociando", "sem interesse")


def _data(valor) -> date | None:
    return modelos._parse_data_iso(valor)


def _br(valor: str | date) -> str:
    d = valor if isinstance(valor, date) else date.fromisoformat(valor[:10])
    return d.strftime("%d/%m")


def textos_modelo(modelo, lead) -> list[str]:
    """Versões do modelo prontas para este lead (as que usam um dado que falta ficam de fora)."""
    textos = []
    for versao in modelos.versoes_modelo(modelo["texto"]):
        texto, faltando = modelos.renderizar(versao, lead)
        if texto.strip() and not faltando:
            textos.append(texto)
    return textos


def _campos_faltando(lista_modelos, lead) -> list[str]:
    faltando = []
    for m in lista_modelos:
        for versao in modelos.versoes_modelo(m["texto"]):
            for campo in modelos.renderizar(versao, lead)[1]:
                if campo not in faltando:
                    faltando.append(campo)
    return faltando


def _opcoes(lista_modelos, lead) -> list[tuple[int, list[str]]]:
    opcoes = [(m["id"], textos_modelo(m, lead)) for m in lista_modelos]
    return [(modelo_id, textos) for modelo_id, textos in opcoes if textos]


# ---------------------------------------------------------------- por situação

def _situacoes_abertas(con, *, place_id=None, origem_id=None, ignorar_item=None):
    """O último envio de cada número que abriu uma situação e ainda espera resposta."""
    return con.execute("""
        SELECT l.*, m.contexto_followup, m.id AS origem_id, m.quando AS origem_quando,
               COALESCE(d.contato, 'desconhecida') AS contato_dest,
               (SELECT MAX(f.dias_retorno) FROM fila f
                WHERE f.followup_origem_id=m.id AND f.estado='enviado') AS ultimo_passo,
               EXISTS (SELECT 1 FROM fila f WHERE f.followup_origem_id=m.id AND f.estado<>'enviado'
                       AND f.id IS NOT :item) AS passo_travado,
               EXISTS (SELECT 1 FROM fila f WHERE f.destinatario=m.destinatario AND f.id IS NOT :item
                       AND f.estado IN ('aberto','incerto')) AS em_envio
        FROM mensagens m JOIN leads l ON l.place_id=m.place_id AND l.destinatario=m.destinatario
        LEFT JOIN destinatarios d ON d.telefone=m.destinatario
        WHERE m.contexto_followup IS NOT NULL AND m.situacao='enviada' AND m.followup_encerrado=0
          AND m.destinatario<>''
          AND (:origem IS NULL OR m.id=:origem)
          AND (:place IS NULL OR l.place_id=:place)
          AND NOT EXISTS (
              SELECT 1 FROM mensagens posterior
              WHERE posterior.destinatario=m.destinatario AND posterior.id>m.id
                AND posterior.situacao IN ('enviada','recebida')
                AND posterior.followup_encerrado=0 AND posterior.etapa IS NOT 'followup_contextual'
          )
        ORDER BY l.proximo_contato, m.id
    """, {"item": ignorar_item, "origem": origem_id, "place": place_id}).fetchall()


def _em_andamento(sit, por_contexto: dict) -> bool:
    """A situação ainda manda no follow-up: tem modelo ativo e o lead está num status que ela atende."""
    contexto = sit["contexto_followup"]
    return bool(por_contexto.get(contexto)) and sit["status"] in STATUS_POR_SITUACAO[contexto]


def _numeros_em_situacao(con, por_contexto: dict | None = None) -> set[str]:
    """Números cuja situação está em andamento: deles cuida só o follow-up por situação."""
    por_contexto = modelos.modelos_retorno_contextuais(con) if por_contexto is None else por_contexto
    if not por_contexto:
        return set()
    return {s["destinatario"] for s in _situacoes_abertas(con) if _em_andamento(s, por_contexto)}


def _avaliar_situacao(sit, por_contexto: dict, hoje: date, config: dict) -> dict:
    contexto = sit["contexto_followup"]
    info = {"sistema": "situacao", "situacao": contexto, "origem_id": sit["origem_id"],
            "desde": sit["origem_quando"][:10], "lead": sit}
    lista = por_contexto.get(contexto, [])
    passos = modelos.passos_situacao(lista)
    if not passos:
        return info | {"estado": "bloqueado", "motivo": "sem_modelo"}
    ultimo = sit["ultimo_passo"] or 0
    restantes = [p for p in passos if p > ultimo]
    if not restantes:
        return info | {"estado": "concluido", "motivo": "concluido", "total": len(passos)}
    passo = restantes[0]
    do_passo = [m for m in lista if m["dias"] == passo]
    alvo = _data(sit["origem_quando"]) + timedelta(days=passo)
    proximo = _data(sit["proximo_contato"])
    ultimo_contato = _data(sit["ultimo_contato"])
    if proximo is not None and proximo > alvo:
        alvo = proximo
    if ultimo_contato is not None and ultimo_contato >= alvo:
        alvo = ultimo_contato + timedelta(days=1)  # nunca dois toques no mesmo dia
    if ultimo and ultimo_contato is not None:  # passo anterior saiu atrasado: mantém a distância entre os dois
        alvo = max(alvo, ultimo_contato + timedelta(days=passo - ultimo))
    info |= {"passo": passo, "indice": len(passos) - len(restantes) + 1, "total": len(passos),
             "data": alvo.isoformat(), "modelos": [m["nome"] for m in do_passo]}
    if sit["contato_dest"] == "negada":
        return info | {"estado": "bloqueado", "motivo": "descadastrado"}
    if sit["status"] not in STATUS_POR_SITUACAO[contexto]:
        return info | {"estado": "bloqueado", "motivo": "status"}
    if not sit["proximo_contato"]:
        return info | {"estado": "bloqueado", "motivo": "sem_retorno"}
    if sit["em_envio"]:
        return info | {"estado": "bloqueado", "motivo": "em_envio"}
    if sit["passo_travado"]:
        return info | {"estado": "bloqueado", "motivo": "travado"}
    if not cfg_prosp.atende_minimo(sit, config):
        return info | {"estado": "bloqueado", "motivo": "fora_do_minimo"}
    opcoes = _opcoes(do_passo, sit)
    if not opcoes:
        return info | {"estado": "bloqueado", "motivo": "campo_faltando",
                       "faltando": _campos_faltando(do_passo, sit)}
    return info | {"estado": "pronto" if alvo <= hoje else "agendado", "opcoes": opcoes}


# ---------------------------------------------------------------- marcos por dia / modelo padrão

def _base_legado(con, hoje_iso: str, incluir_frio: bool, *, place_id=None, so_prontos=True, em_situacao=None):
    """Leads que os marcos por dia / modelo padrão acompanham (fora de uma situação em andamento)."""
    em_situacao = _numeros_em_situacao(con) if em_situacao is None else em_situacao
    status_sql = "('contatado', 'sem interesse')" if incluir_frio else "('contatado')"
    filtro_pronto = "AND l.proximo_contato<>'' AND l.proximo_contato<=:hoje" if so_prontos else ""
    linhas = con.execute(f"""
        SELECT l.place_id, l.nome, l.telefone, l.segmento, l.cidade, l.nota, l.avaliacoes, l.destinatario,
               l.status, l.ultimo_contato, l.proximo_contato, COUNT(m.id) AS toques
        FROM leads l
        LEFT JOIN destinatarios d ON d.telefone=l.destinatario
        LEFT JOIN mensagens m ON m.autor='eu' AND m.situacao='enviada'
             AND (m.place_id=l.place_id OR m.place_id IN (SELECT place_id FROM leads WHERE destinatario=l.destinatario))
        WHERE l.status IN {status_sql}
          AND l.destinatario<>''
          AND (:place IS NULL OR l.place_id=:place)
          {filtro_pronto}
          AND COALESCE(d.contato, 'desconhecida')<>'negada'
          AND (
              (l.status='contatado' AND NOT EXISTS (
                  SELECT 1 FROM mensagens mc
                  WHERE (mc.place_id=l.place_id OR mc.place_id IN (SELECT place_id FROM leads WHERE destinatario=l.destinatario))
                    AND mc.autor='cliente' AND mc.situacao='recebida' AND mc.followup_encerrado=0
              ))
              OR l.status='sem interesse'
          )
          AND NOT EXISTS (
              SELECT 1 FROM fila f
              WHERE f.destinatario=l.destinatario AND f.estado IN ('aberto', 'incerto')
          )
        GROUP BY l.place_id
        HAVING COUNT(m.id) >= 1 OR l.ultimo_contato<>''
        ORDER BY CASE l.status WHEN 'contatado' THEN 0 ELSE 1 END, l.proximo_contato, l.ultimo_contato, l.place_id
    """, {"hoje": hoje_iso, "place": place_id}).fetchall()
    return [lead for lead in linhas if lead["destinatario"] not in em_situacao]


def _modelo_padrao(con, config):
    modelo_id = config.get("auto_followup_modelo_id")
    if not modelo_id:
        return None
    modelo = con.execute("""
        SELECT id, nome, texto, dias_retorno FROM modelos
        WHERE id=? AND etapa='retorno' AND arquivado=0 AND contexto_retorno IS NULL
    """, (modelo_id,)).fetchone()
    return dict(modelo) if modelo is not None else None


def _candidatos_legados(con, hoje: date, config: dict, em_situacao=None) -> list[tuple]:
    """(lead, marco_ou_none, opcoes) prontos hoje pelos marcos por dia ou pelo modelo padrão."""
    incluir_frio = bool(config.get("auto_followup_sem_interesse", True))
    hoje_iso = hoje.isoformat()
    base = _base_legado(con, hoje_iso, incluir_frio, em_situacao=em_situacao)
    min_dias_frio = int(config.get("auto_followup_sem_interesse_min_dias") or 0)
    agendados = modelos.modelos_retorno_agendados(con)
    prontos = []
    if agendados:
        por_dia: dict[int, list[dict]] = {}
        for m in agendados:
            por_dia.setdefault(m["dias_retorno"], []).append(m)
        marcos = sorted(por_dia)
        for lead in base:
            if not cfg_prosp.atende_minimo(lead, config):
                continue
            inicio = modelos.data_primeira_abordagem(con, lead["place_id"], lead["destinatario"])
            if inicio is None:
                continue
            ultimo = _data(lead["ultimo_contato"])
            if ultimo is not None and ultimo >= hoje:
                continue
            dias_desde_inicio = (hoje - inicio).days
            max_enviado = modelos.max_dia_retorno_enviado(con, lead["place_id"], inicio)
            min_marco = min_dias_frio if lead["status"] == "sem interesse" else 0
            devidos = [d for d in marcos if d > max_enviado and d >= min_marco and dias_desde_inicio >= d]
            if not devidos:
                continue
            marco = max(devidos)  # marcos atrasados não viram uma rajada de mensagens
            gap_min = min(2, marco - max_enviado)
            if ultimo is not None and (hoje - ultimo).days < gap_min:
                continue
            opcoes = _opcoes(por_dia[marco], lead)
            if opcoes:
                prontos.append((lead, marco, opcoes))
        return prontos

    modelo = _modelo_padrao(con, config)
    if modelo is None:
        return []
    corte_ultimo = (hoje - timedelta(days=config["auto_followup_dias"])).isoformat()
    for lead in base:
        if not cfg_prosp.atende_minimo(lead, config):
            continue
        if lead["toques"] >= config["auto_followup_max_toques"]:
            continue
        if not lead["ultimo_contato"] or lead["ultimo_contato"] > corte_ultimo:
            continue
        if lead["status"] == "sem interesse":
            corte_frio = (hoje - timedelta(days=min_dias_frio)).isoformat()
            if lead["ultimo_contato"] > corte_frio:
                continue
        opcoes = _opcoes([modelo], lead)
        if opcoes:
            prontos.append((lead, None, opcoes))
    return prontos


def _prever_legado(con, lead, hoje: date, config: dict, prontos_legado: dict, em_situacao=None) -> dict:
    """Mesmas regras de `_candidatos_legados`, para dizer quando (ou por que não) o retorno sai."""
    if lead["place_id"] in prontos_legado:
        marco, opcoes = prontos_legado[lead["place_id"]]
        info = {"sistema": "marcos" if marco is not None else "padrao", "estado": "pronto",
                "data": hoje.isoformat(), "opcoes": opcoes, "lead": lead}
        if marco is not None:
            info["passo"] = marco
        return info
    incluir_frio = bool(config.get("auto_followup_sem_interesse", True))
    agendados = modelos.modelos_retorno_agendados(con)
    modelo = None if agendados else _modelo_padrao(con, config)
    sistema = "marcos" if agendados else "padrao" if modelo else None
    info = {"sistema": sistema, "lead": lead}
    if lead["status"] not in ("contatado", "sem interesse") or (lead["status"] == "sem interesse" and not incluir_frio):
        return info | {"estado": "bloqueado", "motivo": "status_legado"}
    if not lead["proximo_contato"]:
        return info | {"estado": "bloqueado", "motivo": "sem_retorno"}
    base = _base_legado(con, hoje.isoformat(), incluir_frio, place_id=lead["place_id"], so_prontos=False,
                        em_situacao=em_situacao)
    if not base:
        # Fora da base: descadastrado, cliente respondeu ou um envio em andamento.
        contato = con.execute("SELECT contato FROM destinatarios WHERE telefone=?", (lead["destinatario"],)).fetchone()
        if contato is not None and contato[0] == "negada":
            return info | {"estado": "bloqueado", "motivo": "descadastrado"}
        if con.execute("SELECT 1 FROM fila WHERE destinatario=? AND estado IN ('aberto','incerto')",
                       (lead["destinatario"],)).fetchone():
            return info | {"estado": "bloqueado", "motivo": "em_envio"}
        return info | {"estado": "bloqueado", "motivo": "respondeu"}
    lead = base[0]
    info["lead"] = lead
    if sistema is None:
        return info | {"estado": "bloqueado", "motivo": "sem_cadencia"}
    if not cfg_prosp.atende_minimo(lead, config):
        return info | {"estado": "bloqueado", "motivo": "fora_do_minimo"}
    proximo = _data(lead["proximo_contato"])
    ultimo = _data(lead["ultimo_contato"])
    min_dias_frio = int(config.get("auto_followup_sem_interesse_min_dias") or 0)
    if sistema == "marcos":
        inicio = modelos.data_primeira_abordagem(con, lead["place_id"], lead["destinatario"])
        if inicio is None:
            return info | {"estado": "bloqueado", "motivo": "nunca_abordado"}
        max_enviado = modelos.max_dia_retorno_enviado(con, lead["place_id"], inicio)
        min_marco = min_dias_frio if lead["status"] == "sem interesse" else 0
        marcos = sorted({m["dias_retorno"] for m in agendados})
        restantes = [d for d in marcos if d > max_enviado and d >= min_marco]
        if not restantes:
            if lead["status"] == "sem interesse" and not any(d >= min_marco for d in marcos):
                return info | {"estado": "bloqueado", "motivo": "sem_marco_frio", "minimo": min_marco}
            return info | {"estado": "concluido", "motivo": "concluido", "total": len(marcos)}
        alvo = max(inicio + timedelta(days=restantes[0]), proximo or hoje)
        while True:
            # Como no envio: no dia previsto sai o maior marco já vencido (atrasados não viram rajada).
            marco = max(d for d in restantes if inicio + timedelta(days=d) <= alvo)
            novo_alvo = alvo
            if ultimo is not None:
                novo_alvo = max(alvo, ultimo + timedelta(days=max(1, min(2, marco - max_enviado))))
            if novo_alvo == alvo:
                break
            alvo = novo_alvo
        do_marco = [m for m in agendados if m["dias_retorno"] == marco]
        info |= {"passo": marco, "desde": inicio.isoformat(), "data": alvo.isoformat(),
                 "modelos": [m["nome"] for m in do_marco]}
        lista = do_marco
    else:
        if lead["toques"] >= config["auto_followup_max_toques"]:
            return info | {"estado": "concluido", "motivo": "concluido", "total": config["auto_followup_max_toques"]}
        alvo = proximo or hoje
        if ultimo is not None:
            alvo = max(alvo, ultimo + timedelta(days=config["auto_followup_dias"]))
            if lead["status"] == "sem interesse":
                alvo = max(alvo, ultimo + timedelta(days=min_dias_frio))
        info |= {"data": alvo.isoformat(), "modelos": [modelo["nome"]],
                 "indice": lead["toques"], "total": config["auto_followup_max_toques"]}
        lista = [modelo]
    if not _opcoes(lista, lead):
        return info | {"estado": "bloqueado", "motivo": "campo_faltando", "faltando": _campos_faltando(lista, lead)}
    if alvo <= hoje:
        alvo = hoje + timedelta(days=1)  # devido, mas barrado hoje pelo intervalo mínimo entre toques
        info["data"] = alvo.isoformat()
    return info | {"estado": "agendado"}


# ---------------------------------------------------------------- reserva (usada pelo disparo)

def candidatos_prontos(con, instante: datetime, config: dict, *, contextual: bool = True) -> list[tuple]:
    """(lead, passo_ou_marco, opcoes, origem_id) que podem receber follow-up agora, na ordem de envio."""
    hoje = instante.date()
    contextuais = []
    if contextual:
        por_contexto = modelos.modelos_retorno_contextuais(con)
        if por_contexto:
            for sit in _situacoes_abertas(con):
                avaliacao = _avaliar_situacao(sit, por_contexto, hoje, config)
                if avaliacao["estado"] == "pronto":
                    contextuais.append((sit, avaliacao["passo"], avaliacao["opcoes"], sit["origem_id"]))
    return contextuais + [(lead, marco, opcoes, None) for lead, marco, opcoes in _candidatos_legados(con, hoje, config)]


def contar_elegiveis(con, instante: datetime) -> int:
    return len(candidatos_prontos(con, instante, cfg_prosp.ler_config(con)))


def situacao_liberada(con, item, instante: datetime, config: dict) -> bool:
    """Revalida uma reserva por situação: o mesmo passo continua devido e o texto continua valendo."""
    sits = _situacoes_abertas(con, origem_id=item["followup_origem_id"], ignorar_item=item["id"])
    if not sits:
        return False
    avaliacao = _avaliar_situacao(sits[0], modelos.modelos_retorno_contextuais(con), instante.date(), config)
    return (avaliacao["estado"] == "pronto" and avaliacao["passo"] == item["dias_retorno"]
            and any(modelo_id == item["modelo_id"] and item["texto"] in textos
                    for modelo_id, textos in avaliacao["opcoes"]))


# ---------------------------------------------------------------- previsão (tela)

def _frase(p: dict, config: dict) -> str:
    estado, motivo, lead = p["estado"], p.get("motivo"), p["lead"]
    situacao = NOME_SITUACAO.get(p.get("situacao"), "")
    if estado in ("pronto", "agendado"):
        quando = "hoje (dentro do horário do chip)" if p["hoje"] else f"em {_br(p['data'])}"
        if p["sistema"] == "situacao":
            ordem = f"o {p['indice']}º follow-up de {p['total']}" if p["total"] > 1 else "o follow-up"
            return (f"Vai receber {ordem} {quando}: {p['passo']} dias depois "
                    f"{ENVIO_SITUACAO[p['situacao']]} {_br(p['desde'])}, se não responder antes.")
        if p["sistema"] == "marcos":
            desde = f" (contado da 1ª mensagem, em {_br(p['desde'])})" if p.get("desde") else ""
            return f"Vai receber o follow-up de {p['passo']} dias {quando}{desde}, se não responder antes."
        return f"Vai receber o retorno padrão {quando}, se não responder antes."
    if estado == "concluido":
        return "Já recebeu todos os follow-ups automáticos. Daqui para frente, só se você mandar."
    status = NOME_STATUS.get(lead["status"], lead["status"])
    frases = {
        "sem_modelo": f"Não vai receber: falta um modelo de follow-up {situacao} na Biblioteca.",
        "campo_faltando": "Não vai receber: o modelo usa um dado que este lead não tem ("
                          + ", ".join("{" + c + "}" for c in p.get("faltando", [])) + ").",
        "descadastrado": "Não vai receber: pediu para não receber mais mensagens.",
        "status": f"Não vai receber: o status é {status}. O follow-up {situacao} só sai enquanto o lead está "
                  + " ou ".join(NOME_STATUS[s] for s in STATUS_POR_SITUACAO.get(p.get("situacao"), ())) + ".",
        "status_legado": f"Não vai receber: o status é {status}. Nesse status o próximo passo é seu.",
        "sem_retorno": "Não vai receber: o follow-up foi cancelado (Sem retorno).",
        "em_envio": "Uma mensagem para este número está saindo agora ou aguardando confirmação.",
        "travado": "Não vai receber: o último follow-up automático não pôde sair (número sem WhatsApp).",
        "fora_do_minimo": "Não vai receber: está abaixo da nota ou das avaliações mínimas do disparo.",
        "respondeu": "Não vai receber: o cliente já respondeu. Continue a conversa por você.",
        "sem_cadencia": "Não vai receber: nenhum follow-up automático cobre este caso. Crie um follow-up "
                        "da primeira mensagem na Biblioteca.",
        "sem_marco_frio": f"Não vai receber: para quem está Sem interesse o retorno só sai a partir de "
                          f"{p.get('minimo', 0)} dias, e nenhum retorno por dia da Biblioteca chega a isso.",
        "nunca_abordado": "Ainda não recebeu a primeira mensagem.",
    }
    return frases.get(motivo, "Não vai receber follow-up automático.")


class _Avaliador:
    """Calcula uma vez o que vale para todos os leads e avalia cada um com as mesmas regras da reserva."""

    def __init__(self, con, instante: datetime):
        self.con = con
        self.hoje = instante.date()
        self.config = cfg_prosp.ler_config(con)
        self.por_contexto = modelos.modelos_retorno_contextuais(con)
        self.em_situacao = _numeros_em_situacao(con, self.por_contexto)
        self.prontos_legado = {lead["place_id"]: (marco, opcoes) for lead, marco, opcoes
                               in _candidatos_legados(con, self.hoje, self.config, self.em_situacao)}

    def avaliar(self, lead) -> dict:
        sits = _situacoes_abertas(self.con, place_id=lead["place_id"])
        situacao = _avaliar_situacao(sits[0], self.por_contexto, self.hoje, self.config) if sits else None
        if situacao is not None and _em_andamento(sits[0], self.por_contexto):
            p = situacao
        else:
            p = _prever_legado(self.con, lead, self.hoje, self.config, self.prontos_legado, self.em_situacao)
            # A situação não cobre mais o lead (sem modelo ou outro status) e a cadência por dia também não:
            # o motivo da situação explica melhor o que falta.
            if situacao is not None and p["estado"] not in ("pronto", "agendado"):
                p = situacao
        if p["estado"] in ("pronto", "agendado"):
            from leadflow.automacao import estado as est
            # a data prometida na tela é a de um dia em que o chip trabalha
            dia = est.proximo_dia_de_envio(self.config, max(date.fromisoformat(p["data"]), self.hoje))
            p["hoje"] = dia == self.hoje and p["estado"] == "pronto"
            p["data"] = dia.isoformat()
        resultado = {k: v for k, v in p.items() if k not in ("lead", "opcoes", "hoje")}
        resultado["place_id"] = lead["place_id"]
        resultado["vai"] = p["estado"] in ("pronto", "agendado")
        resultado["texto"] = _frase(p, self.config)
        return resultado


def _ficha_ativo(con, config) -> dict:
    from leadflow.automacao import estado as est
    ativo = bool(config.get("auto_followup_ativo"))
    pausa = est.ler_estado(con, "auto_followup_pausa", "") if not ativo else ""
    return {"ativo": ativo, "pausa": pausa}


def previsao_lead(con, place_id: str, instante: datetime) -> dict | None:
    lead = con.execute("SELECT * FROM leads WHERE place_id=?", (place_id,)).fetchone()
    if lead is None:
        return None
    avaliador = _Avaliador(con, instante)
    if lead["status"] in ("vendido", "descartado", "arquivado"):
        resultado = {"place_id": place_id, "estado": "bloqueado", "motivo": lead["status"], "vai": False,
                     "texto": f"{NOME_STATUS[lead['status']]}: não recebe follow-up automático."}
    elif lead["status"] == "novo" or not lead["destinatario"]:
        motivo = "nunca_abordado" if lead["destinatario"] else "sem_whatsapp"
        texto = ("Ainda não recebeu a primeira mensagem." if lead["destinatario"]
                 else "Sem número de WhatsApp: não recebe mensagens automáticas.")
        resultado = {"place_id": place_id, "estado": "bloqueado", "motivo": motivo, "vai": False, "texto": texto}
    else:
        resultado = avaliador.avaliar(lead)
    return resultado | _ficha_ativo(con, avaliador.config)


def painel_followups(con, instante: datetime, dias: int = 30) -> dict:
    """Próximos follow-ups automáticos (até `dias` à frente) e leads que deviam receber mas não vão."""
    avaliador = _Avaliador(con, instante)
    limite = (avaliador.hoje + timedelta(days=dias)).isoformat()
    leads = con.execute(f"""
        SELECT l.* FROM leads l
        WHERE l.destinatario<>'' AND l.status IN {STATUS_ACOMPANHADOS}
          AND EXISTS (SELECT 1 FROM mensagens m WHERE m.place_id=l.place_id AND m.autor='eu' AND m.situacao='enviada')
    """).fetchall()
    proximos, atencao = [], []
    for lead in leads:
        p = avaliador.avaliar(lead)
        p |= {"nome": lead["nome"], "status": lead["status"], "cidade": lead["cidade"]}
        if p["vai"] and p["data"] <= limite:
            proximos.append(p)
        elif p.get("motivo") in BLOQUEIOS_ATENCAO:
            atencao.append(p)
    proximos.sort(key=lambda p: (p["data"], p["nome"] or ""))
    atencao.sort(key=lambda p: p["nome"] or "")
    return {"hoje": avaliador.hoje.isoformat(), "dias": dias, "proximos": proximos, "atencao": atencao,
            **_ficha_ativo(con, avaliador.config)}
