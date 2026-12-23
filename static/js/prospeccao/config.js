/* LeadFlow: cartões de Configurações (Envios, Follow-up e IA) e roteador aoAbrirTela. */

const DIAS_SEMANA = '<option value="1-5">Segunda a sexta</option><option value="1-6">Segunda a sábado</option><option value="1-7">Todos os dias</option>';
const cartaoEnvio = el("div", {className:"cartao"});
cartaoEnvio.innerHTML = `
  <h2>Envios</h2>
  <span class="sub">Dias e horários valem para o chip. No envio manual, o LeadFlow só avisa quando está fora do horário.</span>
  <div class="cfg-grade">
    <div><label for="aDias">Dias de envio</label><select id="aDias">${DIAS_SEMANA}</select></div>
    <div><label for="aJanelas">Horários de envio</label><input id="aJanelas" placeholder="09:00-12:00,14:00-17:00" aria-describedby="aJanelasSub">
      <span class="sub" id="aJanelasSub">Um ou mais períodos, separados por vírgula.</span></div>
    <div><label for="cfgLimite">Primeiras mensagens por dia, no total</label><input id="cfgLimite" type="number" min="1" max="500" aria-describedby="cfgLimiteSub">
      <span class="sub" id="cfgLimiteSub">Soma o que você manda e o que o chip manda.</span></div>
    <div><label for="aLimite">Mensagens por dia pelo chip</label><input id="aLimite" type="number" min="1" max="500" aria-describedby="aLimiteSub">
      <span class="sub" id="aLimiteSub">Comece com poucas e aumente aos poucos: o chip pode ser bloqueado.</span></div>
    <div><label for="cfgMinNota">Nota mínima (acima de)</label>
      <input id="cfgMinNota" type="number" min="0" max="5" step="0.1" placeholder="4.5" aria-describedby="cfgMinSub"></div>
    <div><label for="cfgMinAval">Mínimo de avaliações</label>
      <input id="cfgMinAval" type="number" min="0" max="100000" placeholder="50" aria-describedby="cfgMinSub"></div>
    <span class="sub" id="cfgMinSub" style="grid-column:1/-1">O chip pula empresas abaixo desses mínimos (0 = sem mínimo).</span>
    <div><label for="aMin">Intervalo entre envios do chip (minutos)</label>
      <div class="horas"><input id="aMin" type="number" min="1" max="120" aria-label="Intervalo mínimo em minutos"> a <input id="aMax" type="number" min="1" max="120" aria-label="Intervalo máximo em minutos"></div></div>
    <div><label for="cfgAbrir">Botão WhatsApp abre no</label>
      <select id="cfgAbrir"><option value="desktop">WhatsApp do computador</option><option value="web">WhatsApp Web</option></select></div>
  </div>
  <label class="marcar"><input type="checkbox" id="aPausar"> Pausar as campanhas automáticas se o chip desconectar</label>
  <p class="sub">Envio pelo chip via <b>Evolution API</b>.</p>`;

const cartaoFu = el("div", {className:"cartao"});
cartaoFu.innerHTML = `
  <h2>Follow-up</h2>
  <p class="sub" id="aFuSeq"></p>
  <label class="marcar"><input type="checkbox" id="aFuAtivo"> Mandar os follow-ups da Biblioteca sozinho, pelo chip</label>
  <div class="marcar" style="margin-top:6px;flex-wrap:wrap"><label style="display:inline-flex;align-items:center;gap:6px;margin:0;cursor:pointer"><input type="checkbox" id="aFuSemInt"> Mandar também para <b>Sem interesse</b></label> a partir de <input id="aFuSemIntMin" type="number" min="0" max="365" aria-label="Dias mínimos para leads sem interesse" style="width:66px;padding:3px 6px"> dias</div>
  <div class="cfg-grade">
    <div style="grid-column:1/-1"><label for="cfgCadencia">Lembrar você de chamar de novo depois de quantos dias</label>
      <input id="cfgCadencia" placeholder="3,7,15,30" aria-describedby="cfgCadenciaSub">
      <span class="sub" id="cfgCadenciaSub">Marca o próximo contato na tela Hoje quando a Biblioteca não tem follow-up para o lead.</span></div>
  </div>
  <div class="cfg-grade" id="aFuPadrao" hidden>
    <div style="grid-column:1/-1"><label for="aFuModelo">Follow-up sem dia marcado (só sai se nenhum tiver dia)</label><select id="aFuModelo"></select></div>
    <div><label for="aFuMax">Máximo de mensagens por lead</label><input id="aFuMax" type="number" min="2" max="10"></div>
    <div><label for="aFuDias">Esperar no mínimo (dias)</label><input id="aFuDias" type="number" min="1" max="90"></div>
  </div>`;

