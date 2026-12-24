/* LeadFlow: tela Início (o que o disparo vai fazer e o que espera por você), cadência e templates de retorno. */

let dadosHoje = null, pedidoHoje = 0;
let modelosRetorno = [], modelosAbordagemZap = [];
let cadenciaAtual = [3, 7, 15, 30];

const MOTIVOS_PAUSA_HOJE = {
  desconectado: "chip desconectado",
  erros: "3 falhas seguidas",
  descadastros: "muitos pedidos para parar",
  arquivo_audio: "arquivo de áudio indisponível ou alterado",
};

const MSG_RETORNO_PADRAO =
  "Olá! Passando rapidinho para saber se conseguiram ver a mensagem que enviei sobre a {nome}. Se fizer sentido, posso montar um rascunho gratuito para vocês darem uma olhada, sem compromisso.";
const MSG_RETORNO_FRIO =
  "Olá! Conversamos um tempo atrás sobre um site para a {nome}. Passando só para saber se algo mudou por aí ou se já resolveram essa parte — sem compromisso nenhum.";

// mensagens ativas da Biblioteca que o botão WhatsApp usa (as de áudio, prévia e proposta só saem pelo chip)
window.recarregarMensagens = async function recarregarMensagens() {
  try {
    const ativas = await api("/api/modelos");
    modelosAbordagemZap = ativas.filter(m => m.etapa === "abordagem").sort((a, b) => a.id - b.id);
    modelosRetorno = ativas.filter(m => m.etapa === "retorno" && !m.contexto_retorno);
  } catch { /* mantém a lista atual */ }
};

const modeloDoWhatsApp = () => modelosAbordagemZap.find(m => m.id === cfgProsp.modelo_whatsapp_id) || modelosAbordagemZap[0] || null;
window.mensagensParaTrocar = l => l.status === "novo" ? modelosAbordagemZap : modelosRetorno;

const sortear = lista => lista[Math.floor(Math.random() * lista.length)];
const textoDoModelo = (m, l) => preencher(sortear(versoes(m.texto)) || "", l).pronto;

window.diasCadenciaLead = function diasCadenciaLead(l) {
  const passos = cadenciaAtual.length ? cadenciaAtual : [3];
  const enviados = Math.max(0, Number(l?.toques || 0));
  const idx = Math.min(enviados, passos.length - 1);
  return passos[idx];
};

window.atualizarCadenciaLocal = function atualizarCadenciaLocal(texto) {
  if (typeof texto !== "string") return;
  const passos = texto.replace(/\s+/g, "").split(",").map(Number).filter(n => Number.isInteger(n) && n >= 1 && n <= 365);
  if (passos.length) cadenciaAtual = passos;
};

// escolhe a mensagem certa para o botão WhatsApp:
// - lead Novo: a mensagem de primeira abordagem marcada na Biblioteca (null se não houver nenhuma)
// - lead já contatado: o follow-up do dia correspondente (3, 5, 7, 15, 30d...) ou o geral
window.mensagemParaLead = function mensagemParaLead(l, modeloEscolhidoId = null) {
  if (l.status === "novo") {
    const m = modelosAbordagemZap.find(x => x.id === modeloEscolhidoId) || modeloDoWhatsApp();
    return m && {texto: textoDoModelo(m, l), versao: m.nome.slice(0, 40), modelo_id: m.id};
  }
  let escolhido = null;
  if (modeloEscolhidoId != null) {
    escolhido = modelosRetorno.find(m => m.id === modeloEscolhidoId) || null;
  } else {
    if (l.proximo_marco != null) {
      const doDia = modelosRetorno.filter(m => m.dias_retorno === l.proximo_marco);
      if (doDia.length) escolhido = sortear(doDia);
    }
    if (!escolhido) {
      escolhido = modelosRetorno.find(m => m.dias_retorno == null) || modelosRetorno[0] || null;
    }
  }
  if (escolhido) {
    const sufixo = escolhido.dias_retorno != null ? ` (${escolhido.dias_retorno}d)` : "";
    return {
      texto: textoDoModelo(escolhido, l),
      versao: `Follow-up: ${escolhido.nome}${sufixo}`.slice(0, 40),
      modelo_id: escolhido.id,
    };
  }
  const base = l.status === "sem interesse"
    ? (localStorage.getItem("msgRetornoFrio") || MSG_RETORNO_FRIO)
    : (localStorage.getItem("msgRetorno") || MSG_RETORNO_PADRAO);
  return {
    texto: preencher(base, l).pronto,
    versao: l.status === "sem interesse" ? "Reabordagem" : "Follow-up",
    modelo_id: null,
  };
};

