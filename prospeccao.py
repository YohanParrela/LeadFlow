"""Persistência e regras da prospecção assistida."""
import hashlib
import json
import math
import random
import re
import secrets
import sqlite3
from collections.abc import Mapping
from contextlib import nullcontext
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

import vendas


VERSAO_BANCO = 7
PASTA_AUDIOS = Path(__file__).resolve().parent / "audios"
LIMITE_AUDIO = 10 * 1024 * 1024
DIAS_FOLLOWUP = 3
VARIAVEIS = ("empresa", "nome", "segmento", "cidade", "nota", "avaliacoes")
ETAPAS_MODELO = ("abordagem", "pedido_audio", "pos_audio", "retorno", "outra")
CAMPO_MODELO = re.compile(r"\{([^{}]*)\}")
FILTROS_CAMPANHA = ("segmento", "cidade", "uf", "tipo", "nota_alta", "min_avaliacoes")
ESTADOS_CAMPANHA = ("ativa", "pausada", "encerrada")
MODOS_CAMPANHA = ("manual", "automatico")
# lead com site próprio que o Yohan ainda não revisou (f = fila, l = leads); o disparo automático pula
AGUARDA_REVISAO = "l.tipo='site_ruim' AND l.site_decisao=''"
MOTIVOS_PREVIA = ("descadastrado", "ja_abordado", "sem_celular", "repetido", "em_outra_campanha", "status")
MOTIVOS_PULAR = ("numero_errado", "fora_do_perfil", "depois")
CONFIG_PADRAO = {
    "limite_global": 30,
    "horario_inicio": "08:00",
    "horario_fim": "18:00",
    "dias_uteis": "1-6",
    "abrir_em": "desktop",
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
}

ESQUEMA_V1 = """
ALTER TABLE leads ADD COLUMN destinatario TEXT DEFAULT '';
CREATE INDEX idx_leads_destinatario ON leads(destinatario);
CREATE INDEX idx_leads_status ON leads(status);

CREATE TABLE destinatarios (
  telefone TEXT PRIMARY KEY,
  contato TEXT NOT NULL DEFAULT 'desconhecida' CHECK (contato IN ('desconhecida','concedida','negada')),
  contato_em TEXT, contato_origem TEXT, contato_evidencia TEXT,
  audio TEXT NOT NULL DEFAULT 'nao_pedido' CHECK (audio IN ('nao_pedido','pedido','aceito','recusado')),
  audio_em TEXT, audio_evidencia TEXT,
  primeira_abordagem_em TEXT,
  ultimo_envio_em TEXT
);

CREATE TABLE modelos (
  id INTEGER PRIMARY KEY,
  nome TEXT NOT NULL,
  etapa TEXT NOT NULL CHECK (etapa IN ('abordagem','pedido_audio','pos_audio','retorno','outra')),
  texto TEXT NOT NULL,
  arquivado INTEGER NOT NULL DEFAULT 0,
  criado_em TEXT NOT NULL, atualizado_em TEXT NOT NULL
);

CREATE TABLE audios (
  id INTEGER PRIMARY KEY,
  nome TEXT NOT NULL, descricao TEXT NOT NULL DEFAULT '',
  arquivo TEXT NOT NULL UNIQUE,
  formato TEXT NOT NULL,
  bytes INTEGER NOT NULL, duracao_s REAL, sha256 TEXT NOT NULL,
  arquivado INTEGER NOT NULL DEFAULT 0,
  criado_em TEXT NOT NULL
);

CREATE TABLE campanhas (
  id INTEGER PRIMARY KEY,
  nome TEXT NOT NULL,
  modelo_id INTEGER NOT NULL REFERENCES modelos(id),
  audio_id INTEGER REFERENCES audios(id),
  filtros TEXT NOT NULL DEFAULT '{}',
  limite_diario INTEGER NOT NULL DEFAULT 30,
  estado TEXT NOT NULL DEFAULT 'ativa' CHECK (estado IN ('ativa','pausada','encerrada')),
  criada_em TEXT NOT NULL, atualizada_em TEXT NOT NULL
);

CREATE TABLE fila (
  id INTEGER PRIMARY KEY,
  campanha_id INTEGER NOT NULL REFERENCES campanhas(id),
  place_id TEXT NOT NULL REFERENCES leads(place_id),
  destinatario TEXT NOT NULL,
  ordem INTEGER NOT NULL,
  estado TEXT NOT NULL DEFAULT 'pendente'
        CHECK (estado IN ('pendente','aberto','enviado','pulado','bloqueado')),
  motivo TEXT NOT NULL DEFAULT '',
  chave TEXT,
  aberto_em TEXT, finalizado_em TEXT,
  UNIQUE (campanha_id, destinatario)
);
CREATE INDEX idx_fila_campanha_estado ON fila(campanha_id, estado, ordem);

ALTER TABLE mensagens ADD COLUMN origem TEXT DEFAULT 'legado';
ALTER TABLE mensagens ADD COLUMN situacao TEXT DEFAULT 'nao_confirmada';
ALTER TABLE mensagens ADD COLUMN canal TEXT DEFAULT 'whatsapp_manual';
ALTER TABLE mensagens ADD COLUMN tipo TEXT DEFAULT 'texto';
ALTER TABLE mensagens ADD COLUMN campanha_id INTEGER;
ALTER TABLE mensagens ADD COLUMN modelo_id INTEGER;
ALTER TABLE mensagens ADD COLUMN audio_id INTEGER;
ALTER TABLE mensagens ADD COLUMN chave TEXT;
CREATE UNIQUE INDEX idx_mensagens_chave ON mensagens(chave) WHERE chave IS NOT NULL;

CREATE TABLE eventos (
  id INTEGER PRIMARY KEY,
  quando TEXT NOT NULL,
  place_id TEXT, destinatario TEXT, campanha_id INTEGER,
  tipo TEXT NOT NULL,
  detalhe TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX idx_eventos_tipo_quando ON eventos(tipo, quando);

CREATE TABLE config (chave TEXT PRIMARY KEY, valor TEXT);
"""

