"""Prioridade, elegibilidade, confirmação/desfazer de envios e máquina de estados da fila manual."""
import math
import random
import secrets
import sqlite3
from contextlib import nullcontext
from datetime import date, timedelta
from typing import Callable

from leadflow import relogio
from leadflow.prospeccao import config as cfg_prosp
from leadflow.prospeccao import modelos
from leadflow.prospeccao.erros import (
    CampanhaInexistente,
    ConflitoProspeccao,
    EnvioInexistente,
    EnvioInvalido,
    ItemInexistente,
)

MOTIVOS_PULAR = ("numero_errado", "fora_do_perfil", "depois")
TEXTOS_BLOQUEIO_FILA = {
    "descadastrado": "Esse número pediu para não receber mensagens.",
    "ja_abordado": "Esse número já recebeu uma primeira mensagem.",
    "sem_celular": "Esse lead não tem um telefone válido.",
    "status": "O status do lead mudou e ele saiu da fila.",
    "lead_inexistente": "Lead não encontrado.",
    "numero_alterado": "O celular desse lead mudou.",
    "encerrada": "Essa campanha foi encerrada.",
}


def _lead_para_envio(con: sqlite3.Connection, place_id: str):
    return con.execute("""
        SELECT l.destinatario, l.status, l.proximo_contato, d.contato, d.primeira_abordagem_em
        FROM leads AS l LEFT JOIN destinatarios AS d ON d.telefone=l.destinatario
        WHERE l.place_id=?
    """, (place_id,)).fetchone()


def motivo_bloqueio(con: sqlite3.Connection, place_id: str) -> str | None:
    lead = _lead_para_envio(con, place_id)
    if lead is None:
        return "lead_inexistente"
    destinatario, status, _, contato, primeira_abordagem = lead
    if not destinatario:
        return "sem_celular"
    if contato == "negada":
        return "descadastrado"
    if primeira_abordagem:
        return "ja_abordado"
    if status != "novo":
        return "status"
    return None


def abordagens_hoje(con: sqlite3.Connection, campanha_id: int | None = None, *, hoje=None) -> int:
    hoje = hoje if hoje is not None else relogio.agora().date()
    amanha = hoje + timedelta(days=1)
    sql = "SELECT COUNT(*) FROM eventos WHERE tipo='abordado' AND quando>=? AND quando<?"
    parametros = (hoje.isoformat(), amanha.isoformat())
    if campanha_id is not None:
        sql += " AND campanha_id=?"
        parametros += (campanha_id,)
    return con.execute(sql, parametros).fetchone()[0]


def prioridade(lead, zap: str | None) -> int:
    """0 a 100: empresa ativa, bem avaliada e fácil de contatar vem primeiro."""
    pontos = min(math.log10((lead["avaliacoes"] or 0) + 1) / math.log10(301), 1) * 40
    nota = lead["nota"] or 0
    pontos += 15 if nota >= 4.5 else 8 if nota >= 4 else 0
    pontos += 25 if zap and len(zap) == 13 else 0  # telefone fixo nem sempre tem WhatsApp
    pontos += {"so_rede_social": 20, "site_ruim": 15, "sem_site": 10}.get(lead["tipo"], 0)
    return round(pontos)


def ficha_lead(lead, normalizar: Callable) -> dict:
    zap = normalizar(lead["telefone"])
    ficha = dict(lead)
    ficha["descadastrado"] = bool(ficha.get("descadastrado", ficha.get("contato") == "negada"))
    return ficha | {"whatsapp": zap, "prioridade": prioridade(lead, zap)}


