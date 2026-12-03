"""Persistência e regras da prospecção assistida."""
import json
import sqlite3
from contextlib import nullcontext
from datetime import datetime, timedelta
from typing import Callable


VERSAO_BANCO = 1
DIAS_FOLLOWUP = 3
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


def abordagens_hoje(con: sqlite3.Connection) -> int:
    hoje = agora().date()
    amanha = hoje + timedelta(days=1)
    return con.execute("SELECT COUNT(*) FROM eventos WHERE tipo='abordado' AND quando>=? AND quando<?",
                       (hoje.isoformat(), amanha.isoformat())).fetchone()[0]


class EnvioInvalido(ValueError):
    """O lead da confirmação não existe ou não tem celular."""


def confirmar_envio(con: sqlite3.Connection, place_id: str, texto: str, chave: str,
                    campanha_id: int | None = None, modelo_id: int | None = None, versao: str = "") -> dict:
    # A fila pode confirmar e finalizar o item dentro da mesma transação.
    iniciar = not con.in_transaction
    with con if iniciar else nullcontext():
        if iniciar:
            con.execute("BEGIN IMMEDIATE")
        lead = _lead_para_envio(con, place_id)
        if lead is None:
            raise EnvioInvalido("lead_inexistente")
        destinatario, _, retorno, contato, primeira_abordagem = lead
        if not destinatario:
            raise EnvioInvalido("sem_celular")
        aviso = "descadastrado" if contato == "negada" else None
        if con.execute("SELECT 1 FROM mensagens WHERE chave=?", (chave,)).fetchone():
            return {"ok": True, "proximo_contato": retorno or "", "aviso": aviso, "repetida": True}

        instante = agora()
        quando = instante.isoformat(" ", "seconds")
        hoje = instante.date().isoformat()
        if not retorno or retorno <= hoje:
            retorno = (instante.date() + timedelta(days=DIAS_FOLLOWUP)).isoformat()
        origem = "prospeccao" if campanha_id is not None else "assistente"
        con.execute("""
            INSERT INTO mensagens (place_id, quando, autor, texto, versao, origem, situacao, canal, tipo,
                                   campanha_id, modelo_id, chave)
            VALUES (?, ?, 'eu', ?, ?, ?, 'enviada', 'whatsapp_manual', 'texto', ?, ?, ?)
        """, (place_id, quando, texto, versao, origem, campanha_id, modelo_id, chave))
        con.execute("""
            INSERT INTO destinatarios (telefone, primeira_abordagem_em, ultimo_envio_em)
            VALUES (?, ?, ?)
            ON CONFLICT(telefone) DO UPDATE SET
                primeira_abordagem_em=excluded.primeira_abordagem_em, ultimo_envio_em=excluded.ultimo_envio_em
        """, (destinatario, primeira_abordagem or quando, quando))
        evento = "retorno" if primeira_abordagem else "abordado"
        registrar_evento(con, evento, place_id, destinatario, campanha_id)
        con.execute("""
            UPDATE leads SET status=CASE status WHEN 'novo' THEN 'contatado' ELSE status END,
                             ultimo_contato=?, proximo_contato=? WHERE place_id=?
        """, (hoje, retorno, place_id))
        return {"ok": True, "proximo_contato": retorno, "aviso": aviso, "repetida": False}
