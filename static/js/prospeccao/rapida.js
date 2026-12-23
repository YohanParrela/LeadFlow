/* LeadFlow: Prospecção rápida (envio manual um-a-um com atalhos de teclado). */

// estados: carregando | pronto | pular | aguardando | fim
const R = {
  camp: null, item: null, lead: null, texto: "", faltando: [], chave: null,
  estado: "", ocupado: false, enviados: 0, pulados: 0, hoje: 0, limite: 0, falhou: null, detalhes: false,
};

function diasTrabalho(texto) {
  const dias = new Set();
  for (const parte of String(texto).split(",")) {
    const [a, b = a] = parte.split("-").map(Number);
    for (let d = a; d <= b; d++) dias.add(d % 7);  // 1 = segunda ... 7 = domingo; getDay() usa 0 para domingo
  }
  return dias;
}

function avisoHorario() {
  const agora = new Date(), hm = agora.toTimeString().slice(0, 5);
  const janelas = cfgProsp.auto_janelas.split(",").map(j => j.split("-"));
  const fora = !diasTrabalho(cfgProsp.auto_dias).has(agora.getDay()) || !janelas.some(([ini, fim]) => hm >= ini && hm < fim);
  const dias = {"1-5":"de segunda a sexta", "1-6":"de segunda a sábado", "1-7":"todos os dias"}[cfgProsp.auto_dias] || "nos dias configurados";
  $("rHorario").textContent = `Fora do horário de envio (${dias}, ${janelas.map(j => j.join(" às ")).join(" e ")}). Você pode enviar, mas a mensagem pode chegar numa hora ruim.`;
  $("rHorario").hidden = !fora;
}

function estadoRapida(nome) {
  R.estado = nome;
  $("rCarregando").hidden = nome !== "carregando";
  $("rTrabalho").hidden = !["pronto", "pular", "aguardando"].includes(nome);
  $("rTeclas").hidden = nome !== "pronto";
  $("rPular").hidden = nome !== "pular";
  $("rConf").hidden = nome !== "aguardando";
  $("rFim").hidden = nome !== "fim";
  $("rTextoRot").textContent = nome === "aguardando" ? "Texto enviado (ajuste se mudou algo no WhatsApp)" : `Mensagem (modelo "${R.camp?.modelo || ""}")`;
  if (nome === "pronto") $("rCorpo").focus();
  if (nome === "pular") $("rMotivos").querySelector("button").focus();
  if (nome === "aguardando") $("rSim").focus();
  if (nome === "fim") $("rFimFechar").focus();
}

async function abrirRapida(c) {
  Object.assign(R, {camp:c, enviados:0, pulados:0, hoje:c.hoje, limite:c.limite_diario, falhou:null, chave:null});
  $("rCamp").textContent = c.nome;
  $("rCont").textContent = "";
  $("rAtalhos").hidden = true;
  try { cfgProsp = await api("/api/config"); window.setAbrirEmZap?.(cfgProsp.abrir_em); } catch { /* mantém última config */ }
  avisoHorario();
  estadoRapida("carregando");
  $("rDlg").showModal();
  carregarProximo();
}

async function carregarProximo() {
  estadoRapida("carregando");
  let d;
  try { d = await api(`/api/campanhas/${R.camp.id}/proximo`); }
  catch (e) { fim("erro", e.message); return; }
  if (d.fim) { fim(d.motivo); return; }
  if (R.falhou === d.item.id && d.item.estado !== "aberto") {
    fim("erro", "Este lead não pode ser aberto agora e a fila não conseguiu passar para o próximo. Feche e confira a campanha.");
    return;
  }
  Object.assign(R, {item:d.item, lead:d.lead, texto:d.texto, faltando:d.faltando, chave:d.item.chave || null, hoje:d.hoje, limite:d.limite});
  $("rCont").textContent = `Hoje ${d.hoje} de ${d.limite} · ${plural(d.restantes, "lead", "leads")} na fila`;
  mostrarLead(d.lead);
  $("rTexto").value = d.texto;
  avisosTexto();
  if (d.item.estado !== "aberto") { estadoRapida("pronto"); return; }
  $("rTexto").value = localStorage.getItem(chaveTexto(d.item.id)) || d.texto;
  if (!R.chave) {
    try { R.chave = (await api(`/api/fila/${d.item.id}/abrir`, {texto:d.texto})).chave; }
    catch (e) { R.falhou = d.item.id; aviso(e.message + " Pule este lead (P) para seguir.", {erro:true}); estadoRapida("pronto"); return; }
  }
  $("rConfTitulo").textContent = `Você enviou a mensagem para ${d.lead.nome}?`;
  $("rConfSub").textContent = "Você abriu o WhatsApp para este lead e não confirmou. Só conta como enviada se você confirmar aqui.";
  estadoRapida("aguardando");
}