ESQUEMA_V2 = """
ALTER TABLE campanhas ADD COLUMN modo TEXT NOT NULL DEFAULT 'manual' CHECK (modo IN ('manual','automatico'));
ALTER TABLE campanhas ADD COLUMN pausa_motivo TEXT NOT NULL DEFAULT '';
ALTER TABLE mensagens ADD COLUMN id_externo TEXT;
CREATE UNIQUE INDEX idx_mensagens_id_externo ON mensagens(id_externo) WHERE id_externo IS NOT NULL;

CREATE TABLE fila_v2 (
  id INTEGER PRIMARY KEY,
  campanha_id INTEGER NOT NULL REFERENCES campanhas(id),
  place_id TEXT NOT NULL REFERENCES leads(place_id),
  destinatario TEXT NOT NULL,
  ordem INTEGER NOT NULL,
  estado TEXT NOT NULL DEFAULT 'pendente'
        CHECK (estado IN ('pendente','aberto','enviado','pulado','bloqueado','incerto')),
  motivo TEXT NOT NULL DEFAULT '',
  chave TEXT,
  aberto_em TEXT, finalizado_em TEXT,
  automatico INTEGER NOT NULL DEFAULT 0,
  texto TEXT,
  UNIQUE (campanha_id, destinatario)
);
INSERT INTO fila_v2 (id, campanha_id, place_id, destinatario, ordem, estado, motivo, chave, aberto_em, finalizado_em)
SELECT id, campanha_id, place_id, destinatario, ordem, estado, motivo, chave, aberto_em, finalizado_em FROM fila;
DROP TABLE fila;
ALTER TABLE fila_v2 RENAME TO fila;
CREATE INDEX idx_fila_campanha_estado ON fila(campanha_id, estado, ordem);
"""


ESQUEMA_V5 = """
CREATE TABLE fila_v5 (
  id INTEGER PRIMARY KEY,
  campanha_id INTEGER REFERENCES campanhas(id),
  place_id TEXT NOT NULL REFERENCES leads(place_id),
  destinatario TEXT NOT NULL,
  ordem INTEGER NOT NULL,
  estado TEXT NOT NULL DEFAULT 'pendente'
        CHECK (estado IN ('pendente','aberto','enviado','pulado','bloqueado','incerto')),
  motivo TEXT NOT NULL DEFAULT '',
  chave TEXT,
  aberto_em TEXT, finalizado_em TEXT,
  automatico INTEGER NOT NULL DEFAULT 0,
  texto TEXT,
  tipo TEXT NOT NULL DEFAULT 'abordagem' CHECK (tipo IN ('abordagem','followup')),
  modelo_id INTEGER REFERENCES modelos(id)
);
INSERT INTO fila_v5 (id, campanha_id, place_id, destinatario, ordem, estado, motivo, chave, aberto_em, finalizado_em, automatico, texto)
SELECT id, campanha_id, place_id, destinatario, ordem, estado, motivo, chave, aberto_em, finalizado_em, automatico, texto FROM fila;
DROP TABLE fila;
ALTER TABLE fila_v5 RENAME TO fila;
CREATE UNIQUE INDEX idx_fila_campanha_dest ON fila(campanha_id, destinatario) WHERE campanha_id IS NOT NULL;
CREATE INDEX idx_fila_campanha_estado ON fila(campanha_id, estado, ordem);
"""

ESQUEMA_V6 = """
ALTER TABLE modelos ADD COLUMN dias_retorno INTEGER CHECK (dias_retorno IS NULL OR (dias_retorno BETWEEN 1 AND 365));
ALTER TABLE fila ADD COLUMN dias_retorno INTEGER;
ALTER TABLE mensagens ADD COLUMN dias_retorno INTEGER;
"""

ESQUEMA_V7 = """
CREATE TABLE fila_v7 (
  id INTEGER PRIMARY KEY,
  campanha_id INTEGER REFERENCES campanhas(id),
  place_id TEXT NOT NULL REFERENCES leads(place_id),
  destinatario TEXT NOT NULL,
  ordem INTEGER NOT NULL,
  estado TEXT NOT NULL DEFAULT 'pendente'
        CHECK (estado IN ('pendente','aberto','enviado','pulado','bloqueado','incerto')),
  motivo TEXT NOT NULL DEFAULT '',
  chave TEXT,
  aberto_em TEXT, finalizado_em TEXT,
  automatico INTEGER NOT NULL DEFAULT 0,
  texto TEXT,
  tipo TEXT NOT NULL DEFAULT 'abordagem' CHECK (tipo IN ('abordagem','followup','audio')),
  modelo_id INTEGER REFERENCES modelos(id),
  dias_retorno INTEGER,
  audio_id INTEGER REFERENCES audios(id),
  audio_preparado INTEGER NOT NULL DEFAULT 0
);
INSERT INTO fila_v7 (id, campanha_id, place_id, destinatario, ordem, estado, motivo, chave,
                     aberto_em, finalizado_em, automatico, texto, tipo, modelo_id, dias_retorno)
SELECT id, campanha_id, place_id, destinatario, ordem, estado, motivo, chave,
       aberto_em, finalizado_em, automatico, texto, tipo, modelo_id, dias_retorno FROM fila;
DROP TABLE fila;
ALTER TABLE fila_v7 RENAME TO fila;
CREATE UNIQUE INDEX idx_fila_campanha_dest ON fila(campanha_id, destinatario, tipo) WHERE campanha_id IS NOT NULL;
CREATE INDEX idx_fila_campanha_estado ON fila(campanha_id, estado, ordem);
ALTER TABLE mensagens ADD COLUMN etapa TEXT;
"""


def _aplicar_esquema(con, esquema):
    # executescript confirmaria a transação antes de executar o esquema.
    for instrucao in esquema.strip().rstrip(";").split(";"):
        con.execute(instrucao)