const cartaoIa = $("vendedor").closest(".cartao");
cartaoIa.before(cartaoEnvio, cartaoFu);
cartaoIa.append(
  el("label", {htmlFor:"aIa", textContent:"Quando um cliente responder ao chip"}),
  el("select", {id:"aIa", style:"width:100%"},
    el("option", {value:"nada", textContent:"Só marcar como Respondeu"}),
    el("option", {value:"classificar", textContent:"IA marca Interessado ou Sem interesse"}),
    el("option", {value:"conversa", textContent:"IA sugere a resposta e pede minha aprovação no Telegram"}),
    el("option", {value:"sozinha", textContent:"IA responde sozinha, só em conversas novas"})),
  el("label", {htmlFor:"aIaAte", textContent:"A IA responde até"}),
  el("input", {id:"aIaAte", type:"time", style:"width:130px"}),
  el("span", {className:"sub", textContent:"A IA precisa da chave RIVER_API_KEY. Sozinha, ela manda até 4 mensagens por conversa, dos dias e horários de envio até a hora marcada acima, e para quando você escreve pelo celular. O que ela não souber responder aparece na tela Hoje. A aprovação no Telegram precisa também de TELEGRAM_BOT_TOKEN e TELEGRAM_CHAT_ID."}));

let temRetornoPorDia = false, temRetornoContextual = false;
async function carregarModelosFollowupAuto() {
  try {
    const lista = await api("/api/modelos?etapa=retorno");
    const legados = lista.filter(m => !m.contexto_retorno);
    temRetornoContextual = lista.some(m => m.contexto_retorno);
    const porDia = legados.filter(m => m.dias_retorno != null);
    temRetornoPorDia = porDia.length > 0;
    $("aFuSeq").replaceChildren(
      lista.length ? `${plural(lista.length, "follow-up pronto", "follow-ups prontos")} na Biblioteca. ` : "Nenhum follow-up na Biblioteca ainda. ",
      el("button", {type:"button", className:"link", textContent: lista.length ? "Editar" : "Criar", onclick: () => irPara("biblioteca")}));
    // só para quem já usa follow-up sem dia marcado
    $("aFuPadrao").hidden = cfgProsp.auto_followup_modelo_id == null && legados.length === porDia.length;
    $("aFuModelo").replaceChildren(
      el("option", {value:"", textContent:"Nenhum"}),
      ...legados.map(m => el("option", {value:String(m.id), textContent: m.dias_retorno != null ? `${m.nome} (${m.dias_retorno}d)` : m.nome})),
    );
    $("aFuModelo").value = String(cfgProsp.auto_followup_modelo_id ?? "");
  } catch { /* mantém opções atuais */ }
}

function mostrarCfgAuto() {
  if (![...$("aDias").options].some(o => o.value === cfgProsp.auto_dias))
    $("aDias").append(el("option", {value:cfgProsp.auto_dias, textContent:cfgProsp.auto_dias}));
  $("aDias").value = cfgProsp.auto_dias; $("aLimite").value = cfgProsp.auto_limite_diario;
  $("aJanelas").value = cfgProsp.auto_janelas; $("aMin").value = cfgProsp.auto_intervalo_min; $("aMax").value = cfgProsp.auto_intervalo_max;
  $("aPausar").checked = !!cfgProsp.pausar_ao_desconectar;
  $("aIa").value = cfgProsp.ia_conversa ? (cfgProsp.ia_sozinha ? "sozinha" : "conversa") : cfgProsp.ia_classificar_respostas ? "classificar" : "nada";
  $("aIaAte").value = cfgProsp.ia_ate;
  $("aFuAtivo").checked = !!cfgProsp.auto_followup_ativo;
  $("aFuSemInt").checked = cfgProsp.auto_followup_sem_interesse !== false;
  $("aFuSemIntMin").value = cfgProsp.auto_followup_sem_interesse_min_dias ?? 30;
  $("aFuSemIntMin").disabled = !$("aFuSemInt").checked;
  $("aFuMax").value = cfgProsp.auto_followup_max_toques ?? 2;
  $("aFuDias").value = cfgProsp.auto_followup_dias ?? 3;
  $("aFuModelo").value = cfgProsp.auto_followup_modelo_id != null ? String(cfgProsp.auto_followup_modelo_id) : "";
}
$("aDias").onchange = () => guardarCfg({auto_dias:$("aDias").value});
$("aLimite").onchange = () => guardarCfg({auto_limite_diario:Number($("aLimite").value)});
$("aJanelas").onchange = () => guardarCfg({auto_janelas:$("aJanelas").value.replace(/\s+/g, "")});
$("aMin").onchange = $("aMax").onchange = () => guardarCfg({auto_intervalo_min:Number($("aMin").value), auto_intervalo_max:Number($("aMax").value)});
$("aPausar").onchange = () => guardarCfg({pausar_ao_desconectar:$("aPausar").checked});
$("aIa").onchange = () => guardarCfg({ia_classificar_respostas:$("aIa").value !== "nada", ia_conversa:["conversa", "sozinha"].includes($("aIa").value), ia_sozinha:$("aIa").value === "sozinha"});
$("aIaAte").onchange = () => $("aIaAte").value ? guardarCfg({ia_ate:$("aIaAte").value}) : mostrarCfg();
$("aFuAtivo").onchange = () => {
  const modelo = $("aFuModelo").value ? Number($("aFuModelo").value) : null;
  if ($("aFuAtivo").checked && !temRetornoPorDia && !temRetornoContextual && !modelo) {
    aviso("Crie um modelo de follow-up na Biblioteca antes de ligar.", {erro:true});
    $("aFuAtivo").checked = false;
    return;
  }
  guardarCfg({auto_followup_ativo:$("aFuAtivo").checked, auto_followup_modelo_id:modelo});
};
$("aFuSemInt").onchange = () => guardarCfg({auto_followup_sem_interesse:$("aFuSemInt").checked});
$("aFuSemIntMin").onchange = () => guardarCfg({auto_followup_sem_interesse_min_dias:Math.trunc(Number($("aFuSemIntMin").value))});
$("aFuModelo").onchange = () => {
  const modelo = $("aFuModelo").value ? Number($("aFuModelo").value) : null;
  const dados = {auto_followup_modelo_id:modelo};
  if (modelo === null && !temRetornoPorDia && !temRetornoContextual && cfgProsp.auto_followup_ativo) dados.auto_followup_ativo = false;
  guardarCfg(dados);
};
$("aFuMax").onchange = () => guardarCfg({auto_followup_max_toques:Number($("aFuMax").value)});
$("aFuDias").onchange = () => guardarCfg({auto_followup_dias:Number($("aFuDias").value)});