function mostrarLead(l) {
  const frio = l.contato === "concedida" ? "pediu contato" : "contato frio";
  const links = [];
  if (l.maps_url) links.push(el("a", {href:l.maps_url, target:"_blank", rel:"noopener", textContent:"Google Maps"}));
  if (/^https?:\/\//i.test(l.site_atual || "")) links.push(el("a", {href:l.site_atual, target:"_blank", rel:"noopener",
    textContent: l.tipo === "site_ruim" ? "Site atual" : "Rede social"}));
  const det = el("dl", {className:"dados", id:"rDetalhes", hidden:!R.detalhes},
    el("dt", {textContent:"Endereço"}), el("dd", {textContent:l.endereco || "—"}),
    el("dt", {textContent:"Observação"}), el("dd", {textContent:l.observacao || "—"}),
    links.length && el("dt", {textContent:"Links"}), links.length && el("dd", {className:"links"}, ...links));
  $("rDetBtn").setAttribute("aria-expanded", R.detalhes);
  $("rLead").replaceChildren(avatar(l), el("div", {},
    el("h2", {textContent:l.nome}),
    el("div", {className:"r-linha"}, estrelas(l), l.tipo && selo(l.tipo),
      el("span", {className:"prio " + nivel(l.prioridade), title:"Prioridade de 0 a 100", style:`--p:${l.prioridade}%`}, String(l.prioridade), el("i", {ariaHidden:"true"}))),
    el("div", {className:"r-linha sub"}, `${cap(l.segmento)} · ${l.cidade}, ${l.uf} · ${l.telefone || ""}`,
      el("span", {className:"frio", title:"Ainda não houve conversa com este número", textContent:frio})),
    l.problemas && el("span", {className:"probs", textContent:"Problemas no site: " + l.problemas}),
    det));
}

const chaveTexto = id => "textoAberto:" + id;
const esquecerTexto = () => localStorage.removeItem(chaveTexto(R.item.id));

const precisaEditar = () => R.faltando.length > 0 && $("rTexto").value === R.texto;
function avisosTexto() {
  const nome = R.lead?.nome || "";
  $("rFalta").textContent = `Este lead não tem ${chaves(R.faltando)}: o espaço ficou vazio no texto. Edite a mensagem (Ctrl+Enter) antes de abrir.`;
  $("rFalta").hidden = !precisaEditar();
  const longo = R.texto.includes(nome) && (nome.length > 40 || /\s[|–—-]\s/.test(nome));
  $("rNomeLongo").textContent = `O nome no Google é comprido ("${nome}"). Confira se ele fica natural na mensagem.`;
  $("rNomeLongo").hidden = !longo;
  $("rAbrir").disabled = precisaEditar();
}
$("rTexto").oninput = avisosTexto;

async function abrirItem() {
  if (R.ocupado || R.estado !== "pronto") return;
  const texto = $("rTexto").value.trim();
  if (!texto) { aviso("A mensagem está vazia.", {erro:true}); $("rTexto").focus(); return; }
  if (precisaEditar()) { aviso("Preencha o que faltou no texto antes de abrir.", {erro:true}); $("rTexto").focus(); return; }
  R.ocupado = true;
  try {
    R.chave = (await api(`/api/fila/${R.item.id}/abrir`, {texto})).chave;
  } catch (e) {
    R.ocupado = false;
    if (["limite", "pausada", "encerrada"].includes(e.codigo)) { carregarProximo(); return; }
    aviso(e.message, {erro:true});
    if (BLOQUEIOS.includes(e.codigo)) { R.falhou = R.item.id; carregarProximo(); }
    return;
  }
  R.ocupado = false;
  localStorage.setItem(chaveTexto(R.item.id), texto);
  abrirWhatsApp(R.lead.whatsapp, texto);
  $("rConfTitulo").textContent = `Você enviou a mensagem para ${R.lead.nome}?`;
  $("rConfSub").textContent = "Envie no WhatsApp e volte aqui. Abrir a conversa não conta: só conta se você confirmar.";
  estadoRapida("aguardando");
}