def migrar(con: sqlite3.Connection, normalizar: Callable[[str], str | None]) -> None:
    versao = con.execute("PRAGMA user_version").fetchone()[0]
    if versao < 1 <= VERSAO_BANCO:
        with con:
            con.execute("BEGIN IMMEDIATE")
            if con.execute("PRAGMA user_version").fetchone()[0] < 1:
                _migrar_v1(con, normalizar)
                con.execute("PRAGMA user_version=1")
    if versao < 2 <= VERSAO_BANCO:
        with con:
            con.execute("BEGIN IMMEDIATE")
            if con.execute("PRAGMA user_version").fetchone()[0] < 2:
                _aplicar_esquema(con, ESQUEMA_V2)
                con.execute("PRAGMA user_version=2")
    if versao < 3 <= VERSAO_BANCO:
        with con:
            con.execute("BEGIN IMMEDIATE")
            if con.execute("PRAGMA user_version").fetchone()[0] < 3:
                # decisão do Yohan sobre o site do lead: '' = não revisado, 'mandar' ou 'nao_mandar'
                con.execute("ALTER TABLE leads ADD COLUMN site_decisao TEXT NOT NULL DEFAULT ''")
                # leads com site bloqueados pela trava de 04/12 voltam para a fila, agora para revisão
                con.execute("""
                    UPDATE fila SET estado='pendente', motivo='', finalizado_em=NULL
                    WHERE estado='bloqueado' AND motivo='tem_site'
                """)
                con.execute("PRAGMA user_version=3")
    if versao < 4 <= VERSAO_BANCO:
        with con:
            con.execute("BEGIN IMMEDIATE")
            if con.execute("PRAGMA user_version").fetchone()[0] < 4:
                _aplicar_esquema(con, vendas.ESQUEMA)
                con.execute("PRAGMA user_version=4")
    if versao < 5 <= VERSAO_BANCO:
        with con:
            con.execute("BEGIN IMMEDIATE")
            if con.execute("PRAGMA user_version").fetchone()[0] < 5:
                _aplicar_esquema(con, ESQUEMA_V5)
                con.execute("PRAGMA user_version=5")
    if versao < 6 <= VERSAO_BANCO:
        with con:
            con.execute("BEGIN IMMEDIATE")
            if con.execute("PRAGMA user_version").fetchone()[0] < 6:
                _aplicar_esquema(con, ESQUEMA_V6)
                con.execute("PRAGMA user_version=6")
    if versao < 7 <= VERSAO_BANCO:
        with con:
            con.execute("BEGIN IMMEDIATE")
            if con.execute("PRAGMA user_version").fetchone()[0] < 7:
                _aplicar_esquema(con, ESQUEMA_V7)
                con.execute("PRAGMA user_version=7")


def _migrar_v1(con, normalizar):
    existentes = {c[1] for c in con.execute("PRAGMA table_info(leads)")}
    for coluna in ("problemas", "proximo_contato", "ultimo_contato", "exemplo"):
        if coluna not in existentes:
            con.execute(f"ALTER TABLE leads ADD COLUMN {coluna} TEXT DEFAULT ''")
    _aplicar_esquema(con, ESQUEMA_V1)
    leads = con.execute("SELECT place_id, telefone FROM leads").fetchall()
    con.executemany(
        "UPDATE leads SET destinatario=? WHERE place_id IS ?",
        ((normalizar(telefone) or "", place_id) for place_id, telefone in leads),
    )
    con.execute("""
        INSERT INTO destinatarios (telefone, primeira_abordagem_em)
        SELECT destinatario, MIN(CASE WHEN status='contatado' THEN NULLIF(ultimo_contato, '') END)
        FROM leads WHERE destinatario<>'' GROUP BY destinatario
    """)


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
    return {r[0]: r[1] for r in con.execute(
        "SELECT place_id, COUNT(*) FROM mensagens WHERE autor='eu' AND situacao='enviada' GROUP BY place_id"
    )}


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


def modelos_retorno_agendados(con: sqlite3.Connection) -> list[dict]:
    """Modelos ativos da etapa Retorno configurados com dia específico (ex.: 3, 5, 7, 15, 30)."""
    return [dict(r) for r in con.execute("""
        SELECT id, nome, texto, dias_retorno FROM modelos
        WHERE etapa='retorno' AND arquivado=0 AND dias_retorno IS NOT NULL
        ORDER BY dias_retorno, id
    """)]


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
    if devidos:
        alvo = max(devidos)
    else:
        alvo = next((m for m in marcos if m > max_env), None)
    return {"primeira_abordagem": inicio.isoformat(), "dias_desde_inicio": dias, "proximo_marco": alvo}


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
        elif chave in ("pausar_ao_desconectar", "auto_followup_ativo", "auto_followup_sem_interesse"):
            if type(valor) is not bool:
                raise ValueError("Informe verdadeiro ou falso para essa opção.")
        elif chave == "abrir_em":
            if valor not in ("desktop", "web"):
                raise ValueError("Escolha abrir o WhatsApp no Desktop ou na Web.")
        elif not isinstance(valor, str):
            raise ValueError("Horário, dias de trabalho e perfil devem ser textos.")
    with con:
        con.execute("BEGIN IMMEDIATE")
        config = ler_config(con) | alteracoes
        if config["auto_intervalo_min"] > config["auto_intervalo_max"]:
            raise ValueError("O intervalo mínimo do chip deve ser menor ou igual ao máximo.")
        mod_id = alteracoes.get("auto_followup_modelo_id")
        if mod_id is not None and not con.execute(
            "SELECT 1 FROM modelos WHERE id=? AND etapa='retorno' AND arquivado=0", (mod_id,)
        ).fetchone():
            raise ValueError("Escolha uma mensagem de retorno ativa da Biblioteca.")
        if config["auto_followup_ativo"]:
            tem_agendado = bool(modelos_retorno_agendados(con))
            alvo = config["auto_followup_modelo_id"]
            tem_padrao = alvo is not None and bool(con.execute(
                "SELECT 1 FROM modelos WHERE id=? AND etapa='retorno' AND arquivado=0", (alvo,)
            ).fetchone())
            if not tem_agendado and not tem_padrao:
                raise ValueError("Crie ao menos uma mensagem de Retorno com dias (ex.: 3, 7, 15, 30) na Biblioteca ou escolha um modelo padrão antes de ligar o follow-up automático.")
        con.executemany(
            "INSERT INTO config (chave, valor) VALUES (?, ?) ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor",
            ((chave, json.dumps(valor, ensure_ascii=False)) for chave, valor in alteracoes.items()),
        )
        if alteracoes.get("auto_followup_ativo") is True:
            con.execute("DELETE FROM config WHERE chave='auto_followup_pausa'")
        return ler_config(con)


def agora() -> datetime:
    return datetime.now()


def registrar_evento(con: sqlite3.Connection, tipo: str, place_id: str | None,
                     destinatario: str | None = None, campanha_id: int | None = None,
                     detalhe: dict | None = None) -> int:
    cur = con.execute(
        "INSERT INTO eventos (quando, place_id, destinatario, campanha_id, tipo, detalhe) VALUES (?, ?, ?, ?, ?, ?)",
        (agora().isoformat(" ", "seconds"), place_id, destinatario, campanha_id, tipo,
         json.dumps(detalhe if detalhe is not None else {}, ensure_ascii=False)),
    )
    return cur.lastrowid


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
    hoje = hoje if hoje is not None else agora().date()
    amanha = hoje + timedelta(days=1)
    sql = "SELECT COUNT(*) FROM eventos WHERE tipo='abordado' AND quando>=? AND quando<?"
    parametros = (hoje.isoformat(), amanha.isoformat())
    if campanha_id is not None:
        sql += " AND campanha_id=?"
        parametros += (campanha_id,)
    return con.execute(sql, parametros).fetchone()[0]


