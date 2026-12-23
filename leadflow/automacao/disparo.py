"""Reserva de disparos (áudio > campanha > follow-up), preparo de PTT, confirmação, falhas e incertos."""
import base64
import random
import secrets
from datetime import datetime, timedelta

from leadflow import relogio
from leadflow.automacao import estado as est
from leadflow.automacao import conversa, followup
from leadflow.prospeccao import audios
from leadflow.prospeccao import config as cfg_prosp
from leadflow.prospeccao import fila, modelos
from leadflow.prospeccao.erros import ConflitoProspeccao


def _reserva_campanha(con, campanha, instante: datetime, config: dict, rng: random.Random):
    for item in fila._itens_pendentes(con, campanha["id"]):
        motivo = fila._motivo_item(con, item)
        if motivo:
            fila._bloquear_item(con, item["id"], motivo, instante)
            continue
        if fila._destinatario_em_envio(con, item, automatico=True):
            continue
        lead = con.execute(
            "SELECT nome, telefone, segmento, cidade, nota, avaliacoes, tipo, site_decisao, site_mensagem, "
            f"{cfg_prosp.AGUARDA_CONFERENCIA} AS conferir FROM leads l WHERE place_id=?",
            (cfg_prosp.limite_conferencia(instante), item["place_id"]),
        ).fetchone()
        # pula empresas abaixo do mínimo configurado (ex.: nota > 4,5 e >= 50 avaliações), sem bloquear definitivo
        if not cfg_prosp.atende_minimo(lead, config):
            continue
        # lead com site próprio só sai depois de aprovado na revisão (sites_para_revisar)
        if lead["tipo"] == "site_ruim" and lead["site_decisao"] != "mandar":
            if lead["site_decisao"] == "nao_mandar":
                fila._bloquear_item(con, item["id"], "site_recusado", instante)
            continue
        # o pedido de áudio não é trocado: a resposta a ele libera o áudio
        falar_do_site = lead["site_mensagem"] and campanha["etapa"] == "abordagem"
        if falar_do_site and lead["conferir"]:
            continue
        texto, faltando = modelos.renderizar(
            lead["site_mensagem"] if falar_do_site else modelos.escolher_versao(campanha["texto"], rng), lead)
        if faltando or not texto.strip():
            fila._bloquear_item(con, item["id"], "dados_incompletos", instante)
            continue
        audio_id = campanha["audio_ativo"]
        chave = secrets.token_urlsafe(16)
        con.execute("""
            UPDATE fila SET estado='aberto', automatico=1, chave=?, aberto_em=?, texto=?, audio_id=?,
                            conversa_ate_id=(SELECT COALESCE(MAX(id), 0) FROM mensagens)
            WHERE id=?
        """, (chave, instante.isoformat(" "), texto, audio_id, item["id"]))
        est.gravar_estado(con, "proximo_envio_em", est.sortear_proximo_envio(config, instante, rng).isoformat(" "))
        return {
            "item": {"id": item["id"], "chave": chave},
            "telefone": item["destinatario"],
            "texto": texto,
            "campanha_id": campanha["id"],
        }
    return None


