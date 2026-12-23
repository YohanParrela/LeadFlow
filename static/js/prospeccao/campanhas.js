/* LeadFlow: tela Campanhas, cartão do chip, envios incertos, revisão de sites e diálogo de campanha. */

let campEditada = null, previaPedido = 0, atrasoPrevia, modelosAbordagem = [], exemploCamp = null;
let temAutomatica = false, relogioChip = null;

const resumoSeg = s => Array.isArray(s) ? s.map(cap).join(", ") : (s ? cap(s) : "");
const resumoFiltros = f => [
  resumoSeg(f.segmento), f.cidade, f.uf, f.tipo && TIPOS[f.tipo],
  f.nota_alta && "nota > 4,5", f.min_avaliacoes && `${f.min_avaliacoes}+ avaliações`,
].filter(Boolean).join(" · ") || "Todos os leads novos";

async function atualizarBotaoRevisarSites() {
  try {
    const lista = await api("/api/sites/revisar");
    $("pRevisar").hidden = !lista.length;
    if (lista.length) $("pRevisar").textContent = `Revisar sites (${lista.length})`;
  } catch { /* mantém escondido */ }
}

async function carregarCampanhas() {
  let campanhas;
  try {
    campanhas = await api("/api/campanhas");
  } catch (e) {
    $("pLista").replaceChildren(el("p", {className:"vazio-p erro", textContent:e.message}));
    return;
  }
  atualizarBotaoRevisarSites();
  if (!campanhas.length) {
    $("pLista").replaceChildren(el("div", {className:"vazio-p"}, ico("alvo"),
      el("p", {textContent:"Nenhuma campanha ainda. Uma campanha junta os leads novos de um segmento e cidade com a sua mensagem de abordagem, para você enviar um por vez, só no teclado."}),
      el("button", {className:"btn primario", type:"button", textContent:"Criar a primeira campanha", onclick: () => abrirCampanha()})));
    carregarChip(!!cfgProsp.auto_followup_ativo);
    return;
  }
  $("pLista").replaceChildren(...campanhas.map(cartaoCampanha));
  carregarChip(campanhas.some(c => c.modo === "automatico") || !!cfgProsp.auto_followup_ativo);
}

// cartão do chip (envio automático) e resolução de incertos
const hora = t => t ? t.slice(11, 16) : "";
const quandoChip = t => !t ? "" : t.slice(0, 10) === new Date().toLocaleDateString("sv") ? `às ${hora(t)}` : `em ${dataBr(t.slice(0, 10))} às ${hora(t)}`;

async function carregarChip(mostrar = temAutomatica) {
  temAutomatica = mostrar;
  clearTimeout(relogioChip);
  if (!mostrar) { $("pChip").hidden = true; return; }
  let a;
  try { a = await api("/api/automacao"); }
  catch (e) { $("pChip").hidden = false; $("pChip").replaceChildren(el("p", {className:"erro", textContent:e.message})); return; }
  finally { if (tela === "prospeccao") relogioChip = setTimeout(() => carregarChip(), 30000); }
  const [rotulo, nivelC] = CONEXAO[a.conexao] || CONEXAO.close;
  const proximo = a.conexao !== "open" ? "Sem envios até o chip conectar." :
    !a.dentro_da_janela ? "Fora do horário de envio." :
    a.hoje >= a.limite ? "Limite de hoje atingido." :
    a.proximo_envio_em && a.proximo_envio_em > new Date().toLocaleString("sv") ? `Próximo envio a partir das ${hora(a.proximo_envio_em)}.` : "Pronto para o próximo envio.";
  $("pChip").hidden = false;
  $("pChip").replaceChildren(
    el("div", {className:"chip-linha"},
      el("span", {className:"chip-estado " + nivelC, textContent:rotulo}),
      a.conexao_em && el("span", {className:"sub", textContent:`desde ${quandoChip(a.conexao_em)}`}),
      el("span", {className:"chip-num"}, el("b", {textContent:`${a.hoje} de ${a.limite}`}), " enviadas hoje pelo chip"),
      el("span", {className:"sub", textContent:proximo})),
    a.incertos.length ? el("div", {className:"incertos"},
      el("h3", {textContent:"Não sei se saiu"}),
      el("p", {className:"sub", textContent:"O envio começou e não teve confirmação. Confira no WhatsApp do chip se a mensagem está lá. O LeadFlow nunca reenvia sozinho."}),
      el("ul", {}, ...a.incertos.map(i => el("li", {},
        el("div", {}, el("b", {textContent:i.empresa}),
          el("span", {className:"sub", textContent:` ${i.telefone} · ${i.campanha} · ${quandoChip(i.aberto_em)}`}),
          el("p", {className:"texto-m", textContent:i.texto || ""})),
        el("div", {className:"botoes"},
          el("button", {className:"btn primario", type:"button", textContent:"Saiu", ariaLabel:`A mensagem para ${i.empresa} saiu`, onclick: () => resolverIncerto(i, true)}),
          el("button", {className:"btn", type:"button", textContent:"Não saiu", ariaLabel:`A mensagem para ${i.empresa} não saiu`, onclick: () => resolverIncerto(i, false)})))))) : "");
}

