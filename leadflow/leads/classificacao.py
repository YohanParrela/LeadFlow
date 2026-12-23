"""Classificação de presença online, inspeção de sites, normalização de WhatsApp e extração de leads."""
import http.client
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from leadflow import config


def no_dominio(url: str, dominios: tuple[str, ...]) -> bool:
    try:
        host = urllib.parse.urlparse(url if "//" in url else "//" + url).hostname or ""
    except ValueError:
        return False
    return any(host == d or host.endswith("." + d) for d in dominios)


def classificar(website: str | None) -> str:
    if not website:
        return "sem_site"
    return "so_rede_social" if no_dominio(website, config.REDES_SOCIAIS) else "tem_site"


def analisar_html(url_final: str, html_texto: str) -> list[str]:
    """Problemas visíveis de um site já baixado."""
    problemas = []
    if url_final.lower().startswith("http://"):
        problemas.append("sem HTTPS")
    if not re.search(r"<meta[^>]+name=[\"']?viewport", html_texto, re.I):
        problemas.append("não funciona bem no celular")
    anos = [
        int(a)
        for trecho in re.findall(r"(?:©|&copy;|&#169;|copyright)(.{0,40})", html_texto, re.I | re.S)
        for a in re.findall(r"\b(?:19|20)\d\d\b", trecho)
    ]
    if anos and max(anos) <= datetime.now().year - 3:
        problemas.append(f"desatualizado (© {max(anos)})")
    if no_dominio(url_final, config.PLATAFORMAS_GRATIS):
        problemas.append("site gratuito/amador")
    return problemas


def baixar(url: str, timeout: int = 10) -> tuple[str, str]:
    """(url_final, html) do site. Levanta erro se não abrir."""
    url = url if "//" in url else "http://" + url
    sem_verificar = ssl.create_default_context()
    sem_verificar.check_hostname = False
    sem_verificar.verify_mode = ssl.CERT_NONE
    for ctx in (None, sem_verificar):  # erro de certificado: o Python falha onde o navegador abre; tenta de novo
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=config.NAVEGADOR),
                                        timeout=timeout, context=ctx) as r:
                return r.geturl(), r.read(300_000).decode("utf-8", "replace")
        except urllib.error.URLError as e:
            if ctx or isinstance(e, urllib.error.HTTPError) or not isinstance(e.reason, ssl.SSLError):
                raise
    raise OSError("Não foi possível baixar o site.")


def checar_site(url: str, timeout: int = 10) -> list[str]:
    """Lista de problemas do site; vazia = site ok ou inconclusivo.

    Só diz "fora do ar" depois de três tentativas: há site que falha às vezes ou só abre com (ou sem) "www".
    """
    url = url if "//" in url else "http://" + url
    outro = re.sub(r"//(www\.)?", lambda m: "//" if m[1] else "//www.", url, count=1, flags=re.I)
    for tentativa in (url, outro, url):
        problemas = _tentar_site(tentativa, timeout)
        if not problemas or not problemas[0].startswith("fora do ar"):
            break
    return problemas


def _abre_com_https(url: str, timeout: int) -> bool:
    """O navegador tenta o endereço seguro primeiro: se ele abre, o visitante não vê aviso nenhum."""
    try:
        pedido = urllib.request.Request(re.sub(r"^http:", "https:", url, flags=re.I), headers=config.NAVEGADOR)
        with urllib.request.urlopen(pedido, timeout=timeout) as r:
            return r.geturl().lower().startswith("https://")
    except (ValueError, OSError, http.client.HTTPException):
        return False


def _tentar_site(url: str, timeout: int) -> list[str]:
    try:
        url_final, html_texto = baixar(url, timeout)
        problemas = analisar_html(url_final, html_texto)
        if "sem HTTPS" in problemas and _abre_com_https(url_final, timeout):
            problemas.remove("sem HTTPS")
        return problemas
    except urllib.error.HTTPError as e:
        e.close()
        # 401/403/429/503 costumam ser bloqueio anti-robô, não site quebrado
        return [] if e.code in (401, 403, 429, 503) else [f"fora do ar (erro {e.code})"]
    except (ValueError, OSError, http.client.HTTPException):
        return ["fora do ar"]


def texto_do_site(url: str) -> str:
    """Texto visível do site (para a IA analisar)."""
    try:
        html_texto = baixar(url)[1]
    except (ValueError, OSError, http.client.HTTPException):
        return "(o site não abriu: está fora do ar ou muito lento)"
    html_texto = re.sub(r"<(script|style|noscript)\b.*?</\1>", " ", html_texto, flags=re.S | re.I)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html_texto)).strip()[:4000]


def whatsapp(telefone: str | None) -> str | None:
    """Número para wa.me (55 + DDD + número) ou None. O fixo também pode ter WhatsApp; o disparo confere antes."""
    d = re.sub(r"\D", "", telefone or "")
    if d.startswith("55") and len(d) in (12, 13):
        d = d[2:]
    d = d.lstrip("0")
    if len(d) == 11 and d[2] == "9" or len(d) == 10 and d[2] in "2345":
        return "55" + d
    return None


def extrair_leads(resposta: dict, checar=None) -> list[dict]:
    """Da resposta do Google, devolve empresas abertas sem site, só com rede social ou com site ruim."""
    checar_fn = checar if checar is not None else checar_site
    abertos = [p for p in resposta.get("places", []) if p.get("businessStatus", "OPERATIONAL") == "OPERATIONAL"]
    com_site = [p for p in abertos if classificar(p.get("websiteUri")) == "tem_site"]
    with ThreadPoolExecutor(8) as ex:
        problemas = dict(zip([p["id"] for p in com_site], ex.map(lambda p: checar_fn(p["websiteUri"]), com_site)))
    leads = []
    for p in abertos:
        tipo = classificar(p.get("websiteUri"))
        if tipo == "tem_site":
            if not problemas[p["id"]]:
                continue
            tipo = "site_ruim"
        leads.append({
            "place_id": p["id"],
            "nome": p.get("displayName", {}).get("text", ""),
            "endereco": p.get("formattedAddress", ""),
            "telefone": p.get("nationalPhoneNumber", ""),
            "site_atual": p.get("websiteUri", ""),
            "tipo": tipo,
            "nota": p.get("rating"),
            "avaliacoes": p.get("userRatingCount", 0),
            "maps_url": p.get("googleMapsUri", ""),
            "problemas": ", ".join(problemas.get(p["id"], [])),
        })
    return leads
