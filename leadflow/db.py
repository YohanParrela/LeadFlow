"""Conexão SQLite (WAL), schema base, backups consistentes e contagem mensal de uso."""
import os
import sqlite3
import tempfile
import threading
from collections.abc import Iterator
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
_TRAVA_BACKUP_DIARIO = threading.Lock()


def mover_dados_da_raiz() -> None:
    """Leva leads.db, audios/ e backups/ do layout antigo (raiz do projeto) para dados/."""
    itens = ("leads.db", "leads.db-wal", "leads.db-shm", "audios", "backups")
    antigos = [config.PASTA / nome for nome in itens if (config.PASTA / nome).exists()]
    if not antigos:
        return
    if any((config.DADOS / p.name).exists() for p in antigos):
        print("Aviso: há dados na raiz e em dados/. Nada foi movido; confira as duas pastas.")
        return
    config.DADOS.mkdir(parents=True, exist_ok=True)
    for origem in antigos:
        os.replace(origem, config.DADOS / origem.name)
    print("Dados locais movidos para a pasta dados/.")


def conectar() -> sqlite3.Connection:
    banco_existia = config.DB.exists()
    config.DB.parent.mkdir(parents=True, exist_ok=True)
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
        _copiar_banco(con, arquivo)
        # Publica a cópia completa sem substituir a de outra conexão.
        try:
            os.link(arquivo, destino)
        except FileExistsError:
            pass


def _copiar_banco(origem: sqlite3.Connection, arquivo: Path) -> None:
    with closing(sqlite3.connect(arquivo)) as copia:
        origem.backup(copia)
        modo = copia.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
        if modo != "delete":
            raise sqlite3.OperationalError("O backup precisa caber em um único arquivo SQLite.")


def _arquivos_auxiliares(arquivo: Path) -> Iterator[Path]:
    for sufixo in ("-wal", "-shm", "-journal"):
        yield arquivo.with_name(arquivo.name + sufixo)


def _backup_diario_valido(arquivo: Path) -> bool:
    if not arquivo.is_file() or any(auxiliar.exists() for auxiliar in _arquivos_auxiliares(arquivo)):
        return False
    uri = arquivo.absolute().as_uri() + "?mode=ro&immutable=1"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as copia:
            tabelas_base = copia.execute("""
                SELECT COUNT(*) FROM sqlite_master
                WHERE type='table' AND name IN ('leads', 'buscas', 'uso', 'mensagens')
            """).fetchone()[0]
            return tabelas_base == 4 and copia.execute("PRAGMA quick_check").fetchall() == [("ok",)]
    except sqlite3.OperationalError:
        if arquivo.exists():
            raise
        return False
    except sqlite3.DatabaseError:
        return False


def _salvar_backup_diario(destino: Path) -> None:
    with tempfile.TemporaryDirectory(dir=destino.parent) as temporaria:
        arquivo = Path(temporaria) / destino.name
        with closing(conectar()) as origem:
            _copiar_banco(origem, arquivo)
        if not _backup_diario_valido(arquivo):
            raise sqlite3.DatabaseError("A cópia diária do banco falhou na verificação.")
        if not _backup_diario_valido(destino):
            for auxiliar in _arquivos_auxiliares(destino):
                auxiliar.unlink(missing_ok=True)
            try:
                os.replace(arquivo, destino)
            except PermissionError:
                if not _backup_diario_valido(destino):
                    raise


def fazer_backup(manter: int = 7) -> None:
    """Uma cópia por dia do banco em backups/, guardando as últimas `manter`."""
    if not config.DB.exists():
        return
    with _TRAVA_BACKUP_DIARIO:
        pasta = config.DB.parent / "backups"
        pasta.mkdir(exist_ok=True)
        destino = pasta / f"leads.db.{date.today().isoformat()}"
        if not _backup_diario_valido(destino):
            _salvar_backup_diario(destino)
        for velho in sorted(pasta.glob("leads.db.????-??-??"))[:-manter]:  # AAAA-MM-DD ordena por data
            for arquivo in (velho, *_arquivos_auxiliares(velho)):
                arquivo.unlink(missing_ok=True)


def mes_atual() -> str:
    return datetime.now().strftime("%Y-%m")


def uso_mes(con: sqlite3.Connection) -> int:
    r = con.execute("SELECT requisicoes FROM uso WHERE mes=?", (mes_atual(),)).fetchone()
    return r[0] if r else 0
