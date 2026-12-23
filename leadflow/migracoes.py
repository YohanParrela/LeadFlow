"""Migrações versionadas do banco SQLite (PRAGMA user_version = 1..10)."""
import sqlite3
from typing import Callable

from leadflow import vendas

VERSAO_BANCO = 12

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


ESQUEMA_V8 = """
ALTER TABLE modelos ADD COLUMN contexto_retorno TEXT CHECK (
    contexto_retorno IS NULL OR (etapa='retorno' AND dias_retorno IS NULL
        AND contexto_retorno IN ('abordagem','audio','previa','proposta')));
ALTER TABLE mensagens ADD COLUMN destinatario TEXT;
ALTER TABLE mensagens ADD COLUMN contexto_followup TEXT CHECK (
    contexto_followup IS NULL OR contexto_followup IN ('abordagem','audio','previa','proposta'));
ALTER TABLE mensagens ADD COLUMN proximo_contato_anterior TEXT;
ALTER TABLE mensagens ADD COLUMN followup_encerrado INTEGER NOT NULL DEFAULT 0;
ALTER TABLE fila ADD COLUMN followup_origem_id INTEGER REFERENCES mensagens(id);
ALTER TABLE fila ADD COLUMN followup_liberado INTEGER NOT NULL DEFAULT 0;
ALTER TABLE fila ADD COLUMN conversa_ate_id INTEGER;
CREATE INDEX idx_mensagens_destinatario_id ON mensagens(destinatario, id) WHERE destinatario IS NOT NULL;
CREATE UNIQUE INDEX idx_fila_followup_origem ON fila(followup_origem_id) WHERE followup_origem_id IS NOT NULL;
"""


# v9: vários follow-ups por situação (ex.: 3, 7 e 15 dias depois da proposta).
# `dias_situacao` guarda o passo do modelo; NULL vale como o passo padrão de 3 dias.
# Cada reserva guarda o passo em `fila.dias_retorno`; a unicidade passa a ser por envio de origem + passo.
ESQUEMA_V9 = """
ALTER TABLE modelos ADD COLUMN dias_situacao INTEGER CHECK (
    dias_situacao IS NULL OR (contexto_retorno IS NOT NULL AND dias_situacao BETWEEN 1 AND 365));
UPDATE fila SET dias_retorno=3 WHERE followup_origem_id IS NOT NULL AND dias_retorno IS NULL;
DROP INDEX idx_fila_followup_origem;
CREATE UNIQUE INDEX idx_fila_followup_origem_passo ON fila(followup_origem_id, dias_retorno)
    WHERE followup_origem_id IS NOT NULL
"""


# v10: respostas sugeridas pela IA, que só entram na fila depois da aprovação do usuário.
ESQUEMA_V10 = """
CREATE TABLE rascunhos (
  id INTEGER PRIMARY KEY,
  place_id TEXT NOT NULL REFERENCES leads(place_id),
  destinatario TEXT NOT NULL,
  mensagem_id INTEGER NOT NULL UNIQUE REFERENCES mensagens(id),
  situacao TEXT NOT NULL DEFAULT '',
  texto TEXT,
  resumo TEXT NOT NULL DEFAULT '',
  estado TEXT NOT NULL CHECK (estado IN ('aguardando','aprovado','vencido','chamou')),
  telegram_id INTEGER,
  falha_avisada INTEGER NOT NULL DEFAULT 0,
  criado_em TEXT NOT NULL, decidido_em TEXT
);
CREATE INDEX idx_rascunhos_destinatario ON rascunhos(destinatario, estado);
ALTER TABLE fila ADD COLUMN rascunho_id INTEGER REFERENCES rascunhos(id);
CREATE UNIQUE INDEX idx_fila_rascunho ON fila(rascunho_id) WHERE rascunho_id IS NOT NULL
"""


def _aplicar_esquema(con: sqlite3.Connection, esquema: str) -> None:
    # executescript confirmaria a transação antes de executar o esquema.
    for instrucao in esquema.strip().rstrip(";").split(";"):
        con.execute(instrucao)


def _migrar_v1(con: sqlite3.Connection, normalizar: Callable[[str], str | None]) -> None:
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


def _migrar_v11(con: sqlite3.Connection, normalizar: Callable[[str], str | None]) -> None:
    """Telefone fixo passou a valer como WhatsApp: preenche os leads que estavam sem número."""
    for place_id, telefone, contato in con.execute(
            "SELECT place_id, telefone, NULLIF(ultimo_contato, '') FROM leads WHERE COALESCE(destinatario, '')=''").fetchall():
        numero = normalizar(telefone)
        if numero:
            con.execute("UPDATE leads SET destinatario=? WHERE place_id=?", (numero, place_id))
            con.execute("""
                INSERT INTO destinatarios (telefone, primeira_abordagem_em) VALUES (?, ?) ON CONFLICT(telefone)
                DO UPDATE SET primeira_abordagem_em=COALESCE(primeira_abordagem_em, excluded.primeira_abordagem_em)
            """, (numero, contato))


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
                # decisão sobre o site do lead: '' = não revisado, 'mandar' ou 'nao_mandar'
                con.execute("ALTER TABLE leads ADD COLUMN site_decisao TEXT NOT NULL DEFAULT ''")
                # leads com site bloqueados pela trava antiga voltam para a fila, agora para revisão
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
    if versao < 8 <= VERSAO_BANCO:
        with con:
            con.execute("BEGIN IMMEDIATE")
            if con.execute("PRAGMA user_version").fetchone()[0] < 8:
                _aplicar_esquema(con, ESQUEMA_V8)
                con.execute("PRAGMA user_version=8")
    if versao < 9 <= VERSAO_BANCO:
        with con:
            con.execute("BEGIN IMMEDIATE")
            if con.execute("PRAGMA user_version").fetchone()[0] < 9:
                _aplicar_esquema(con, ESQUEMA_V9)
                con.execute("PRAGMA user_version=9")
    if versao < 10 <= VERSAO_BANCO:
        with con:
            con.execute("BEGIN IMMEDIATE")
            if con.execute("PRAGMA user_version").fetchone()[0] < 10:
                _aplicar_esquema(con, ESQUEMA_V10)
                con.execute("PRAGMA user_version=10")
    if versao < 11 <= VERSAO_BANCO:
        with con:
            con.execute("BEGIN IMMEDIATE")
            if con.execute("PRAGMA user_version").fetchone()[0] < 11:
                _migrar_v11(con, normalizar)
                con.execute("PRAGMA user_version=11")
    if versao < 12 <= VERSAO_BANCO:
        with con:
            con.execute("BEGIN IMMEDIATE")
            if con.execute("PRAGMA user_version").fetchone()[0] < 12:
                # primeira mensagem que fala do site do lead ('' = a da campanha) e quando o site fora do ar foi retestado
                con.execute("ALTER TABLE leads ADD COLUMN site_mensagem TEXT NOT NULL DEFAULT ''")
                con.execute("ALTER TABLE leads ADD COLUMN site_conferido_em TEXT NOT NULL DEFAULT ''")
                con.execute("PRAGMA user_version=12")
