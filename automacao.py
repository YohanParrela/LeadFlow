"""Ritmo e fila do disparo automático, sem chamadas externas."""

import base64
import json
import random
import re
import secrets
import unicodedata
from contextlib import nullcontext
from datetime import datetime, timedelta

import prospeccao
from prospeccao import ConflitoProspeccao

_DESCADASTRO_EXATO = {"sair", "pare", "parar", "stop", "descadastrar", "cancelar"}
_DESCADASTRO_RE = re.compile(
    r"\b(?:"
    r"nao quero mais(?:\s+receber)?|"
    r"nao mande mais|nao envie mais|nao me mande|nao me envie|"
    r"nao entre mais em contato|nao entrar mais em contato|"
    r"pare de (?:mandar|enviar|chamar|escrever)|parar de receber|"
    r"(?:me )?tir(?:e|a|ar) da lista|tir(?:e|a|ar) meu numero|"
    r"(?:me )?remov(?:a|e|er) da lista|remov(?:a|e|er) meu numero|descadastr(?:ar|e|o)|"
    r"vou bloquear|bloquear esse numero|isso e spam"
    r")\b"
)
_RECUSA_AUDIO = re.compile(
    r"nao (?:obrigado|obrigada|tenho interesse|temos interesse|"
    r"precisa(?: (?:mandar|enviar))?(?: (?:o |um )?audio)?|"
    r"(?:quero|queremos)(?: receber)?(?: (?:o |um )?audio)?|"
    r"(?:pode|podes) (?:mandar|enviar)(?: (?:o |um )?audio)?|"
    r"(?:mande|manda|envie|envia)(?: (?:o |um )?audio)?)"
    r"|sem interesse|(?:prefiro|so) texto"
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


def _registrar_resposta_audio(con, pedido, destinatario, texto, quando, *, status_anterior):
    if pedido is None or pedido["destinatario"] != destinatario or pedido["campanha_id"] is None:
        return
    if pedido["tipo"] == "audio" or pedido["etapa"] == "pos_audio":
        return
    campanha_id, place_id = pedido["campanha_id"], pedido["place_id"]
    limpo = " ".join(re.sub(r"[^\w\s]", " ", _sem_acentos(texto)).split())
    if limpo and _RECUSA_AUDIO.fullmatch(limpo):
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
        prospeccao.registrar_evento(con, "audio_aceito", place_id, destinatario, campanha_id)


def registrar_resposta(con, telefone: str, texto: str, id_externo: str | None = None, *,
                       normalizar, instante: datetime) -> dict:
    """Registra uma resposta recebida no WhatsApp, promove o lead para Respondeu e trata descadastros."""
    if not isinstance(telefone, str) or not telefone.strip():
        raise ValueError("Informe o telefone de quem respondeu.")
    if not isinstance(texto, str) or not texto.strip():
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
            SELECT m.campanha_id, m.etapa, m.place_id, f.audio_id, f.destinatario, f.tipo
            FROM mensagens m LEFT JOIN fila f ON f.chave=m.chave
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
        con.execute("""
            INSERT INTO mensagens (place_id, quando, autor, texto, versao, origem, situacao, canal, tipo,
                                   campanha_id, id_externo)
            VALUES (?, ?, 'cliente', ?, '', 'evolution', 'recebida', 'evolution', 'texto', ?, ?)
        """, (place_id, quando, texto, campanha_id, id_externo))
        detalhe = {"id_externo": id_externo} if id_externo else {}
        prospeccao.registrar_evento(con, "respondeu", place_id, destinatario, campanha_id, detalhe)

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
            prospeccao.registrar_evento(con, "descadastro", place_id, destinatario, campanha_id,
                                        {"evidencia": texto[:300]})
            if status_atual != "vendido":
                novo_status = "sem interesse"
                con.execute("UPDATE leads SET status=?, proximo_contato='' WHERE place_id=?", (novo_status, place_id))
                if novo_status != status_atual:
                    prospeccao.registrar_evento(con, "status", place_id, destinatario,
                                                detalhe={"de": status_atual, "para": novo_status, "origem": "descadastro"})
            inicio, fim = _limites_do_dia(instante)
            qtd_hoje = con.execute("""
                SELECT COUNT(DISTINCT destinatario) FROM eventos
                WHERE tipo='descadastro' AND quando>=? AND quando<?
            """, (inicio, fim)).fetchone()[0]
            if qtd_hoje >= 3:
                pausou = pausar_automaticas(con, "descadastros")
        else:
            if status_atual in ("novo", "contatado", "sem interesse"):
                novo_status = "respondeu"
                con.execute("UPDATE leads SET status=? WHERE place_id=?", (novo_status, place_id))
                prospeccao.registrar_evento(con, "status", place_id, destinatario,
                                            detalhe={"de": status_atual, "para": novo_status, "origem": "resposta"})
            if status_atual != "vendido" and (not lead["proximo_contato"] or lead["proximo_contato"] > hoje):
                con.execute("UPDATE leads SET proximo_contato=? WHERE place_id=?", (hoje, place_id))
            con.execute("""
                UPDATE fila SET estado='bloqueado', motivo='status', finalizado_em=?
                WHERE destinatario=? AND tipo='abordagem' AND estado='pendente'
            """, (quando, destinatario))
            _registrar_resposta_audio(con, ultimo_envio, destinatario, texto, quando,
                                      status_anterior=status_atual)
        return {
            "ok": True, "encontrado": True, "repetida": False,
            "place_id": place_id, "status": novo_status, "descadastro": descadastro, "pausou": pausou,
        }


def ler_estado(con, chave: str, padrao=None):
    registro = con.execute("SELECT valor FROM config WHERE chave=?", (chave,)).fetchone()
    return json.loads(registro[0]) if registro is not None else padrao


def gravar_estado(con, chave: str, valor) -> None:
    with nullcontext() if con.in_transaction else con:
        con.execute("""
            INSERT INTO config (chave, valor) VALUES (?, ?) ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor
        """, (chave, json.dumps(valor, ensure_ascii=False)))


def dentro_da_janela(config: dict, instante: datetime) -> bool:
    hora = instante.strftime("%H:%M")
    return instante.isoweekday() in prospeccao.dias_config(config["auto_dias"]) and any(
        inicio <= hora < fim for inicio, fim in prospeccao.janelas_config(config["auto_janelas"])
    )


def sortear_proximo_envio(config: dict, instante: datetime, rng: random.Random) -> datetime:
    return instante + timedelta(minutes=rng.uniform(config["auto_intervalo_min"], config["auto_intervalo_max"]))


def marcar_incertos(con, instante: datetime) -> int:
    vencimento = (instante - timedelta(minutes=10)).isoformat(" ")
    with nullcontext() if con.in_transaction else con:
        expirados_sem_audio = con.execute("""
            SELECT id FROM fila
            WHERE automatico=1 AND estado='aberto' AND tipo='audio' AND audio_preparado=0 AND aberto_em<?
        """, (vencimento,)).fetchall()
        for item in expirados_sem_audio:
            _voltar_para_fila(con, item["id"])
        return con.execute("""
            UPDATE fila SET estado='incerto' WHERE automatico=1 AND estado='aberto' AND aberto_em<?
        """, (vencimento,)).rowcount


def _limites_do_dia(instante):
    hoje = instante.date()
    return hoje.isoformat(), (hoje + timedelta(days=1)).isoformat()


def _envios_do_chip_hoje(con, instante):
    inicio, fim = _limites_do_dia(instante)
    # A exclusão de uma campanha apaga a fila, mas preserva o evento do disparo.
    # Áudios enviados como resposta a um lead que respondeu não consomem o limite diário de abordagens frias.
    return con.execute("""
        SELECT
            (SELECT COUNT(*) FROM fila
             WHERE automatico=1 AND tipo<>'audio' AND estado IN ('aberto', 'incerto', 'enviado')
               AND aberto_em>=? AND aberto_em<?)
            + (SELECT COUNT(*) FROM eventos WHERE campanha_id IS NULL AND tipo IN ('abordado', 'retorno')
               AND json_extract(detalhe, '$.reserva_em')>=? AND json_extract(detalhe, '$.reserva_em')<?)
    """, (inicio, fim, inicio, fim)).fetchone()[0]


def _reserva_campanha(con, campanha, instante, config, rng):
    for item in prospeccao._itens_pendentes(con, campanha["id"]):
        motivo = prospeccao._motivo_item(con, item)
        if motivo:
            prospeccao._bloquear_item(con, item["id"], motivo, instante)
            continue
        if prospeccao._destinatario_em_envio(con, item, automatico=True):
            continue
        lead = con.execute("SELECT nome, segmento, cidade, nota, avaliacoes, tipo, site_decisao FROM leads WHERE place_id=?",
                           (item["place_id"],)).fetchone()
        # pula empresas abaixo do mínimo configurado (ex.: nota > 4,5 e >= 50 avaliações), sem bloquear definitivo
        if not prospeccao.atende_minimo(lead, config):
            continue
        # lead com site próprio só sai depois que o Yohan olhar o site e aprovar (sites_para_revisar)
        if lead["tipo"] == "site_ruim" and lead["site_decisao"] != "mandar":
            if lead["site_decisao"] == "nao_mandar":
                prospeccao._bloquear_item(con, item["id"], "site_recusado", instante)
            continue
        texto, faltando = prospeccao.renderizar(prospeccao.escolher_versao(campanha["texto"], rng), lead)
        if faltando or not texto.strip():
            prospeccao._bloquear_item(con, item["id"], "dados_incompletos", instante)
            continue
        audio_id = campanha["audio_ativo"]
        chave = secrets.token_urlsafe(16)
        con.execute("""
            UPDATE fila SET estado='aberto', automatico=1, chave=?, aberto_em=?, texto=?, audio_id=? WHERE id=?
        """, (chave, instante.isoformat(" "), texto, audio_id, item["id"]))
        gravar_estado(con, "proximo_envio_em", sortear_proximo_envio(config, instante, rng).isoformat(" "))
        return {"item": {"id": item["id"], "chave": chave}, "telefone": item["destinatario"],
                "texto": texto, "campanha_id": campanha["id"]}
    return None


def _reservar_audio(con, campanha_id, instante, config, rng, *, envio_em_andamento):
    item = con.execute("""
        SELECT f.id, f.destinatario FROM fila f
        JOIN campanhas c ON c.id=f.campanha_id AND c.audio_id=f.audio_id
        JOIN audios a ON a.id=f.audio_id AND a.arquivado=0
        JOIN destinatarios d ON d.telefone=f.destinatario AND d.contato<>'negada' AND d.audio='aceito'
        JOIN leads l ON l.place_id=f.place_id AND l.destinatario=f.destinatario AND l.status<>'vendido'
        WHERE f.campanha_id=? AND f.tipo='audio' AND f.estado='pendente'
          AND NOT EXISTS (
              SELECT 1 FROM fila outro WHERE outro.destinatario=f.destinatario AND outro.estado IN ('aberto', 'incerto')
          )
        ORDER BY f.id LIMIT 1
    """, (campanha_id,)).fetchone()
    if item is None:
        return None
    if envio_em_andamento:
        return {"nada": True, "motivo": "envio_em_andamento"}
    chave = secrets.token_urlsafe(16)
    texto = "Mensagem de voz"
    con.execute("""
        UPDATE fila SET estado='aberto', automatico=1, chave=?, aberto_em=?, texto=? WHERE id=?
    """, (chave, instante.isoformat(" "), texto, item["id"]))
    gravar_estado(con, "proximo_envio_em", sortear_proximo_envio(config, instante, rng).isoformat(" "))
    return {"item": {"id": item["id"], "chave": chave}, "telefone": item["destinatario"],
            "texto": texto, "campanha_id": campanha_id, "tipo": "audio"}


def _candidatos_followup_prontos(con, instante: datetime, config: dict) -> list[tuple]:
    """Lista (lead, marco_ou_none, modelos_disponiveis) prontos para follow-up automático hoje."""
    incluir_frio = bool(config.get("auto_followup_sem_interesse", True))
    status_sql = "('contatado', 'sem interesse')" if incluir_frio else "('contatado')"
    hoje = instante.date()
    hoje_iso = hoje.isoformat()
    base = con.execute(f"""
        SELECT l.place_id, l.nome, l.segmento, l.cidade, l.nota, l.avaliacoes, l.destinatario,
               l.status, l.ultimo_contato, l.proximo_contato, COUNT(m.id) AS toques
        FROM leads l
        LEFT JOIN destinatarios d ON d.telefone=l.destinatario
        LEFT JOIN mensagens m ON m.place_id=l.place_id AND m.autor='eu' AND m.situacao='enviada'
        WHERE l.status IN {status_sql}
          AND l.destinatario<>''
          AND l.proximo_contato<>''
          AND COALESCE(d.contato, 'desconhecida')<>'negada'
          AND (
              (l.status='contatado' AND NOT EXISTS (
                  SELECT 1 FROM mensagens mc
                  WHERE (mc.place_id=l.place_id OR mc.place_id IN (SELECT place_id FROM leads WHERE destinatario=l.destinatario))
                    AND mc.autor='cliente' AND mc.situacao='recebida'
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
    """).fetchall()

    agendados = prospeccao.modelos_retorno_agendados(con)
    prontos = []
    if agendados:
        por_dia: dict[int, list[dict]] = {}
        for m in agendados:
            por_dia.setdefault(m["dias_retorno"], []).append(m)
        marcos = sorted(por_dia)
        min_dias_frio = int(config.get("auto_followup_sem_interesse_min_dias") or 0)
        for lead in base:
            if not prospeccao.atende_minimo(lead, config):
                continue
            inicio = prospeccao.data_primeira_abordagem(con, lead["place_id"], lead["destinatario"])
            if inicio is None:
                continue
            ultimo = prospeccao._parse_data_iso(lead["ultimo_contato"])
            if ultimo is not None and ultimo >= hoje:
                continue
            dias_desde_inicio = (hoje - inicio).days
            max_enviado = prospeccao.max_dia_retorno_enviado(con, lead["place_id"], inicio)
            min_marco = min_dias_frio if lead["status"] == "sem interesse" else 0
            devidos = [d for d in marcos if d > max_enviado and d >= min_marco and dias_desde_inicio >= d]
            if not devidos:
                continue
            marco = max(devidos)
            gap_min = min(2, marco - max_enviado)
            if ultimo is not None and (hoje - ultimo).days < gap_min:
                continue
            prontos.append((lead, marco, por_dia[marco]))
        return prontos

    # fallback: modelo único de retorno (quando ainda não há modelos configurados com dias_retorno)
    modelo_id = config.get("auto_followup_modelo_id")
    if not modelo_id:
        return []
    modelo = con.execute(
        "SELECT id, nome, texto, dias_retorno FROM modelos WHERE id=? AND etapa='retorno' AND arquivado=0",
        (modelo_id,),
    ).fetchone()
    if modelo is None:
        return []
    corte_ultimo = (hoje - timedelta(days=config["auto_followup_dias"])).isoformat()
    max_toques = config["auto_followup_max_toques"]
    mod_dict = dict(modelo)
    for lead in base:
        if not prospeccao.atende_minimo(lead, config):
            continue
        if lead["toques"] >= max_toques:
            continue
        if not lead["proximo_contato"] or lead["proximo_contato"] > hoje_iso:
            continue
        if not lead["ultimo_contato"] or lead["ultimo_contato"] > corte_ultimo:
            continue
        prontos.append((lead, None, [mod_dict]))
    return prontos


def contar_elegiveis_followup(con, instante: datetime) -> int:
    config = prospeccao.ler_config(con)
    return len(_candidatos_followup_prontos(con, instante, config))


def _reservar_followup(con, instante, config, rng):
    """Reserva um follow-up automático (por dia 3/5/7/15/30 ou modelo padrão) quando ativado em Configurações."""
    if not config.get("auto_followup_ativo"):
        return None
    for lead, marco, modelos in _candidatos_followup_prontos(con, instante, config):
        modelo = rng.choice(modelos)
        texto, faltando = prospeccao.renderizar(prospeccao.escolher_versao(modelo["texto"], rng), lead)
        if faltando or not texto.strip():
            continue
        chave = secrets.token_urlsafe(16)
        item_id = con.execute("""
            INSERT INTO fila (campanha_id, place_id, destinatario, ordem, estado, chave, aberto_em,
                              automatico, texto, tipo, modelo_id, dias_retorno)
            VALUES (NULL, ?, ?, 0, 'aberto', ?, ?, 1, ?, 'followup', ?, ?)
        """, (lead["place_id"], lead["destinatario"], chave, instante.isoformat(" "),
              texto, modelo["id"], marco)).lastrowid
        gravar_estado(con, "proximo_envio_em", sortear_proximo_envio(config, instante, rng).isoformat(" "))
        resp = {"item": {"id": item_id, "chave": chave}, "telefone": lead["destinatario"],
                "texto": texto, "campanha_id": None, "tipo": "followup"}
        if marco is not None:
            resp["dias_retorno"] = marco
        return resp
    return None


def _conectando_ha_muito(con, instante):
    desde = ler_estado(con, "conexao_em")
    return desde is not None and instante - datetime.fromisoformat(desde) >= timedelta(minutes=5)


def _pausar_por_desconexao(con):
    if prospeccao.ler_config(con)["pausar_ao_desconectar"]:
        return pausar_automaticas(con, "desconectado")
    return []


def reservar(con, instante: datetime, rng: random.Random) -> dict:
    with con:
        con.execute("BEGIN IMMEDIATE")
        marcar_incertos(con, instante)
        conexao = ler_estado(con, "conexao_estado")
        if conexao == "connecting":
            if not _conectando_ha_muito(con, instante):
                return {"nada": True, "motivo": "conectando"}
            _pausar_por_desconexao(con)
        if conexao != "open":
            return {"nada": True, "motivo": "desconectado"}
        campanhas = con.execute("""
            SELECT c.id, c.limite_diario, m.texto, m.etapa, a.id AS audio_ativo,
                   (SELECT COUNT(*) FROM fila f WHERE f.campanha_id=c.id AND f.tipo='audio'
                    AND (f.estado IN ('aberto', 'incerto') OR
                         (f.estado='enviado' AND f.aberto_em>=? AND f.aberto_em<?))) AS audios_hoje
            FROM campanhas c JOIN modelos m ON m.id=c.modelo_id LEFT JOIN audios a ON a.id=c.audio_id AND a.arquivado=0
            WHERE c.modo='automatico' AND c.estado='ativa'
            ORDER BY (
                SELECT COUNT(*) FROM fila f WHERE f.campanha_id=c.id AND f.automatico=1
                    AND f.estado IN ('aberto', 'incerto', 'enviado') AND f.aberto_em>=? AND f.aberto_em<?
            ), c.id
        """, _limites_do_dia(instante) * 2).fetchall()
        config = prospeccao.ler_config(con)
        followup_ativo = bool(config.get("auto_followup_ativo")
                              and (prospeccao.modelos_retorno_agendados(con) or config.get("auto_followup_modelo_id")))
        if not campanhas and not followup_ativo:
            return {"nada": True, "motivo": "sem_campanha"}
        if not dentro_da_janela(config, instante):
            return {"nada": True, "motivo": "fora_da_janela"}
        proximo = ler_estado(con, "proximo_envio_em")
        if proximo and datetime.fromisoformat(proximo) > instante:
            return {"nada": True, "motivo": "intervalo"}
        abertos = con.execute("SELECT tipo FROM fila WHERE automatico=1 AND estado='aberto'").fetchall()
        if any(row["tipo"] == "audio" for row in abertos):
            return {"nada": True, "motivo": "envio_em_andamento"}
        # Respostas em áudio têm prioridade e não ficam barradas pelo limite diário de abordagens frias.
        for campanha in campanhas:
            reserva = _reservar_audio(con, campanha["id"], instante, config, rng,
                                      envio_em_andamento=bool(abertos))
            if reserva is not None:
                return reserva
        if _envios_do_chip_hoje(con, instante) >= config["auto_limite_diario"]:
            return {"nada": True, "motivo": "limite"}
        com_saldo = []
        for campanha in campanhas:
            _, usados, limite = prospeccao._limite_fila(con, campanha["id"], campanha["limite_diario"],
                                                       hoje=instante.date())
            if usados < limite:
                com_saldo.append(campanha)
        for campanha in com_saldo:
            reserva = _reserva_campanha(con, campanha, instante, config, rng)
            if reserva is not None:
                return reserva
        if followup_ativo:
            reserva_fu = _reservar_followup(con, instante, config, rng)
            if reserva_fu is not None:
                return reserva_fu
        if campanhas and not com_saldo:
            return {"nada": True, "motivo": "limite"}
        aguardando = con.execute(f"""
            SELECT 1 FROM fila f JOIN leads l ON l.place_id=f.place_id JOIN campanhas c ON c.id=f.campanha_id
            WHERE c.modo='automatico' AND c.estado='ativa' AND f.estado='pendente' AND {prospeccao.AGUARDA_REVISAO}
            LIMIT 1
        """).fetchone()
        return {"nada": True, "motivo": "revisar" if aguardando else "vazia"}


def _item_automatico(con, item_id):
    item = prospeccao._buscar_item(con, item_id)
    if not item["automatico"]:
        raise ConflitoProspeccao("item_manual", "Esse item não foi reservado pelo disparo automático.")
    return item


def _confirmar(con, item, texto, id_externo=None):
    resultado = prospeccao._confirmar_envio_fila(con, item, texto, canal="evolution", id_externo=id_externo)
    if not resultado["repetida"]:
        gravar_estado(con, "falhas_seguidas", 0)
    return {"ok": True}


def preparar_audio(con, item_id: int, chave: str) -> dict:
    with con:
        con.execute("BEGIN IMMEDIATE")
        instante = prospeccao.agora()
        item = _item_automatico(con, item_id)
        prospeccao._validar_chave_item(item, chave)
        if (item["tipo"] != "audio" or item["estado"] != "aberto" or item["audio_preparado"]
                or instante >= datetime.fromisoformat(item["aberto_em"]) + timedelta(minutes=2)):
            raise ConflitoProspeccao("audio_indisponivel", "Esse áudio não tem uma reserva válida para envio.")
        audio = con.execute("""
            SELECT a.* FROM audios a JOIN campanhas c ON c.audio_id=a.id
            JOIN destinatarios d ON d.telefone=? AND d.contato<>'negada' AND d.audio='aceito'
            JOIN leads l ON l.place_id=? AND l.destinatario=d.telefone AND l.status<>'vendido'
            WHERE a.id=? AND a.arquivado=0 AND c.id=? AND c.estado='ativa' AND c.modo='automatico'
        """, (item["destinatario"], item["place_id"], item["audio_id"], item["campanha_id"])).fetchone()
        if item["estado_campanha"] == "pausada" or ler_estado(con, "conexao_estado") != "open":
            _voltar_para_fila(con, item_id)
        elif audio is None:
            prospeccao._bloquear_item(con, item_id, "audio_indisponivel", instante)
        else:
            try:
                dados = prospeccao.ler_audio_cadastrado(audio)
            except ValueError as e:
                _voltar_para_fila(con, item_id)
                con.execute("""
                    UPDATE campanhas SET estado='pausada', pausa_motivo='arquivo_audio', atualizada_em=? WHERE id=?
                """, (instante.isoformat(" ", "seconds"), item["campanha_id"]))
                prospeccao.registrar_evento(con, "falha_envio", item["place_id"], item["destinatario"],
                                           item["campanha_id"], {"motivo": "arquivo_audio", "detalhe": str(e)})
            else:
                con.execute("UPDATE fila SET audio_preparado=1 WHERE id=?", (item_id,))
                return {"audio": base64.b64encode(dados).decode("ascii")}
    raise ConflitoProspeccao("audio_indisponivel", "O áudio não está disponível para envio.")


def confirmar(con, item_id: int, chave: str, texto: str, id_externo: str) -> dict:
    if not isinstance(id_externo, str) or not id_externo.strip():
        raise ValueError("Informe o identificador da mensagem na Evolution.")
    with con:
        con.execute("BEGIN IMMEDIATE")
        item = _item_automatico(con, item_id)
        prospeccao._validar_chave_item(item, chave)
        if item["estado"] not in ("aberto", "incerto", "enviado"):
            raise ConflitoProspeccao("item_finalizado", "Esse item já saiu da fila.")
        if item["tipo"] == "audio" and not item["audio_preparado"] and item["estado"] != "enviado":
            raise ConflitoProspeccao("audio_indisponivel", "O áudio ainda não foi preparado para envio.")
        if item["audio_id"] is not None:
            texto = item["texto"]
        prospeccao._validar_texto_envio(texto)
        return _confirmar(con, item, texto, id_externo)


def _voltar_para_fila(con, item_id):
    con.execute("""
        UPDATE fila SET estado='pendente', motivo='', chave=NULL, aberto_em=NULL, finalizado_em=NULL,
                        automatico=0, texto=NULL, audio_preparado=0 WHERE id=?
    """, (item_id,))


def pausar_automaticas(con, motivo: str) -> list[int]:
    iniciar = not con.in_transaction
    with con if iniciar else nullcontext():
        if iniciar:
            con.execute("BEGIN IMMEDIATE")
        ids = [linha[0] for linha in con.execute("""
            SELECT id FROM campanhas WHERE modo='automatico' AND estado='ativa' ORDER BY id
        """)]
        con.execute("""
            UPDATE campanhas SET estado='pausada', pausa_motivo=?, atualizada_em=?
            WHERE modo='automatico' AND estado='ativa'
        """, (motivo, prospeccao.agora().isoformat(" ", "seconds")))
        if motivo in ("erros", "descadastros") and prospeccao.ler_config(con).get("auto_followup_ativo"):
            gravar_estado(con, "auto_followup_ativo", False)
            gravar_estado(con, "auto_followup_pausa", motivo)
    return ids


def registrar_conexao(con, estado: str, instante: datetime) -> dict:
    if estado not in ("open", "connecting", "close"):
        raise ValueError("Informe um estado válido da conexão do chip.")
    with con:
        con.execute("BEGIN IMMEDIATE")
        if ler_estado(con, "conexao_estado") != estado:
            gravar_estado(con, "conexao_estado", estado)
            gravar_estado(con, "conexao_em", instante.isoformat(" "))
        pausou = []
        if estado == "close" or (estado == "connecting" and _conectando_ha_muito(con, instante)):
            pausou = _pausar_por_desconexao(con)
        return {"ok": True, "pausou": pausou}


def _mudar_estado_campanha(con, campanha_id, estado, pausa_motivo):
    with con:
        con.execute("BEGIN IMMEDIATE")
        campanha = con.execute("SELECT modo, estado FROM campanhas WHERE id=?", (campanha_id,)).fetchone()
        if campanha is None:
            raise prospeccao.CampanhaInexistente
        if campanha["estado"] == "encerrada":
            raise ConflitoProspeccao("encerrada", "Essa campanha foi encerrada.")
        if estado == "ativa" and campanha["modo"] == "automatico" and ler_estado(con, "conexao_estado") != "open":
            raise ConflitoProspeccao("desconectado", "Conecte o chip antes de iniciar.")
        con.execute("UPDATE campanhas SET estado=?, pausa_motivo=?, atualizada_em=? WHERE id=?",
                    (estado, pausa_motivo, prospeccao.agora().isoformat(" ", "seconds"), campanha_id))


def iniciar_campanha(con, campanha_id: int) -> None:
    _mudar_estado_campanha(con, campanha_id, "ativa", "")


def pausar_campanha(con, campanha_id: int) -> None:
    _mudar_estado_campanha(con, campanha_id, "pausada", "manual")


def estado_automacao(con, instante: datetime) -> dict:
    with con:
        con.execute("BEGIN IMMEDIATE")
        marcar_incertos(con, instante)
        config = prospeccao.ler_config(con)
        incertos = con.execute("""
            SELECT f.id AS item_id, l.nome AS empresa, f.destinatario AS telefone, f.texto, f.aberto_em,
                   CASE
                     WHEN f.tipo='audio' THEN c.nome || ' · Áudio'
                     WHEN c.nome IS NOT NULL THEN c.nome
                     WHEN f.dias_retorno IS NOT NULL THEN 'Follow-up automático · ' || f.dias_retorno || 'd'
                     ELSE 'Follow-up automático'
                   END AS campanha
            FROM fila f JOIN leads l ON l.place_id=f.place_id LEFT JOIN campanhas c ON c.id=f.campanha_id
            WHERE f.automatico=1 AND f.estado='incerto' ORDER BY f.aberto_em, f.id
        """)
        return {
            "conexao": ler_estado(con, "conexao_estado", "close"),
            "conexao_em": ler_estado(con, "conexao_em"),
            "dentro_da_janela": dentro_da_janela(config, instante),
            "proximo_envio_em": ler_estado(con, "proximo_envio_em"),
            "hoje": _envios_do_chip_hoje(con, instante),
            "limite": config["auto_limite_diario"],
            "incertos": [dict(item) for item in incertos],
        }


def falhou(con, item_id: int, chave: str, motivo: str, detalhe: str = "") -> dict:
    if motivo not in ("sem_whatsapp", "erro_envio"):
        raise ValueError("Informe um motivo válido para a falha no disparo.")
    if not isinstance(detalhe, str):
        raise ValueError("O detalhe da falha deve ser um texto.")
    with con:
        con.execute("BEGIN IMMEDIATE")
        instante = prospeccao.agora()
        marcar_incertos(con, instante)
        item = _item_automatico(con, item_id)
        prospeccao._validar_chave_item(item, chave)
        if item["estado"] == "aberto":
            pausou = []
            if motivo == "sem_whatsapp":
                prospeccao._bloquear_item(con, item_id, motivo, instante)
            else:
                if item["tipo"] == "followup":
                    con.execute("UPDATE fila SET estado='pulado', motivo='erro_envio', finalizado_em=? WHERE id=?",
                                (instante.isoformat(" ", "seconds"), item_id))
                else:
                    _voltar_para_fila(con, item_id)
                falhas = ler_estado(con, "falhas_seguidas", 0) + 1
                gravar_estado(con, "falhas_seguidas", falhas)
                if falhas >= 3:
                    pausou = pausar_automaticas(con, "erros")
            prospeccao.registrar_evento(con, "falha_envio", item["place_id"], item["destinatario"],
                                       item["campanha_id"], {"motivo": motivo, "detalhe": detalhe})
            return {"ok": True, "pausou": pausou}
    # A transação precisa preservar a mudança para incerto antes de responder com conflito.
    raise ConflitoProspeccao("item_finalizado", "Esse item já saiu da fila de envios em aberto.")


def resolver_incerto(con, item_id: int, saiu: bool) -> dict:
    if type(saiu) is not bool:
        raise ValueError("Indique se a mensagem saiu.")
    with con:
        con.execute("BEGIN IMMEDIATE")
        item = _item_automatico(con, item_id)
        if item["estado"] != "incerto":
            raise ConflitoProspeccao("item_finalizado", "Esse item não está com envio incerto.")
        if saiu:
            if item["tipo"] == "audio" and not item["audio_preparado"]:
                raise ConflitoProspeccao("audio_indisponivel", "O áudio não chegou a ser preparado para envio.")
            return _confirmar(con, item, item["texto"])
        if item["tipo"] == "followup":
            con.execute("UPDATE fila SET estado='pulado', motivo='nao_enviado', finalizado_em=? WHERE id=?",
                        (prospeccao.agora().isoformat(" ", "seconds"), item_id))
        else:
            _voltar_para_fila(con, item_id)
        return {"ok": True}
