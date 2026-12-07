"""Conexão SQLite (WAL), schema base, backups consistentes e contagem mensal de uso."""
import os
import sqlite3
import tempfile
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

from leadflow import config, migracoes
from leadflow.leads import classificacao

ESQUEMA_BASE = """
CREATE TABLE IF NOT EXISTS leads (
    place_id TEXT PRIMARY KEY, nome TEXT, segmento TEXT, cidade TEXT, uf TEXT, endereco TEXT,
    telefone TEXT, site_atual TEXT, tipo TEXT, nota REAL, avaliacoes INTEGER, maps_url TEXT,
    status TEXT DEFAULT 'novo', observacao TEXT DEFAULT '', criado_em TEXT);
CREATE TABLE IF NOT EXISTS buscas (
    segmento TEXT, cidade TEXT, uf TEXT, quando TEXT, qtd INTEGER, PRIMARY KEY (segmento, cidade, uf));
CREATE TABLE IF NOT EXISTS uso (mes TEXT PRIMARY KEY, requisicoes INTEGER);
CREATE TABLE IF NOT EXISTS mensagens (
    id INTEGER PRIMARY KEY, place_id TEXT, quando TEXT, autor TEXT, texto TEXT, versao TEXT DEFAULT '');
"""


def conectar() -> sqlite3.Connection:
    banco_existia = config.DB.exists()
    con = sqlite3.connect(config.DB)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA busy_timeout=5000")
        if banco_existia and con.execute("PRAGMA user_version").fetchone()[0] < migracoes.VERSAO_BANCO:
            backup_antes_de_migrar(con)
        con.executescript(ESQUEMA_BASE)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA foreign_keys=ON")
        migracoes.migrar(con, normalizar=classificacao.whatsapp)
    except Exception:
        con.close()
        raise
    return con


def backup_antes_de_migrar(con: sqlite3.Connection) -> None:
    pasta = config.DB.parent / "backups"
    destino = pasta / f"leads.db.antes-v{migracoes.VERSAO_BANCO}"
    if destino.exists():
        return
    pasta.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=pasta) as temporaria:
        arquivo = Path(temporaria) / destino.name
        with closing(sqlite3.connect(arquivo)) as copia:
            con.backup(copia)
            copia.execute("PRAGMA journal_mode=DELETE")  # cópia num arquivo só, sem -wal/-shm
        # Publica a cópia completa sem substituir a de outra conexão.
        try:
            os.link(arquivo, destino)
        except FileExistsError:
            pass


def fazer_backup(manter: int = 7) -> None:
    """Uma cópia por dia do banco em backups/, guardando as últimas `manter`."""
    if not config.DB.exists():
        return
    pasta = config.DB.parent / "backups"
    pasta.mkdir(exist_ok=True)
    destino = pasta / f"leads.db.{date.today().isoformat()}"
    if not destino.exists():
        origem, copia = conectar(), sqlite3.connect(destino)
        origem.backup(copia)  # API do SQLite: cópia consistente mesmo com o banco aberto
        copia.execute("PRAGMA journal_mode=DELETE")  # cópia num arquivo só, sem -wal/-shm
        copia.close()
        origem.close()
    for velho in sorted(pasta.glob("leads.db.????-??-??"))[:-manter]:  # nomes com AAAA-MM-DD ordenam por data
        for arquivo in (velho, velho.with_name(velho.name + "-wal"), velho.with_name(velho.name + "-shm")):
            arquivo.unlink(missing_ok=True)


def mes_atual() -> str:
    return datetime.now().strftime("%Y-%m")


def uso_mes(con: sqlite3.Connection) -> int:
    r = con.execute("SELECT requisicoes FROM uso WHERE mes=?", (mes_atual(),)).fetchone()
    return r[0] if r else 0
