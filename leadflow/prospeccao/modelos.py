"""Biblioteca de modelos de mensagem, variáveis, variações (---) e marcos de retorno por dia."""
import random
import re
import sqlite3
from collections.abc import Mapping
from datetime import date

from leadflow import relogio
from leadflow.prospeccao import config as cfg_prosp
from leadflow.prospeccao import previa
from leadflow.prospeccao.erros import NomeModeloEmUso

VARIAVEIS = ("empresa", "nome", "segmento", "cidade", "nota", "avaliacoes", "previa")
ETAPAS_MODELO = ("abordagem", "pedido_audio", "pos_audio", "retorno", "outra")
CONTEXTOS_RETORNO = ("abordagem", "audio", "previa", "proposta")
DIAS_SITUACAO_PADRAO = 3  # passo de um modelo por situação sem dias definidos
CAMPO_MODELO = re.compile(r"\{([^{}]*)\}")


def modelos_retorno_agendados(con: sqlite3.Connection) -> list[dict]:
    """Modelos ativos da etapa Retorno configurados com dia específico (ex.: 3, 5, 7, 15, 30)."""
    return [dict(r) for r in con.execute("""
        SELECT id, nome, texto, dias_retorno FROM modelos
        WHERE etapa='retorno' AND arquivado=0 AND dias_retorno IS NOT NULL
        ORDER BY dias_retorno, id
    """)]


def modelos_retorno_contextuais(con: sqlite3.Connection) -> dict[str, list[dict]]:
    """Modelos ativos por situação; `dias` é o passo (dias depois do envio que abriu a situação)."""
    por_contexto = {}
    for row in con.execute("""
        SELECT id, nome, texto, contexto_retorno, dias_situacao FROM modelos
        WHERE contexto_retorno IS NOT NULL AND arquivado=0 ORDER BY id
    """):
        modelo = dict(row) | {"dias": row["dias_situacao"] or DIAS_SITUACAO_PADRAO}
        por_contexto.setdefault(row["contexto_retorno"], []).append(modelo)
    return por_contexto


def passos_situacao(modelos_do_contexto: list[dict]) -> list[int]:
    """Dias dos follow-ups de uma situação, em ordem (ex.: [3, 7, 15])."""
    return sorted({m["dias"] for m in modelos_do_contexto})


def primeiro_passo(con: sqlite3.Connection, contexto: str) -> int | None:
    """Dias até o 1º follow-up da situação, ou None se não há modelo ativo para ela."""
    passos = passos_situacao(modelos_retorno_contextuais(con).get(contexto, []))
    return passos[0] if passos else None


def marcos_retorno(con: sqlite3.Connection) -> list[int]:
    return [r[0] for r in con.execute("""
        SELECT DISTINCT dias_retorno FROM modelos
        WHERE etapa='retorno' AND arquivado=0 AND dias_retorno IS NOT NULL
        ORDER BY dias_retorno
    """)]


def _parse_data_iso(valor: str | None) -> date | None:
    if not valor or len(valor) < 10:
        return None
    try:
        return date.fromisoformat(valor[:10])
    except ValueError:
        return None


def data_primeira_abordagem(con: sqlite3.Connection, place_id: str, destinatario: str = "") -> date | None:
    primeira_msg = con.execute(
        "SELECT MIN(quando) FROM mensagens WHERE place_id=? AND autor='eu' AND situacao='enviada'",
        (place_id,),
    ).fetchone()[0]
    d = _parse_data_iso(primeira_msg)
    if d is not None:
        return d
    if destinatario:
        dest = con.execute("SELECT primeira_abordagem_em FROM destinatarios WHERE telefone=?",
                           (destinatario,)).fetchone()
        d = _parse_data_iso(dest[0] if dest else None)
        if d is not None:
            return d
    ult = con.execute("SELECT ultimo_contato FROM leads WHERE place_id=?", (place_id,)).fetchone()
    return _parse_data_iso(ult[0] if ult else None)


def max_dia_retorno_enviado(con: sqlite3.Connection, place_id: str, inicio: date | None) -> int:
    row = con.execute("""
        SELECT MAX(dias_retorno), COUNT(*), MAX(quando)
        FROM mensagens WHERE place_id=? AND autor='eu' AND situacao='enviada'
    """, (place_id,)).fetchone()
    max_dia = row[0] or 0
    toques = row[1] or 0
    # envios de retorno antigos (sem dias_retorno salvo): considera os dias já cobertos até o último envio
    if toques >= 2 and inicio is not None:
        ultimo = _parse_data_iso(row[2])
        if ultimo is not None:
            max_dia = max(max_dia, max(0, (ultimo - inicio).days))
    return max_dia