def prioridade(lead, tem_whatsapp: bool) -> int:
    """0 a 100: empresa ativa, bem avaliada e fácil de contatar vem primeiro."""
    pontos = min(math.log10((lead["avaliacoes"] or 0) + 1) / math.log10(301), 1) * 40
    nota = lead["nota"] or 0
    pontos += 15 if nota >= 4.5 else 8 if nota >= 4 else 0
    pontos += 25 if tem_whatsapp else 0
    pontos += {"so_rede_social": 20, "site_ruim": 15, "sem_site": 10}.get(lead["tipo"], 0)
    return round(pontos)


def ficha_lead(lead, normalizar: Callable) -> dict:
    whatsapp = normalizar(lead["telefone"])
    return dict(lead) | {"whatsapp": whatsapp, "prioridade": prioridade(lead, bool(whatsapp))}


class EnvioInvalido(ValueError):
    """O lead da confirmação não existe ou não tem celular."""


def confirmar_envio(con: sqlite3.Connection, place_id: str, texto: str, chave: str,
                    campanha_id: int | None = None, modelo_id: int | None = None, versao: str = "",
                    *, destinatario_original: str | None = None, canal: str = "whatsapp_manual",
                    id_externo: str | None = None, reserva_em: str | None = None,
                    dias_retorno: int | None = None, etapa: str | None = None, audio_id: int | None = None) -> dict:
    # A fila pode confirmar e finalizar o item dentro da mesma transação.
    iniciar = not con.in_transaction
    with con if iniciar else nullcontext():
        if iniciar:
            con.execute("BEGIN IMMEDIATE")
        lead = _lead_para_envio(con, place_id)
        if lead is None:
            raise EnvioInvalido("lead_inexistente")
        destinatario, _, retorno, contato, primeira_abordagem = lead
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

        instante = agora()
        quando = instante.isoformat(" ", "seconds")
        hoje_data = instante.date()
        hoje = hoje_data.isoformat()
        if dias_retorno is None and modelo_id is not None:
            mod_row = con.execute("SELECT dias_retorno FROM modelos WHERE id=?", (modelo_id,)).fetchone()
            if mod_row is not None:
                dias_retorno = mod_row[0]
        toques_antes = contar_toques(con, place_id)
        toques = toques_antes + 1
        marcos = marcos_retorno(con)
        inicio_antes = data_primeira_abordagem(con, place_id, destinatario) if toques_antes > 0 else hoje_data
        inicio = inicio_antes or hoje_data
        max_env_antes = max_dia_retorno_enviado(con, place_id, inicio) if toques_antes > 0 else 0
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
            retorno = (hoje_data + timedelta(days=dias_proximo_followup(con, toques))).isoformat()
        origem = "prospeccao" if campanha_id is not None else "assistente"
        if canal == "evolution":
            origem = "automatico"
        con.execute("""
            INSERT INTO mensagens (place_id, quando, autor, texto, versao, origem, situacao, canal, tipo,
                                   campanha_id, modelo_id, chave, id_externo, dias_retorno, etapa, audio_id)
            VALUES (?, ?, 'eu', ?, ?, ?, 'enviada', ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (place_id, quando, texto, versao, origem, canal, "audio" if audio_id is not None else "texto",
              campanha_id, modelo_id, chave, id_externo, dias_retorno, etapa, audio_id))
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
        registrar_evento(con, evento, place_id, destinatario, campanha_id, detalhe)
        con.execute("""
            UPDATE leads SET status=CASE status WHEN 'novo' THEN 'contatado' ELSE status END,
                             ultimo_contato=?, proximo_contato=? WHERE place_id=?
        """, (hoje, retorno, place_id))
        return {"ok": True, "proximo_contato": retorno, "aviso": aviso, "repetida": False}


class EnvioInexistente(LookupError):
    """Não há envio confirmado com essa chave (ou ele já foi desfeito)."""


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
    """Desfaz um "Sim, enviei" dado por engano: a mensagem deixa de contar (fica 'desfeita'), o evento
    sai do funil e do limite do dia, e o lead volta a ser elegível se este era o único envio."""
    if not isinstance(chave, str) or not chave.strip():
        raise ValueError("Informe qual envio desfazer.")
    with con:
        con.execute("BEGIN IMMEDIATE")
        msg = con.execute("""
            SELECT id, place_id, quando, campanha_id FROM mensagens
            WHERE chave=? AND autor='eu' AND situacao='enviada' AND canal IS NOT 'evolution'
        """, (chave,)).fetchone()
        if msg is None:
            raise EnvioInexistente
        place_id = msg["place_id"]
        con.execute("UPDATE mensagens SET situacao='desfeita' WHERE id=?", (msg["id"],))
        evento = _evento_do_envio(con, chave, msg)
        if evento is not None:
            con.execute("DELETE FROM eventos WHERE id=?", (evento["id"],))
        item = con.execute("SELECT id, destinatario FROM fila WHERE chave=? AND estado='enviado'", (chave,)).fetchone()
        lead = con.execute("SELECT status, destinatario FROM leads WHERE place_id=?", (place_id,)).fetchone()
        destinatario = ((item and item["destinatario"]) or (evento and evento["destinatario"])
                        or (lead and lead["destinatario"]) or None)
        registrar_evento(con, "envio_desfeito", place_id, destinatario, msg["campanha_id"], {"chave": chave})

        # o número só deixa de estar abordado se este envio foi a primeira abordagem (não apaga a de antes do módulo)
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
            registrar_evento(con, "status", place_id, destinatario, detalhe={"de": "contatado", "para": "novo"})
            status = "novo"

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
        return {"ok": True, "status": status, "voltou_para_fila": voltou}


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


DECISOES_SITE = ("mandar", "nao_mandar", "")


def sites_para_revisar(con: sqlite3.Connection, campanha_id: int) -> list[dict]:
    """Leads com site próprio na fila da campanha que esperam o Yohan olhar o site (o disparo pula esses)."""
    if con.execute("SELECT 1 FROM campanhas WHERE id=?", (campanha_id,)).fetchone() is None:
        raise CampanhaInexistente
    return [dict(r) for r in con.execute(f"""
        SELECT l.place_id, l.nome, l.cidade, l.nota, l.avaliacoes, l.site_atual, l.problemas
        FROM fila f JOIN leads l ON l.place_id=f.place_id
        WHERE f.campanha_id=? AND f.estado='pendente' AND {AGUARDA_REVISAO}
        ORDER BY f.ordem DESC, f.id
    """, (campanha_id,))]


def todos_sites_para_revisar(con: sqlite3.Connection, normalizar: Callable) -> list[dict]:
    """Todos os leads com site próprio ainda sem decisão (em campanha ou fora), ordenados por prioridade."""
    em_campanha = {r[0] for r in con.execute("""
        SELECT f.place_id FROM fila f JOIN campanhas c ON c.id=f.campanha_id
        WHERE c.estado IN ('ativa', 'pausada') AND f.estado='pendente'
    """)}
    linhas = [dict(r) for r in con.execute("""
        SELECT place_id, nome, cidade, segmento, telefone, tipo, nota, avaliacoes, site_atual, problemas
        FROM leads WHERE tipo='site_ruim' AND site_decisao='' AND status<>'vendido'
    """)]
    for r in linhas:
        r["prioridade"] = prioridade(r, bool(normalizar(r["telefone"])))
        r["em_campanha"] = r["place_id"] in em_campanha
    linhas.sort(key=lambda r: (0 if r["em_campanha"] else 1, -r["prioridade"], r["nome"] or ""))
    return linhas


def decidir_site(con: sqlite3.Connection, place_id: str, decisao: str) -> bool:
    """Grava se o disparo automático pode mandar para esse lead com site ('' desfaz). False se o lead não existe."""
    if decisao not in DECISOES_SITE:
        raise ValueError("Escolha mandar ou não mandar.")
    with con:
        return con.execute("UPDATE leads SET site_decisao=? WHERE place_id=?", (decisao, place_id)).rowcount > 0


class NomeModeloEmUso(ValueError):
    """Já existe um modelo ativo com esse nome."""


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


def renderizar(texto: str, lead: Mapping) -> tuple[str, list[str]]:
    lead = dict(lead)
    nome = lead.get("nome")
    nota = lead.get("nota")
    valores = {
        "empresa": nome, "nome": nome, "segmento": (lead.get("segmento") or "").lower(),
        "cidade": lead.get("cidade"), "nota": str(nota).replace(".", ",") if nota is not None else None,
        "avaliacoes": lead.get("avaliacoes"),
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
        SELECT mo.id, mo.nome, mo.etapa, mo.texto, mo.arquivado, mo.dias_retorno, COUNT(m.modelo_id) AS usos,
               COUNT(DISTINCT CASE WHEN EXISTS (
                   SELECT 1 FROM eventos e WHERE e.tipo='respondeu'
                   AND e.destinatario=COALESCE(f.destinatario, l.destinatario) AND e.quando>m.quando
               ) THEN COALESCE(f.destinatario, l.destinatario) END) AS respostas
        FROM modelos mo LEFT JOIN mensagens m ON m.modelo_id=mo.id AND m.situacao='enviada'
                        LEFT JOIN leads l ON l.place_id=m.place_id
                        LEFT JOIN fila f ON f.campanha_id=m.campanha_id AND f.chave=m.chave
        WHERE mo.arquivado=? AND (? IS NULL OR mo.etapa=?) AND (? IS NULL OR mo.dias_retorno=?)
        GROUP BY mo.id ORDER BY mo.dias_retorno IS NULL, mo.dias_retorno, mo.nome, mo.id
    """, (int(arquivados), etapa, etapa, dias_retorno, dias_retorno))
    return [dict(m) for m in modelos]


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


