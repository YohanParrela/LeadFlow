"""Processamento de respostas recebidas via Evolution/n8n: promoção a Respondeu, descadastro e fila de áudio."""
import json
import re
import unicodedata
from datetime import datetime, timedelta

from leadflow.automacao import estado as est
from leadflow.prospeccao import config as cfg_prosp

_DESCADASTRO_EXATO = {"sair", "pare", "parar", "stop", "descadastrar", "cancelar"}
_DESCADASTRO_RE = re.compile(
    r"\b(?:"
    r"nao quero mais(?:\s+receber)?|"
    r"nao (?:quero|queremos|desejo|desejamos)(?: mais)? receber(?: \w+){0,3} (?:mensage(?:m|ns)|msgs?|contatos?)(?! de (?:audio|voz))|"
    r"nao (?:me |nos )?(?:mand|envi|cham|procur)(?:e|em|a|ar) mais|nao me mande|nao me envie|"
    r"nao entr(?:e|em|a|ar) mais em contato|nao autoriz(?:o|amos|ei)|me deix(?:a|e|em) em paz|"
    r"par[ae] de (?:me )?(?:mandar|enviar|chamar|escrever)|parar de receber|"
    r"(?:tir|retir|remov|exclu)(?:e|em|a|am|i|ir|ar|er) (?:me |nos )?d(?:a|o|e|ess[ae]|est[ae]) (?:sua |seu )?"
    r"(?:lista|crm|cadastro|contatos)|"
    r"(?:tir|retir|remov|exclu|apag)(?:e|em|a|am|i|ir|ar|er) (?:o )?(?:meu|nosso) (?:numero|contato|telefone|cadastro)|"
    r"me exclu(?:a|am|i|ir)|descadastr(?:ar|e|o)|"
    r"vou (?:te |voces? )?(?:bloquear|denunciar)|bloquear esse numero|isso e spam"
    r")\b"
)
_RECUSA_AUDIO = re.compile(
    r"nao (?:obrigado|obrigada|tenho interesse|temos interesse|"
    r"precisa(?: (?:mandar|enviar))?(?: (?:o |um )?audio)?|"
    r"(?:quero|queremos)(?: receber)?(?: (?:o |um )?audio)?|"
    r"(?:pode|podes) (?:mandar|enviar)(?: (?:o |um )?audio)?|"
    r"(?:mande|manda|envie|envia)(?: (?:o |um )?audio)?)"
    r"|sem interesse|nao (?:agora|por enquanto)|(?:nao )?(?:prefiro (?:so |apenas )?|so |apenas )texto"
)


def _sem_acentos(texto: str) -> str:
    nfkd = unicodedata.normalize("NFKD", texto.lower())
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def eh_descadastro(texto: str) -> bool:
    limpo = re.sub(r"[^\w\s]", " ", _sem_acentos(texto or "")).strip()
    limpo = re.sub(r"\s+", " ", limpo)
    if not limpo:
        return False
    return limpo in _DESCADASTRO_EXATO or bool(_DESCADASTRO_RE.search(limpo))


def _candidatos_telefone(telefone: str, normalizar) -> list[str]:
    bruto = telefone.split("@", 1)[0].split(":", 1)[0]
    digitos = re.sub(r"\D", "", bruto)
    saida = []
    norm = normalizar(bruto)
    if norm:
        saida.append(norm)
    # WhatsApp no Brasil às vezes entrega JID sem o 9º dígito (55 + DDD + 8 dígitos), incluindo faixas 91xxx–95xxx.
    if digitos.startswith("55") and len(digitos) == 12 and digitos[4] != "0":
        com_nove = digitos[:4] + "9" + digitos[4:]
        if com_nove not in saida:
            saida.append(com_nove)
    elif len(digitos) == 10 and digitos[2] != "0":
        com_nove = "55" + digitos[:2] + "9" + digitos[2:]
        if com_nove not in saida:
            saida.append(com_nove)
    return saida


