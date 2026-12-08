"""Biblioteca de áudios (PTT): upload seguro, validação de cabeçalhos, SHA-256 e leitura."""
import hashlib
import secrets
from pathlib import Path

from leadflow import config, relogio

PASTA_AUDIOS = config.DADOS / "audios"
LIMITE_AUDIO = 10 * 1024 * 1024
AUDIO_MIMES = {
    "ogg": "audio/ogg",
    "opus": "audio/ogg",
    "mp3": "audio/mpeg",
    "m4a": "audio/mp4",
    "wav": "audio/wav",
}


def _formato_audio(arquivo) -> str:
    if not isinstance(arquivo, str) or not arquivo or any(c in arquivo for c in "/\\:\x00"):
        raise ValueError("Informe o nome de um arquivo da pasta audios.")
    formato = Path(arquivo).suffix.lower().lstrip(".")
    if formato not in {"ogg", "opus", "mp3", "m4a", "wav"}:
        raise ValueError("Use um arquivo OGG, OPUS, MP3, M4A ou WAV.")
    return formato


def _ler_arquivo_audio(arquivo: str) -> tuple[str, bytes]:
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


def _inserir_audio(con, nome: str, arquivo: str, formato: str, dados: bytes) -> int:
    return con.execute("""
        INSERT INTO audios (nome, arquivo, formato, bytes, sha256, criado_em) VALUES (?, ?, ?, ?, ?, ?)
    """, (nome, arquivo, formato, len(dados), hashlib.sha256(dados).hexdigest(),
          relogio.agora().isoformat(" ", "seconds"))).lastrowid


def cadastrar_audio(con, nome: str, arquivo: str) -> int:
    if not isinstance(nome, str) or not nome.strip():
        raise ValueError("Informe o nome do áudio.")
    formato, dados = _ler_arquivo_audio(arquivo)
    with con:
        con.execute("BEGIN IMMEDIATE")
        existente = con.execute("SELECT id FROM audios WHERE arquivo=?", (arquivo,)).fetchone()
        if existente:
            raise ValueError("Esse arquivo já foi cadastrado. Use outro nome de arquivo para uma nova versão.")
        return _inserir_audio(con, nome.strip(), arquivo, formato, dados)


def salvar_upload_audio(con, arquivo: str, dados: bytes, nome: str | None = None) -> dict:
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
    PASTA_AUDIOS.mkdir(parents=True, exist_ok=True)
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


def listar_audios(con, arquivados: bool = False) -> list[dict]:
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


def ler_audio_cadastrado(audio) -> bytes:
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
