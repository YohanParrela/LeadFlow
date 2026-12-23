"""Configurações persistidas em `config`, validação de horários/cadência, mínimos e eventos."""
import json
import re
import sqlite3
from collections.abc import Mapping
from datetime import datetime, timedelta

from leadflow import relogio

DIAS_FOLLOWUP = 3
# resposta mais rápida que isso é o robô de saudação do WhatsApp da empresa, não uma pessoa
SEGUNDOS_RESPOSTA_AUTOMATICA = 15
# lead com site próprio ainda não revisado (f = fila, l = leads); o disparo automático pula
# a mensagem diz que o site não abriu: precisa de um teste nas últimas 24 h (parâmetro: `limite_conferencia`)
AGUARDA_CONFERENCIA = "l.site_mensagem<>'' AND l.problemas LIKE 'fora do ar%' AND l.site_conferido_em<?"
AGUARDA_REVISAO = "l.tipo='site_ruim' AND l.site_decisao='' AND l.status NOT IN ('descartado','arquivado')"
# place_id de quem já demonstrou interesse; o evento guarda isso mesmo depois de arquivar ou mudar o status
INTERESSADOS = """
    SELECT place_id FROM leads WHERE status IN ('interessado','negociando','vendido')
    UNION SELECT place_id FROM eventos
    WHERE tipo='status' AND json_extract(detalhe, '$.para') IN ('interessado','negociando','vendido')
"""

CONFIG_PADRAO = {
    "limite_global": 30,
    "abrir_em": "desktop",
    "modelo_whatsapp_id": None,
    "vendedor": "",
    "auto_dias": "1-5",
    "auto_janelas": "09:00-12:00,14:00-17:00",
    "auto_intervalo_min": 3,
    "auto_intervalo_max": 8,
    "auto_limite_diario": 20,
    "pausar_ao_desconectar": True,
    "cadencia_followup": "3,7,15,30",
    "min_nota": 4.5,
    "min_avaliacoes": 50,
    "auto_followup_ativo": False,
    "auto_followup_sem_interesse": True,
    "auto_followup_sem_interesse_min_dias": 30,
    "auto_followup_modelo_id": None,
    "auto_followup_max_toques": 2,
    "auto_followup_dias": 3,
    "ia_classificar_respostas": False,
    "ia_conversa": False,
    "ia_sozinha": False,
    "ia_ate": "20:00",
}


def limite_conferencia(instante: datetime) -> str:
    return (instante - timedelta(hours=24)).isoformat(" ", "seconds")


def ler_config(con: sqlite3.Connection) -> dict:
    config = CONFIG_PADRAO.copy()
    for chave, valor in con.execute("SELECT chave, valor FROM config"):
        if chave in config:
            config[chave] = json.loads(valor)
    return config


def dias_config(texto: str) -> set[int]:
    if isinstance(texto, str) and re.fullmatch(r"[1-7]-[1-7]", texto):
        inicio, fim = map(int, texto.split("-"))
        if inicio <= fim:
            return set(range(inicio, fim + 1))
    if isinstance(texto, str) and re.fullmatch(r"[1-7](?:,[1-7])*", texto):
        return set(map(int, texto.split(",")))
    raise ValueError("Informe os dias do chip como 1-5 ou 1,3,5 (segunda=1, domingo=7).")


def janelas_config(texto: str) -> list[tuple[str, str]]:
    horario = r"(?:[01][0-9]|2[0-3]):[0-5][0-9]"
    if isinstance(texto, str) and re.fullmatch(fr"{horario}-{horario}(?:,{horario}-{horario})*", texto):
        janelas = [(janela[:5], janela[6:]) for janela in texto.split(",")]
        if all(inicio < fim for inicio, fim in janelas):
            return janelas
    raise ValueError("Informe as janelas do chip como 09:00-12:00,14:00-17:00, com início antes do fim.")


def cadencia_config(texto: str) -> list[int]:
    if isinstance(texto, str):
        limpo = texto.replace(" ", "")
        if re.fullmatch(r"\d+(?:,\d+){0,9}", limpo):
            passos = [int(p) for p in limpo.split(",")]
            if all(1 <= p <= 365 for p in passos):
                return passos
    raise ValueError("Informe a cadência como dias separados por vírgula entre 1 e 365 (ex.: 3,7,15,30).")