def _registrar_resposta_audio(con, pedido, destinatario: str, texto: str, quando: str, *, status_anterior: str) -> None:
    if pedido is None or pedido["destinatario"] != destinatario or pedido["campanha_id"] is None:
        return
    if pedido["tipo"] == "audio" or pedido["etapa"] == "pos_audio":
        return
    campanha_id, place_id = pedido["campanha_id"], pedido["place_id"]
    frases = [" ".join(re.sub(r"[^\w\s]", " ", frase).split())
              for frase in re.split(r"[.!?;\n]+", _sem_acentos(texto))]
    if any(frase == "nao" or _RECUSA_AUDIO.fullmatch(frase) for frase in frases):
        con.execute("""
            UPDATE destinatarios SET audio='recusado', audio_em=?, audio_evidencia=?
            WHERE telefone=? AND audio IN ('nao_pedido', 'pedido', 'aceito')
        """, (quando, texto[:300], destinatario))
        con.execute("""
            UPDATE fila SET estado='bloqueado', motivo='audio_recusado', finalizado_em=?
            WHERE campanha_id=? AND destinatario=? AND tipo='audio' AND audio_preparado=0
              AND estado IN ('pendente', 'aberto')
        """, (quando, campanha_id, destinatario))
        return
    if pedido["etapa"] == "pedido_audio" and pedido["audio_id"] is not None:
        audio_id = pedido["audio_id"]
        aceita_nao_pedido = 0
    elif pedido["tipo"] == "abordagem" and status_anterior == "contatado":
        row = con.execute("""
            SELECT a.id FROM campanhas c JOIN audios a ON a.id=c.audio_id
            WHERE c.id=? AND c.modo='automatico' AND c.estado<>'encerrada' AND a.arquivado=0
        """, (campanha_id,)).fetchone()
        if row is None:
            return
        audio_id = row["id"]
        aceita_nao_pedido = 1
    else:
        return
    inserido = con.execute("""
        INSERT INTO fila (campanha_id, place_id, destinatario, ordem, tipo, audio_id)
        SELECT c.id, ?, d.telefone, 0, 'audio', a.id
        FROM destinatarios d JOIN campanhas c ON c.id=?
        JOIN audios a ON a.id=c.audio_id
        WHERE d.telefone=? AND d.contato<>'negada'
          AND (d.audio='pedido' OR (?=1 AND d.audio='nao_pedido'))
          AND c.modo='automatico' AND c.estado<>'encerrada' AND a.id=? AND a.arquivado=0
        ON CONFLICT DO NOTHING
    """, (place_id, campanha_id, destinatario, aceita_nao_pedido, audio_id)).rowcount
    if inserido:
        con.execute("UPDATE destinatarios SET audio='aceito', audio_em=?, audio_evidencia=? WHERE telefone=?",
                    (quando, texto[:300], destinatario))
        cfg_prosp.registrar_evento(con, "audio_aceito", place_id, destinatario, campanha_id)


MIDIAS_RESPOSTA = {
    "audio": "[Mensagem de áudio]", "imagem": "[Imagem]", "video": "[Vídeo]",
    "documento": "[Documento]", "figurinha": "[Figurinha]",
}


def registrar_propria(con, telefone: str, texto: str, id_externo: str, *, tipo: str = "texto",
                      normalizar, instante: datetime) -> dict:
    """Guarda o que o usuário escreveu direto no celular do chip, só em conversa que o cliente já respondeu.

    É o que faz a IA parar. O eco do que o próprio LeadFlow mandou não conta.
    """
    if not isinstance(telefone, str) or not telefone.strip():
        raise ValueError("Informe o telefone da conversa.")
    if not isinstance(tipo, str) or (tipo != "texto" and tipo not in MIDIAS_RESPOSTA):
        raise ValueError("Informe um tipo de mensagem válido.")
    if not isinstance(texto, str) or (not texto.strip() and tipo == "texto"):
        raise ValueError("Informe o texto da mensagem.")
    if not isinstance(id_externo, str) or not id_externo.strip():
        raise ValueError("Informe um identificador válido da mensagem.")
    texto, id_externo = texto.strip()[:4000], id_externo.strip()
    candidatos = _candidatos_telefone(telefone, normalizar)
    if not candidatos:
        return {"ok": True, "registrada": False}
    marcas = ",".join("?" * len(candidatos))
    with con:
        con.execute("BEGIN IMMEDIATE")
        if con.execute("SELECT 1 FROM mensagens WHERE id_externo=?", (id_externo,)).fetchone():
            return {"ok": True, "registrada": False}
        # O eco pode chegar antes de o n8n confirmar o envio: o item ainda está aberto.
        for item in con.execute(f"""
            SELECT tipo, texto FROM fila WHERE destinatario IN ({marcas}) AND automatico=1 AND estado IN ('aberto', 'incerto')
        """, candidatos):
            if tipo == "audio" and item["tipo"] == "audio" or (item["texto"] or "").strip()[:4000] == texto != "":
                return {"ok": True, "registrada": False}
        conversa = con.execute(f"""
            SELECT place_id, destinatario FROM mensagens
            WHERE destinatario IN ({marcas}) AND autor='cliente' AND situacao='recebida' ORDER BY id DESC LIMIT 1
        """, candidatos).fetchone()
        if conversa is None:
            return {"ok": True, "registrada": False}
        con.execute("""
            INSERT INTO mensagens (place_id, quando, autor, texto, versao, origem, situacao, canal, tipo, id_externo, destinatario)
            VALUES (?, ?, 'eu', ?, '', 'celular', 'enviada', 'whatsapp_manual', ?, ?, ?)
        """, (conversa["place_id"], instante.isoformat(" ", "seconds"), texto or MIDIAS_RESPOSTA[tipo], tipo,
              id_externo, conversa["destinatario"]))
    return {"ok": True, "registrada": True}