def criar_modelo(con: sqlite3.Connection, nome: str, etapa: str, texto: str,
                 dias_retorno: int | None = None) -> int:
    with con:
        con.execute("BEGIN IMMEDIATE")
        nome, dias_validos = _validar_dados_modelo(con, nome, etapa, texto, 0, dias_retorno=dias_retorno)
        quando = agora().isoformat(" ", "seconds")
        return con.execute("""
            INSERT INTO modelos (nome, etapa, texto, dias_retorno, criado_em, atualizado_em)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (nome, etapa, texto, dias_validos, quando, quando)).lastrowid


def editar_modelo(con: sqlite3.Connection, id: int, dados: dict) -> bool:
    with con:
        con.execute("BEGIN IMMEDIATE")
        atual = con.execute("SELECT nome, etapa, texto, arquivado, dias_retorno FROM modelos WHERE id=?",
                            (id,)).fetchone()
        if atual is None:
            return False
        nome, etapa, texto, arquivado, dias_retorno = (dados.get(campo, atual[campo]) for campo in atual.keys())
        nome, dias_validos = _validar_dados_modelo(con, nome, etapa, texto, arquivado, id, dias_retorno=dias_retorno)
        con.execute("""
            UPDATE modelos SET nome=?, etapa=?, texto=?, arquivado=?, dias_retorno=?, atualizado_em=? WHERE id=?
        """, (nome, etapa, texto, arquivado, dias_validos, agora().isoformat(" ", "seconds"), id))
        return True


class CampanhaInexistente(LookupError):
    """A campanha solicitada não existe."""


class ConflitoProspeccao(ValueError):
    def __init__(self, codigo: str, texto: str):
        super().__init__(texto)
        self.codigo = codigo


def _filtros_campanha(filtros: dict) -> dict:
    if not isinstance(filtros, dict):
        raise ValueError("Informe os filtros da campanha.")
    validos = {}
    for campo in FILTROS_CAMPANHA:
        valor = filtros.get(campo)
        if valor is None:
            continue
        if campo == "nota_alta":
            if type(valor) not in (bool, int, str) or valor not in (0, 1, "0", "1", ""):
                raise ValueError("Informe se a campanha exige nota acima de 4,5.")
            validos[campo] = valor in (1, "1")
        elif campo == "min_avaliacoes":
            if valor == "":
                continue
            if isinstance(valor, str) and re.fullmatch(r"\d+", valor.strip()):
                valor = int(valor.strip())
            if type(valor) is not int or not 0 <= valor <= 100000:
                raise ValueError("O mínimo de avaliações deve ser um número inteiro entre 0 e 100000.")
            if valor > 0:
                validos[campo] = valor
        elif campo == "segmento" and isinstance(valor, list):
            if not all(isinstance(v, str) for v in valor):
                raise ValueError("Informe os segmentos da campanha como texto.")
            itens = list(dict.fromkeys(v.strip() for v in valor if v.strip()))
            if len(itens) == 1:
                validos[campo] = itens[0]
            elif len(itens) > 1:
                validos[campo] = itens
        elif isinstance(valor, str):
            validos[campo] = valor.strip()
        else:
            raise ValueError("Informe os filtros de texto da campanha.")
    return validos


def _candidatos_campanha(con, filtros, filtrar, campanha_id=None):
    ocupados = {r[0] for r in con.execute("""
        SELECT f.destinatario FROM fila f JOIN campanhas c ON c.id=f.campanha_id
        WHERE c.id IS NOT ? AND (
            (c.estado IN ('ativa', 'pausada') AND f.estado IN ('pendente', 'aberto'))
            OR (f.automatico=1 AND f.estado IN ('aberto', 'incerto'))
        )
    """, (campanha_id,))}
    anteriores = {r[0] for r in con.execute("SELECT destinatario FROM fila WHERE campanha_id=?", (campanha_id,))}
    candidatos = []
    vistos = set()
    excluidos = dict.fromkeys(MOTIVOS_PREVIA, 0)
    for lead in sorted(filtrar(con, filtros), key=lambda lead: -lead["prioridade"]):
        telefone = lead["destinatario"]
        if telefone in anteriores:
            continue
        motivo = motivo_bloqueio(con, lead["place_id"])
        if motivo is None:
            if telefone in vistos:
                motivo = "repetido"
            elif telefone in ocupados:
                motivo = "em_outra_campanha"
            vistos.add(telefone)
        if motivo:
            excluidos[motivo] += 1
        else:
            candidatos.append(lead)
    return candidatos, excluidos


def previa_campanha(con, filtros: dict, filtrar: Callable) -> dict:
    filtros = _filtros_campanha(filtros)
    with con:
        con.execute("BEGIN")
        candidatos, excluidos = _candidatos_campanha(con, filtros, filtrar)
    return {"entram": len(candidatos), "ficam_fora": excluidos,
            "exemplo_lead": candidatos[0] if candidatos else None}


def _formato_audio(arquivo):
    if not isinstance(arquivo, str) or not arquivo or any(c in arquivo for c in "/\\:\x00"):
        raise ValueError("Informe o nome de um arquivo da pasta audios.")
    formato = Path(arquivo).suffix.lower().lstrip(".")
    if formato not in {"ogg", "opus", "mp3", "m4a", "wav"}:
        raise ValueError("Use um arquivo OGG, OPUS, MP3, M4A ou WAV.")
    return formato


def _ler_arquivo_audio(arquivo):
    formato = _formato_audio(arquivo)
    try:
        pasta = PASTA_AUDIOS.resolve()
        caminho = (pasta / arquivo).resolve()
        if caminho.parent != pasta or not caminho.is_file():
            raise ValueError("O arquivo de áudio não está na pasta audios.")
        with caminho.open("rb") as fonte:
            dados = fonte.read(LIMITE_AUDIO + 1)
    except (OSError, RuntimeError) as e:
        raise ValueError("Não foi possível ler o arquivo de áudio.") from e
    if not 0 < len(dados) <= LIMITE_AUDIO:
        raise ValueError("O áudio deve ter entre 1 byte e 10 MB.")
    return formato, dados


def _inserir_audio(con, nome, arquivo, formato, dados):
    return con.execute("""
        INSERT INTO audios (nome, arquivo, formato, bytes, sha256, criado_em) VALUES (?, ?, ?, ?, ?, ?)
    """, (nome, arquivo, formato, len(dados), hashlib.sha256(dados).hexdigest(),
          agora().isoformat(" ", "seconds"))).lastrowid


def cadastrar_audio(con, nome, arquivo):
    if not isinstance(nome, str) or not nome.strip():
        raise ValueError("Informe o nome do áudio.")
    formato, dados = _ler_arquivo_audio(arquivo)
    with con:
        con.execute("BEGIN IMMEDIATE")
        existente = con.execute("SELECT id FROM audios WHERE arquivo=?", (arquivo,)).fetchone()
        if existente:
            raise ValueError("Esse arquivo já foi cadastrado. Use outro nome de arquivo para uma nova versão.")
        return _inserir_audio(con, nome.strip(), arquivo, formato, dados)


AUDIO_MIMES = {
    "ogg": "audio/ogg",
    "opus": "audio/ogg",
    "mp3": "audio/mpeg",
    "m4a": "audio/mp4",
    "wav": "audio/wav",
}


def salvar_upload_audio(con, arquivo, dados, nome=None):
    formato = _formato_audio(arquivo)
    if not 0 < len(dados) <= LIMITE_AUDIO:
        raise ValueError("Escolha um arquivo de áudio de até 10 MB.")
    match formato:
        case "ogg" | "opus":
            esperado = dados.startswith(b"OggS")
        case "wav":
            esperado = dados.startswith((b"RIFF", b"RIFX", b"RF64")) and dados[8:12] == b"WAVE"
        case "m4a":
            esperado = dados[4:8] == b"ftyp"
        case "mp3":
            esperado = dados.startswith(b"ID3") or len(dados) >= 2 and dados[:2] in {
                b"\xff\xe2", b"\xff\xe3", b"\xff\xf2", b"\xff\xf3", b"\xff\xfa", b"\xff\xfb",
            }
    if not esperado:
        raise ValueError("O conteúdo do arquivo não corresponde ao formato de áudio.")
    nome_limpo = nome.strip() if isinstance(nome, str) and nome.strip() else Path(arquivo).stem.strip()
    if not nome_limpo:
        raise ValueError("Informe um nome para o arquivo de áudio.")
    PASTA_AUDIOS.mkdir(exist_ok=True)
    caminho = PASTA_AUDIOS / f"{secrets.token_hex(16)}.{formato}"
    fonte = caminho.open("xb")
    try:
        with fonte:
            fonte.write(dados)
        with con:
            audio_id = _inserir_audio(con, nome_limpo, caminho.name, formato, dados)
    except BaseException:
        caminho.unlink(missing_ok=True)
        raise
    return {"id": audio_id, "nome": nome_limpo, "formato": formato, "bytes": len(dados), "arquivado": 0}


def listar_audios(con, arquivados: bool = False):
    return [dict(audio) for audio in con.execute("""
        SELECT id, nome, formato, bytes, arquivado FROM audios
        WHERE arquivado=? ORDER BY nome COLLATE NOCASE, id
    """, (1 if arquivados else 0,))]


def editar_audio(con, audio_id: int, dados: dict) -> bool:
    with con:
        con.execute("BEGIN IMMEDIATE")
        atual = con.execute("SELECT nome, arquivado FROM audios WHERE id=?", (audio_id,)).fetchone()
        if atual is None:
            return False
        nome = dados.get("nome", atual["nome"])
        arquivado = dados.get("arquivado", atual["arquivado"])
        if not isinstance(nome, str) or not nome.strip():
            raise ValueError("Informe o nome do áudio.")
        if type(arquivado) not in (bool, int) or arquivado not in (0, 1):
            raise ValueError("Informe se o áudio está arquivado.")
        con.execute("UPDATE audios SET nome=?, arquivado=? WHERE id=?", (nome.strip(), int(arquivado), audio_id))
        return True


def ler_audio_cadastrado(audio):
    _, dados = _ler_arquivo_audio(audio["arquivo"])
    if len(dados) != audio["bytes"] or hashlib.sha256(dados).hexdigest() != audio["sha256"]:
        raise ValueError("O arquivo de áudio mudou depois do cadastro.")
    return dados


def arquivo_audio(con, audio_id: int) -> tuple[bytes, str] | None:
    audio = con.execute("SELECT * FROM audios WHERE id=?", (audio_id,)).fetchone()
    if audio is None:
        return None
    dados = ler_audio_cadastrado(audio)
    return dados, AUDIO_MIMES.get(audio["formato"], "application/octet-stream")


def _validar_campos_campanha(con, dados):
    if "nome" in dados:
        nome = dados["nome"]
        if not isinstance(nome, str) or not nome.strip():
            raise ValueError("Informe o nome da campanha.")
        dados["nome"] = nome.strip()
    if "estado" in dados and dados["estado"] not in ESTADOS_CAMPANHA:
        raise ValueError("Escolha um estado válido para a campanha.")
    if "modo" in dados and dados["modo"] not in MODOS_CAMPANHA:
        raise ValueError("Escolha enviar manualmente ou automaticamente.")
    if "limite_diario" in dados:
        limite = dados["limite_diario"]
        if type(limite) is not int or not 1 <= limite <= 500:
            raise ValueError("O limite diário deve ser um número inteiro entre 1 e 500.")
    if "modelo_id" in dados:
        modelo = dados["modelo_id"]
        if type(modelo) is not int or not 1 <= modelo < 2**63 or not con.execute(
            "SELECT 1 FROM modelos WHERE id=? AND etapa IN ('abordagem', 'pedido_audio') AND arquivado=0", (modelo,)
        ).fetchone():
            raise ValueError("Escolha uma mensagem de abordagem ativa.")
    audio = dados.get("audio_id")
    if audio is not None and (type(audio) is not int or not 1 <= audio < 2**63 or not con.execute(
        "SELECT 1 FROM audios WHERE id=? AND arquivado=0", (audio,)
    ).fetchone()):
        raise ValueError("Escolha um áudio ativo ou deixe o áudio em branco.")


def _inserir_fila(con, campanha_id, candidatos):
    con.executemany("INSERT INTO fila (campanha_id, place_id, destinatario, ordem) VALUES (?, ?, ?, ?)",
                    ((campanha_id, l["place_id"], l["destinatario"], l["prioridade"]) for l in candidatos))


def criar_campanha(con, nome, modelo_id, audio_id, filtros, limite_diario, filtrar: Callable,
                   modo: str = "manual") -> dict:
    filtros = _filtros_campanha(filtros)
    dados = {"nome": nome, "modelo_id": modelo_id, "audio_id": audio_id, "limite_diario": limite_diario, "modo": modo}
    with con:
        con.execute("BEGIN IMMEDIATE")
        _validar_campos_campanha(con, dados)
        candidatos, _ = _candidatos_campanha(con, filtros, filtrar)
        agora_str = agora().isoformat(" ", "seconds")
        campanha_id = con.execute("""
            INSERT INTO campanhas (nome, modelo_id, audio_id, filtros, limite_diario, criada_em, atualizada_em, modo)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (dados["nome"], modelo_id, audio_id, json.dumps(filtros, ensure_ascii=False), limite_diario,
              agora_str, agora_str, modo)).lastrowid
        _inserir_fila(con, campanha_id, candidatos)
    return {"id": campanha_id, "entram": len(candidatos)}


