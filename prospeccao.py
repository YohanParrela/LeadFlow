"""Persistência e regras da prospecção assistida."""
import json
import sqlite3
from datetime import datetime
from typing import Callable


VERSAO_BANCO = 1
CONFIG_PADRAO = {
    "limite_global": 30,
    "horario_inicio": "08:00",
    "horario_fim": "18:00",
    "dias_uteis": "1-6",
    "abrir_em": "desktop",
    "vendedor": "",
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


def migrar(con: sqlite3.Connection, normalizar: Callable[[str], str | None]) -> None:
    if con.execute("PRAGMA user_version").fetchone()[0] >= VERSAO_BANCO:
        return
    with con:
        con.execute("BEGIN IMMEDIATE")
        if con.execute("PRAGMA user_version").fetchone()[0] >= VERSAO_BANCO:
            return
        existentes = {c[1] for c in con.execute("PRAGMA table_info(leads)")}
        for coluna in ("problemas", "proximo_contato", "ultimo_contato", "exemplo"):
            if coluna not in existentes:
                con.execute(f"ALTER TABLE leads ADD COLUMN {coluna} TEXT DEFAULT ''")
        # executescript confirmaria a transação antes de executar o esquema.
        for instrucao in ESQUEMA_V1.strip().rstrip(";").split(";"):
            con.execute(instrucao)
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
        con.execute(f"PRAGMA user_version={VERSAO_BANCO}")


def ler_config(con: sqlite3.Connection) -> dict:
    config = CONFIG_PADRAO.copy()
    for chave, valor in con.execute("SELECT chave, valor FROM config"):
        if chave in config:
            config[chave] = json.loads(valor)
    return config


def salvar_config(con: sqlite3.Connection, dados: dict) -> dict:
    alteracoes = {chave: dados[chave] for chave in CONFIG_PADRAO if chave in dados}
    for chave, valor in alteracoes.items():
        if chave == "limite_global":
            if type(valor) is not int or not 1 <= valor <= 500:
                raise ValueError("O limite diário deve ser um número inteiro entre 1 e 500.")
        elif chave == "abrir_em":
            if valor not in ("desktop", "web"):
                raise ValueError("Escolha abrir o WhatsApp no Desktop ou na Web.")
        elif not isinstance(valor, str):
            raise ValueError("Horário, dias de trabalho e perfil devem ser textos.")
    with con:
        con.executemany(
            "INSERT INTO config (chave, valor) VALUES (?, ?) ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor",
            ((chave, json.dumps(valor, ensure_ascii=False)) for chave, valor in alteracoes.items()),
        )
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