def _reservar_audio(con, campanha_id: int, instante: datetime, config: dict, rng: random.Random,
                    *, envio_em_andamento: bool):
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
        UPDATE fila SET estado='aberto', automatico=1, chave=?, aberto_em=?, texto=?,
                        conversa_ate_id=(SELECT COALESCE(MAX(id), 0) FROM mensagens)
        WHERE id=?
    """, (chave, instante.isoformat(" "), texto, item["id"]))
    est.gravar_estado(con, "proximo_envio_em", est.sortear_proximo_envio(config, instante, rng).isoformat(" "))
    return {
        "item": {"id": item["id"], "chave": chave},
        "telefone": item["destinatario"],
        "texto": texto,
        "campanha_id": campanha_id,
        "tipo": "audio",
    }


def contar_elegiveis_followup(con, instante: datetime) -> int:
    return followup.contar_elegiveis(con, instante)


def _reservar_followup(con, instante: datetime, config: dict, rng: random.Random, *, contextual: bool):
    """Reserva o próximo follow-up automático devido (por situação, por dia ou modelo padrão)."""
    if not config.get("auto_followup_ativo"):
        return None
    for lead, passo, opcoes, origem_id in followup.candidatos_prontos(con, instante, config, contextual=contextual):
        modelo_id, textos = rng.choice(opcoes)
        texto = rng.choice(textos)
        chave = secrets.token_urlsafe(16)
        item_id = con.execute("""
            INSERT INTO fila (campanha_id, place_id, destinatario, ordem, estado, chave, aberto_em,
                              automatico, texto, tipo, modelo_id, dias_retorno, followup_origem_id)
            VALUES (NULL, ?, ?, 0, 'aberto', ?, ?, 1, ?, 'followup', ?, ?, ?)
        """, (lead["place_id"], lead["destinatario"], chave, instante.isoformat(" "),
              texto, modelo_id, passo, origem_id)).lastrowid
        est.gravar_estado(con, "proximo_envio_em", est.sortear_proximo_envio(config, instante, rng).isoformat(" "))
        resp = {
            "item": {"id": item_id, "chave": chave},
            "telefone": lead["destinatario"],
            "texto": texto,
            "campanha_id": None,
            "tipo": "followup",
        }
        if passo is not None:
            resp["dias_retorno"] = passo
        if origem_id is not None:
            resp["contexto_retorno"] = lead["contexto_followup"]
        return resp
    return None


def reservar(con, instante: datetime, rng: random.Random, *, contextual: bool = True) -> dict:
    with con:
        con.execute("BEGIN IMMEDIATE")
        est.marcar_incertos(con, instante)
        conexao = est.ler_estado(con, "conexao_estado")
        if conexao == "connecting":
            if not est._conectando_ha_muito(con, instante):
                return {"nada": True, "motivo": "conectando"}
            est._pausar_por_desconexao(con)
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
        """, est._limites_do_dia(instante) * 2).fetchall()
        config = cfg_prosp.ler_config(con)
        # Quem respondeu está esperando: a resposta aprovada não depende de campanha, intervalo nem limite de frios.
        if config["ia_conversa"] and est.ia_pode_responder(config, instante) and not con.execute(
                "SELECT 1 FROM fila WHERE automatico=1 AND estado='aberto' LIMIT 1").fetchone():
            resposta = conversa.reservar_resposta(con, instante)
            if resposta is not None:
                return resposta
        followup_ativo = bool(
            config.get("auto_followup_ativo")
            and (modelos.modelos_retorno_agendados(con) or config.get("auto_followup_modelo_id")
                 or (contextual and modelos.modelos_retorno_contextuais(con)))
        )
        if not campanhas and not followup_ativo:
            return {"nada": True, "motivo": "sem_campanha"}
        if not est.dentro_da_janela(config, instante):
            return {"nada": True, "motivo": "fora_da_janela"}
        proximo = est.ler_estado(con, "proximo_envio_em")
        if proximo and datetime.fromisoformat(proximo) > instante:
            return {"nada": True, "motivo": "intervalo"}
        abertos = con.execute("SELECT tipo FROM fila WHERE automatico=1 AND estado='aberto'").fetchall()
        if any(row["tipo"] == "audio" for row in abertos):
            return {"nada": True, "motivo": "envio_em_andamento"}
        # Respostas em áudio têm prioridade e não ficam barradas pelo limite diário de abordagens frias.
        for campanha in campanhas:
            reserva = _reservar_audio(con, campanha["id"], instante, config, rng, envio_em_andamento=bool(abertos))
            if reserva is not None:
                return reserva
        if est._envios_do_chip_hoje(con, instante) >= config["auto_limite_diario"]:
            return {"nada": True, "motivo": "limite"}
        com_saldo = []
        for campanha in campanhas:
            _, usados, limite = fila._limite_fila(con, campanha["id"], campanha["limite_diario"], hoje=instante.date())
            if usados < limite:
                com_saldo.append(campanha)
        for campanha in com_saldo:
            reserva = _reserva_campanha(con, campanha, instante, config, rng)
            if reserva is not None:
                return reserva
        if followup_ativo:
            reserva_fu = _reservar_followup(con, instante, config, rng, contextual=contextual)
            if reserva_fu is not None:
                return reserva_fu
        if campanhas and not com_saldo:
            return {"nada": True, "motivo": "limite"}
        aguardando = con.execute(f"""
            SELECT 1 FROM fila f JOIN leads l ON l.place_id=f.place_id JOIN campanhas c ON c.id=f.campanha_id
            WHERE c.modo='automatico' AND c.estado='ativa' AND f.estado='pendente' AND {cfg_prosp.AGUARDA_REVISAO}
            LIMIT 1
        """).fetchone()
        return {"nada": True, "motivo": "revisar" if aguardando else "vazia"}


def revalidar_followup(con, item_id: int, chave: str, instante: datetime) -> dict:
    """Confere a etapa e o silêncio mais uma vez, antes do envio externo."""
    with con:
        con.execute("BEGIN IMMEDIATE")
        est.marcar_incertos(con, instante)
        item = _item_automatico(con, item_id)
        fila._validar_chave_item(item, chave)
        if (item["estado"] != "aberto" or item["followup_origem_id"] is None
                or item["followup_liberado"]):
            return {"enviar": False}
        config = cfg_prosp.ler_config(con)
        if (config["auto_followup_ativo"] and est.ler_estado(con, "conexao_estado") == "open"
                and est.dentro_da_janela(config, instante)
                and followup.situacao_liberada(con, item, instante, config)):
            con.execute("UPDATE fila SET followup_liberado=1 WHERE id=?", (item_id,))
            return {"enviar": True}
        con.execute("""
            UPDATE fila SET estado='pulado', motivo='followup_cancelado', finalizado_em=?, followup_origem_id=NULL
            WHERE id=?
        """, (instante.isoformat(" ", "seconds"), item_id))
        return {"enviar": False}


