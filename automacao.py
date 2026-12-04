"""Ritmo e fila do disparo automático, sem chamadas externas."""

import json
import random
import secrets
from contextlib import nullcontext
from datetime import datetime, timedelta

import prospeccao
from prospeccao import ConflitoProspeccao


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
        return con.execute("""
            UPDATE fila SET estado='incerto' WHERE automatico=1 AND estado='aberto' AND aberto_em<?
        """, (vencimento,)).rowcount


def _limites_do_dia(instante):
    hoje = instante.date()
    return hoje.isoformat(), (hoje + timedelta(days=1)).isoformat()


def _envios_do_chip_hoje(con, instante):
    inicio, fim = _limites_do_dia(instante)
    # A exclusão de uma campanha apaga a fila, mas preserva o evento do disparo.
    return con.execute("""
        SELECT
            (SELECT COUNT(*) FROM fila
             WHERE automatico=1 AND estado IN ('aberto', 'incerto', 'enviado') AND aberto_em>=? AND aberto_em<?)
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
        # lead com site próprio só sai depois que o Yohan olhar o site e aprovar (sites_para_revisar)
        if lead["tipo"] == "site_ruim" and lead["site_decisao"] != "mandar":
            if lead["site_decisao"] == "nao_mandar":
                prospeccao._bloquear_item(con, item["id"], "site_recusado", instante)
            continue
        texto, faltando = prospeccao.renderizar(prospeccao.escolher_versao(campanha["texto"], rng), lead)
        if faltando or not texto.strip():
            prospeccao._bloquear_item(con, item["id"], "dados_incompletos", instante)
            continue
        chave = secrets.token_urlsafe(16)
        con.execute("""
            UPDATE fila SET estado='aberto', automatico=1, chave=?, aberto_em=?, texto=? WHERE id=?
        """, (chave, instante.isoformat(" "), texto, item["id"]))
        gravar_estado(con, "proximo_envio_em", sortear_proximo_envio(config, instante, rng).isoformat(" "))
        return {"item": {"id": item["id"], "chave": chave}, "telefone": item["destinatario"],
                "texto": texto, "campanha_id": campanha["id"]}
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
            SELECT c.id, c.limite_diario, m.texto FROM campanhas c JOIN modelos m ON m.id=c.modelo_id
            WHERE c.modo='automatico' AND c.estado='ativa'
            ORDER BY (
                SELECT COUNT(*) FROM fila f WHERE f.campanha_id=c.id AND f.automatico=1
                    AND f.estado IN ('aberto', 'incerto', 'enviado') AND f.aberto_em>=? AND f.aberto_em<?
            ), c.id
        """, _limites_do_dia(instante)).fetchall()
        if not campanhas:
            return {"nada": True, "motivo": "sem_campanha"}
        config = prospeccao.ler_config(con)
        if not dentro_da_janela(config, instante):
            return {"nada": True, "motivo": "fora_da_janela"}
        proximo = ler_estado(con, "proximo_envio_em")
        if proximo and datetime.fromisoformat(proximo) > instante:
            return {"nada": True, "motivo": "intervalo"}
        if _envios_do_chip_hoje(con, instante) >= config["auto_limite_diario"]:
            return {"nada": True, "motivo": "limite"}
        alguma_com_saldo = False
        for campanha in campanhas:
            _, usados, limite = prospeccao._limite_fila(con, campanha["id"], campanha["limite_diario"],
                                                       hoje=instante.date())
            if usados < limite:
                alguma_com_saldo = True
                reserva = _reserva_campanha(con, campanha, instante, config, rng)
                if reserva is not None:
                    return reserva
        if not alguma_com_saldo:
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


def confirmar(con, item_id: int, chave: str, texto: str, id_externo: str) -> dict:
    prospeccao._validar_texto_envio(texto)
    if not isinstance(id_externo, str) or not id_externo.strip():
        raise ValueError("Informe o identificador da mensagem na Evolution.")
    with con:
        con.execute("BEGIN IMMEDIATE")
        item = _item_automatico(con, item_id)
        prospeccao._validar_chave_item(item, chave)
        if item["estado"] not in ("aberto", "incerto", "enviado"):
            raise ConflitoProspeccao("item_finalizado", "Esse item já saiu da fila.")
        return _confirmar(con, item, texto, id_externo)


def _voltar_para_fila(con, item_id):
    con.execute("""
        UPDATE fila SET estado='pendente', motivo='', chave=NULL, aberto_em=NULL, finalizado_em=NULL,
                        automatico=0, texto=NULL WHERE id=?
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
            SELECT f.id AS item_id, l.nome AS empresa, f.destinatario AS telefone, f.texto, f.aberto_em, c.nome AS campanha
            FROM fila f JOIN leads l ON l.place_id=f.place_id JOIN campanhas c ON c.id=f.campanha_id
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
            return _confirmar(con, item, item["texto"])
        _voltar_para_fila(con, item_id)
        return {"ok": True}
