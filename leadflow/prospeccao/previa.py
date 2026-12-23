"""Link da prévia de site do lead: página pública fixa que se monta com os dados do próprio link.

Os dados vão depois do `#`, que o navegador não envia ao servidor da página. Assim o painel nunca é exposto e
não é preciso publicar uma página por lead.
"""
import re
from collections.abc import Mapping
from urllib.parse import quote_plus

from leadflow import config


def nome_curto(nome: str) -> str:
    """O nome sem a descrição que muitas empresas põem no Google ("Fulano | Móveis sob medida")."""
    return re.split(r"\s*\|\s*|\s+[-–—•]\s+|\s*\(", nome.strip(), maxsplit=1)[0].strip()[:60] or nome.strip()[:60]


def link(lead: Mapping) -> str:
    """'' quando a página não foi configurada (`LEADFLOW_PREVIA`) ou o lead não tem nome."""
    base, nome = config.chave("LEADFLOW_PREVIA"), nome_curto(lead.get("nome") or "")
    if not base or not nome:
        return ""
    telefone = re.sub(r"\D", "", lead.get("telefone") or "")
    campos = (nome, lead.get("segmento"), lead.get("cidade"), telefone, lead.get("nota"), lead.get("avaliacoes"))
    return base + "#" + "/".join(quote_plus(str(c or "")) for c in campos)