def dias_proximo_followup(con: sqlite3.Connection, toques_enviados: int) -> int:
    try:
        passos = cadencia_config(ler_config(con)["cadencia_followup"])
    except ValueError:
        return DIAS_FOLLOWUP
    indice = min(max(toques_enviados - 1, 0), len(passos) - 1)
    return passos[indice]


def contar_toques(con: sqlite3.Connection, place_id: str) -> int:
    return con.execute(
        "SELECT COUNT(*) FROM mensagens WHERE place_id=? AND autor='eu' AND situacao='enviada'",
        (place_id,),
    ).fetchone()[0]


def mapa_toques(con: sqlite3.Connection) -> dict[str, int]:
    return {
        r[0]: r[1]
        for r in con.execute(
            "SELECT place_id, COUNT(*) FROM mensagens WHERE autor='eu' AND situacao='enviada' GROUP BY place_id"
        )
    }


def atende_minimo(lead: Mapping, config: Mapping) -> bool:
    """Confere se o lead atinge a nota mínima (estritamente acima) e o mínimo de avaliações."""
    min_nota = float(config.get("min_nota") or 0)
    min_aval = int(config.get("min_avaliacoes") or 0)
    nota = lead["nota"]
    avaliacoes = lead["avaliacoes"] or 0
    if min_nota > 0 and (nota is None or float(nota) <= min_nota):
        return False
    if min_aval > 0 and avaliacoes < min_aval:
        return False
    return True


