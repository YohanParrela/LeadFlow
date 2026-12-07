/* LeadFlow: inicialização determinística após o carregamento de todos os módulos JS. */

carregarConfig();
api("/api/config").then(c => { cfgProsp = c; mostrarCfg(); }).catch(() => mostrarCfg());
carregarCidades();
carregarResumo();
acompanhar();
window.recarregarModelosRetorno?.();
if (tela === "hoje") window.carregarHoje?.();
