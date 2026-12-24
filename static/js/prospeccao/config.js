/* LeadFlow: tela Ajustes (mensagens por dia, horário, textos, IA e perfil) e roteador aoAbrirTela.
   As outras opções de /api/config continuam valendo com o valor salvo, sem aparecer aqui. */

const NOME_DIAS = {"1-5": "De segunda a sexta", "1-6": "De segunda a sábado", "1-7": "Todos os dias"};
// o aviso da Evolution API é condição da licença dela: não tirar
$("cartaoPerfil").insertAdjacentHTML("afterend", `<p class="sub">Envio pelo chip via <b>Evolution API</b>.</p>`);
$("cartaoPerfil").insertAdjacentHTML("beforebegin", `
  <div class="cartao ajuste">
    <div><h2><label for="aLimite">Mensagens por dia</label></h2><p class="sub">Comece com poucas: mandar demais pode bloquear o chip. Os retornos contam aqui.</p></div>
    <input id="aLimite" type="number" min="1" max="500">
  </div>
  <div class="cartao ajuste">
    <div><h2 id="aHoraRot">Horário de envio</h2><p class="sub" id="aHoraSub"></p></div>
    <div class="horas" role="group" aria-labelledby="aHoraRot">
      <input id="aInicio" type="time" aria-label="Começa às"> às <input id="aFim" type="time" aria-label="Termina às"></div>
  </div>
  <div class="cartao">
    <h2>Textos</h2>
    <ul class="textos" id="aTextos"></ul>
    <button type="button" class="link" id="aTodosTextos">Criar, arquivar e ver qual responde mais</button>
  </div>
  <div class="cartao ajuste">
    <div><h2><label for="aIa">IA responde os clientes</label></h2><p class="sub" id="aIaSub"></p></div>
    <input id="aIa" type="checkbox" role="switch" class="chave" aria-describedby="aIaSub">
  </div>`);

async function carregarTextos() {
  let lista;
  try { lista = (await api("/api/modelos")).filter(m => ["abordagem", "retorno"].includes(m.etapa)); }
  catch (e) { $("aTextos").replaceChildren(el("li", {className:"erro", textContent:e.message})); return; }
  lista.sort((a, b) => a.etapa.localeCompare(b.etapa) || (a.dias_retorno ?? 0) - (b.dias_retorno ?? 0) || a.id - b.id);
  $("aTextos").replaceChildren(...(lista.length ? lista.map(m => el("li", {},
    el("div", {}, el("b", {textContent: m.etapa === "abordagem" ? "Primeira mensagem"
      : m.dias_retorno != null ? `Retorno depois de ${plural(m.dias_retorno, "dia", "dias")}` : rotuloEtapaModelo(m).replace("Follow-up", "Retorno")}),
      el("p", {className:"texto-m", textContent:m.texto})),
    el("button", {type:"button", className:"btn", textContent:"Editar", ariaLabel:`Editar ${m.nome}`, onclick: () => editarModelo(m)})))
    : [el("li", {}, el("span", {textContent:"Nenhum texto ainda."}),
        el("button", {type:"button", className:"btn primario", textContent:"Criar a primeira mensagem", onclick: () => editarModelo()}))]));
}
$("aTodosTextos").onclick = () => irPara("biblioteca");

function mostrarCfg() {
  window.setAbrirEmZap?.(cfgProsp.abrir_em);
  window.setMinimos?.(cfgProsp.min_nota ?? 4.5, cfgProsp.min_avaliacoes ?? 50);
  if (cfgProsp.cadencia_followup) window.atualizarCadenciaLocal?.(cfgProsp.cadencia_followup);
  if (!("auto_limite_diario" in cfgProsp)) return;
  $("aLimite").value = Math.min(cfgProsp.auto_limite_diario, cfgProsp.limite_global);
  const periodos = cfgProsp.auto_janelas.split(",");
  $("aInicio").value = periodos[0].split("-")[0];
  $("aFim").value = periodos.at(-1).split("-")[1];
  $("aHoraSub").textContent = `${NOME_DIAS[cfgProsp.auto_dias] || "Nos dias escolhidos"}, menos feriado nacional.` +
    (periodos.length > 1 ? ` Hoje com pausa (${cfgProsp.auto_janelas.replaceAll(",", " e ")}); mudar aqui tira a pausa.` : "");
  const sozinha = cfgProsp.ia_conversa && cfgProsp.ia_sozinha;
  $("aIa").checked = sozinha;
  $("aIaSub").textContent = sozinha
    ? `Nos dias de envio, até ${cfgProsp.ia_ate}. Ela para quando você escreve pelo celular. Se desligar e ligar de novo, as conversas já começadas ficam com você.`
    : cfgProsp.ia_conversa ? "Hoje ela só sugere a resposta no Telegram. Ligue para responder sozinha."
    : "Desligada: quem responder fica com você. Ao ligar, ela só entra em conversas novas.";
}

async function guardarCfg(dados) {
  const ok = await salvarConfig(dados);
  if (ok) { Object.assign(cfgProsp, dados); aviso("Ajuste salvo."); }
  mostrarCfg();
  return ok;
}

$("aLimite").onchange = async () => {
  const n = Number($("aLimite").value);
  if (!Number.isInteger(n) || n < 1 || n > 500) { aviso("O limite por dia vai de 1 a 500.", {erro:true}); mostrarCfg(); return; }
  // o motor respeita três limites (geral, do chip e de cada campanha): aqui os três andam juntos
  if (!await guardarCfg({limite_global:n, auto_limite_diario:n})) return;
  try {
    const automaticas = (await api("/api/campanhas")).filter(c => c.modo === "automatico" && c.estado !== "encerrada");
    await Promise.all(automaticas.map(c => api(`/api/campanhas/${c.id}`, {limite_diario:n})));
  } catch (e) { aviso(`O limite não chegou à campanha: ${e.message}`, {erro:true}); }
};
$("aInicio").onchange = $("aFim").onchange = () => {
  const inicio = $("aInicio").value, fim = $("aFim").value;
  if (!inicio || !fim) return;
  if (inicio >= fim) { aviso("O horário de terminar precisa ser depois do de começar.", {erro:true}); mostrarCfg(); return; }
  guardarCfg({auto_janelas:`${inicio}-${fim}`});
};
$("aIa").onchange = () => guardarCfg($("aIa").checked
  ? {ia_classificar_respostas:true, ia_conversa:true, ia_sozinha:true}
  : {ia_conversa:false, ia_sozinha:false});

window.aoAbrirTela = v => {
  if (v === "biblioteca") { carregarBiblioteca(); carregarResumo(); }
  else if (v === "vendas") window.aoAbrirVendas?.();
  else if (v === "config") {
    carregarTextos();
    api("/api/config").then(c => { cfgProsp = c; mostrarCfg(); }).catch(e => aviso(e.message, {erro:true}));
  }
};
