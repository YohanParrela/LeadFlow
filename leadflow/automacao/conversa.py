"""IA que continua a conversa: quando pode escrever, rascunhos para aprovação e reserva da resposta aprovada.

A IA só sugere o texto. O que ela pode fazer é decidido aqui. A aprovação é do usuário no Telegram ou, com
`ia_sozinha` ligada, automática.
"""
import re
import secrets
from datetime import datetime

from leadflow.automacao import estado as est
from leadflow.automacao import respostas
from leadflow.prospeccao import previa
from leadflow.prospeccao.erros import ConflitoProspeccao

MAX_RESPOSTAS_IA = 4
LIMITE_TEXTO = 1000
ENCERRAMENTO = "Tudo bem, obrigado pelo retorno."
# Fixo porque a IA repetia "Aqui é o Fulano, faço sites" para quem tinha acabado de ler isso.
CONFIRMAR_DONO = "Tudo bem! É você quem cuida dessa parte de site por aí?"
PALAVRAS_CUMPRIMENTO = set("oi ola opa bom boa dia tarde noite tudo bem e vc voce como vai em no o que posso podemos ajudar te lhe".split())
# Fixo porque a IA já respondeu, a quem perguntou se era robô, que quem falava era o profissional.
SOU_ROBO = ("Sou um assistente virtual e respondo as primeiras mensagens por aqui. "
            "Prefere falar direto com o responsável pelos sites?")
# Fixo porque leva o link, que a IA é proibida de escrever.
PREVIA = ("Fiz esta prévia do site de vocês: {link}\n\n"
          "É um primeiro rascunho: as fotos e os textos certos entram depois. O que achou?")
# situação lida pela IA: (o que fazer, classe usada para atualizar o status do lead)
SITUACOES = {
    "dono": ("responder", None),
    "atendente": ("responder", None),
    "quem_e": ("responder", None),
    "explicar": ("responder", None),  # não entendeu a apresentação ("mas você faz o quê?"): explica uma única vez
    "robo": ("responder", None),
    "insistir": ("responder", None),  # primeiro "não" do dono: uma única tentativa educada
    "recusa": ("responder", "sem_interesse"),
    "pediu_exemplo": ("chamar", "interessado"),
    "preco": ("chamar", "interessado"),
    "fechar": ("chamar", "interessado"),
    "automatica": ("ignorar", None),
    "outro": ("chamar", None),
}
# Promessas que só o usuário pode fazer (preço, prazo, desconto, garantia, link, ligação, exemplo que ainda não existe)
# e lacunas que a IA deixou sem preencher, como "[nome]".
_PROIBIDO = re.compile(
    r"[\[\]{}<>]|r\$|\b\d+\s*(?:reais|%|por cento|x\b|dias?\b|horas?\b|semanas?\b)|https?://|www\.|garant|descont"
    r"|\bj[aá]\s+(?:montei|fiz|criei|preparei|deixei)\b"
    r"|\b(?:posso|vou|eu)\s+(?:te\s+|lhe\s+)?(?:ligar|ligue|ligo)\b"
    r"|\bn[aã]o\s+(?:é|e|sou|somos)\s+(?:um\s+|uma\s+)?(?:rob[oô]|ia\b|intelig|bot\b|autom)|\bsou\s+(?:humano|uma pessoa|de verdade)", re.I)


def texto_permitido(texto: str) -> bool:
    return bool(texto.strip()) and len(texto) <= 550 and not _PROIBIDO.search(texto)


def _chegou_outra(con, destinatario: str, mensagem_id: int) -> bool:
    return con.execute("""
        SELECT 1 FROM mensagens WHERE destinatario=? AND id>? AND autor='cliente' AND situacao='recebida' LIMIT 1
    """, (destinatario, mensagem_id)).fetchone() is not None


def _contato_negado(con, destinatario: str) -> bool:
    return con.execute("SELECT 1 FROM destinatarios WHERE telefone=? AND contato='negada'",
                       (destinatario,)).fetchone() is not None


def _so_cumprimento(texto: str) -> bool:
    palavras = re.findall(r"\w+", respostas._sem_acentos(texto))
    return bool(palavras) and set(palavras) <= PALAVRAS_CUMPRIMENTO