async function resolverIncerto(i, saiu) {
  if (!saiu && !confirm(`Confirma que a mensagem para ${i.empresa} NÃO está no WhatsApp do chip? O lead volta para a fila e pode receber a mensagem depois.`)) return;
  try { await api(`/api/fila/${i.item_id}/incerto`, {saiu}); }
  catch (e) { aviso(e.message, {erro:true}); return; }
  aviso(saiu ? `Envio para ${i.empresa} registrado.` : `${i.empresa} voltou para a fila.`);
  carregarCampanhas();
}

function cartaoCampanha(c) {
  const f = c.funil, b = (texto, fn, primario = false) =>
    el("button", {className:"btn" + (primario ? " primario" : ""), type:"button", textContent:texto, onclick:fn});
  const principais = [], extras = [], auto = c.modo === "automatico";
  const editar = () => b("Editar", () => abrirCampanha(c)), encerrar = () => b("Encerrar", () => mudarEstado(c, "encerrada"));
  if (auto && c.estado === "ativa") {
    principais.push(b("Pausar", () => controlar(c, "pausar")), editar());
    extras.push(b("Atualizar fila", () => atualizarFila(c)), encerrar());
  } else if (auto && c.estado === "pausada") {
    principais.push(b("Iniciar", () => controlar(c, "iniciar"), true), editar());
    extras.push(encerrar());
  } else if (c.estado === "ativa") {
    const rotulo = !c.pendentes ? "Fila vazia" : c.hoje >= c.limite_diario ? "Limite de hoje atingido" : f.abordados ? "Continuar" : "Começar";
    const continuar = b(rotulo, () => abrirRapida(c), true);
    continuar.disabled = !c.pendentes;
    principais.push(continuar, editar());
    extras.push(b("Pausar", () => mudarEstado(c, "pausada")), b("Atualizar fila", () => atualizarFila(c)), encerrar());
  } else if (c.estado === "pausada") {
    principais.push(b("Retomar", () => mudarEstado(c, "ativa"), true), editar());
    extras.push(encerrar());
  } else if (c.pendentes) {
    principais.push(b("Responder o item aberto", () => abrirRapida(c), true));
  }
  if (auto && c.para_revisar > 0 && c.estado !== "encerrada") principais.push(b(`Revisar sites (${c.para_revisar})`, () => revisarSites(c)));
  if (f.abordados) extras.push(b("Ver enviados", () => verEnviados(c)));
  const excluir = b("Excluir", () => excluirCampanha(c));
  excluir.classList.add("perigo");
  extras.push(excluir);
  return el("article", {className:"cartao-p campanha" + (c.estado === "encerrada" ? " apagado" : "")},
    el("div", {className:"topo"}, el("h2", {textContent:c.nome}),
      el("div", {className:"selos"}, auto && el("span", {className:"selo auto", textContent:"Automática"}),
        el("span", {className:"selo " + c.estado, textContent:ESTADOS[c.estado]}))),
    auto && c.estado === "pausada" && c.pausa_motivo && el("p", {className:"alerta" + (c.pausa_motivo === "manual" ? "" : " forte"), textContent:PAUSAS[c.pausa_motivo] || "Pausada."}),
    el("div", {className:"meta"},
      el("span", {className:"sub", textContent:`Mensagem: ${c.modelo}` + (c.audio ? ` · Áudio: ${c.audio}` : "")}),
      el("span", {className:"sub", textContent:resumoFiltros(c.filtros)})),
    el("div", {className:"numeros"},
      el("div", {}, el("b", {}, String(c.hoje), el("small", {textContent:` de ${c.limite_diario}`})), el("span", {textContent:auto ? "enviadas hoje" : "primeiras mensagens hoje"})),
      el("div", {}, el("b", {textContent:c.pendentes}), el("span", {textContent:"na fila"})),
      auto && c.para_revisar > 0 && el("div", {}, el("b", {textContent:c.para_revisar}), el("span", {textContent:"para revisar"}))),
    el("ol", {className:"funil", ariaLabel:"Funil da campanha"},
      ...[["abordados", "abordados"], ["responderam", "respostas"], ["interessados", "interessados"], ["vendas", "vendas"]]
        .map(([k, t]) => el("li", {}, el("b", {textContent:f[k]}), el("span", {textContent:t})))),
    el("div", {className:"botoes"}, ...principais, menuMais(extras, `Mais ações da campanha ${c.nome}`)));
}

