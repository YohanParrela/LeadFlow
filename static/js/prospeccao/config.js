/* LeadFlow: cartões de Configurações (Prospecção + Envio automático/Follow-up) e roteador aoAbrirTela. */

const cartaoCfg = el("div", {className:"cartao"});
cartaoCfg.innerHTML = `
  <h2>Prospecção</h2>
  <span class="sub">Vale para todas as campanhas e para os envios fora delas.</span>
  <div class="cfg-grade">
    <div><label for="cfgLimite">Limite de primeiras mensagens por dia</label><input id="cfgLimite" type="number" min="1" max="500"></div>
    <div><label for="cfgAbrir">Abrir as conversas no</label>
      <select id="cfgAbrir"><option value="desktop">WhatsApp do computador</option><option value="web">WhatsApp Web</option></select></div>
    <div><label for="cfgDias">Dias de trabalho</label>
      <select id="cfgDias"><option value="1-5">Segunda a sexta</option><option value="1-6">Segunda a sábado</option><option value="1-7">Todos os dias</option></select></div>
    <div><label for="cfgIni">Horário comercial</label>
      <div class="horas"><input id="cfgIni" type="time" aria-label="Início do horário comercial"> às <input id="cfgFim" type="time" aria-label="Fim do horário comercial"></div></div>
    <div><label for="cfgMinNota">Nota mínima (acima de)</label>
      <input id="cfgMinNota" type="number" min="0" max="5" step="0.1" placeholder="4.5">
      <span class="sub">Ex.: <b>4,5</b> aborda só empresas acima de 4,5★ (0 = sem mínimo).</span></div>
    <div><label for="cfgMinAval">Mínimo de avaliações</label>
      <input id="cfgMinAval" type="number" min="0" max="100000" placeholder="50">
      <span class="sub">O disparo automático pula empresas abaixo desses mínimos.</span></div>
    <div style="grid-column:1/-1"><label for="cfgCadencia">Cadência padrão de follow-up (usada quando não houver modelos por dia)</label>
      <input id="cfgCadencia" placeholder="3,7,15,30">
      <span class="sub">Quando você configura retornos por dia na Biblioteca (3d, 5d, 7d, 15d, 30d), as datas são contadas automaticamente a partir da 1ª mensagem.</span></div>
  </div>
  <p class="sub">Fora do horário, a Prospecção rápida avisa, mas não impede o envio.</p>`;
$("telaConfig").querySelector(".cartao").before(cartaoCfg);

const cartaoAuto = el("div", {className:"cartao"});
cartaoAuto.innerHTML = `
  <h2>Envio automático (chip)</h2>
  <span class="sub">Vale para todas as campanhas automáticas, somadas. O limite geral de cima também conta.</span>
  <div class="cfg-grade">
    <div><label for="aDias">Dias de envio</label>
      <select id="aDias"><option value="1-5">Segunda a sexta</option><option value="1-6">Segunda a sábado</option><option value="1-7">Todos os dias</option></select></div>
    <div><label for="aLimite">Mensagens por dia pelo chip</label><input id="aLimite" type="number" min="1" max="500"></div>
    <div><label for="aJanelas">Horários de envio</label><input id="aJanelas" placeholder="09:00-12:00,14:00-17:00" aria-describedby="aJanelasSub">
      <span class="sub" id="aJanelasSub">Um ou mais períodos, separados por vírgula.</span></div>
    <div><label for="aMin">Intervalo entre envios (minutos)</label>
      <div class="horas"><input id="aMin" type="number" min="1" max="120" aria-label="Intervalo mínimo em minutos"> a <input id="aMax" type="number" min="1" max="120" aria-label="Intervalo máximo em minutos"></div></div>
  </div>
  <label class="marcar"><input type="checkbox" id="aPausar"> Pausar as campanhas automáticas se o chip desconectar</label>
  <label class="marcar"><input type="checkbox" id="aIaClassificar"> Usar a IA para ler as respostas e marcar o lead como <b>Interessado</b> ou <b>Sem interesse</b> (precisa da chave RIVER_API_KEY)</label>
  <hr style="border:0;border-top:1px solid var(--linha);margin:18px 0 14px">
  <h3 style="margin:0 0 4px;font-size:15.5px;font-weight:700">Follow-up automático</h3>
  <p class="sub" style="margin:0 0 10px">Quando existe modelo para a situação (primeira mensagem, áudio, prévia ou proposta), usa os prazos desses modelos (ex.: <b>3, 7 e 15 dias sem resposta</b>). Sem modelo para a situação, segue os retornos por dia ou o modelo padrão. Veja quem vai receber e quando na tela <b>Hoje</b>.</p>
  <div id="aFuSeq" class="sub" style="margin:0 0 10px"></div>
  <label class="marcar"><input type="checkbox" id="aFuAtivo"> Ligar follow-up automático pelo chip</label>
  <div class="marcar" style="margin-top:6px;flex-wrap:wrap"><label style="display:inline-flex;align-items:center;gap:6px;margin:0;cursor:pointer"><input type="checkbox" id="aFuSemInt"> Enviar também para leads <b>Sem interesse</b></label> a partir de <input id="aFuSemIntMin" type="number" min="0" max="365" aria-label="Dias mínimos para leads sem interesse" style="width:66px;padding:3px 6px"> dias (pula descadastrados e "Sem retorno")</div>
  <div class="cfg-grade" style="margin-top:6px">
    <div style="grid-column:1/-1"><label for="aFuModelo">Modelo padrão (opcional — só usado se não houver retornos por dia)</label>
      <select id="aFuModelo"><option value="">Usar os retornos por dia da Biblioteca</option></select></div>
    <div><label for="aFuMax">Máximo de mensagens (só modo padrão)</label><input id="aFuMax" type="number" min="2" max="10"></div>
    <div><label for="aFuDias">Esperar no mínimo em dias (só modo padrão)</label><input id="aFuDias" type="number" min="1" max="90"></div>
  </div>
  <p class="sub" style="margin-top:14px">Comece com poucas mensagens por dia e aumente aos poucos: o chip pode ser bloqueado. Envio via <b>Evolution API</b>.</p>`;