async function confirmarItem() {
  if (R.ocupado || R.estado !== "aguardando") return;
  const texto = $("rTexto").value.trim();
  if (!texto) { aviso("Escreva o texto que você enviou.", {erro:true}); $("rTexto").focus(); return; }
  R.ocupado = true; $("rSim").disabled = true;
  let d;
  try { d = await api(`/api/fila/${R.item.id}/confirmar`, {chave:R.chave, texto}); }
  catch (e) { aviso(e.message, {erro:true}); return; }
  finally { R.ocupado = false; $("rSim").disabled = false; }
  const chave = R.chave, nome = R.lead.nome;
  R.enviados++; R.hoje++; R.chave = null; esquecerTexto();
  const desfazer = {rotulo:"Desfazer", fn: async () => {
    const x = await desfazerEnvio(chave);
    if (!x) return;
    R.enviados--; R.hoje--;
    avisoDesfeito(nome, x);
    if (["pronto", "fim"].includes(R.estado)) carregarProximo();
  }};
  if (d.aviso === "descadastrado") aviso(`Envio registrado, mas ${nome} pediu para não receber mais mensagens.`, {erro:true, acao:desfazer});
  else aviso(`Envio para ${nome} registrado. Retorno em ${dataBr(d.proximo_contato)}.`, {acao:desfazer, segundos:10});
  carregarProximo();
}

async function desistirItem() {
  if (R.ocupado || R.estado !== "aguardando") return;
  R.ocupado = true;
  try { await api(`/api/fila/${R.item.id}/desistir`, {}); }
  catch (e) { aviso(e.message, {erro:true}); return; }
  finally { R.ocupado = false; }
  R.chave = null; R.item.estado = "pendente"; esquecerTexto();
  aviso("Nada foi registrado. O lead continua na fila.");
  estadoRapida("pronto");
}

async function jaFalei() {
  if (R.ocupado || !["pular", "pronto"].includes(R.estado)) return;
  R.ocupado = true;
  try {
    if (R.chave || R.item.estado === "aberto") await api(`/api/fila/${R.item.id}/desistir`, {});
    await api(`/api/leads/${encodeURIComponent(R.lead.place_id)}`, {status:"contatado"});
  } catch (e) { aviso(e.message, {erro:true}); estadoRapida("pronto"); return; }
  finally { R.ocupado = false; }
  R.pulados++; R.chave = null; esquecerTexto();
  aviso(`${R.lead.nome} saiu da fila e ficou como Contatado. Não entra em outras campanhas.`);
  carregarProximo();
}

async function pularItem(motivo) {
  if (motivo === "ja_falei") return jaFalei();
  if (R.ocupado || !["pular", "pronto"].includes(R.estado)) return;
  R.ocupado = true;
  try { await api(`/api/fila/${R.item.id}/pular`, {motivo}); }
  catch (e) { aviso(e.message, {erro:true}); estadoRapida("pronto"); return; }
  finally { R.ocupado = false; }
  R.pulados++; R.chave = null; esquecerTexto();
  const rotulo = PULAR.find(([m]) => m === motivo)[1].toLowerCase();
  aviso(motivo === "depois" ? `${R.lead.nome} foi para o fim da fila.` : `${R.lead.nome} saiu da fila (${rotulo}).`);
  carregarProximo();
}

const FIM = {
  limite:["Limite de hoje atingido", "Você chegou ao limite de primeiras mensagens de hoje. Amanhã a fila continua daqui."],
  vazia:["Fila vazia", "Todos os leads desta campanha já foram vistos. No cartão da campanha, Atualizar fila inclui leads novos que passaram a se encaixar."],
  pausada:["Campanha pausada", "Retome a campanha na tela de Prospecção para continuar."],
  encerrada:["Campanha encerrada", "Esta campanha não recebe mais envios."],
  erro:["Não foi possível continuar", ""],
};
function fim(motivo, texto = "") {
  const [titulo, explicacao] = FIM[motivo] || FIM.vazia;
  $("rFimTitulo").textContent = titulo;
  $("rFimTexto").textContent = texto || explicacao;
  $("rFimResumo").textContent = `Nesta sessão: ${plural(R.enviados, "mensagem enviada", "mensagens enviadas")} e ${plural(R.pulados, "lead pulado", "leads pulados")}. ` +
    `Hoje nesta campanha: ${R.hoje} de ${R.limite}.`;
  $("rCont").textContent = `Hoje ${R.hoje} de ${R.limite}`;
  estadoRapida("fim");
}