function menuMais(itens, rotulo) {
  const menu = el("details", {className:"mais"},
    el("summary", {className:"btn icone", ariaLabel:rotulo, title:"Mais ações"}, ico("mais")),
    el("div", {className:"mais-lista"}, ...itens));
  menu.addEventListener("click", e => { if (e.target.closest(".mais-lista button")) menu.open = false; });
  menu.addEventListener("keydown", e => { if (e.key === "Escape" && menu.open) { e.stopPropagation(); menu.open = false; menu.querySelector("summary").focus(); } });
  return menu;
}
document.addEventListener("click", e => {
  document.querySelectorAll("details.mais[open]").forEach(m => { if (!m.contains(e.target)) m.open = false; });
});

async function controlar(c, acao) {
  try { await api(`/api/campanhas/${c.id}/${acao}`, {}); }
  catch (e) { aviso(e.message, {erro:true}); return; }
  carregarCampanhas();
  if (acao === "pausar") aviso(`"${c.nome}" foi pausada.`, {acao:{rotulo:"Desfazer", fn: () => controlar(c, "iniciar")}});
  else aviso(`"${c.nome}" está ativa. Os envios saem sozinhos no horário configurado.`);
}

async function mudarEstado(c, estado) {
  if (estado === "encerrada" && !confirm(`Encerrar a campanha "${c.nome}"? Os leads que ainda não receberam mensagem saem da fila e ela não volta a ser ativada.`)) return;
  try { await api(`/api/campanhas/${c.id}`, {estado}); }
  catch (e) { aviso(e.message, {erro:true}); return; }
  carregarCampanhas();
  if (estado === "pausada") aviso(`"${c.nome}" foi pausada.`, {acao:{rotulo:"Desfazer", fn: () => mudarEstado(c, "ativa")}});
  else if (estado === "ativa") aviso(`"${c.nome}" está ativa de novo.`);
  else aviso(`"${c.nome}" foi encerrada.`);
}

async function excluirCampanha(c) {
  const envios = c.funil.abordados;
  if (!confirm(`Excluir a campanha "${c.nome}"? A fila dela é apagada e isso não pode ser desfeito.` +
    (envios ? `\n\n${plural(envios, "envio confirmado continua", "envios confirmados continuam")} no histórico dos leads e esses números seguem como já abordados. Se algum foi confirmado por engano, cancele e use "Ver enviados" antes.` : ""))) return;
  try { await api(`/api/campanhas/${c.id}/excluir`, {}); }
  catch (e) { aviso(e.message, {erro:true}); return; }
  aviso(`Campanha "${c.nome}" excluída.`);
  carregarCampanhas();
}

async function verEnviados(c) {
  let lista;
  try { lista = await api(`/api/campanhas/${c.id}/enviados`); }
  catch (e) { aviso(e.message, {erro:true}); return; }
  $("eTitulo").textContent = `Envios confirmados: ${c.nome}`;
  $("eLista").replaceChildren(...lista.map(m => el("li", {},
    el("div", {},
      el("b", {textContent:m.nome}),
      el("span", {className:"sub", textContent:`${dataBr(m.quando.slice(0, 10))} às ${m.quando.slice(11, 16)} · ${m.telefone || ""}`}),
      el("p", {className:"texto-m", textContent:m.texto})),
    el("button", {className:"btn", type:"button", textContent:"Não enviei", ariaLabel:`Não enviei para ${m.nome}`,
      onclick: async () => {
        if (!confirm(`Desfazer o envio para ${m.nome}? A mensagem deixa de contar, o limite de hoje ganha a vaga de volta e o lead volta para a fila.`)) return;
        const d = await desfazerEnvio(m.chave);
        if (!d) return;
        avisoDesfeito(m.nome, d);
        carregarCampanhas();
        verEnviados(c);
      }}))));
  if (!lista.length) $("eLista").append(el("li", {className:"sub", textContent:"Nenhum envio confirmado nesta campanha."}));
  if (!$("eDlg").open) $("eDlg").showModal();
}

