"""Domínio de automação (disparo via Evolution/n8n, respostas, estado do chip e follow-up automático)."""
from leadflow.automacao import conversa, disparo, estado, followup, respostas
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
from leadflow.automacao.followup import painel_followups, previsao_lead
from leadflow.automacao.plano import plano_disparo
from leadflow.automacao.respostas import (
    aplicar_classificacao,
    conversa_para_classificar,
    desfazer_resposta_automatica,
    eh_descadastro,
    registrar_propria,
    registrar_resposta,
)

__all__ = [
    "conversa", "disparo", "estado", "followup", "respostas",
    "aplicar_classificacao", "confirmar", "contar_elegiveis_followup", "conversa_para_classificar", "dentro_da_janela", "desfazer_resposta_automatica", "eh_descadastro",
    "estado_automacao", "falhou", "gravar_estado", "iniciar_campanha", "ler_estado",
    "marcar_incertos", "painel_followups", "pausar_automaticas", "plano_disparo", "previsao_lead", "pausar_campanha", "preparar_audio",
    "registrar_conexao", "registrar_propria", "registrar_resposta", "reservar", "revalidar_followup", "resolver_incerto", "sortear_proximo_envio",
]