def registrar_resposta(con, telefone: str, texto: str, id_externo: str | None = None, *, tipo: str = "texto",
                       normalizar, instante: datetime) -> dict:
    """Registra uma resposta recebida no WhatsApp, promove o lead para Respondeu e trata descadastros."""
    if not isinstance(telefone, str) or not telefone.strip():
        raise ValueError("Informe o telefone de quem respondeu.")
    if not isinstance(tipo, str) or (tipo != "texto" and tipo not in MIDIAS_RESPOSTA):
        raise ValueError("Informe um tipo de resposta válido.")
    if not isinstance(texto, str) or (not texto.strip() and tipo == "texto"):
        raise ValueError("Informe o texto da mensagem recebida.")
    if id_externo is not None and (not isinstance(id_externo, str) or not id_externo.strip()):
        raise ValueError("Informe um identificador válido da mensagem.")
    texto = texto.strip()[:4000]
    id_externo = id_externo.strip() if id_externo else None
    candidatos = _candidatos_telefone(telefone, normalizar)
    if not candidatos:
        return {"ok": True, "encontrado": False, "repetida": False}
    with con:
        con.execute("BEGIN IMMEDIATE")
        if id_externo and con.execute("SELECT 1 FROM mensagens WHERE id_externo=?", (id_externo,)).fetchone():
            return {"ok": True, "encontrado": True, "repetida": True}
        placeholders = ",".join("?" * len(candidatos))
        lead = con.execute(f"""
            SELECT place_id, status, destinatario, proximo_contato FROM leads
            WHERE destinatario IN ({placeholders})
            ORDER BY CASE status WHEN 'novo' THEN 1 ELSE 0 END, ultimo_contato DESC, rowid DESC
            LIMIT 1
        """, candidatos).fetchone()
        if lead is None:
            return {"ok": True, "encontrado": False, "repetida": False}
        place_id = lead["place_id"]
        destinatario = lead["destinatario"]
        status_atual = lead["status"]
        quando = instante.isoformat(" ", "seconds")
        hoje = instante.date().isoformat()
        ultimo_envio = con.execute("""
            SELECT COALESCE(origem.campanha_id, m.campanha_id) AS campanha_id,
                   COALESCE(origem.etapa, m.etapa) AS etapa, m.place_id, f.audio_id, f.destinatario, f.tipo
            FROM mensagens m
            LEFT JOIN fila retorno ON m.etapa='followup_contextual' AND retorno.chave=m.chave
            LEFT JOIN mensagens origem ON origem.id=retorno.followup_origem_id
            LEFT JOIN fila f ON f.chave=COALESCE(origem.chave, m.chave)
            WHERE (m.place_id=? OR m.place_id IN (SELECT place_id FROM leads WHERE destinatario=?))
              AND m.autor='eu' AND m.situacao='enviada'
            ORDER BY m.id DESC LIMIT 1
        """, (place_id, destinatario)).fetchone()
        campanha_id = ultimo_envio["campanha_id"] if ultimo_envio else None
        if campanha_id is None:
            camp = con.execute("""
                SELECT campanha_id FROM mensagens
                WHERE (place_id=? OR place_id IN (SELECT place_id FROM leads WHERE destinatario=?))
                  AND autor='eu' AND situacao='enviada' AND campanha_id IS NOT NULL
                ORDER BY id DESC LIMIT 1
            """, (place_id, destinatario)).fetchone()
            campanha_id = camp[0] if camp else None
        mensagem_id = con.execute("""
            INSERT INTO mensagens (place_id, quando, autor, texto, versao, origem, situacao, canal, tipo,
                                   campanha_id, id_externo, destinatario)
            VALUES (?, ?, 'cliente', ?, '', 'evolution', 'recebida', 'evolution', ?, ?, ?, ?)
        """, (place_id, quando, texto or MIDIAS_RESPOSTA[tipo], tipo, campanha_id, id_externo, destinatario)).lastrowid
        detalhe = {"id_externo": id_externo} if id_externo else {}
        cfg_prosp.registrar_evento(con, "respondeu", place_id, destinatario, campanha_id, detalhe)

        descadastro = eh_descadastro(texto)
        novo_status = status_atual
        pausou = []
        if descadastro:
            con.execute("""
                INSERT INTO destinatarios (telefone, contato, contato_em, contato_origem, contato_evidencia)
                VALUES (?, 'negada', ?, 'whatsapp_resposta', ?)
                ON CONFLICT(telefone) DO UPDATE SET
                    contato='negada', contato_em=excluded.contato_em,
                    contato_origem=excluded.contato_origem, contato_evidencia=excluded.contato_evidencia
            """, (destinatario, quando, texto[:300]))
            con.execute("""
                UPDATE fila SET estado='bloqueado', motivo='descadastrado', finalizado_em=?
                WHERE destinatario=? AND (estado='pendente'
                    OR (tipo='audio' AND estado='aberto' AND audio_preparado=0))
            """, (quando, destinatario))
            cfg_prosp.registrar_evento(con, "descadastro", place_id, destinatario, campanha_id,
                                       {"evidencia": texto[:300]})
            if status_atual != "vendido":
                novo_status = "sem interesse"
                con.execute("UPDATE leads SET status=?, proximo_contato='' WHERE place_id=?", (novo_status, place_id))
                if novo_status != status_atual:
                    cfg_prosp.registrar_evento(con, "status", place_id, destinatario,
                                               detalhe={"de": status_atual, "para": novo_status, "origem": "descadastro"})
            inicio, fim = est._limites_do_dia(instante)
            qtd_hoje = con.execute("""
                SELECT COUNT(DISTINCT destinatario) FROM eventos
                WHERE tipo='descadastro' AND quando>=? AND quando<?
            """, (inicio, fim)).fetchone()[0]
            if qtd_hoje >= 3:
                pausou = est.pausar_automaticas(con, "descadastros")
        else:
            if status_atual in ("novo", "contatado", "sem interesse", "arquivado"):
                novo_status = "respondeu"
                con.execute("UPDATE leads SET status=? WHERE place_id=?", (novo_status, place_id))
                cfg_prosp.registrar_evento(con, "status", place_id, destinatario,
                                           detalhe={"de": status_atual, "para": novo_status, "origem": "resposta",
                                                    "retorno": lead["proximo_contato"] or ""})
            if status_atual != "vendido" and (not lead["proximo_contato"] or lead["proximo_contato"] > hoje):
                con.execute("UPDATE leads SET proximo_contato=? WHERE place_id=?", (hoje, place_id))
            con.execute("""
                UPDATE fila SET estado='bloqueado', motivo='status', finalizado_em=?
                WHERE destinatario=? AND tipo='abordagem' AND estado='pendente'
            """, (quando, destinatario))
            if texto:
                _registrar_resposta_audio(con, ultimo_envio, destinatario, texto, quando, status_anterior=status_atual)
        return {
            "ok": True,
            "encontrado": True,
            "repetida": False,
            "place_id": place_id,
            "mensagem_id": mensagem_id,
            "status": novo_status,
            "descadastro": descadastro,
            "pausou": pausou,
        }