PULAR.forEach(([motivo, rotulo], i) => $("rMotivos").append(
  el("button", {className:"btn", type:"button", onclick: () => pularItem(motivo)}, el("kbd", {textContent:i + 1}), " " + rotulo)));
$("rMotivos").append(el("button", {className:"btn", type:"button", style:"margin-left:auto", onclick: () => estadoRapida("pronto")},
  "Voltar ", el("kbd", {textContent:"Esc"})));

const editarTexto = () => { const t = $("rTexto"); t.focus(); t.setSelectionRange(t.value.length, t.value.length); };
function alternarDetalhes() {
  R.detalhes = !R.detalhes;
  $("rDetalhes").hidden = !R.detalhes;
  $("rDetBtn").setAttribute("aria-expanded", R.detalhes);
}
const abrirExemplo = () => window.open("/exemplo/" + encodeURIComponent(R.lead.place_id), "_blank", "noopener");
const alternarAjuda = () => { $("rAtalhos").hidden = !$("rAtalhos").hidden; };

$("rAbrir").onclick = abrirItem;
$("rPularBtn").onclick = () => estadoRapida("pular");
$("rEditar").onclick = editarTexto;
$("rExemplo").onclick = abrirExemplo;
$("rDetBtn").onclick = alternarDetalhes;
$("rAjudaBtn").onclick = alternarAjuda;
$("rSim").onclick = confirmarItem;
$("rNao").onclick = desistirItem;
$("rReabrir").onclick = () => abrirWhatsApp(R.lead.whatsapp, $("rTexto").value.trim());
$("rFimFechar").onclick = () => $("rDlg").close();

$("rDlg").addEventListener("cancel", ev => ev.preventDefault());
$("rDlg").addEventListener("keydown", ev => {
  const campo = ev.target.matches("textarea, input, select");
  if (ev.key === "Escape") {
    ev.preventDefault();
    if (!$("rAtalhos").hidden) return alternarAjuda();
    if (campo) return $("rCorpo").focus();
    if (R.estado === "aguardando") return desistirItem();
    if (R.estado === "pular") return estadoRapida("pronto");
    return $("rDlg").close();
  }
  if (ev.key === "Enter" && ev.ctrlKey) {
    ev.preventDefault();
    if (R.estado === "aguardando") return confirmarItem();
    if (R.estado === "pronto") return campo ? abrirItem() : editarTexto();
    return;
  }
  if (campo || ev.ctrlKey || ev.altKey || ev.metaKey) return;
  if (ev.key === "Enter" && ev.target.matches("button, a")) return;
  const k = ev.key.toLowerCase();
  if (k === "?" || ev.shiftKey && ["Slash", "IntlRo"].includes(ev.code)) { ev.preventDefault(); return alternarAjuda(); }
  if (ev.key === "Enter") {
    ev.preventDefault();
    if (R.estado === "pronto") return abrirItem();
    if (R.estado === "aguardando") return confirmarItem();
    if (R.estado === "fim") return $("rDlg").close();
    return;
  }
  if (R.estado === "pular" && PULAR[Number(k) - 1]) { ev.preventDefault(); return pularItem(PULAR[Number(k) - 1][0]); }
  if (R.estado !== "pronto") return;
  const acoes = {p: () => estadoRapida("pular"), e: abrirExemplo, d: alternarDetalhes};
  if (acoes[k]) { ev.preventDefault(); acoes[k](); }
});
$("rDlg").addEventListener("close", () => {
  if (R.estado === "aguardando")
    aviso(`${R.lead.nome} ficou aguardando confirmação. Na próxima vez, a fila pergunta por ele primeiro.`);
  R.estado = "";
  if (tela === "prospeccao") carregarCampanhas();
});