def preparar(con, place_id: str, mensagem_id: int) -> dict | None:
    """Decide sem a IA. None = nada a fazer; `chamar` = é com o usuário; `historico` = a IA pode sugerir."""
    lead = con.execute("SELECT * FROM leads WHERE place_id=?", (place_id,)).fetchone()
    msg = con.execute("""
        SELECT tipo, destinatario FROM mensagens WHERE id=? AND place_id=? AND autor='cliente' AND situacao='recebida'
    """, (mensagem_id, place_id)).fetchone()
    if lead is None or msg is None or not msg["destinatario"]:
        return None
    destinatario = msg["destinatario"]
    # Uma mensagem mais nova cuida da conversa inteira.
    if _chegou_outra(con, destinatario, mensagem_id) or _contato_negado(con, destinatario):
        return None
    # O áudio da campanha já é a resposta.
    if con.execute("SELECT 1 FROM fila WHERE destinatario=? AND tipo='audio' AND estado IN ('pendente','aberto','incerto')",
                   (destinatario,)).fetchone():
        return None
    if lead["status"] != "respondeu" or con.execute(
            "SELECT 1 FROM rascunhos WHERE destinatario=? AND estado='chamou' LIMIT 1", (destinatario,)).fetchone():
        return {"chamar": "Essa conversa já está com você."}
    if con.execute("""
        SELECT 1 FROM mensagens m WHERE m.destinatario=? AND m.autor='eu' AND m.situacao='enviada'
          AND m.canal<>'evolution' AND m.id>(SELECT MIN(id) FROM mensagens
              WHERE destinatario=m.destinatario AND autor='cliente' AND situacao='recebida') LIMIT 1
    """, (destinatario,)).fetchone():
        return {"chamar": "Você já entrou nessa conversa."}
    # O LeadFlow não vê o que foi conversado antes pelo celular: sem saber disso, a IA se apresentaria de novo.
    desde = est.ler_estado(con, "ia_desde")
    primeira = con.execute("""
        SELECT autor, canal, quando FROM mensagens
        WHERE (destinatario=? OR place_id=?) AND situacao IN ('enviada', 'recebida') ORDER BY quando, id LIMIT 1
    """, (destinatario, place_id)).fetchone()
    if not desde or primeira["autor"] != "eu" or primeira["canal"] != "evolution" or primeira["quando"] < desde:
        return {"chamar": "Essa conversa começou antes de você ligar a IA ou fora do disparo automático.", "antiga": True}
    if msg["tipo"] != "texto":
        return {"chamar": "O cliente mandou áudio, foto ou arquivo."}
    # Só conta o que saiu: uma resposta aprovada e cancelada porque a conversa andou nunca chegou ao cliente.
    ja_enviou = {r[0] for r in con.execute("""
        SELECT r.situacao FROM rascunhos r JOIN fila f ON f.rascunho_id=r.id
        WHERE r.destinatario=? AND f.estado IN ('aberto', 'incerto', 'enviado')
    """, (destinatario,))}
    if "recusa" in ja_enviou:
        return {"chamar": "A IA já se despediu nessa conversa e o cliente escreveu de novo."}
    enviadas = con.execute("""
        SELECT COUNT(*) FROM mensagens WHERE destinatario=? AND etapa='resposta_ia' AND situacao='enviada'
    """, (destinatario,)).fetchone()[0]
    if enviadas >= MAX_RESPOSTAS_IA:
        return {"chamar": f"A IA já mandou {enviadas} mensagens nessa conversa."}
    historico = con.execute("""
        SELECT autor, texto FROM (
            SELECT id, autor, texto FROM mensagens
            WHERE (destinatario=? OR place_id=?) AND id<=? AND situacao IN ('enviada', 'recebida')
            ORDER BY id DESC LIMIT 12
        ) ORDER BY id
    """, (destinatario, place_id, mensagem_id)).fetchall()
    abertura = " ".join(m["texto"] for m in historico if m["autor"] == "cliente")
    return {"lead": dict(lead), "historico": [dict(m) for m in historico],
            "ja_apresentou": "dono" in ja_enviou, "ja_insistiu": "insistir" in ja_enviou,
            "ja_disse": bool(ja_enviou & {"dono", "quem_e"}) or any(
                m["autor"] == "eu" and re.search(r"\bfaço sites\b", m["texto"], re.I) for m in historico), "ja_explicou": "explicar" in ja_enviou,
            "previa": previa.link(dict(lead)), "cumprimentou": not ja_enviou and _so_cumprimento(abertura)}


