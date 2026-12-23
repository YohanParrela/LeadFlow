"""Cliente HTTP para a API da River (compatível com OpenAI) e parsers de resposta."""
import json
import re
import urllib.request

from leadflow import config

IA_URL = "https://api.river.ai/v1/chat/completions"
IA_MODELO = "deepseek-ai/DeepSeek-V4.1-Flash-1017"


def perguntar_ia(mensagens: list[dict]) -> str:
    req = urllib.request.Request(
        IA_URL,
        data=json.dumps({"model": IA_MODELO, "messages": mensagens}).encode(),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + config.chave("RIVER_API_KEY"),
        },
    )
    with urllib.request.urlopen(req, timeout=90) as r:
        texto = json.load(r)["choices"][0]["message"]["content"] or ""
    return re.sub(r"<think>.*?</think>", "", texto, flags=re.S).strip()  # alguns modelos devolvem o raciocínio junto


def textos_exemplo(resposta: str) -> dict:
    """Lê o JSON que a IA devolve para o exemplo grátis; corta os tamanhos e recusa formato errado."""
    erro = "a IA não devolveu os textos do exemplo no formato esperado. Tente de novo."
    m = re.search(r"\{.*\}", resposta, re.S)  # o modelo às vezes embrulha em ```json ou põe texto antes
    try:
        d = json.loads(m.group(0)) if m else {}
    except (ValueError, RecursionError):
        raise ValueError(erro) from None
    if not isinstance(d.get("cartoes"), list):
        raise ValueError(erro)
    cartoes = [
        {"titulo": str(c.get("titulo", "")).strip()[:40], "texto": str(c.get("texto", "")).strip()[:160]}
        for c in d.get("cartoes", [])
        if isinstance(c, dict)
    ][:3]
    chamada = str(d.get("chamada", "")).strip()[:120]
    if not chamada or len(cartoes) < 3 or not all(c["titulo"] and c["texto"] for c in cartoes):
        raise ValueError(erro)
    return {"chamada": chamada, "cartoes": cartoes}


def decisao_conversa(resposta: str) -> dict | None:
    """Lê o JSON da IA que continua a conversa; None se veio fora do formato."""
    m = re.search(r"\{.*\}", resposta, re.S)
    try:
        d = json.loads(m.group(0), strict=False) if m else None  # o texto pode vir com quebra de linha crua
    except (ValueError, RecursionError):
        return None
    if not isinstance(d, dict) or not isinstance(d.get("situacao"), str):
        return None
    return {c: d[c].strip() if isinstance(d.get(c), str) else "" for c in ("situacao", "texto", "resumo")}


def separar_versoes(texto: str) -> list[str]:
    """Divide a resposta da IA nas versões separadas por '---' e tira rótulos que o modelo insista em pôr."""
    partes = (
        re.sub(r"^\W*(vers[aã]o|op[cç][aã]o)\s*\d[^\n]*\n", "", p.strip(), flags=re.I).strip()
        for p in re.split(r"^\s*-{3,}\s*$", texto, flags=re.M)
    )
    return [p for p in partes if p] or [texto]


CLASSES_RESPOSTA = ("interessado", "sem_interesse", "neutro")


def classe_resposta(resposta: str) -> str:
    """Lê o JSON da classificação; qualquer formato inesperado vale como neutro (não muda nada)."""
    m = re.search(r"\{.*?\}", resposta, re.S)
    try:
        classe = json.loads(m.group(0)).get("classe") if m else None
    except (ValueError, AttributeError, RecursionError):
        return "neutro"
    return classe if classe in CLASSES_RESPOSTA else "neutro"