def editar_campanha(con, id: int, dados: dict) -> bool:
    alteracoes = {campo: dados[campo] for campo in ("nome", "modelo_id", "audio_id", "limite_diario", "estado", "modo")
                  if campo in dados}
    with con:
        con.execute("BEGIN IMMEDIATE")
        atual = con.execute("SELECT nome, modelo_id, audio_id, limite_diario, estado, modo, pausa_motivo FROM campanhas WHERE id=?",
                            (id,)).fetchone()
        if atual is None:
            return False
        _validar_campos_campanha(con, alteracoes)
        novos = dict(atual) | alteracoes
        if novos["modo"] != atual["modo"] and _tem_item_sem_confirmacao(con, id):
            raise ConflitoProspeccao("item_aberto", "Resolva o envio sem confirmação antes de alterar o modo.")
        if novos["estado"] != atual["estado"]:
            if "automatico" in (atual["modo"], novos["modo"]) and atual["estado"] == "encerrada":
                raise ConflitoProspeccao("encerrada", "Essa campanha foi encerrada.")
            if novos["modo"] == "automatico" and novos["estado"] == "ativa":
                raise ConflitoProspeccao("iniciar_campanha", "Use Iniciar para retomar a campanha automática.")
            novos["pausa_motivo"] = "manual" if novos["estado"] == "pausada" else ""
        quando = agora().isoformat(" ", "seconds")
        con.execute("""
            UPDATE campanhas SET nome=:nome, modelo_id=:modelo_id, audio_id=:audio_id, limite_diario=:limite_diario,
                                 estado=:estado, modo=:modo, pausa_motivo=:pausa_motivo, atualizada_em=:quando WHERE id=:id
        """, novos | {"quando": quando, "id": id})
        if novos["audio_id"] != atual["audio_id"]:
            con.execute("""
                UPDATE fila SET estado='bloqueado', motivo='audio_alterado', finalizado_em=?
                WHERE campanha_id=? AND tipo='audio' AND audio_preparado=0 AND estado IN ('pendente', 'aberto')
            """, (quando, id))
        if novos["estado"] == "encerrada":
            con.execute("""
                UPDATE fila SET estado='bloqueado', motivo='encerrada', finalizado_em=?
                WHERE campanha_id=? AND estado='pendente'
            """, (quando, id))
        return True