def desfazer_resposta_automatica(con, place_id: str, mensagem_id: int) -> bool:
    """Devolve aos retornos o lead que só teve a saudação do robô da empresa como resposta."""
    with con:
        con.execute("BEGIN IMMEDIATE")
        lead = con.execute("SELECT status, destinatario FROM leads WHERE place_id=?",
                           (place_id,)).fetchone()
        if lead is None or lead["status"] != "respondeu" or not lead["destinatario"]:
            return False
        destinatario = lead["destinatario"]
        # Um rascunho ou aviso mostra que uma pessoa já escreveu; mensagem mais nova cuida da conversa inteira.
        if con.execute("""
            SELECT 1 FROM rascunhos WHERE destinatario=?
            UNION ALL SELECT 1 FROM mensagens WHERE destinatario=? AND id>? AND autor='cliente' AND situacao='recebida'
        """, (destinatario, destinatario, mensagem_id)).fetchone():
            return False
        evento = con.execute("SELECT detalhe FROM eventos WHERE tipo='status' AND place_id=? ORDER BY id DESC LIMIT 1",
                             (place_id,)).fetchone()
        mudanca = json.loads(evento["detalhe"] or "{}") if evento else {}
        anterior = mudanca.get("de")
        if (mudanca.get("origem") != "resposta" or "retorno" not in mudanca
                or anterior not in ("contatado", "sem interesse")):
            return False
        con.execute("UPDATE leads SET status=?, proximo_contato=? WHERE place_id=?", (anterior, mudanca["retorno"], place_id))
        con.execute("""
            UPDATE mensagens SET followup_encerrado=1
            WHERE destinatario=? AND id<=? AND autor='cliente' AND situacao='recebida'
        """, (destinatario, mensagem_id))
        cfg_prosp.registrar_evento(con, "status", place_id, destinatario,
                                   detalhe={"de": "respondeu", "para": anterior, "origem": "automatica"})
        return True