def confirmar_envio(con: sqlite3.Connection, place_id: str, texto: str, chave: str,
                    campanha_id: int | None = None, modelo_id: int | None = None, versao: str = "",
                    *, destinatario_original: str | None = None, canal: str = "whatsapp_manual",
                    id_externo: str | None = None, reserva_em: str | None = None,
                    dias_retorno: int | None = None, etapa: str | None = None, audio_id: int | None = None,
                    followup_origem_id: int | None = None, conversa_ate_id: int | None = None) -> dict:
    # A fila pode confirmar e finalizar o item dentro da mesma transação.
    iniciar = not con.in_transaction
    with con if iniciar else nullcontext():
        if iniciar:
            con.execute("BEGIN IMMEDIATE")
        lead = _lead_para_envio(con, place_id)
        if lead is None:
            raise EnvioInvalido("lead_inexistente")
        destinatario, status, retorno, contato, primeira_abordagem = lead
        if destinatario_original and destinatario_original != destinatario:
            destinatario = destinatario_original
            origem_envio = con.execute("SELECT contato, primeira_abordagem_em FROM destinatarios WHERE telefone=?",
                                       (destinatario,)).fetchone()
            contato, primeira_abordagem = origem_envio if origem_envio is not None else (None, None)
        if not destinatario:
            raise EnvioInvalido("sem_celular")
        aviso = "descadastrado" if contato == "negada" else None
        registrada = con.execute("SELECT id_externo FROM mensagens WHERE chave=?", (chave,)).fetchone()
        if id_externo is not None and (registrada is None or registrada[0] is None):
            if con.execute("SELECT 1 FROM mensagens WHERE id_externo=?", (id_externo,)).fetchone():
                raise ConflitoProspeccao("id_externo", "Esse identificador já pertence a outro envio.")
            if registrada is not None:
                con.execute("UPDATE mensagens SET id_externo=? WHERE chave=?", (id_externo, chave))
        if registrada is not None:
            return {"ok": True, "proximo_contato": retorno or "", "aviso": aviso, "repetida": True}

        instante = relogio.agora()
        quando = instante.isoformat(" ", "seconds")
        hoje_data = instante.date()
        hoje = hoje_data.isoformat()
        if dias_retorno is None and modelo_id is not None:
            mod_row = con.execute("SELECT dias_retorno FROM modelos WHERE id=?", (modelo_id,)).fetchone()
            if mod_row is not None:
                dias_retorno = mod_row[0]
        toques_antes = cfg_prosp.contar_toques(con, place_id)
        toques = toques_antes + 1
        marcos = modelos.marcos_retorno(con)
        inicio_antes = modelos.data_primeira_abordagem(con, place_id, destinatario) if toques_antes > 0 else hoje_data
        inicio = inicio_antes or hoje_data
        max_env_antes = modelos.max_dia_retorno_enviado(con, place_id, inicio) if toques_antes > 0 else 0
        if marcos and (not retorno or retorno <= hoje or dias_retorno is not None):
            enviado_ate = max(max_env_antes, dias_retorno or 0)
            if toques_antes > 0 and dias_retorno is None:
                enviado_ate = max(enviado_ate, max(0, (hoje_data - inicio).days))
            prox_marco = next((m for m in marcos if m > enviado_ate), None)
            if prox_marco is not None:
                data_alvo = inicio + timedelta(days=prox_marco)
                gap_min = min(2, prox_marco - enviado_ate) if toques_antes > 0 else 1
                minimo_data = hoje_data + timedelta(days=gap_min)
                retorno = max(data_alvo, minimo_data).isoformat()
            else:
                retorno = ""
        elif not retorno or retorno <= hoje:
            retorno = (hoje_data + timedelta(days=cfg_prosp.dias_proximo_followup(con, toques))).isoformat()
        contexto = {"previa_enviada": "previa", "proposta_enviada": "proposta"}.get(etapa)
        if contexto is None and followup_origem_id is None and con.execute(
            "SELECT 1 FROM config WHERE chave='followup_contextual_configurado'"
        ).fetchone():
            if etapa == "pos_audio":
                contexto = "audio"
            elif primeira_abordagem is None and status in ("novo", "contatado"):
                contexto = "abordagem"
            # Sem modelo ativo para a situação, o envio segue a cadência por dia/modelo padrão.
            if contexto is not None and modelos.primeiro_passo(con, contexto) is None:
                contexto = None
        conversa_avancou_na_reserva = bool(contexto and conversa_ate_id is not None and con.execute("""
            SELECT 1 FROM mensagens WHERE destinatario=? AND id>?
              AND situacao IN ('recebida','enviada') AND followup_encerrado=0
              AND etapa IS NOT 'followup_contextual' LIMIT 1
        """, (destinatario, conversa_ate_id)).fetchone())
        if aviso or (contexto and status in ("vendido", "sem interesse")):
            retorno = ""
        elif contexto:
            passo = modelos.primeiro_passo(con, contexto) or cfg_prosp.DIAS_FOLLOWUP
            retorno = lead[2] if conversa_avancou_na_reserva else (hoje_data + timedelta(days=passo)).isoformat()
        elif followup_origem_id is not None:
            etapa = "followup_contextual"
            # A confirmação atrasada não pode apagar uma resposta ou um novo envio.
            msg_posterior = con.execute("""
                SELECT 1 FROM mensagens WHERE destinatario=? AND id>?
                AND situacao IN ('enviada', 'recebida') AND followup_encerrado=0
                AND etapa IS NOT 'followup_contextual' LIMIT 1
            """, (destinatario, followup_origem_id)).fetchone()
            retorno = lead[2] if msg_posterior else _proximo_passo_situacao(
                con, followup_origem_id, dias_retorno, hoje_data)
        origem = "prospeccao" if campanha_id is not None else "assistente"
        if canal == "evolution":
            origem = "automatico"
        con.execute("""
            INSERT INTO mensagens (place_id, quando, autor, texto, versao, origem, situacao, canal, tipo,
                                   campanha_id, modelo_id, chave, id_externo, dias_retorno, etapa, audio_id,
                                   destinatario, contexto_followup, proximo_contato_anterior, followup_encerrado)
            VALUES (?, ?, 'eu', ?, ?, ?, 'enviada', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (place_id, quando, texto, versao, origem, canal, "audio" if audio_id is not None else "texto",
              campanha_id, modelo_id, chave, id_externo, dias_retorno, etapa, audio_id, destinatario, contexto,
              (lead[2] or "") if contexto else None, int(conversa_avancou_na_reserva)))
        con.execute("""
            INSERT INTO destinatarios (telefone, primeira_abordagem_em, ultimo_envio_em)
            VALUES (?, ?, ?)
            ON CONFLICT(telefone) DO UPDATE SET
                primeira_abordagem_em=excluded.primeira_abordagem_em, ultimo_envio_em=excluded.ultimo_envio_em
        """, (destinatario, primeira_abordagem or quando, quando))
        if etapa == "pedido_audio":
            con.execute("""
                UPDATE destinatarios SET audio='pedido', audio_em=?, audio_evidencia=NULL
                WHERE telefone=? AND contato<>'negada'
            """, (quando, destinatario))
        evento = "pos_audio" if etapa == "pos_audio" else "retorno" if primeira_abordagem else "abordado"
        detalhe = {"chave": chave}
        if reserva_em is not None:
            detalhe["reserva_em"] = reserva_em
        cfg_prosp.registrar_evento(con, evento, place_id, destinatario, campanha_id, detalhe)
        con.execute("""
            UPDATE leads SET status=CASE status WHEN 'novo' THEN 'contatado' ELSE status END,
                             ultimo_contato=CASE WHEN ? THEN ultimo_contato ELSE ? END,
                   proximo_contato=? WHERE place_id=?
        """, (conversa_avancou_na_reserva, hoje, retorno, place_id))
        return {"ok": True, "proximo_contato": retorno, "aviso": aviso, "repetida": False}


def _proximo_passo_situacao(con, origem_id: int, passo_atual: int | None, hoje_data: date) -> str:
    """Data do próximo follow-up da situação depois deste passo, ou "" quando era o último."""
    origem = con.execute("SELECT contexto_followup, quando FROM mensagens WHERE id=?", (origem_id,)).fetchone()
    if origem is None or origem["contexto_followup"] is None:
        return ""
    passos = modelos.passos_situacao(modelos.modelos_retorno_contextuais(con).get(origem["contexto_followup"], []))
    seguinte = next((p for p in passos if p > (passo_atual or 0)), None)
    if seguinte is None:
        return ""
    alvo = date.fromisoformat(origem["quando"][:10]) + timedelta(days=seguinte)
    return max(alvo, hoje_data + timedelta(days=1)).isoformat()


def _evento_do_envio(con, chave, msg):
    """O evento abordado/retorno gravado junto com a mensagem. Envios antigos não guardam a chave no
    evento: vale o do mesmo lead e campanha gravado no mesmo instante (mesma transação)."""
    return con.execute("""
        SELECT id, destinatario FROM eventos
        WHERE tipo IN ('abordado', 'retorno') AND place_id=? AND campanha_id IS ?
          AND (json_extract(detalhe, '$.chave')=?
               OR (json_extract(detalhe, '$.chave') IS NULL AND quando>=? AND quando<=datetime(?, '+5 seconds')))
        ORDER BY json_extract(detalhe, '$.chave') IS NULL, quando, id LIMIT 1
    """, (msg["place_id"], msg["campanha_id"], chave, msg["quando"], msg["quando"])).fetchone()


def desfazer_envio(con: sqlite3.Connection, chave: str) -> dict:
    """Desfaz um 'Sim, enviei' dado por engano (nunca para envios automáticos via Evolution)."""
    if not isinstance(chave, str) or not chave.strip():
        raise ValueError("Informe qual envio desfazer.")
    with con:
        con.execute("BEGIN IMMEDIATE")
        msg = con.execute("""
            SELECT id, place_id, quando, campanha_id, destinatario, proximo_contato_anterior, contexto_followup
            FROM mensagens WHERE chave=? AND autor='eu' AND situacao='enviada' AND canal IS NOT 'evolution'
        """, (chave,)).fetchone()
        if msg is None:
            raise EnvioInexistente
        place_id = msg["place_id"]
        con.execute("UPDATE mensagens SET situacao='desfeita' WHERE id=?", (msg["id"],))
        evento = _evento_do_envio(con, chave, msg)
        if evento is not None:
            con.execute("DELETE FROM eventos WHERE id=?", (evento["id"],))
        item = con.execute("SELECT id, destinatario FROM fila WHERE chave=? AND estado='enviado'", (chave,)).fetchone()
        lead = con.execute("SELECT status, destinatario, proximo_contato FROM leads WHERE place_id=?", (place_id,)).fetchone()
        destinatario = (msg["destinatario"] or (item and item["destinatario"]) or (evento and evento["destinatario"])
                        or (lead and lead["destinatario"]) or None)
        cfg_prosp.registrar_evento(con, "envio_desfeito", place_id, destinatario, msg["campanha_id"], {"chave": chave})

        # o número só deixa de estar abordado se este envio foi a primeira abordagem
        abordado = False
        if destinatario:
            atual = con.execute("SELECT primeira_abordagem_em, ultimo_envio_em FROM destinatarios WHERE telefone=?",
                                (destinatario,)).fetchone()
            if atual is not None:
                primeira, ultimo = atual
                restantes = con.execute("""
                    SELECT MIN(m.quando), MAX(m.quando) FROM mensagens m JOIN leads l ON l.place_id=m.place_id
                    WHERE l.destinatario=? AND m.autor='eu' AND m.situacao='enviada'
                """, (destinatario,)).fetchone()
                if primeira == msg["quando"]:
                    primeira = restantes[0]
                if ultimo == msg["quando"]:
                    ultimo = restantes[1]
                con.execute("UPDATE destinatarios SET primeira_abordagem_em=?, ultimo_envio_em=? WHERE telefone=?",
                            (primeira, ultimo, destinatario))
                abordado = primeira is not None

        status = lead["status"] if lead is not None else None
        outro_envio = con.execute("""
            SELECT MAX(quando) FROM mensagens WHERE place_id=? AND autor='eu' AND situacao='enviada'
        """, (place_id,)).fetchone()[0]
        if outro_envio:
            con.execute("UPDATE leads SET ultimo_contato=? WHERE place_id=?", (outro_envio[:10], place_id))
        elif status == "contatado" and not abordado:
            con.execute("UPDATE leads SET status='novo', ultimo_contato='', proximo_contato='' WHERE place_id=?",
                        (place_id,))
            cfg_prosp.registrar_evento(con, "status", place_id, destinatario, detalhe={"de": "contatado", "para": "novo"})
            status = "novo"

        anterior = msg["proximo_contato_anterior"]
        if anterior is not None and lead["destinatario"] == destinatario and status not in ("novo", "vendido", "sem interesse"):
            passo = modelos.primeiro_passo(con, msg["contexto_followup"]) or cfg_prosp.DIAS_FOLLOWUP
            agendado = (date.fromisoformat(msg["quando"][:10]) + timedelta(days=passo)).isoformat()
            if lead["proximo_contato"] == agendado and not con.execute("""
                SELECT 1 FROM mensagens WHERE destinatario=? AND id>?
                  AND situacao IN ('enviada','recebida') LIMIT 1
            """, (destinatario, msg["id"])).fetchone():
                con.execute("UPDATE leads SET proximo_contato=? WHERE place_id=?", (anterior, place_id))

        if item is not None:  # volta para a fila; em campanha encerrada fica bloqueado como os outros pendentes
            con.execute("""
                UPDATE fila SET chave=NULL, aberto_em=NULL, finalizado_em=NULL,
                       estado=CASE (SELECT estado FROM campanhas WHERE id=fila.campanha_id)
                              WHEN 'encerrada' THEN 'bloqueado' ELSE 'pendente' END,
                       motivo=CASE (SELECT estado FROM campanhas WHERE id=fila.campanha_id)
                              WHEN 'encerrada' THEN 'encerrada' ELSE '' END
                WHERE id=?
            """, (item["id"],))
        if destinatario and not abordado:  # itens tirados da fila só porque este número tinha sido abordado
            con.execute("""
                UPDATE fila SET estado='pendente', motivo='', finalizado_em=NULL
                WHERE destinatario=? AND estado='bloqueado' AND motivo='ja_abordado'
                  AND campanha_id IN (SELECT id FROM campanhas WHERE estado IN ('ativa', 'pausada'))
            """, (destinatario,))
        voltou = item is not None and con.execute("SELECT estado FROM fila WHERE id=?", (item["id"],)).fetchone()[0] == "pendente"
        resposta = {"ok": True, "status": status, "voltou_para_fila": voltou}
        if anterior is not None:
            resposta["proximo_contato"] = con.execute(
                "SELECT proximo_contato FROM leads WHERE place_id=?", (place_id,)
            ).fetchone()[0]
        return resposta


def enviados_campanha(con: sqlite3.Connection, campanha_id: int) -> list[dict]:
    """Envios confirmados da campanha, do mais recente ao mais antigo (para conferir e desfazer)."""
    if con.execute("SELECT 1 FROM campanhas WHERE id=?", (campanha_id,)).fetchone() is None:
        raise CampanhaInexistente
    return [dict(r) for r in con.execute("""
        SELECT m.chave, m.quando, m.texto, l.place_id, l.nome, l.cidade, l.telefone
        FROM mensagens m JOIN leads l ON l.place_id=m.place_id
        WHERE m.campanha_id=? AND m.autor='eu' AND m.situacao='enviada' AND m.chave IS NOT NULL
        ORDER BY m.quando DESC, m.id DESC
    """, (campanha_id,))]


def _limite_fila(con, campanha_id, limite_diario, *, hoje=None):
    data = hoje if hoje is not None else relogio.agora().date()
    confirmados = abordagens_hoje(con, campanha_id, hoje=data)
    abertos_campanha, abertos_global = con.execute("""
        SELECT COUNT(CASE WHEN campanha_id=? THEN 1 END),
               COUNT(CASE WHEN tipo='abordagem' THEN 1 END)
        FROM fila WHERE tipo='abordagem' AND estado IN ('aberto','incerto')
    """, (campanha_id,)).fetchone()
    usados = confirmados + abertos_campanha
    usados_global = abordagens_hoje(con, hoje=data) + abertos_global
    saldo_global = max(0, cfg_prosp.ler_config(con)["limite_global"] - usados_global)
    return confirmados, usados, min(limite_diario, usados + saldo_global)


def _motivo_item(con, item):
    motivo = motivo_bloqueio(con, item["place_id"])
    if motivo is not None:
        return motivo
    if item["destinatario_atual"] != item["destinatario"]:
        return "numero_alterado"
    return None


def _buscar_item(con, item_id):
    item = con.execute("""
        SELECT f.*, l.destinatario AS destinatario_atual,
               c.modelo_id AS campanha_modelo_id,
               c.limite_diario, c.estado AS estado_campanha,
               COALESCE(c.modo, 'automatico') AS modo
        FROM fila f LEFT JOIN campanhas c ON c.id=f.campanha_id LEFT JOIN leads l ON l.place_id=f.place_id
        WHERE f.id=?
    """, (item_id,)).fetchone()
    if item is None:
        raise ItemInexistente
    return item


def _itens_pendentes(con, campanha_id):
    return con.execute("""
        SELECT f.*, l.destinatario AS destinatario_atual FROM fila f LEFT JOIN leads l ON l.place_id=f.place_id
        WHERE f.campanha_id=? AND f.tipo='abordagem' AND f.estado='pendente' ORDER BY f.ordem DESC, f.id
    """, (campanha_id,)).fetchall()


def _destinatario_em_envio(con, item, *, automatico=False):
    return con.execute("""
        SELECT 1 FROM fila WHERE destinatario=? AND id<>? AND estado IN ('aberto', 'incerto')
          AND (? OR automatico=1) LIMIT 1
    """, (item["destinatario"], item["id"], automatico)).fetchone() is not None


def _bloquear_item(con, item_id, motivo, instante):
    con.execute("UPDATE fila SET estado='bloqueado', motivo=?, finalizado_em=? WHERE id=?",
                (motivo, instante.isoformat(" ", "seconds"), item_id))


def _validar_texto_envio(texto):
    if not isinstance(texto, str) or not texto.strip():
        raise ValueError("Informe o texto da mensagem.")


def _validar_chave_item(item, chave):
    if not isinstance(chave, str) or chave != item["chave"]:
        raise ConflitoProspeccao("chave", "A chave de confirmação é inválida.")


def _confirmar_envio_fila(con, item, texto, *, canal="whatsapp_manual", id_externo=None):
    chave = item["chave"]
    if item["estado"] != "enviado" and con.execute("SELECT 1 FROM mensagens WHERE chave=?", (chave,)).fetchone():
        raise ConflitoProspeccao("chave", "A chave de confirmação já foi usada em outro envio.")
    modelo_id = item["modelo_id"] if item["modelo_id"] is not None else item["campanha_modelo_id"]
    etapa = None
    audio_id = None
    if item["tipo"] == "audio":
        etapa, audio_id, modelo_id = "pos_audio", item["audio_id"], None
    elif item["audio_id"] is not None and canal == "evolution":
        etapa = "pedido_audio"
    elif item["rascunho_id"] is not None:
        etapa = "resposta_ia"
    resultado = confirmar_envio(
        con, item["place_id"], texto, chave, item["campanha_id"], modelo_id,
        modelos.versao_enviada(con, modelo_id, item["place_id"], texto) if item["tipo"] == "abordagem" else "",
        destinatario_original=item["destinatario"], canal=canal, id_externo=id_externo,
        reserva_em=item["aberto_em"] if item["automatico"] else None,
        dias_retorno=item["dias_retorno"], etapa=etapa, audio_id=audio_id,
        followup_origem_id=item["followup_origem_id"], conversa_ate_id=item["conversa_ate_id"],
    )
    if item["estado"] != "enviado":
        quando = relogio.agora().isoformat(" ", "seconds")
        con.execute("UPDATE fila SET estado='enviado', motivo='', finalizado_em=? WHERE id=?", (quando, item["id"]))
        if item["campanha_id"] is not None and item["tipo"] == "abordagem":
            con.execute("""
                UPDATE fila SET estado='bloqueado', motivo='ja_abordado', finalizado_em=?
                WHERE destinatario=? AND campanha_id<>? AND estado='pendente' AND tipo='abordagem'
            """, (quando, item["destinatario"], item["campanha_id"]))
    return resultado


def _exigir_item_manual(item):
    if item["automatico"] or item["tipo"] == "audio":
        raise ConflitoProspeccao("campanha_automatica", "Esse envio é da campanha automática.")


def proximo_item(con, campanha_id, normalizar: Callable) -> dict:
    """Retoma um aberto ou devolve fim por limite, fila vazia, pausa ou encerramento."""
    with con:
        con.execute("BEGIN IMMEDIATE")
        campanha = con.execute("""
            SELECT c.estado, c.limite_diario, c.modo, m.texto FROM campanhas c JOIN modelos m ON m.id=c.modelo_id
            WHERE c.id=?
        """, (campanha_id,)).fetchone()
        if campanha is None:
            raise CampanhaInexistente
        if campanha["modo"] == "automatico":
            return {"fim": True, "motivo": "automatica"}
        confirmados, usados, limite = _limite_fila(con, campanha_id, campanha["limite_diario"])
        item = con.execute("""
            SELECT * FROM fila WHERE campanha_id=? AND tipo='abordagem' AND estado='aberto'
            ORDER BY aberto_em, id LIMIT 1
        """, (campanha_id,)).fetchone()
        if item is None:
            if campanha["estado"] != "ativa":
                return {"fim": True, "motivo": campanha["estado"]}
            if usados >= limite:
                return {"fim": True, "motivo": "limite"}
            for pendente in _itens_pendentes(con, campanha_id):
                motivo = _motivo_item(con, pendente)
                if motivo is not None:
                    _bloquear_item(con, pendente["id"], motivo, relogio.agora())
                elif not _destinatario_em_envio(con, pendente):
                    item = pendente
                    break
            if item is None:
                return {"fim": True, "motivo": "vazia"}
        lead = dict(con.execute("""
            SELECT l.*, COALESCE(d.contato, 'desconhecida') AS contato, COALESCE(d.audio, 'nao_pedido') AS audio
            FROM leads l LEFT JOIN destinatarios d ON d.telefone=? WHERE l.place_id=?
        """, (item["destinatario"], item["place_id"])).fetchone())
        if lead["destinatario"] != item["destinatario"]:
            lead["telefone"] = lead["destinatario"] = item["destinatario"]
        lead = ficha_lead(lead, normalizar) | {"toques": cfg_prosp.contar_toques(con, item["place_id"])}
        texto, faltando = modelos.renderizar(modelos.escolher_versao(campanha["texto"], random.Random(item["id"])), lead)
        restantes = con.execute("""
            SELECT COUNT(*) FROM fila WHERE campanha_id=? AND estado IN ('pendente', 'aberto')
        """, (campanha_id,)).fetchone()[0]
        return {
            "item": {"id": item["id"], "estado": item["estado"]},
            "lead": lead,
            "texto": texto,
            "faltando": faltando,
            "hoje": confirmados,
            "limite": limite,
            "restantes": restantes,
        }


def abrir_item(con, item_id, texto) -> dict:
    with con:
        con.execute("BEGIN IMMEDIATE")
        item = _buscar_item(con, item_id)
        if item["modo"] == "automatico" or item["tipo"] == "audio":
            raise ConflitoProspeccao("campanha_automatica", "Essa campanha envia sozinha.")
        if item["estado"] in ("enviado", "pulado"):
            raise ConflitoProspeccao("item_finalizado", "Esse item já saiu da fila.")
        _validar_texto_envio(texto)
        motivo = _motivo_item(con, item)
        if item["estado"] == "bloqueado":
            motivo = motivo or item["motivo"] or "item_finalizado"
        if motivo:
            raise ConflitoProspeccao(motivo, TEXTOS_BLOQUEIO_FILA.get(motivo, "Esse item está bloqueado."))
        if item["estado"] == "aberto":
            return {"chave": item["chave"]}
        if _destinatario_em_envio(con, item):
            raise ConflitoProspeccao("item_aberto", "Já existe um envio sem confirmação para esse número.")
        if item["estado_campanha"] != "ativa":
            estado = item["estado_campanha"]
            raise ConflitoProspeccao(estado, f"Essa campanha está {estado}.")
        _, usados, limite = _limite_fila(con, item["campanha_id"], item["limite_diario"])
        if usados >= limite:
            raise ConflitoProspeccao("limite", "O limite de primeiras abordagens de hoje foi atingido.")
        chave = secrets.token_urlsafe(16)
        con.execute("UPDATE fila SET estado='aberto', chave=?, aberto_em=? WHERE id=?",
                    (chave, relogio.agora().isoformat(" ", "seconds"), item_id))
        return {"chave": chave}


def confirmar_item(con, item_id, chave, texto) -> dict:
    with con:
        con.execute("BEGIN IMMEDIATE")
        item = _buscar_item(con, item_id)
        _exigir_item_manual(item)
        _validar_chave_item(item, chave)
        _validar_texto_envio(texto)
        bloqueado_por_descadastro = item["estado"] == "bloqueado" and item["motivo"] == "descadastrado"
        if item["estado"] not in ("aberto", "enviado") and not bloqueado_por_descadastro:
            raise ConflitoProspeccao("item_finalizado", "Esse item já saiu da fila.")
        resultado = _confirmar_envio_fila(con, item, texto)
        resposta = {"ok": resultado["ok"], "proximo_contato": resultado["proximo_contato"]}
        if resultado["aviso"]:
            resposta["aviso"] = resultado["aviso"]
        return resposta


def desistir_item(con, item_id) -> None:
    with con:
        con.execute("BEGIN IMMEDIATE")
        item = _buscar_item(con, item_id)
        _exigir_item_manual(item)
        if item["estado"] not in ("aberto", "pendente"):
            raise ConflitoProspeccao("item_finalizado", "Esse item já saiu da fila.")
        con.execute("UPDATE fila SET estado='pendente', chave=NULL, aberto_em=NULL WHERE id=?", (item_id,))


def pular_item(con, item_id, motivo) -> None:
    if motivo not in MOTIVOS_PULAR:
        raise ValueError("Escolha um motivo válido para pular o lead.")
    with con:
        con.execute("BEGIN IMMEDIATE")
        item = _buscar_item(con, item_id)
        _exigir_item_manual(item)
        if item["estado"] not in ("aberto", "pendente"):
            if item["estado"] == "pulado" and item["motivo"] == motivo:
                return
            raise ConflitoProspeccao("item_finalizado", "Esse item já saiu da fila.")
        if motivo == "depois":
            con.execute("""
                UPDATE fila SET estado='pendente', ordem=ordem-1000, chave=NULL, aberto_em=NULL WHERE id=?
            """, (item_id,))
        else:
            con.execute("""
                UPDATE fila SET estado='pulado', motivo=?, chave=NULL, finalizado_em=? WHERE id=?
            """, (motivo, relogio.agora().isoformat(" ", "seconds"), item_id))
            cfg_prosp.registrar_evento(con, "pulado", item["place_id"], item["destinatario"], item["campanha_id"],
                                       {"motivo": motivo})