function resumoToques(l) {
  const n = Number(l.toques || 0);
  const partes = [];
  if (n > 0) partes.push(plural(n, "mensagem enviada", "mensagens enviadas"));
  if (l.dias_desde_inicio != null && l.dias_desde_inicio > 0) {
    partes.push(`dia ${l.dias_desde_inicio} desde o 1º contato`);
  } else if (l.ultimo_contato) {
    const dif = Math.round((new Date(dataHoje() + "T00:00") - new Date(l.ultimo_contato + "T00:00")) / 864e5);
    if (dif === 0) partes.push("último hoje");
    else if (dif === 1) partes.push("último ontem");
    else if (dif > 1) partes.push(`último há ${dif}d`);
  }
  return partes.join(" · ");
}

window.adiarLead = async function adiarLead(l, dias = null) {
  const passo = dias ?? diasCadenciaLead(l);
  const antes = l.proximo_contato || "", nova = somarDias(dataHoje(), passo);
  if (!await salvar(l.place_id, {proximo_contato: nova})) return false;
  l.proximo_contato = nova;
  aviso(`${l.nome} adiado +${passo}d (para ${dataBr(nova)}).`, {
    acao: {rotulo: "Desfazer", fn: async () => { if (await salvar(l.place_id, {proximo_contato: antes})) atualizar(); }},
    segundos: 8,
  });
  atualizar();
  return true;
};

// deixa o lead "Sem retorno" (nenhum follow-up automático sai), com desfazer; usado em Conversas e no detalhe
async function cancelarFollowup(l) {
  const antes = l.proximo_contato || "";
  const mudar = async valor => {
    if (!await salvar(l.place_id, {proximo_contato: valor})) return false;
    l.proximo_contato = valor;
    if (detLead?.place_id === l.place_id && $("detProx")) {
      detLead.proximo_contato = $("detProx").value = valor;
      carregarPrevisaoFollowup(detLead);
    }
    atualizar();
    return true;
  };
  if (await mudar("")) aviso(`Follow-up de ${l.nome} cancelado.`, {acao: {rotulo: "Desfazer", fn: () => mudar(antes)}, segundos: 10});
}

// ---- Início: o plano do disparo (GET /api/inicio) e o que espera por você
async function controlarDisparo(acao) {
  const alvo = acao === "iniciar" ? "pausada" : "ativa";
  try {
    for (const c of dadosHoje.plano.automaticas.filter(x => x.estado === alvo)) await api(`/api/campanhas/${c.id}/${acao}`, {});
    aviso(acao === "iniciar" ? "Campanha iniciada. As mensagens saem sozinhas no horário." : "Campanha pausada.");
  } catch (e) { aviso(e.message, {erro: true}); }
  carregarHoje();
}

function tituloPlano(p) {
  if (!p.rodando) return ["Campanha pausada", "medio"];
  if (p.conexao !== "open") return ["Parada: o WhatsApp do chip desconectou", "ruim"];
  if (!p.prontos) return ["Ligada, mas a fila acabou", "medio"];
  return p.agora ? ["Enviando", "ok"] : ["Ligada, esperando o horário", "ok"];
}

