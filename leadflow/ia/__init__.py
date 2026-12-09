"""Assistente de IA comercial (prompts e cliente HTTP compatível com OpenAI/River)."""
from leadflow.ia.cliente import (
    CLASSES_RESPOSTA, IA_MODELO, IA_URL, classe_resposta, perguntar_ia, separar_versoes, textos_exemplo,
)
from leadflow.ia.prompts import SISTEMA_CLASSIFICAR, SISTEMA_EXEMPLO, SISTEMA_IA, VERSOES, montar_prompt, prompt_classificar

__all__ = [
    "CLASSES_RESPOSTA", "IA_MODELO", "IA_URL", "SISTEMA_CLASSIFICAR", "SISTEMA_EXEMPLO", "SISTEMA_IA", "VERSOES",
    "classe_resposta", "montar_prompt", "perguntar_ia", "prompt_classificar", "separar_versoes", "textos_exemplo",
]