def atualizar_fila(con, id: int, filtrar: Callable) -> int:
    with con:
        con.execute("BEGIN IMMEDIATE")
        campanha = con.execute("SELECT estado, filtros FROM campanhas WHERE id=?", (id,)).fetchone()
        if campanha is None:
            raise CampanhaInexistente
        if campanha["estado"] == "encerrada":
            raise ConflitoProspeccao("encerrada", "Essa campanha foi encerrada.")
        candidatos, _ = _candidatos_campanha(con, json.loads(campanha["filtros"]), filtrar, id)
        _inserir_fila(con, id, candidatos)
        return len(candidatos)


def _tem_item_sem_confirmacao(con, campanha_id):
    return con.execute("SELECT 1 FROM fila WHERE campanha_id=? AND estado IN ('aberto', 'incerto') LIMIT 1",
                       (campanha_id,)).fetchone() is not None


def excluir_campanha(con, id: int) -> bool:
    """Apaga a campanha e a fila dela. Envios confirmados continuam no histórico dos leads (e o número
    continua abordado), só deixam de apontar para a campanha. Com item aberto, pede para resolver antes."""
    with con:
        con.execute("BEGIN IMMEDIATE")
        if con.execute("SELECT 1 FROM campanhas WHERE id=?", (id,)).fetchone() is None:
            return False
        if _tem_item_sem_confirmacao(con, id):
            raise ConflitoProspeccao("item_aberto", "Há um lead aberto no WhatsApp sem confirmação nesta campanha. "
                                                    "Responda se enviou ou não antes de excluir.")
        con.execute("DELETE FROM fila WHERE campanha_id=?", (id,))
        con.execute("UPDATE mensagens SET campanha_id=NULL WHERE campanha_id=?", (id,))
        con.execute("UPDATE eventos SET campanha_id=NULL WHERE campanha_id=?", (id,))
        con.execute("DELETE FROM campanhas WHERE id=?", (id,))
        return True