def conversa_para_classificar(con, place_id: str, mensagem_id: int, limite: int = 12) -> list[dict] | None:
    """Conversa até a mensagem recebida, para a IA classificar; None se não há o que classificar."""
    lead = con.execute("SELECT status, destinatario FROM leads WHERE place_id=?", (place_id,)).fetchone()
    msg = con.execute("""
        SELECT tipo FROM mensagens WHERE id=? AND place_id=? AND autor='cliente' AND situacao='recebida'
    """, (mensagem_id, place_id)).fetchone()
    if lead is None or msg is None or lead["status"] != "respondeu" or msg["tipo"] != "texto":
        return None
    linhas = con.execute("""
        SELECT autor, texto FROM (
            SELECT id, autor, texto FROM mensagens
            WHERE (place_id=? OR (destinatario=? AND destinatario<>'')) AND id<=?
              AND situacao IN ('enviada', 'recebida')
            ORDER BY id DESC LIMIT ?
        ) ORDER BY id
    """, (place_id, lead["destinatario"] or "", mensagem_id, limite)).fetchall()
    return [dict(m) for m in linhas]


def aplicar_classificacao(con, place_id: str, mensagem_id: int, classe: str, instante: datetime) -> str | None:
    """Muda o status conforme a IA, só se o lead continua em Respondeu e a conversa não andou depois."""
    novo = {"interessado": "interessado", "sem_interesse": "sem interesse"}.get(classe)
    if novo is None:
        return None
    with con:
        con.execute("BEGIN IMMEDIATE")
        lead = con.execute("SELECT status, destinatario, proximo_contato FROM leads WHERE place_id=?",
                           (place_id,)).fetchone()
        if lead is None or lead["status"] != "respondeu":
            return None
        if con.execute("""
            SELECT 1 FROM mensagens WHERE id>? AND situacao IN ('enviada', 'recebida')
              AND (place_id=? OR (destinatario=? AND destinatario<>'')) LIMIT 1
        """, (mensagem_id, place_id, lead["destinatario"] or "")).fetchone():
            return None
        con.execute("UPDATE leads SET status=? WHERE place_id=?", (novo, place_id))
        if novo == "sem interesse":
            hoje = instante.date()
            if not lead["proximo_contato"] or lead["proximo_contato"] <= hoje.isoformat():
                dias = cfg_prosp.dias_proximo_followup(con, max(1, cfg_prosp.contar_toques(con, place_id)))
                con.execute("UPDATE leads SET proximo_contato=? WHERE place_id=?",
                            ((hoje + timedelta(days=dias)).isoformat(), place_id))
        cfg_prosp.registrar_evento(con, "status", place_id, lead["destinatario"] or None,
                                   detalhe={"de": "respondeu", "para": novo, "origem": "ia"})
        return novo
