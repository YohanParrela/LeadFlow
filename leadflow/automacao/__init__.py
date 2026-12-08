"""Domínio de automação (disparo via Evolution/n8n, respostas, estado do chip e follow-up automático)."""
from leadflow.automacao import disparo, estado, respostas
from leadflow.automacao.disparo import (
    confirmar,
    contar_elegiveis_followup,
    falhou,
    preparar_audio,
    reservar,
    revalidar_followup,
    resolver_incerto,
)
from leadflow.automacao.estado import (
    dentro_da_janela,
    estado_automacao,
    gravar_estado,
    iniciar_campanha,
    ler_estado,
    marcar_incertos,
    pausar_automaticas,
    pausar_campanha,
    registrar_conexao,
    sortear_proximo_envio,
)
from leadflow.automacao.respostas import eh_descadastro, registrar_resposta

__all__ = [
    "disparo", "estado", "respostas",
    "confirmar", "contar_elegiveis_followup", "dentro_da_janela", "eh_descadastro",
    "estado_automacao", "falhou", "gravar_estado", "iniciar_campanha", "ler_estado",
    "marcar_incertos", "pausar_automaticas", "pausar_campanha", "preparar_audio",
    "registrar_conexao", "registrar_resposta", "reservar", "revalidar_followup", "resolver_incerto", "sortear_proximo_envio",
]