def _item_automatico(con, item_id: int):
    item = fila._buscar_item(con, item_id)
    if not item["automatico"]:
        raise ConflitoProspeccao("item_manual", "Esse item não foi reservado pelo disparo automático.")
    return item


def _confirmar(con, item, texto: str, id_externo: str | None = None) -> dict:
    resultado = fila._confirmar_envio_fila(con, item, texto, canal="evolution", id_externo=id_externo)
    if not resultado["repetida"]:
        est.gravar_estado(con, "falhas_seguidas", 0)
    return {"ok": True}


def preparar_audio(con, item_id: int, chave: str) -> dict:
    with con:
        con.execute("BEGIN IMMEDIATE")
        instante = relogio.agora()
        item = _item_automatico(con, item_id)
        fila._validar_chave_item(item, chave)
        if (item["tipo"] != "audio" or item["estado"] != "aberto" or item["audio_preparado"]
                or instante >= datetime.fromisoformat(item["aberto_em"]) + timedelta(minutes=2)):
            raise ConflitoProspeccao("audio_indisponivel", "Esse áudio não tem uma reserva válida para envio.")
        audio = con.execute("""
            SELECT a.* FROM audios a JOIN campanhas c ON c.audio_id=a.id
            JOIN destinatarios d ON d.telefone=? AND d.contato<>'negada' AND d.audio='aceito'
            JOIN leads l ON l.place_id=? AND l.destinatario=d.telefone AND l.status<>'vendido'
            WHERE a.id=? AND a.arquivado=0 AND c.id=? AND c.estado='ativa' AND c.modo='automatico'
        """, (item["destinatario"], item["place_id"], item["audio_id"], item["campanha_id"])).fetchone()
        if item["estado_campanha"] == "pausada" or est.ler_estado(con, "conexao_estado") != "open":
            est._voltar_para_fila(con, item_id)
        elif audio is None:
            fila._bloquear_item(con, item_id, "audio_indisponivel", instante)
        else:
            try:
                dados = audios.ler_audio_cadastrado(audio)
            except ValueError as e:
                est._voltar_para_fila(con, item_id)
                con.execute("""
                    UPDATE campanhas SET estado='pausada', pausa_motivo='arquivo_audio', atualizada_em=? WHERE id=?
                """, (instante.isoformat(" ", "seconds"), item["campanha_id"]))
                cfg_prosp.registrar_evento(con, "falha_envio", item["place_id"], item["destinatario"],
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
        fila._validar_chave_item(item, chave)
        if item["estado"] not in ("aberto", "incerto", "enviado"):
            raise ConflitoProspeccao("item_finalizado", "Esse item já saiu da fila.")
        if item["tipo"] == "audio" and not item["audio_preparado"] and item["estado"] != "enviado":
            raise ConflitoProspeccao("audio_indisponivel", "O áudio ainda não foi preparado para envio.")
        if item["followup_origem_id"] is not None and not item["followup_liberado"]:
            raise ConflitoProspeccao("followup_nao_liberado", "O follow-up ainda não foi revalidado para envio.")
        if item["audio_id"] is not None or item["followup_origem_id"] is not None or item["rascunho_id"] is not None:
            texto = item["texto"]
        fila._validar_texto_envio(texto)
        return _confirmar(con, item, texto, id_externo)


def falhou(con, item_id: int, chave: str, motivo: str, detalhe: str = "") -> dict:
    if motivo not in ("sem_whatsapp", "erro_envio"):
        raise ValueError("Informe um motivo válido para a falha no disparo.")
    if not isinstance(detalhe, str):
        raise ValueError("O detalhe da falha deve ser um texto.")
    with con:
        con.execute("BEGIN IMMEDIATE")
        instante = relogio.agora()
        est.marcar_incertos(con, instante)
        item = _item_automatico(con, item_id)
        fila._validar_chave_item(item, chave)
        if item["estado"] == "aberto":
            pausou = []
            if motivo == "sem_whatsapp":
                fila._bloquear_item(con, item_id, motivo, instante)
            else:
                if item["tipo"] == "followup":
                    con.execute("""
                        UPDATE fila SET estado='pulado', motivo='erro_envio', finalizado_em=?,
                                        followup_origem_id=NULL WHERE id=?
                    """, (instante.isoformat(" ", "seconds"), item_id))
                else:
                    est._voltar_para_fila(con, item_id)
                falhas = est.ler_estado(con, "falhas_seguidas", 0) + 1
                est.gravar_estado(con, "falhas_seguidas", falhas)
                if falhas >= 3:
                    pausou = est.pausar_automaticas(con, "erros")
            cfg_prosp.registrar_evento(con, "falha_envio", item["place_id"], item["destinatario"],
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
            con.execute("""
                UPDATE fila SET estado='pulado', motivo='nao_enviado', finalizado_em=?, followup_origem_id=NULL
                WHERE id=?
            """, (relogio.agora().isoformat(" ", "seconds"), item_id))
        else:
            est._voltar_para_fila(con, item_id)
        return {"ok": True}