function mostrarModalSites(titulo, lista) {
  $("sTitulo").textContent = titulo;
  $("sLista").replaceChildren(...lista.map(s => {
    const acoes = el("div", {className:"acoes"});
    const texto = el("textarea", {rows:3, maxLength:4000, value:s.mensagem_site, ariaLabel:`Mensagem falando do site de ${s.nome}`});
    const decidir = async (decisao, mensagem) => {
      try { await api(`/api/leads/${encodeURIComponent(s.place_id)}/site`, {decisao, mensagem}); }
      catch (e) { aviso(e.message, {erro:true}); return; }
      texto.disabled = !!decisao;
      mostrar(decisao, mensagem);
      if (tela === "prospeccao") carregarCampanhas();
      else if (tela === "hoje") window.carregarHoje?.();
    };
    const mostrar = (decisao, mensagem) => acoes.replaceChildren(...(decisao ? [
      el("span", {className:"decidido", textContent:decisao !== "mandar" ? "Não vai receber" : mensagem ? "Vai receber a mensagem sobre o site" : "Vai receber a mensagem normal"}),
      el("button", {className:"btn", type:"button", textContent:"Desfazer", ariaLabel:`Desfazer a decisão sobre ${s.nome}`, onclick: () => decidir("")}),
    ] : [
      el("button", {className:"btn", type:"button", textContent:"Não mandar", ariaLabel:`Não mandar para ${s.nome}`, onclick: () => decidir("nao_mandar")}),
      el("button", {className:"btn", type:"button", textContent:"Mandar normal", ariaLabel:`Mandar a mensagem normal para ${s.nome}`, onclick: () => decidir("mandar")}),
      el("button", {className:"btn primario", type:"button", textContent:"Mandar falando do site", ariaLabel:`Mandar a mensagem sobre o site para ${s.nome}`, onclick: () => decidir("mandar", texto.value)}),
    ]));
    mostrar("");
    return el("li", {},
      el("div", {},
        el("b", {}, s.nome, s.em_campanha && el("span", {className:"selo etapa", style:"margin-left:8px", textContent:"Na fila"})),
        el("span", {className:"sub", textContent:[s.segmento && cap(s.segmento), s.cidade, s.nota != null && `★${String(s.nota).replace(".", ",")} (${s.avaliacoes || 0})`].filter(Boolean).join(" · ")}),
        el("a", {className:"site", href:s.site_atual, target:"_blank", rel:"noopener noreferrer", textContent:s.site_atual.replace(/^https?:\/\/(www\.)?/, "").replace(/\/$/, "") + " ↗"}),
        s.problemas && el("span", {className:"sub", textContent:`Problemas: ${s.problemas}`})),
      texto, acoes);
  }));
  if (!lista.length) $("sLista").append(el("li", {className:"sub", textContent:"Nenhum site esperando revisão."}));
  if (!$("sDlg").open) $("sDlg").showModal();
}

async function revisarSites(c) {
  let lista;
  try { lista = await api(`/api/campanhas/${c.id}/revisar`); }
  catch (e) { aviso(e.message, {erro:true}); return; }
  mostrarModalSites(`Revisar sites: ${c.nome}`, lista);
}

window.revisarTodosSites = async function revisarTodosSites() {
  let lista;
  try { lista = await api("/api/sites/revisar"); }
  catch (e) { aviso(e.message, {erro:true}); return; }
  mostrarModalSites(`Revisar sites (${lista.length})`, lista);
};
$("pRevisar").onclick = () => window.revisarTodosSites();

async function atualizarFila(c) {
  try {
    const d = await api(`/api/campanhas/${c.id}/atualizar-fila`, {});
    aviso(d.adicionados ? `${plural(d.adicionados, "lead novo entrou", "leads novos entraram")} na fila de "${c.nome}".` : "Nenhum lead novo se encaixa nesta campanha.");
  } catch (e) { aviso(e.message, {erro:true}); return; }
  carregarCampanhas();
}