def interpretar(decisao: dict | None, ja_insistiu: bool = False, ja_apresentou: bool = False,
                ja_disse: bool = False, ja_explicou: bool = False, cumprimentou: bool = False, link_previa: str = "") -> dict:
    """Aplica as regras fixas ao que a IA devolveu: {acao, situacao, classe, texto, resumo}."""
    d = decisao or {}
    situacao = d.get("situacao") if d.get("situacao") in SITUACOES else "outro"
    texto, resumo = d.get("texto") or "", d.get("resumo") or ""
    if cumprimentou and ja_disse and situacao in ("quem_e", "explicar", "outro"):
        situacao, texto = "quem_e", CONFIRMAR_DONO
    elif situacao in ("quem_e", "explicar"):  # a mesma dúvida, antes ou depois de dizer o que faz
        situacao = "explicar" if ja_disse or ja_apresentou else "quem_e"
    # No segundo "não" a conversa acaba. A despedida é fixa: a IA já errou o nome e tentou perguntar de novo.
    if situacao == "insistir" and ja_insistiu or situacao == "recusa":
        situacao, texto = "recusa", ENCERRAMENTO
    elif situacao == "robo":
        texto = SOU_ROBO
    elif situacao == "dono" and ja_disse:  # a mensagem anterior já trouxe nome e serviço
        texto = re.sub(r"^[^.!?]*\bfaço sites\b[^.!?]*[.!]\s*", "", texto, flags=re.I)
    acao, classe = SITUACOES[situacao]
    if situacao == "pediu_exemplo" and link_previa:
        acao, texto = "responder", PREVIA.format(link=link_previa)
    if not decisao:
        resumo = "A IA não conseguiu ler essa resposta."
    elif situacao == "dono" and ja_apresentou or situacao == "explicar" and ja_explicou:  # cada uma sai uma vez só
        acao, situacao = "chamar", "outro"
    elif acao == "responder" and situacao != "pediu_exemplo" and not texto_permitido(texto):
        acao, resumo = "chamar", "A sugestão da IA saiu das regras e foi descartada. " + resumo
    return {"acao": acao, "situacao": situacao, "classe": classe, "resumo": resumo.strip(),
            "texto": texto.strip() if acao == "responder" else None}


def registrar(con, place_id: str, mensagem_id: int, instante: datetime, *, acao: str, situacao: str = "",
              texto: str | None = None, resumo: str = "") -> int | None:
    """Guarda o rascunho ou o aviso. O Telegram é avisado depois, a partir desta tabela."""
    with con:
        con.execute("BEGIN IMMEDIATE")
        msg = con.execute("SELECT destinatario FROM mensagens WHERE id=?", (mensagem_id,)).fetchone()
        if msg is None or _chegou_outra(con, msg["destinatario"], mensagem_id):
            return None
        con.execute("UPDATE rascunhos SET estado='vencido', decidido_em=? WHERE destinatario=? AND estado='aguardando'",
                    (instante.isoformat(" ", "seconds"), msg["destinatario"]))
        cur = con.execute("""
            INSERT INTO rascunhos (place_id, destinatario, mensagem_id, situacao, texto, resumo, estado, criado_em)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(mensagem_id) DO NOTHING
        """, (place_id, msg["destinatario"], mensagem_id, situacao, texto, resumo[:500],
              "aguardando" if acao == "responder" else "chamou", instante.isoformat(" ", "seconds")))
        return cur.lastrowid if cur.rowcount else None


def _rascunho_aguardando(con, rascunho_id: int):
    r = con.execute("SELECT * FROM rascunhos WHERE id=?", (rascunho_id,)).fetchone()
    if r is None or r["estado"] != "aguardando":
        raise ConflitoProspeccao("rascunho_finalizado", "Essa sugestão já foi resolvida ou perdeu a validade.")
    return r


def aprovar(con, rascunho_id: int, instante: datetime, texto: str | None = None) -> None:
    """Põe a resposta na fila do chip. `texto` substitui a sugestão quando o usuário corrige."""
    if texto is not None and (not texto.strip() or len(texto) > LIMITE_TEXTO):
        raise ValueError(f"O texto deve ter de 1 a {LIMITE_TEXTO} caracteres.")
    quando = instante.isoformat(" ", "seconds")
    with con:
        con.execute("BEGIN IMMEDIATE")
        r = _rascunho_aguardando(con, rascunho_id)
        final = (texto or r["texto"]).strip()
        con.execute("UPDATE rascunhos SET estado='aprovado', texto=?, decidido_em=? WHERE id=?",
                    (final, quando, rascunho_id))
        con.execute("""
            INSERT INTO fila (campanha_id, place_id, destinatario, ordem, automatico, texto, tipo, rascunho_id)
            VALUES (NULL, ?, ?, 0, 1, ?, 'followup', ?)
        """, (r["place_id"], r["destinatario"], final, rascunho_id))


def descartar(con, rascunho_id: int, instante: datetime) -> None:
    """O usuário assume: a IA não volta a escrever nessa conversa."""
    with con:
        con.execute("BEGIN IMMEDIATE")
        _rascunho_aguardando(con, rascunho_id)
        con.execute("UPDATE rascunhos SET estado='chamou', decidido_em=? WHERE id=?",
                    (instante.isoformat(" ", "seconds"), rascunho_id))