def salvar_config(con: sqlite3.Connection, dados: dict) -> dict:
    alteracoes = {chave: dados[chave] for chave in CONFIG_PADRAO if chave in dados}
    for chave, valor in alteracoes.items():
        if chave in ("limite_global", "auto_limite_diario"):
            if type(valor) is not int or not 1 <= valor <= 500:
                raise ValueError("O limite diário deve ser um número inteiro entre 1 e 500.")
        elif chave in ("auto_intervalo_min", "auto_intervalo_max"):
            if type(valor) is not int or not 1 <= valor <= 120:
                raise ValueError("O intervalo do chip deve ser um número inteiro entre 1 e 120 minutos.")
        elif chave == "auto_janelas":
            janelas_config(valor)
        elif chave == "ia_ate":
            if not isinstance(valor, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", valor):
                raise ValueError("Informe até que horas a IA responde, como 20:00.")
        elif chave == "auto_dias":
            dias_config(valor)
        elif chave == "cadencia_followup":
            alteracoes[chave] = ",".join(str(p) for p in cadencia_config(valor))
        elif chave == "min_nota":
            if type(valor) not in (int, float) or not 0 <= float(valor) <= 5:
                raise ValueError("A nota mínima deve ser um número entre 0 e 5 (ex.: 4.5).")
            alteracoes[chave] = round(float(valor), 1)
        elif chave == "min_avaliacoes":
            if type(valor) is not int or not 0 <= valor <= 100000:
                raise ValueError("O mínimo de avaliações deve ser um número inteiro entre 0 e 100000.")
        elif chave == "auto_followup_max_toques":
            if type(valor) is not int or not 2 <= valor <= 10:
                raise ValueError("O máximo de mensagens por lead deve ser um inteiro entre 2 e 10.")
        elif chave == "auto_followup_dias":
            if type(valor) is not int or not 1 <= valor <= 90:
                raise ValueError("O intervalo mínimo do follow-up automático deve ser entre 1 e 90 dias.")
        elif chave == "auto_followup_sem_interesse_min_dias":
            if type(valor) is not int or not 0 <= valor <= 365:
                raise ValueError("O mínimo de dias para leads sem interesse deve ser um inteiro entre 0 e 365.")
        elif chave == "auto_followup_modelo_id":
            if valor is not None and (type(valor) is not int or not 1 <= valor < 2**63):
                raise ValueError("Escolha uma mensagem de retorno ativa.")
        elif chave == "modelo_whatsapp_id":
            if valor is not None and (type(valor) is not int or not 1 <= valor < 2**63):
                raise ValueError("Escolha uma mensagem de primeira abordagem ativa.")
        elif chave in ("pausar_ao_desconectar", "auto_followup_ativo", "auto_followup_sem_interesse",
                       "ia_classificar_respostas", "ia_conversa", "ia_sozinha"):
            if type(valor) is not bool:
                raise ValueError("Informe verdadeiro ou falso para essa opção.")
        elif chave == "abrir_em":
            if valor not in ("desktop", "web"):
                raise ValueError("Escolha abrir o WhatsApp no Desktop ou na Web.")
        elif not isinstance(valor, str):
            raise ValueError("O perfil deve ser um texto.")
    with con:
        con.execute("BEGIN IMMEDIATE")
        antes = ler_config(con)
        config = antes | alteracoes
        if config["auto_intervalo_min"] > config["auto_intervalo_max"]:
            raise ValueError("O intervalo mínimo do chip deve ser menor ou igual ao máximo.")
        zap_id = alteracoes.get("modelo_whatsapp_id")
        if zap_id is not None and not con.execute(
            "SELECT 1 FROM modelos WHERE id=? AND etapa='abordagem' AND arquivado=0", (zap_id,)
        ).fetchone():
            raise ValueError("Escolha uma mensagem de primeira abordagem ativa da Biblioteca.")
        mod_id = alteracoes.get("auto_followup_modelo_id")
        if mod_id is not None and not con.execute(
            "SELECT 1 FROM modelos WHERE id=? AND etapa='retorno' AND arquivado=0 AND contexto_retorno IS NULL", (mod_id,)
        ).fetchone():
            raise ValueError("Escolha uma mensagem de retorno ativa da Biblioteca.")
        if config["auto_followup_ativo"]:
            tem_agendado = bool(con.execute(
                "SELECT 1 FROM modelos WHERE etapa='retorno' AND arquivado=0 AND (dias_retorno IS NOT NULL OR contexto_retorno IS NOT NULL) LIMIT 1"
            ).fetchone())
            alvo = config["auto_followup_modelo_id"]
            tem_padrao = alvo is not None and bool(con.execute(
                "SELECT 1 FROM modelos WHERE id=? AND etapa='retorno' AND arquivado=0 AND contexto_retorno IS NULL", (alvo,)
            ).fetchone())
            if not tem_agendado and not tem_padrao:
                raise ValueError(
                    "Crie ao menos uma mensagem de Retorno por situação ou por dia na Biblioteca "
                    "ou escolha um modelo padrão antes de ligar o follow-up automático."
                )
        con.executemany(
            "INSERT INTO config (chave, valor) VALUES (?, ?) ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor",
            ((chave, json.dumps(valor, ensure_ascii=False)) for chave, valor in alteracoes.items()),
        )
        if config["ia_conversa"] and not antes["ia_conversa"]:
            # A IA só entra em conversas começadas daqui em diante (`conversa.preparar`).
            con.execute("INSERT INTO config (chave, valor) VALUES ('ia_desde', ?) ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor",
                        (json.dumps(relogio.agora().isoformat(" ", "seconds")),))
        if alteracoes.get("ia_conversa") is False or alteracoes.get("ia_sozinha") is False:
            # Desligar vale para o que ainda não saiu; religar depois não pode soltar resposta velha.
            con.execute("""
                UPDATE fila SET estado='pulado', motivo='ia_desligada', finalizado_em=?
                WHERE rascunho_id IS NOT NULL AND estado='pendente'
            """, (relogio.agora().isoformat(" ", "seconds"),))
        if alteracoes.get("auto_followup_ativo") is True:
            con.execute("DELETE FROM config WHERE chave='auto_followup_pausa'")
        return ler_config(con)


def registrar_evento(con: sqlite3.Connection, tipo: str, place_id: str | None,
                     destinatario: str | None = None, campanha_id: int | None = None,
                     detalhe: dict | None = None) -> int:
    cur = con.execute(
        "INSERT INTO eventos (quando, place_id, destinatario, campanha_id, tipo, detalhe) VALUES (?, ?, ?, ?, ?, ?)",
        (relogio.agora().isoformat(" ", "seconds"), place_id, destinatario, campanha_id, tipo,
         json.dumps(detalhe if detalhe is not None else {}, ensure_ascii=False)),
    )
    return cur.lastrowid