async function carregarModelosAbordagem(manter = null) {
  const [abordagens, pedidosAudio] = await Promise.all([
    api("/api/modelos?etapa=abordagem"),
    api("/api/modelos?etapa=pedido_audio"),
  ]);
  modelosAbordagem = [...abordagens, ...pedidosAudio];
  const opcoesM = modelosAbordagem.map(m => el("option", {
    value:m.id,
    textContent: m.etapa === "pedido_audio" ? `${m.nome} (Pedido de áudio)` : m.nome,
  }));
  if (campEditada) opcoesM.unshift(el("option", {value:"", textContent:`Manter a atual: ${campEditada.modelo}`}));
  $("cModelo").replaceChildren(...opcoesM);
  if (manter != null) $("cModelo").value = manter;
}

function atualizarPlayerCampanha() {
  const player = $("cAudioPlayer");
  const id = $("cAudio").value;
  const desabilitado = $("cAudio").selectedOptions[0]?.disabled;
  if (!id || desabilitado) {
    player.pause();
    player.removeAttribute("src");
    player.hidden = true;
    return;
  }
  const src = `/api/audios/${id}/arquivo`;
  if (player.getAttribute("src") !== src) {
    player.pause();
    player.src = src;
  }
  player.hidden = false;
}

async function abrirCampanha(c = null) {
  campEditada = c; exemploCamp = null;
  clearTimeout(atrasoPrevia);
  previaPedido++;
  let res, audios;
  try {
    [res, audios] = await Promise.all([
      api("/api/resumo"), api("/api/audios"), carregarModelosAbordagem(),
      exemploLead(), api("/api/config").then(x => cfgProsp = x),
    ]);
  } catch (e) { aviso(e.message, {erro:true}); return; }
  const opcoesAudio = audios.map(a => el("option", {value:a.id, textContent:a.nome}));
  if (c?.audio_id && !audios.some(a => a.id === c.audio_id))
    opcoesAudio.push(el("option", {value:c.audio_id, disabled:true, textContent:`${c.audio} (arquivado)`}));
  $("cAudio").replaceChildren(el("option", {value:"", textContent:"Sem áudio"}), ...opcoesAudio);
  $("cAudio").value = c?.audio_id ?? "";
  $("cAudioEstado").textContent = "";
  atualizarPlayerCampanha();
  $("cTitulo").textContent = c ? "Editar campanha" : "Nova campanha";
  $("cSalvar").textContent = c ? "Salvar" : "Criar campanha";
  $("cSalvar").disabled = false;
  $("cErro").textContent = ""; $("cConta").textContent = "";
  $("cNome").value = c?.nome || "";
  $("cModo").value = c?.modo || "manual";
  explicarModo();
  const f = c?.filtros || {};
  const segsSalvos = new Set(Array.isArray(f.segmento) ? f.segmento : (f.segmento ? [f.segmento] : []));
  const segMapa = {...(res.segmento || {})};
  for (const s of segsSalvos) if (!(s in segMapa)) segMapa[s] = 0;
  const segLista = Object.entries(segMapa).sort(([a], [b]) => a.localeCompare(b, "pt-BR"));
  $("cSegLista").replaceChildren(...(segLista.length ? segLista.map(([seg, qtd]) => {
    const chk = el("input", {type:"checkbox", value:seg, checked:segsSalvos.has(seg)});
    return el("label", {className:"seg-chip"}, chk, " ", cap(seg), qtd ? el("span", {textContent:String(qtd)}) : "");
  }) : [el("span", {className:"sub", textContent:"Nenhum segmento cadastrado ainda."})]));
  atualizarInfoSeg();
  opcoes($("cCid"), "Todas as cidades", res.cidade || {});
  $("cCid").value = f.cidade || ""; $("cTipo").value = f.tipo || "";
  $("cNota").checked = c ? !!f.nota_alta : (cfgProsp.min_nota ?? 4.5) > 0;
  $("cMinAval").value = c ? (f.min_avaliacoes || 0) : (cfgProsp.min_avaliacoes ?? 50);
  $("cQuem").disabled = !!c; $("cFixos").hidden = !c;
  $("cLimite").value = c ? c.limite_diario : Math.min(30, cfgProsp.limite_global);
  $("cLimiteSub").textContent = `Vale também o limite geral de ${cfgProsp.limite_global} por dia (Configurações), somando todas as campanhas e os envios fora delas.`;
  previaCampanha();
  $("cDlg").showModal();
  $("cNome").focus();
  if (!c) contarCampanha();
}