function linhasPlano(p, fu) {
  const horario = !p.data ? "Primeiras mensagens" : p.agora ? `Hoje, até ${p.fim}` : `${quando(p.data)}, das ${p.inicio} às ${p.fim}`;
  const primeiras = !p.data ? ["Nenhum horário de envio", "Escolha o horário em Ajustes."]
    : !p.prontos ? ["Nenhuma primeira mensagem", "A fila está vazia."]
    : [`Até ${plural(p.quantas, "primeira mensagem", "primeiras mensagens")}`,
       `Uma a cada ${p.intervalo[0]} a ${p.intervalo[1]} minutos. ${plural(p.prontos, "empresa pronta", "empresas prontas")} na fila.`];
  const ia = {
    sozinha: ["A IA responde quem chamar", "Quando ela não souber responder, a conversa fica com você."],
    aprovacao: ["A IA sugere a resposta", "Ela só envia depois da sua aprovação no Telegram."],
    desligada: ["A IA está desligada", "Quem responder fica com você."],
  }[p.ia];
  const proximos = fu?.proximos || [], deHoje = proximos.filter(x => x.data <= fu.hoje).length;
  const retorno = !p.followup ? ["Nenhum retorno automático", "O retorno automático está desligado."]
    : deHoje ? [`${plural(deHoje, "retorno pronto", "retornos prontos")} para hoje`, "Saem depois das primeiras mensagens, dentro do limite do dia."]
    : proximos.length ? [`Próximo retorno: ${quando(proximos[0].data).toLowerCase()}`, `${plural(proximos.length, "empresa espera", "empresas esperam")} um retorno.`]
    : ["Recebe um retorno alguns dias depois", "Se responder antes, o retorno não sai."];
  return [
    [horario, ...primeiras],
    [p.ia === "desligada" ? "Quem responder" : `Dias de envio, até ${p.ia_ate}`, ...ia],
    ["Quem não responder", ...retorno],
    p.enviadas_hoje > 0 && ["Já saíram hoje", `${p.enviadas_hoje} de ${p.limite} mensagens`, ""],
  ].filter(Boolean);
}

function renderizarPlano(p, fu) {
  if (!p.automaticas.length) {
    $("plano").replaceChildren(
      el("div", {className: "plano-topo"}, el("h2", {textContent: "Nenhuma empresa na fila"}),
        el("button", {type: "button", className: "btn primario", textContent: "Buscar empresas", onclick: () => { irPara("leads"); abrirBusca(); }})),
      el("p", {className: "plano-nota", textContent: "Escolha o nicho e a cidade. As empresas encontradas entram na fila, e nada é enviado até você clicar em Iniciar."}));
    return;
  }
  const [titulo, cor] = tituloPlano(p);
  $("plano").replaceChildren(
    el("div", {className: "plano-topo"},
      el("h2", {}, el("span", {className: "ponto " + cor, ariaHidden: "true"}), titulo),
      p.rodando
        ? el("button", {type: "button", className: "btn", textContent: "Pausar", onclick: () => controlarDisparo("pausar")})
        : el("button", {type: "button", className: "btn primario", textContent: "Iniciar", disabled: p.conexao !== "open",
            title: p.conexao !== "open" ? "Conecte o WhatsApp do chip primeiro" : "", onclick: () => controlarDisparo("iniciar")})),
    el("p", {className: "plano-intro", textContent: p.rodando ? "O que vai acontecer" : "Se iniciar agora"}),
    el("dl", {className: "plano-linhas"}, ...linhasPlano(p, fu).map(([rotulo, texto, sub]) => el("div", {},
      el("dt", {textContent: rotulo}),
      el("dd", {}, el("b", {textContent: texto}), sub && el("span", {className: "sub", textContent: sub}))))),
    p.proximos.length && el("p", {className: "plano-nota"}, el("b", {textContent: "Próximas: "}),
      p.proximos.join(", ") + (p.prontos > p.proximos.length ? ` e mais ${p.prontos - p.proximos.length}. ` : ". "),
      el("button", {type: "button", className: "link", textContent: "Ver todas", onclick: () => { window.definirFiltroStatus("novo"); irPara("leads"); }})),
    !p.rodando && (p.followup || p.ia === "sozinha") && el("p", {className: "plano-nota",
      textContent: "Mesmo pausada, quem já recebeu mensagem continua recebendo " +
        [p.ia === "sozinha" && "a resposta da IA", p.followup && "o retorno automático"].filter(Boolean).join(" e ") + "."}));
}