def listar_campanhas(con) -> list[dict]:
    hoje = agora().date()
    campanhas = con.execute(f"""
        WITH funis AS (
            SELECT campanha_id,
                   COUNT(DISTINCT CASE WHEN tipo='abordado' THEN destinatario END) AS abordados,
                   COUNT(DISTINCT CASE WHEN tipo='respondeu' THEN destinatario END) AS responderam,
                   COUNT(DISTINCT CASE WHEN tipo='audio_aceito' THEN destinatario END) AS audio_aceito,
                   COUNT(DISTINCT CASE WHEN tipo='interessado' THEN destinatario END) AS interessados,
                   COUNT(DISTINCT CASE WHEN tipo='vendido' THEN destinatario END) AS vendas,
                   COUNT(CASE WHEN tipo='abordado' AND quando>=? AND quando<? THEN 1 END) AS hoje
            FROM eventos WHERE campanha_id IS NOT NULL GROUP BY campanha_id
        )
        SELECT c.id, c.nome, c.estado, c.modo, c.pausa_motivo,
               m.nome AS modelo, a.nome AS audio, c.audio_id, c.filtros, c.limite_diario,
               COALESCE(f.hoje, 0) AS hoje, COALESCE(f.abordados, 0) AS abordados,
               COALESCE(f.responderam, 0) AS responderam, COALESCE(f.audio_aceito, 0) AS audio_aceito,
               COALESCE(f.interessados, 0) AS interessados, COALESCE(f.vendas, 0) AS vendas,
               (SELECT COUNT(*) FROM fila WHERE campanha_id=c.id AND estado IN ('pendente', 'aberto')) AS pendentes,
               CASE c.modo WHEN 'automatico' THEN (
                   SELECT COUNT(*) FROM fila f JOIN leads l ON l.place_id=f.place_id
                   WHERE f.campanha_id=c.id AND f.estado='pendente' AND {AGUARDA_REVISAO}
               ) ELSE 0 END AS para_revisar
        FROM campanhas c JOIN modelos m ON m.id=c.modelo_id LEFT JOIN audios a ON a.id=c.audio_id
                         LEFT JOIN funis f ON f.campanha_id=c.id
        ORDER BY c.id DESC
    """, (hoje.isoformat(), (hoje + timedelta(days=1)).isoformat()))
    lista = []
    for campanha in campanhas:
        dados = dict(campanha)
        dados["funil"] = {campo: dados.pop(campo) for campo in
                         ("abordados", "responderam", "audio_aceito", "interessados", "vendas")}
        dados["filtros"] = json.loads(dados["filtros"])
        lista.append(dados)
    return lista


class ItemInexistente(LookupError):
    """O item solicitado não existe na fila."""


def _limite_fila(con, campanha_id, limite_diario, *, hoje=None):
    data = hoje if hoje is not None else agora().date()
    confirmados = abordagens_hoje(con, campanha_id, hoje=data)
    abertos_campanha, abertos_global = con.execute("""
        SELECT COUNT(CASE WHEN campanha_id=? THEN 1 END),
               COUNT(CASE WHEN tipo='abordagem' THEN 1 END)
        FROM fila WHERE tipo='abordagem' AND estado IN ('aberto','incerto')
    """, (campanha_id,)).fetchone()
    usados = confirmados + abertos_campanha
    usados_global = abordagens_hoje(con, hoje=data) + abertos_global
    saldo_global = max(0, ler_config(con)["limite_global"] - usados_global)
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
                    _bloquear_item(con, pendente["id"], motivo, agora())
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
        lead = ficha_lead(lead, normalizar) | {"toques": contar_toques(con, item["place_id"])}
        texto, faltando = renderizar(escolher_versao(campanha["texto"], random.Random(item["id"])), lead)
        restantes = con.execute("""
            SELECT COUNT(*) FROM fila WHERE campanha_id=? AND estado IN ('pendente', 'aberto')
        """, (campanha_id,)).fetchone()[0]
        return {
            "item": {"id": item["id"], "estado": item["estado"]}, "lead": lead,
            "texto": texto, "faltando": faltando, "hoje": confirmados, "limite": limite, "restantes": restantes,
        }


TEXTOS_BLOQUEIO_FILA = {
    "descadastrado": "Esse número pediu para não receber mensagens.",
    "ja_abordado": "Esse número já recebeu uma primeira mensagem.",
    "sem_celular": "Esse lead não tem um celular válido.",
    "status": "O status do lead mudou e ele saiu da fila.",
    "lead_inexistente": "Lead não encontrado.",
    "numero_alterado": "O celular desse lead mudou.",
    "encerrada": "Essa campanha foi encerrada.",
}


def _validar_texto_envio(texto):
    if not isinstance(texto, str) or not texto.strip():
        raise ValueError("Informe o texto da mensagem.")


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
                    (chave, agora().isoformat(" ", "seconds"), item_id))
        return {"chave": chave}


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
    resultado = confirmar_envio(con, item["place_id"], texto, chave, item["campanha_id"], modelo_id,
                                destinatario_original=item["destinatario"], canal=canal, id_externo=id_externo,
                                reserva_em=item["aberto_em"] if item["automatico"] else None,
                                dias_retorno=item["dias_retorno"], etapa=etapa, audio_id=audio_id)
    if item["estado"] != "enviado":
        quando = agora().isoformat(" ", "seconds")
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
            """, (motivo, agora().isoformat(" ", "seconds"), item_id))
            registrar_evento(con, "pulado", item["place_id"], item["destinatario"], item["campanha_id"],
                             {"motivo": motivo})