function explicarModo() {
  $("cModoSub").textContent = $("cModo").value === "automatico"
    ? "O chip conectado manda sozinho, nos dias, horários e intervalos das Configurações. Quem responder, você atende pelo celular do chip."
    : "Você abre cada conversa na Prospecção rápida, envia pelo seu WhatsApp e confirma.";
}
$("cModo").onchange = () => { explicarModo(); previaCampanha(); };

function segmentosMarcados() {
  return [...$("cSegLista").querySelectorAll("input[type=checkbox]:checked")].map(i => i.value);
}
function atualizarInfoSeg() {
  const n = segmentosMarcados().length;
  $("cSegInfo").textContent = n ? `(${plural(n, "selecionado", "selecionados")})` : "(todos)";
  $("cSegLimpar").hidden = !n;
}

function filtrosCampanha() {
  const f = {};
  const segs = segmentosMarcados();
  if (segs.length === 1) f.segmento = segs[0];
  else if (segs.length > 1) f.segmento = segs;
  if ($("cCid").value) f.cidade = $("cCid").value;
  if ($("cTipo").value) f.tipo = $("cTipo").value;
  if ($("cNota").checked) f.nota_alta = 1;
  const minAval = Number($("cMinAval").value);
  if (Number.isInteger(minAval) && minAval > 0) f.min_avaliacoes = minAval;
  return f;
}

async function contarCampanha() {
  const pedido = ++previaPedido;
  $("cConta").textContent = "Contando os leads…";
  try {
    const d = await api("/api/campanhas/previa", {filtros:filtrosCampanha()});
    if (pedido !== previaPedido) return;
    const fora = Object.entries(d.ficam_fora).filter(([, n]) => n);
    const soma = fora.reduce((t, [, n]) => t + n, 0);
    $("cConta").textContent = `${plural(d.entram, "lead entra", "leads entram")} na fila` + (!soma ? "." :
      `. ${plural(soma, "fica", "ficam")} de fora: ${fora.map(([k, n]) => `${n} ${FORA[k]?.[n === 1 ? 0 : 1] || k}`).join(", ")}.`);
    $("cSalvar").disabled = !d.entram;
    exemploCamp = d.exemplo_lead;
    previaCampanha();
  } catch (e) { if (pedido === previaPedido) $("cConta").textContent = e.message; }
}

function previaCampanha() {
  const l = exemploCamp || leadExemplo;
  const m = modelosAbordagem.find(x => $("cModelo").value ? String(x.id) === $("cModelo").value : x.nome === campEditada?.modelo);
  if (!m) {
    $("cPreviaRot").textContent = "Prévia";
    $("cPrevia").textContent = modelosAbordagem.length ? (campEditada ? "A mensagem atual continua." : "") :
      "Você ainda não tem mensagem de primeira abordagem. Crie uma em Nova mensagem.";
    return;
  }
  const vs = versoes(m.texto);
  $("cPreviaRot").textContent = l ? `Prévia com ${l.nome}` : "Prévia";
  $("cPrevia").textContent = preencher(vs[0] || "", l).pronto +
    (vs.length > 1 ? `\n\n(+ ${plural(vs.length - 1, "outra versão", "outras versões")}: cada envio sorteia uma)` : "");
}

const agendarPrevia = (ms = 200) => { clearTimeout(atrasoPrevia); atrasoPrevia = setTimeout(contarCampanha, ms); };
$("cSegLista").addEventListener("change", () => { atualizarInfoSeg(); agendarPrevia(); });
$("cSegTodos").onclick = () => {
  $("cSegLista").querySelectorAll("input[type=checkbox]").forEach(i => { i.checked = true; });
  atualizarInfoSeg(); agendarPrevia(0);
};
$("cSegLimpar").onclick = () => {
  $("cSegLista").querySelectorAll("input[type=checkbox]").forEach(i => { i.checked = false; });
  atualizarInfoSeg(); agendarPrevia(0);
};
for (const id of ["cCid", "cTipo", "cNota", "cMinAval"])
  $(id).addEventListener("change", () => agendarPrevia());