def reservar_resposta(con, instante: datetime) -> dict | None:
    """Próxima resposta aprovada, dentro da transação de `disparo.reservar`."""
    itens = con.execute("""
        SELECT f.id, f.destinatario, f.texto, r.mensagem_id, r.situacao, l.status, l.destinatario AS atual
        FROM fila f JOIN rascunhos r ON r.id=f.rascunho_id JOIN leads l ON l.place_id=f.place_id
        WHERE f.estado='pendente' AND NOT EXISTS (
            SELECT 1 FROM fila o WHERE o.destinatario=f.destinatario AND o.estado IN ('aberto', 'incerto'))
        ORDER BY f.id
    """).fetchall()
    for item in itens:
        # Se a conversa andou depois da aprovação, o texto pode não fazer mais sentido.
        esperados = ("interessado",) if item["situacao"] == "pediu_exemplo" else ("respondeu", "sem interesse")
        if (item["status"] not in esperados or item["atual"] != item["destinatario"]
                or _contato_negado(con, item["destinatario"])
                or con.execute("""
                    SELECT 1 FROM mensagens WHERE destinatario=? AND id>? AND situacao IN ('enviada','recebida') LIMIT 1
                """, (item["destinatario"], item["mensagem_id"])).fetchone()):
            con.execute("UPDATE fila SET estado='pulado', motivo='conversa_andou', finalizado_em=? WHERE id=?",
                        (instante.isoformat(" ", "seconds"), item["id"]))
            continue
        chave = secrets.token_urlsafe(16)
        con.execute("UPDATE fila SET estado='aberto', chave=?, aberto_em=? WHERE id=?",
                    (chave, instante.isoformat(" "), item["id"]))
        return {"item": {"id": item["id"], "chave": chave}, "telefone": item["destinatario"],
                "texto": item["texto"], "campanha_id": None, "tipo": "resposta"}
    return None


def situacao_na_tela(con, destinatario: str) -> dict | None:
    """Quem está com a conversa, para a tela Hoje: {com_voce, texto}."""
    r = con.execute("""
        SELECT r.estado, r.resumo, f.estado AS envio FROM rascunhos r LEFT JOIN fila f ON f.rascunho_id=r.id
        WHERE r.destinatario=? ORDER BY r.id DESC LIMIT 1
    """, (destinatario,)).fetchone()
    if r is None or r["estado"] == "vencido":
        return None
    if r["estado"] == "chamou":
        return {"com_voce": True, "texto": r["resumo"] or "A IA deixou essa conversa com você."}
    if r["estado"] == "aguardando":
        return {"com_voce": True, "texto": "A sugestão da IA espera sua aprovação."}
    if r["envio"] == "incerto":
        return {"com_voce": True, "texto": "Não sei se a resposta da IA saiu. Confira no celular."}
    if r["envio"] in ("pulado", "bloqueado"):
        return {"com_voce": True, "texto": "A resposta da IA não saiu."}
    texto = "A IA respondeu." if r["envio"] == "enviado" else "A IA vai responder."
    return {"com_voce": False, "texto": f"{texto} {r['resumo']}".strip()}


def sem_aviso(con) -> list[dict]:
    """Rascunhos e avisos que ainda não chegaram ao Telegram, do mais antigo para o mais novo."""
    return [dict(r) for r in con.execute("""
        SELECT r.*, l.nome, l.cidade, m.texto AS mensagem FROM rascunhos r
        JOIN leads l ON l.place_id=r.place_id JOIN mensagens m ON m.id=r.mensagem_id
        WHERE r.telegram_id IS NULL AND r.estado IN ('aguardando', 'chamou') ORDER BY r.id
    """)]


def nao_enviadas(con) -> list[dict]:
    """Respostas aprovadas que não saíram e ainda não foram avisadas."""
    return [dict(r) for r in con.execute("""
        SELECT f.id, f.texto, f.motivo, f.estado, l.nome FROM fila f JOIN leads l ON l.place_id=f.place_id
        JOIN rascunhos r ON r.id=f.rascunho_id
        WHERE f.estado IN ('pulado', 'bloqueado', 'incerto') AND r.falha_avisada=0 ORDER BY f.id
    """)]


def marcar_falha_avisada(con, item_id: int) -> None:
    with con:
        con.execute("UPDATE rascunhos SET falha_avisada=1 WHERE id=(SELECT rascunho_id FROM fila WHERE id=?)", (item_id,))


def guardar_telegram(con, rascunho_id: int, telegram_id: int) -> None:
    with con:
        con.execute("UPDATE rascunhos SET telegram_id=? WHERE id=?", (telegram_id, rascunho_id))


def rascunho_do_telegram(con, telegram_id: int) -> int | None:
    r = con.execute("SELECT id FROM rascunhos WHERE telegram_id=?", (telegram_id,)).fetchone()
    return r["id"] if r else None
