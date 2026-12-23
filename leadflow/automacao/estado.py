"""Estado do chip, janelas de horário, contagem diária, incertos e controle de campanhas automáticas."""
import json
import random
from contextlib import nullcontext
from datetime import date, datetime, timedelta

from leadflow import relogio
from leadflow.prospeccao import config as cfg_prosp
from leadflow.prospeccao.erros import CampanhaInexistente, ConflitoProspeccao


def ler_estado(con, chave: str, padrao=None):
    registro = con.execute("SELECT valor FROM config WHERE chave=?", (chave,)).fetchone()
    return json.loads(registro[0]) if registro is not None else padrao


def gravar_estado(con, chave: str, valor) -> None:
    with nullcontext() if con.in_transaction else con:
        con.execute("""
            INSERT INTO config (chave, valor) VALUES (?, ?) ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor
        """, (chave, json.dumps(valor, ensure_ascii=False)))


# shortcut: só feriados nacionais de data fixa; incluir Carnaval, Sexta-feira Santa e Corpus Christi se incomodarem
FERIADOS = {"01-01", "04-21", "05-01", "09-07", "10-12", "11-02", "11-15", "11-20", "12-25"}


def dia_de_envio(config: dict, data: date) -> bool:
    return data.strftime("%m-%d") not in FERIADOS and data.isoweekday() in cfg_prosp.dias_config(config["auto_dias"])


def proximo_dia_de_envio(config: dict, data: date) -> date:
    for _ in range(15):  # sempre há um dia de envio em duas semanas
        if dia_de_envio(config, data):
            break
        data += timedelta(days=1)
    return data


def dentro_da_janela(config: dict, instante: datetime) -> bool:
    hora = instante.strftime("%H:%M")
    return dia_de_envio(config, instante) and any(
        inicio <= hora < fim for inicio, fim in cfg_prosp.janelas_config(config["auto_janelas"])
    )


def ia_pode_responder(config: dict, instante: datetime) -> bool:
    """Quem escreveu está esperando: a IA vai da primeira janela até `ia_ate`, sem parar no almoço."""
    inicio = min(janela[0] for janela in cfg_prosp.janelas_config(config["auto_janelas"]))
    return dentro_da_janela(config, instante) or (
        instante.isoweekday() in cfg_prosp.dias_config(config["auto_dias"])
        and inicio <= instante.strftime("%H:%M") < config["ia_ate"])


def sortear_proximo_envio(config: dict, instante: datetime, rng: random.Random) -> datetime:
    return instante + timedelta(minutes=rng.uniform(config["auto_intervalo_min"], config["auto_intervalo_max"]))


def _limites_do_dia(instante: datetime) -> tuple[str, str]:
    hoje = instante.date()
    return hoje.isoformat(), (hoje + timedelta(days=1)).isoformat()


def _voltar_para_fila(con, item_id: int) -> None:
    con.execute("""
        UPDATE fila SET estado='pendente', motivo='', chave=NULL, aberto_em=NULL, finalizado_em=NULL,
                        automatico=0, texto=NULL, audio_preparado=0 WHERE id=?
    """, (item_id,))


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


def _envios_do_chip_hoje(con, instante: datetime) -> int:
    inicio, fim = _limites_do_dia(instante)
    # A exclusão de uma campanha apaga a fila, mas preserva o evento do disparo.
    # Áudios e respostas aprovadas, mandados a quem já respondeu, não consomem o limite diário de abordagens frias.
    return con.execute("""
        SELECT
            (SELECT COUNT(*) FROM fila
             WHERE automatico=1 AND tipo<>'audio' AND rascunho_id IS NULL AND estado IN ('aberto', 'incerto', 'enviado')
               AND aberto_em>=? AND aberto_em<?)
            + (SELECT COUNT(*) FROM eventos e WHERE campanha_id IS NULL AND tipo IN ('abordado', 'retorno')
               AND json_extract(detalhe, '$.reserva_em')>=? AND json_extract(detalhe, '$.reserva_em')<?
               AND NOT EXISTS (SELECT 1 FROM fila f WHERE f.destinatario=e.destinatario
                               AND f.aberto_em=json_extract(e.detalhe, '$.reserva_em')))
    """, (inicio, fim, inicio, fim)).fetchone()[0]


def _conectando_ha_muito(con, instante: datetime) -> bool:
    desde = ler_estado(con, "conexao_em")
    return desde is not None and instante - datetime.fromisoformat(desde) >= timedelta(minutes=5)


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
        """, (motivo, relogio.agora().isoformat(" ", "seconds")))
        if motivo in ("erros", "descadastros") and cfg_prosp.ler_config(con).get("auto_followup_ativo"):
            gravar_estado(con, "auto_followup_ativo", False)
            gravar_estado(con, "auto_followup_pausa", motivo)
    return ids


def _pausar_por_desconexao(con) -> list[int]:
    if cfg_prosp.ler_config(con)["pausar_ao_desconectar"]:
        return pausar_automaticas(con, "desconectado")
    return []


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


def _mudar_estado_campanha(con, campanha_id: int, estado: str, pausa_motivo: str) -> None:
    with con:
        con.execute("BEGIN IMMEDIATE")
        campanha = con.execute("SELECT modo, estado FROM campanhas WHERE id=?", (campanha_id,)).fetchone()
        if campanha is None:
            raise CampanhaInexistente
        if campanha["estado"] == "encerrada":
            raise ConflitoProspeccao("encerrada", "Essa campanha foi encerrada.")
        if estado == "ativa" and campanha["modo"] == "automatico" and ler_estado(con, "conexao_estado") != "open":
            raise ConflitoProspeccao("desconectado", "Conecte o chip antes de iniciar.")
        con.execute(
            "UPDATE campanhas SET estado=?, pausa_motivo=?, atualizada_em=? WHERE id=?",
            (estado, pausa_motivo, relogio.agora().isoformat(" ", "seconds"), campanha_id),
        )


def iniciar_campanha(con, campanha_id: int) -> None:
    _mudar_estado_campanha(con, campanha_id, "ativa", "")


def pausar_campanha(con, campanha_id: int) -> None:
    _mudar_estado_campanha(con, campanha_id, "pausada", "manual")


def estado_automacao(con, instante: datetime) -> dict:
    with con:
        con.execute("BEGIN IMMEDIATE")
        marcar_incertos(con, instante)
        config = cfg_prosp.ler_config(con)
        incertos = con.execute("""
            SELECT f.id AS item_id, l.nome AS empresa, f.destinatario AS telefone, f.texto, f.aberto_em,
                   CASE
                     WHEN f.rascunho_id IS NOT NULL THEN 'Resposta da IA'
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