$("cMinAval").addEventListener("input", () => agendarPrevia(300));
$("cModelo").onchange = previaCampanha;
$("cAudio").onchange = () => { atualizarPlayerCampanha(); previaCampanha(); };
$("cDlg").addEventListener("close", () => { $("cAudioPlayer").pause(); });
$("cEnviarAudio").onclick = () => $("cArquivoAudio").click();
$("cArquivoAudio").onchange = async () => {
  const arquivo = $("cArquivoAudio").files[0];
  $("cArquivoAudio").value = "";
  if (!arquivo) return;
  const estado = $("cAudioEstado"), seletor = $("cAudio"), primeiraOpcao = seletor.firstElementChild;
  if (!arquivo.size || arquivo.size > 10 * 1024 * 1024) {
    estado.textContent = "Escolha um arquivo de áudio de até 10 MB.";
    return;
  }
  $("cEnviarAudio").disabled = true;
  estado.textContent = "Enviando áudio…";
  try {
    const audio = await api(`/api/audios?${new URLSearchParams({arquivo:arquivo.name})}`, arquivo);
    if (seletor.firstElementChild === primeiraOpcao && $("cDlg").open) {
      seletor.add(el("option", {value:audio.id, textContent:audio.nome}));
      seletor.value = audio.id;
      estado.textContent = "Áudio anexado e selecionado.";
      atualizarPlayerCampanha();
      previaCampanha();
    } else {
      aviso("Áudio enviado para a biblioteca.");
    }
  } catch (e) {
    if (seletor.firstElementChild === primeiraOpcao && $("cDlg").open) estado.textContent = e.message;
    else aviso(e.message, {erro:true});
  } finally {
    $("cEnviarAudio").disabled = false;
  }
};
$("cNovaMsg").onclick = () => {
  aoSalvarModelo = async (id, etapa) => {
    await carregarModelosAbordagem(["abordagem", "pedido_audio"].includes(etapa) ? id : null).catch(e => aviso(e.message, {erro:true}));
    previaCampanha();
  };
  editarModelo(null, "abordagem");
};

$("cForm").onsubmit = async ev => {
  ev.preventDefault();
  const nome = $("cNome").value.trim(), limite = Number($("cLimite").value);
  const audioId = $("cAudio").value ? Number($("cAudio").value) : null;
  const erro = t => { $("cErro").textContent = t; };
  if ($("cEnviarAudio").disabled) { erro("Aguarde o envio do arquivo antes de salvar."); return; }
  if (!nome) { erro("Dê um nome para a campanha."); $("cNome").focus(); return; }
  if (!Number.isInteger(limite) || limite < 1 || limite > 500) { erro("O limite por dia vai de 1 a 500."); $("cLimite").focus(); return; }
  if (!campEditada && !$("cModelo").value) { erro("Escolha a mensagem de abordagem."); $("cModelo").focus(); return; }
  $("cSalvar").disabled = true;
  try {
    if (campEditada) {
      const dados = {nome, limite_diario:limite};
      if (audioId !== (campEditada.audio_id ?? null)) dados.audio_id = audioId;
      if ($("cModo").value !== (campEditada.modo || "manual")) {
        dados.modo = $("cModo").value;
        // virar automática nunca começa a enviar sozinho: fica pausada até o Iniciar (que confere o chip)
        if (dados.modo === "automatico" && campEditada.estado === "ativa") dados.estado = "pausada";
      }
      if ($("cModelo").value) dados.modelo_id = Number($("cModelo").value);
      await api(`/api/campanhas/${campEditada.id}`, dados);
      aviso(dados.estado === "pausada" ? "Campanha salva como automática e pausada. Clique em Iniciar quando quiser que o chip comece a enviar." : "Campanha salva.");
    } else {
      const d = await api("/api/campanhas", {nome, modelo_id:Number($("cModelo").value), audio_id:audioId,
                                             filtros:filtrosCampanha(), limite_diario:limite, modo:$("cModo").value});
      aviso(`Campanha criada com ${plural(d.entram, "lead", "leads")} na fila.` +
            ($("cModo").value === "automatico" ? " Os envios começam sozinhos quando o chip estiver conectado e no horário." : ""));
    }
  } catch (e) { erro(e.message); $("cSalvar").disabled = false; return; }
  $("cDlg").close();
  carregarCampanhas();
};
$("pNova").onclick = () => abrirCampanha();