function mostrarCfg() {
  $("cfgLimite").value = cfgProsp.limite_global;
  $("cfgAbrir").value = cfgProsp.abrir_em;
  $("cfgMinNota").value = cfgProsp.min_nota ?? 4.5;
  $("cfgMinAval").value = cfgProsp.min_avaliacoes ?? 50;
  window.setAbrirEmZap?.(cfgProsp.abrir_em);
  window.setMinimos?.(cfgProsp.min_nota ?? 4.5, cfgProsp.min_avaliacoes ?? 50);
  if (cfgProsp.cadencia_followup) {
    $("cfgCadencia").value = cfgProsp.cadencia_followup;
    window.atualizarCadenciaLocal?.(cfgProsp.cadencia_followup);
  }
  if ("auto_limite_diario" in cfgProsp) mostrarCfgAuto();
}
async function guardarCfg(dados) {
  if (await salvarConfig(dados)) {
    Object.assign(cfgProsp, dados);
    if ("abrir_em" in dados) window.setAbrirEmZap?.(dados.abrir_em);
    if ("min_nota" in dados || "min_avaliacoes" in dados)
      window.setMinimos?.(cfgProsp.min_nota ?? 4.5, cfgProsp.min_avaliacoes ?? 50);
    if ("cadencia_followup" in dados) window.atualizarCadenciaLocal?.(dados.cadencia_followup);
    mostrarCfg();
    aviso("Configuração salva.");
  } else {
    mostrarCfg();
  }
}
$("cfgMinNota").onchange = () => guardarCfg({min_nota:Number($("cfgMinNota").value)});
$("cfgMinAval").onchange = () => guardarCfg({min_avaliacoes:Math.trunc(Number($("cfgMinAval").value))});
$("cfgCadencia").onchange = () => guardarCfg({cadencia_followup:$("cfgCadencia").value.replace(/\s+/g, "")});
$("cfgLimite").onchange = () => {
  const n = Number($("cfgLimite").value);
  if (!Number.isInteger(n) || n < 1 || n > 500) { aviso("O limite por dia vai de 1 a 500.", {erro:true}); mostrarCfg(); return; }
  guardarCfg({limite_global:n});
};
$("cfgAbrir").onchange = () => guardarCfg({abrir_em:$("cfgAbrir").value});
window.aoAbrirTela = v => {
  if (v !== "prospeccao") clearTimeout(relogioChip);
  if (v === "prospeccao") carregarCampanhas();
  else if (v === "biblioteca") { carregarBiblioteca(); carregarResumo(); }
  else if (v === "vendas") window.aoAbrirVendas?.();
  else if (v === "config") {
    api("/api/config").then(c => { cfgProsp = c; mostrarCfg(); return carregarModelosFollowupAuto(); }).catch(() => {});
  }
};
