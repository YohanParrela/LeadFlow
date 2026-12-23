"""Configuração global, constantes de domínio e leitura de variáveis de ambiente."""
import os
from pathlib import Path

LIMITE_MENSAL = 900  # requisições ao Google por mês; ajuste conforme sua cota grátis
PORTA = 8000
PASTA = Path(__file__).resolve().parent.parent
DADOS = PASTA / "dados"  # dados pessoais locais: leads.db, audios/, backups/
DB = DADOS / "leads.db"

PLACES_URL = "https://places.googleapis.com/v1/places:searchText"
CAMPOS = ",".join([
    "places.id", "places.displayName", "places.formattedAddress", "places.nationalPhoneNumber",
    "places.websiteUri", "places.rating", "places.userRatingCount", "places.googleMapsUri",
    "places.businessStatus", "nextPageToken",
])

REDES_SOCIAIS = (
    "instagram.com", "facebook.com", "fb.com", "fb.me", "wa.me", "whatsapp.com", "linktr.ee",
    "linkin.bio", "beacons.ai", "business.site", "tiktok.com", "bio.link", "taplink.cc", "taplink.at",
)
PLATAFORMAS_GRATIS = (
    "wixsite.com", "sites.google.com", "negocio.site", "blogspot.com", "wordpress.com",
    "webnode.page", "webnode.com.br", "godaddysites.com", "ueniweb.com", "site123.me", "jimdosite.com",
    "weebly.com", "yolasite.com", "webflow.io", "netlify.app", "vercel.app",
)
NAVEGADOR = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36",
    "Accept-Language": "pt-BR,pt;q=0.9",
}

STATUS = ("novo", "contatado", "respondeu", "interessado", "negociando", "vendido", "sem interesse", "descartado", "arquivado")
FORA_DA_LISTA = ("descartado", "arquivado")  # só aparecem quando pedidos de propósito
STATUS_QUENTES = ("negociando", "interessado", "respondeu")
SITUACAO = {
    "sem_site": "não tem site",
    "so_rede_social": "só tem rede social, sem site próprio",
    "site_ruim": "tem site, mas com problemas",
}
PARA_HOJE = "proximo_contato<>'' AND proximo_contato<=? AND status<>'vendido'"


def chave(nome: str) -> str | None:
    """Lê a variável; no Windows também pega a salva com setx, sem precisar reabrir o terminal."""
    valor = os.environ.get(nome)
    if not valor and os.name == "nt":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                valor = winreg.QueryValueEx(k, nome)[0]
        except OSError:
            pass
    return valor or None
