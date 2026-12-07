"""Assistente de IA comercial (prompts e cliente HTTP compatível com OpenAI/River)."""
from leadflow.ia.cliente import IA_MODELO, IA_URL, perguntar_ia, separar_versoes, textos_exemplo
from leadflow.ia.prompts import SISTEMA_EXEMPLO, SISTEMA_IA, VERSOES, montar_prompt

__all__ = [
    "IA_MODELO", "IA_URL", "SISTEMA_EXEMPLO", "SISTEMA_IA", "VERSOES",
    "montar_prompt", "perguntar_ia", "separar_versoes", "textos_exemplo",
]