def info_retorno_lead(con: sqlite3.Connection, place_id: str, destinatario: str, hoje: date,
                      marcos: list[int] | None = None) -> dict:
    marcos = marcos if marcos is not None else marcos_retorno(con)
    inicio = data_primeira_abordagem(con, place_id, destinatario)
    if inicio is None:
        return {"primeira_abordagem": "", "dias_desde_inicio": None, "proximo_marco": None}
    dias = max(0, (hoje - inicio).days)
    if not marcos:
        return {"primeira_abordagem": inicio.isoformat(), "dias_desde_inicio": dias, "proximo_marco": None}
    max_env = max_dia_retorno_enviado(con, place_id, inicio)
    devidos = [m for m in marcos if m > max_env and dias >= m]
    alvo = max(devidos) if devidos else next((m for m in marcos if m > max_env), None)
    return {"primeira_abordagem": inicio.isoformat(), "dias_desde_inicio": dias, "proximo_marco": alvo}


def validar_modelo(texto: str) -> None:
    if not isinstance(texto, str) or not texto.strip() or len(texto) > 4000:
        raise ValueError("Informe uma mensagem de até 4000 caracteres.")
    for campo in CAMPO_MODELO.finditer(texto):
        if campo[1] not in VARIAVEIS:
            raise ValueError(f"Variável desconhecida: {campo[0]}.")


def versoes_modelo(texto: str) -> list[str]:
    partes = re.split(r"^[ \t]*---[ \t]*\r?$", texto, flags=re.MULTILINE)
    return [parte.strip() for parte in partes if parte.strip()]


def escolher_versao(texto: str, rng: random.Random) -> str:
    versoes = versoes_modelo(texto)
    return rng.choice(versoes) if versoes else ""


def versao_enviada(con: sqlite3.Connection, modelo_id: int | None, place_id: str, texto: str) -> str:
    """Qual versão do modelo gerou este texto, para comparar os resultados ('' se foi editado)."""
    modelo = con.execute("SELECT texto FROM modelos WHERE id=?", (modelo_id,)).fetchone()
    lead = con.execute("SELECT nome, telefone, segmento, cidade, nota, avaliacoes FROM leads WHERE place_id=?", (place_id,)).fetchone()
    if modelo is None or lead is None:
        return ""
    return next((v[:200] for v in versoes_modelo(modelo[0]) if renderizar(v, lead)[0].strip() == texto.strip()), "")


def renderizar(texto: str, lead: Mapping) -> tuple[str, list[str]]:
    lead = dict(lead)
    nome = lead.get("nome")
    nota = lead.get("nota")
    valores = {
        "empresa": nome,
        "nome": nome,
        "segmento": (lead.get("segmento") or "").lower(),
        "cidade": lead.get("cidade"),
        "nota": str(nota).replace(".", ",") if nota is not None else None,
        "avaliacoes": lead.get("avaliacoes"),
        "previa": previa.link(lead),
    }
    faltando = []

    def substituir(campo):
        if campo[1] not in valores:
            return campo[0]
        valor = valores[campo[1]]
        if valor is not None and str(valor).strip():
            return str(valor)
        if campo[1] not in faltando:
            faltando.append(campo[1])
        return ""

    pronto = CAMPO_MODELO.sub(substituir, texto)
    return pronto, faltando


def listar_modelos(con: sqlite3.Connection, etapa: str | None = None, arquivados: bool = False,
                   dias_retorno: int | None = None) -> list[dict]:
    if etapa is not None and etapa not in ETAPAS_MODELO:
        raise ValueError("Escolha uma etapa válida para a mensagem.")
    if dias_retorno is not None and (type(dias_retorno) is not int or not 1 <= dias_retorno <= 365):
        raise ValueError("Informe o dia do retorno entre 1 e 365.")
    modelos = con.execute("""
        SELECT mo.id, mo.nome, mo.etapa, mo.texto, mo.arquivado, mo.dias_retorno, mo.contexto_retorno,
               mo.dias_situacao, COUNT(m.modelo_id) AS usos,
               COUNT(DISTINCT CASE WHEN EXISTS (
                   SELECT 1 FROM eventos e WHERE e.tipo='respondeu'
                   AND e.destinatario=COALESCE(f.destinatario, l.destinatario) AND e.quando>datetime(m.quando, ?)
               ) THEN COALESCE(f.destinatario, l.destinatario) END) AS respostas
        FROM modelos mo LEFT JOIN mensagens m ON m.modelo_id=mo.id AND m.situacao='enviada'
                        LEFT JOIN leads l ON l.place_id=m.place_id
                        LEFT JOIN fila f ON f.campanha_id=m.campanha_id AND f.chave=m.chave
        WHERE mo.arquivado=? AND (? IS NULL OR mo.etapa=?) AND (? IS NULL OR mo.dias_retorno=?)
        GROUP BY mo.id ORDER BY mo.dias_retorno IS NULL, mo.dias_retorno, mo.nome, mo.id
    """, (f"+{cfg_prosp.SEGUNDOS_RESPOSTA_AUTOMATICA} seconds", int(arquivados), etapa, etapa, dias_retorno, dias_retorno))
    return [{chave: valor for chave, valor in m.items()
             if chave not in ("contexto_retorno", "dias_situacao") or valor is not None}
            for m in map(dict, modelos)]