function itensParaVoce(d) {
  const p = d.pendencias, plano = d.plano, itens = [], conversas = separarConversas(d);
  if (p.chip_desconectado) itens.push(["O WhatsApp do chip desconectou. Conecte de novo para as mensagens voltarem a sair."]);
  for (const c of p.campanhas_pausadas) {
    itens.push([`A campanha parou sozinha: ${MOTIVOS_PAUSA_HOJE[c.motivo] || c.motivo}.`, plano.rodando && "Iniciar de novo", () => controlarDisparo("iniciar")]);
  }
  if (plano.rodando && plano.automaticas.some(c => c.estado === "pausada" && ["", "manual"].includes(c.motivo))) {
    itens.push(["Parte da fila está pausada.", "Iniciar", () => controlarDisparo("iniciar")]);
  }
  if (p.auto_followup_pausa) {
    itens.push([`O retorno automático parou: ${MOTIVOS_PAUSA_HOJE[p.auto_followup_pausa] || p.auto_followup_pausa}.`, "Ligar de novo",
      async () => { await guardarCfg({auto_followup_ativo: true}); carregarHoje(); }]);
  }
  if (p.incertos) {
    itens.push([`${plural(p.incertos, "mensagem", "mensagens")} sem confirmação de envio.`, "Conferir", () => window.conferirIncertos()]);
  }
  if (conversas.voce.length) {
    itens.push([`${plural(conversas.voce.length, "cliente esperando", "clientes esperando")} você.`, "Abrir", () => irPara("conversas")]);
  }
  const sites = p.sites_revisar.reduce((t, s) => t + s.qtd, 0);
  if (sites) itens.push([`${plural(sites, "empresa que já tem site", "empresas que já têm site")} para revisar.`, "Revisar", () => window.revisarTodosSites()]);
  if (conversas.retornos.length) {
    itens.push([`${plural(conversas.retornos.length, "retorno", "retornos")} para você mandar.`, "Abrir", () => irPara("conversas")]);
  }
  const semRetorno = d.followups.atencao.length;
  if (semRetorno) {
    itens.push([`${plural(semRetorno, "empresa não vai", "empresas não vão")} receber retorno por causa do texto.`, "Ver",
      () => { followupsAbertos = true; irPara("conversas"); }]);
  }
  if (p.vendas_sem_valor) itens.push([`${plural(p.vendas_sem_valor, "venda", "vendas")} sem valor preenchido.`, "Preencher", () => irPara("vendas")]);
  return itens;
}

function renderizarHoje(d) {
  dadosHoje = d;
  if (Array.isArray(d.cadencia) && d.cadencia.length) cadenciaAtual = d.cadencia;
  $("hojeSub").textContent = dataExtenso(d.data);
  renderizarPlano(d.plano, d.followups);
  const itens = itensParaVoce(d);
  $("precisa").replaceChildren(el("h2", {textContent: "Precisa de você"}),
    itens.length
      ? el("ul", {}, ...itens.map(([texto, rotulo, fn]) => el("li", {}, el("span", {textContent: texto}),
          rotulo && el("button", {type: "button", className: "btn", textContent: rotulo, onclick: fn}))))
      : el("p", {className: "sub", textContent: "Nada por enquanto."}));
  renderizarConversas(d);
}

window.carregarHoje = async function carregarHoje() {
  const pedido = ++pedidoHoje;
  try {
    const [plano, d, followups] = await Promise.all([
      api("/api/inicio"), api("/api/hoje"), api("/api/followups"), recarregarMensagens(), carregarAbordados(),
    ]);
    if (pedido === pedidoHoje) renderizarHoje({...d, plano, followups});
  } catch (e) {
    if (pedido === pedidoHoje) $("hojeSub").textContent = $("convSub").textContent = e.message;
  }
};
setInterval(() => { if (tela === "hoje" && !document.hidden && !document.querySelector("dialog[open]")) carregarHoje(); }, 60000);
