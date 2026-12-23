/* LeadFlow: inicialização determinística após o carregamento de todos os módulos JS. */

carregarConfig().then(c => { if (c) cfgProsp = c; mostrarCfg(); if (c) return migrarMensagemFixa(); }).catch(() => {});
carregarCidades();
carregarResumo();
acompanhar();
window.recarregarMensagens();
if (tela === "hoje") window.carregarHoje?.();