def _validar_dias_retorno(etapa: str, dias_retorno):
    if etapa != "retorno":
        return None
    if dias_retorno is None or dias_retorno == "":
        return None
    if type(dias_retorno) is not int or not 1 <= dias_retorno <= 365:
        raise ValueError("O dia do retorno deve ser um número inteiro entre 1 e 365.")
    return dias_retorno


def _validar_dados_modelo(con, nome, etapa, texto, arquivado, modelo_id=None, dias_retorno=None):
    if not isinstance(nome, str) or not nome.strip():
        raise ValueError("Informe o nome da mensagem.")
    if etapa not in ETAPAS_MODELO:
        raise ValueError("Escolha uma etapa válida para a mensagem.")
    if type(arquivado) not in (bool, int) or arquivado not in (0, 1):
        raise ValueError("Informe se a mensagem está arquivada.")
    dias_validos = _validar_dias_retorno(etapa, dias_retorno)
    validar_modelo(texto)
    nome = nome.strip()
    if not arquivado and con.execute(
        "SELECT 1 FROM modelos WHERE nome=? AND arquivado=0 AND id IS NOT ?", (nome, modelo_id)
    ).fetchone():
        raise NomeModeloEmUso("Já existe uma mensagem com esse nome.")
    return nome, dias_validos


def _validar_contexto_retorno(etapa, contexto, dias):
    if contexto is None or contexto == "":
        return None
    if etapa != "retorno" or contexto not in CONTEXTOS_RETORNO or dias is not None:
        raise ValueError("Escolha uma situação de follow-up sem marco por dia.")
    return contexto


def _validar_dias_situacao(contexto, dias):
    if dias is None or dias == "":
        return None
    if contexto is None:
        raise ValueError("Os dias depois só valem para follow-up por situação.")
    if type(dias) is not int or not 1 <= dias <= 365:
        raise ValueError("Informe em quantos dias o follow-up sai, entre 1 e 365.")
    return dias


def _ativar_contexto(con, contexto):
    if contexto:
        con.execute("""
            INSERT OR IGNORE INTO config (chave, valor) VALUES ('followup_contextual_configurado', 'true')
        """)


def criar_modelo(con: sqlite3.Connection, nome: str, etapa: str, texto: str,
                 dias_retorno: int | None = None, *, contexto_retorno: str | None = None,
                 dias_situacao: int | None = None) -> int:
    with con:
        con.execute("BEGIN IMMEDIATE")
        nome, dias_validos = _validar_dados_modelo(con, nome, etapa, texto, 0, dias_retorno=dias_retorno)
        contexto = _validar_contexto_retorno(etapa, contexto_retorno, dias_validos)
        passo = _validar_dias_situacao(contexto, dias_situacao)
        _ativar_contexto(con, contexto)
        quando = relogio.agora().isoformat(" ", "seconds")
        return con.execute("""
            INSERT INTO modelos (nome, etapa, texto, dias_retorno, contexto_retorno, dias_situacao,
                                 criado_em, atualizado_em)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (nome, etapa, texto, dias_validos, contexto, passo, quando, quando)).lastrowid


def editar_modelo(con: sqlite3.Connection, id: int, dados: dict) -> bool:
    with con:
        con.execute("BEGIN IMMEDIATE")
        atual = con.execute("""
            SELECT nome, etapa, texto, arquivado, dias_retorno, contexto_retorno, dias_situacao FROM modelos WHERE id=?
        """, (id,)).fetchone()
        if atual is None:
            return False
        nome, etapa, texto, arquivado, dias_retorno, contexto, passo = (
            dados.get(campo, atual[campo]) for campo in atual.keys())
        nome, dias_validos = _validar_dados_modelo(con, nome, etapa, texto, arquivado, id, dias_retorno=dias_retorno)
        contexto = _validar_contexto_retorno(etapa, contexto, dias_validos)
        # Ao deixar de ser um modelo por situação, os dias depois deixam de valer.
        passo = _validar_dias_situacao(contexto, passo if contexto is not None else None)
        _ativar_contexto(con, contexto)
        con.execute("""
            UPDATE modelos SET nome=?, etapa=?, texto=?, arquivado=?, dias_retorno=?, contexto_retorno=?,
                               dias_situacao=?, atualizado_em=? WHERE id=?
        """, (nome, etapa, texto, arquivado, dias_validos, contexto, passo,
              relogio.agora().isoformat(" ", "seconds"), id))
        return True