cartaoCfg.after(cartaoAuto);

let temRetornoPorDia = false, temRetornoContextual = false;
async function carregarModelosFollowupAuto() {
  try {
    const lista = await api("/api/modelos?etapa=retorno");
    const legados = lista.filter(m => !m.contexto_retorno);
    temRetornoContextual = lista.some(m => m.contexto_retorno);
    const porDia = legados.filter(m => m.dias_retorno != null).sort((a, b) => a.dias_retorno - b.dias_retorno);
    temRetornoPorDia = porDia.length > 0;
    const diasUnicos = [...new Set(porDia.map(m => m.dias_retorno))];
    $("aFuSeq").replaceChildren(
      temRetornoContextual ? "Modelos por situação configurados. " : "",
      temRetornoPorDia
        ? `Sequência antiga: ${diasUnicos.map(d => `${d}d ✓`).join(" · ")} — `
        : "Nenhum retorno por dia configurado ainda — ",
      el("button", {type:"button", className:"link", textContent:"Editar modelos na Biblioteca", onclick: () => irPara("biblioteca")}),
    );
    const sel = $("aFuModelo");
    sel.replaceChildren(
      el("option", {value:"", textContent: temRetornoPorDia ? "Usar a sequência por dia da Biblioteca" : (legados.length ? "Escolha um modelo de retorno…" : "Nenhum modelo de retorno ativo (crie na Biblioteca)")}),
      ...legados.map(m => el("option", {value:String(m.id), textContent: m.dias_retorno != null ? `${m.nome} (${m.dias_retorno}d)` : m.nome})),
    );
    sel.value = cfgProsp.auto_followup_modelo_id != null ? String(cfgProsp.auto_followup_modelo_id) : "";
  } catch { /* mantém opções atuais */ }
}

function mostrarCfgAuto() {
  if (![...$("aDias").options].some(o => o.value === cfgProsp.auto_dias))
    $("aDias").append(el("option", {value:cfgProsp.auto_dias, textContent:cfgProsp.auto_dias}));
  $("aDias").value = cfgProsp.auto_dias; $("aLimite").value = cfgProsp.auto_limite_diario;
  $("aJanelas").value = cfgProsp.auto_janelas; $("aMin").value = cfgProsp.auto_intervalo_min; $("aMax").value = cfgProsp.auto_intervalo_max;
  $("aPausar").checked = !!cfgProsp.pausar_ao_desconectar;
  $("aIaClassificar").checked = !!cfgProsp.ia_classificar_respostas;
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
$("aIaClassificar").onchange = () => guardarCfg({ia_classificar_respostas:$("aIaClassificar").checked});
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
  if (![...$("cfgDias").options].some(o => o.value === cfgProsp.dias_uteis))
    $("cfgDias").append(el("option", {value:cfgProsp.dias_uteis, textContent:cfgProsp.dias_uteis}));
  $("cfgDias").value = cfgProsp.dias_uteis;
  $("cfgIni").value = cfgProsp.horario_inicio; $("cfgFim").value = cfgProsp.horario_fim;
  if ("auto_dias" in cfgProsp) mostrarCfgAuto();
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
$("cfgDias").onchange = () => guardarCfg({dias_uteis:$("cfgDias").value});
$("cfgIni").onchange = $("cfgFim").onchange = () => {
  if (!$("cfgIni").value || !$("cfgFim").value || $("cfgIni").value >= $("cfgFim").value) {
    aviso("O horário de início precisa vir antes do fim.", {erro:true}); mostrarCfg(); return;
  }
  guardarCfg({horario_inicio:$("cfgIni").value, horario_fim:$("cfgFim").value});
};

window.aoAbrirTela = v => {
  if (v !== "prospeccao") clearTimeout(relogioChip);
  if (v === "prospeccao") carregarCampanhas();
  else if (v === "biblioteca") carregarBiblioteca();
  else if (v === "vendas") window.aoAbrirVendas?.();
  else if (v === "config") {
    api("/api/config").then(c => { cfgProsp = c; mostrarCfg(); return carregarModelosFollowupAuto(); }).catch(() => {});
  }
};
