/* LeadFlow: tela Hoje (central de ação do dia), fila "Fazer um por um", cadência e templates de retorno. */

let dadosHoje = null, pedidoHoje = 0;
let modelosRetorno = [];
let cadenciaAtual = [3, 7, 15, 30];
let esconderSemInteresseHoje = localStorage.getItem("esconderSemInteresse") === "1";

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

window.recarregarModelosRetorno = async function recarregarModelosRetorno() {
  try {
    const r = await fetch("/api/modelos?etapa=retorno");
    if (r.ok) modelosRetorno = (await r.json()).filter(m => !m.contexto_retorno);
  } catch { /* mantém a lista atual */ }
  return modelosRetorno;
};

window.modelosRetornoAtivos = () => modelosRetorno;

function escolherVersaoTexto(texto) {
  const partes = String(texto || "").split(/^[ \t]*---[ \t]*$/m).map(v => v.trim()).filter(Boolean);
  if (!partes.length) return "";
  return partes[Math.floor(Math.random() * partes.length)];
}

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
// - lead Novo: mensagem fixa de primeira abordagem
// - lead já contatado: modelo "Retorno" do dia correspondente (3, 5, 7, 15, 30d...) ou geral
window.mensagemParaLead = function mensagemParaLead(l, modeloEscolhidoId = null) {
  if (l.status === "novo") {
    return {texto: renderizarModelo($("msg").value, l), versao: "Mensagem fixa", modelo_id: null};
  }
  let escolhido = null;
  if (modeloEscolhidoId != null) {
    escolhido = modelosRetorno.find(m => m.id === modeloEscolhidoId) || null;
  } else {
    if (l.proximo_marco != null) {
      const doDia = modelosRetorno.filter(m => m.dias_retorno === l.proximo_marco);
      if (doDia.length) escolhido = doDia[Math.floor(Math.random() * doDia.length)];
    }
    if (!escolhido) {
      escolhido = modelosRetorno.find(m => m.dias_retorno == null) || modelosRetorno[0] || null;
    }
  }
  if (escolhido) {
    const sufixo = escolhido.dias_retorno != null ? ` (${escolhido.dias_retorno}d)` : "";
    return {
      texto: renderizarModelo(escolherVersaoTexto(escolhido.texto), l),
      versao: `Retorno: ${escolhido.nome}${sufixo}`.slice(0, 40),
      modelo_id: escolhido.id,
    };
  }
  const base = l.status === "sem interesse"
    ? (localStorage.getItem("msgRetornoFrio") || MSG_RETORNO_FRIO)
    : (localStorage.getItem("msgRetorno") || MSG_RETORNO_PADRAO);
  return {
    texto: renderizarModelo(base, l),
    versao: l.status === "sem interesse" ? "Reabordagem" : "Follow-up",
    modelo_id: null,
  };
};

function resumoToques(l) {
  const n = Number(l.toques || 0);
  const partes = [];
  if (n > 0) partes.push(n === 1 ? "1º toque enviado" : `${n} toques enviados`);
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

window.tarefasDoDia = function tarefasDoDia(d = dadosHoje) {
  if (!d) return [];
  const hoje = dataHoje();
  const quentesHoje = d.quentes.filter(l => l.proximo_contato && l.proximo_contato <= hoje);
  const quentesSemData = d.quentes.filter(l => !l.proximo_contato);
  return [...quentesHoje, ...quentesSemData, ...d.retornos, ...(esconderSemInteresseHoje ? [] : d.sem_interesse)];
};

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

async function limparRetorno(l) {
  const antes = l.proximo_contato || "";
  if (!await salvar(l.place_id, {proximo_contato: ""})) return;
  l.proximo_contato = "";
  aviso(`Follow-up de ${l.nome} removido.`, {
    acao: {rotulo: "Desfazer", fn: async () => { if (await salvar(l.place_id, {proximo_contato: antes})) atualizar(); }},
    segundos: 8,
  });
  atualizar();
}

function cartaoTarefa(l, tipo) {
  const d = l.proximo_contato;
  const hoje = dataHoje();
  const atrasado = !!d && d < hoje, ehHoje = d === hoje;
  const clsQuando = atrasado ? " atrasado" : ehHoje ? " hoje" : "";
  const txtQuando = !d ? "Sem data" : atrasado ? `Atrasado · ${quando(d)}` : ehHoje ? "Para hoje" : quando(d);
  const clsCard = "tarefa" + (tipo === "fria" ? " fria" : atrasado ? " atrasada" : tipo === "quente" ? " quente" : "");
  const passo = diasCadenciaLead(l);
  const infoToques = resumoToques(l);
  const fu = dadosHoje?.followups;
  const auto = fu?.ativo ? (fu.proximos || []).find(p => p.place_id === l.place_id) : null;
  const botoesExtra = [];
  if (atrasado || ehHoje || !d) {
    botoesExtra.push(el("button", {
      type: "button", className: "btn suave",
      title: `Adiar próximo contato em ${passo} ${passo === 1 ? "dia" : "dias"} (conforme sua cadência)`,
      textContent: `+${passo}d`,
      onclick: () => adiarLead(l, passo),
    }));
  }
  if (tipo === "fria") {
    botoesExtra.push(el("button", {
      type: "button", className: "btn suave", title: "Tirar da lista de follow-up",
      textContent: "Sem retorno", onclick: () => limparRetorno(l),
    }));
  }
  return el("article", {className: clsCard},
    el("div", {className: "emp tarefa-info"}, avatar(l), el("div", {className: "tarefa-info"},
      el("button", {className: "nome", textContent: l.nome, title: l.nome, onclick: () => abrirDetalhe(l)}),
      el("span", {className: "sub", textContent: `${cap(l.segmento)} · ${l.cidade}, ${l.uf}`}),
      infoToques && el("span", {className: "tarefa-toques", textContent: infoToques}),
      l.observacao && el("span", {className: "tarefa-obs", textContent: l.observacao, title: l.observacao}))),
    el("div", {className: "tarefa-meta"},
      auto && el("span", {
        className: "tarefa-marco auto",
        title: auto.texto + " Se você mandar antes pelo WhatsApp e confirmar, o automático não sai.",
        textContent: auto.data <= hoje ? "Automático hoje" : `Automático ${quando(auto.data).toLowerCase()}`,
      }),
      !auto && l.proximo_marco != null && el("span", {
        className: "tarefa-marco",
        title: `Mensagem de retorno configurada para ${l.proximo_marco} dias após a 1ª abordagem`,
        textContent: `Retorno ${l.proximo_marco}d`,
      }),
      seletorStatus(l),
      el("span", {className: "tarefa-quando" + clsQuando, textContent: txtQuando})),
    el("div", {className: "acoes"},
      ...botoesExtra,
      botaoZap(l),
      botaoIA(l),
      el("button", {
        type: "button", className: "btn icone", ariaLabel: "Detalhes de " + l.nome, title: "Detalhes",
        onclick: () => abrirDetalhe(l),
      }, ico("mais"))));
}

// ---- follow-ups automáticos: quem vai receber, quando e por quê (GET /api/followups)
const ROTULO_SITUACAO = {abordagem: "1ª mensagem", audio: "Áudio", previa: "Prévia", proposta: "Proposta"};
let mostrarTodosFollowups = false;

async function cancelarFollowup(l, nome) {
  const antes = l.proximo_contato || "";
  if (!await salvar(l.place_id, {proximo_contato: ""})) return;
  l.proximo_contato = "";
  aviso(`Follow-up automático de ${nome} cancelado.`, {
    acao: {rotulo: "Desfazer", fn: async () => { if (await salvar(l.place_id, {proximo_contato: antes})) atualizar(); }},
    segundos: 10,
  });
  atualizar();
}

function etiquetaFollowup(p) {
  if (p.sistema === "situacao") {
    const ordem = p.total > 1 ? ` · ${p.indice}º de ${p.total}` : "";
    return `${ROTULO_SITUACAO[p.situacao] || p.situacao} + ${p.passo}d${ordem}`;
  }
  if (p.sistema === "marcos") return `Retorno ${p.passo}d`;
  return "Retorno padrão";
}

function linhaFollowup(p) {
  const l = p.lead || {place_id: p.place_id, nome: p.nome};
  return el("li", {className: "fu-linha"},
    el("div", {className: "fu-info"},
      el("div", {className: "fu-topo"},
        el("button", {type: "button", className: "nome", textContent: p.nome || l.nome, title: "Abrir o lead",
          onclick: () => p.lead && abrirDetalhe(p.lead)}),
        p.vai && el("span", {className: "tarefa-marco", textContent: etiquetaFollowup(p)})),
      el("span", {className: "sub", textContent: p.texto})),
    p.vai
      ? el("button", {type: "button", className: "btn suave", textContent: "Cancelar",
          title: "Não mandar este follow-up automático (o lead fica Sem retorno; dá para desfazer)",
          onclick: () => cancelarFollowup(l, p.nome || l.nome)})
      : el("button", {type: "button", className: "btn suave", textContent: "Biblioteca",
          title: "Criar ou ajustar o modelo de follow-up", onclick: () => irPara("biblioteca")}));
}

function blocoFollowups(fu) {
  if (!fu) return null;
  const proximos = fu.proximos || [], atencao = fu.atencao || [];
  if (!proximos.length && !atencao.length) return null;
  const porDia = new Map();
  const visiveis = mostrarTodosFollowups ? proximos : proximos.slice(0, 40);
  for (const p of visiveis) {
    const dia = p.data <= fu.hoje ? fu.hoje : p.data;
    if (!porDia.has(dia)) porDia.set(dia, []);
    porDia.get(dia).push(p);
  }
  const dica = !fu.ativo
    ? `Desligado em Ajustes${fu.pausa ? ` (${MOTIVOS_PAUSA_HOJE[fu.pausa] || fu.pausa})` : ""}: nada disso sai sozinho até você ligar.`
    : `O que o disparo vai mandar sozinho nos próximos ${fu.dias} dias, se o cliente não responder antes.`;
  return el("section", {className: "bloco-hoje", id: "blocoFollowups"},
    el("div", {className: "bloco-topo"},
      el("h2", {}, el("span", {className: "dot retorno"}), "Follow-ups automáticos"),
      el("span", {className: "qtd", textContent: String(proximos.length)}),
      el("span", {className: "dica" + (fu.ativo ? "" : " alerta-fu"), textContent: dica})),
    atencao.length && el("div", {className: "pendencias fu-atencao"},
      el("div", {className: "pendencias-tit"},
        `${atencao.length} ${atencao.length === 1 ? "lead devia receber follow-up, mas não vai" : "leads deviam receber follow-up, mas não vão"}`),
      el("ul", {className: "fu-lista"}, ...atencao.map(linhaFollowup))),
    ...[...porDia].map(([dia, itens]) => el("div", {className: "fu-dia"},
      el("h3", {className: "fu-dia-tit", textContent: `${quando(dia)} · ${itens.length}`}),
      el("ul", {className: "fu-lista"}, ...itens.map(linhaFollowup)))),
    proximos.length > visiveis.length && el("button", {type: "button", className: "link",
      textContent: `Mostrar todos (${proximos.length})`,
      onclick: () => { mostrarTodosFollowups = true; renderizarHoje(dadosHoje); }}));
}

function montarPendencias(p) {
  const itens = [];
  if (p.chip_desconectado) {
    itens.push(["O chip do disparo automático está desconectado.", "Abrir Prospecção", () => irPara("prospeccao")]);
  }
  for (const c of p.campanhas_pausadas || []) {
    itens.push([`Campanha "${c.nome}" pausada (${MOTIVOS_PAUSA_HOJE[c.motivo] || c.motivo}).`, "Ver campanha", () => irPara("prospeccao")]);
  }
  if (p.auto_followup_pausa) {
    itens.push([`Follow-up automático pausado (${MOTIVOS_PAUSA_HOJE[p.auto_followup_pausa] || p.auto_followup_pausa}).`, "Ver ajustes", () => irPara("config")]);
  }
  if (p.incertos) {
    itens.push([`${p.incertos} ${p.incertos === 1 ? "envio automático" : "envios automáticos"} sem confirmação.`, "Conferir", () => irPara("prospeccao")]);
  }
  for (const s of p.sites_revisar || []) {
    itens.push([`${s.qtd} ${s.qtd === 1 ? "site aguardando revisão" : "sites aguardando revisão"} na campanha "${s.campanha}".`, "Revisar sites", () => window.revisarTodosSites ? window.revisarTodosSites() : irPara("prospeccao")]);
  }
  if (p.vendas_sem_valor) {
    itens.push([`${p.vendas_sem_valor} ${p.vendas_sem_valor === 1 ? "venda sem valor" : "vendas sem valor"} preenchido.`, "Preencher", () => irPara("vendas")]);
  }
  const box = $("hojePendencias");
  box.hidden = !itens.length;
  if (!itens.length) { box.replaceChildren(); return; }
  box.replaceChildren(
    el("div", {className: "pendencias-tit"}, `Atenção (${itens.length} ${itens.length === 1 ? "pendência" : "pendências"})`),
    el("ul", {}, ...itens.map(([txt, rotulo, fn]) => el("li", {},
      el("span", {textContent: txt}),
      el("button", {type: "button", className: "btn", textContent: rotulo, onclick: fn})))));
}

function renderizarHoje(d) {
  dadosHoje = d;
  if (Array.isArray(d.cadencia) && d.cadencia.length) cadenciaAtual = d.cadencia;
  const hoje = dataHoje();
  const quentesHoje = d.quentes.filter(l => l.proximo_contato && l.proximo_contato <= hoje);
  const totalFazer = quentesHoje.length + d.retornos.length + d.sem_interesse.length;
  const filaLista = tarefasDoDia(d);

  $("hojeSub").textContent = `${dataExtenso(d.data || hoje)} · ` +
    (totalFazer ? `${totalFazer} ${totalFazer === 1 ? "tarefa para fazer agora" : "tarefas para fazer agora"}`
      : "Tudo em dia por hoje!");
  $("btnFazerDia").replaceChildren(ico("seta"), filaLista.length ? `Fazer um por um (${filaLista.length})` : "Próximo lead novo");
  document.querySelectorAll(".conta-hoje").forEach(e => { e.textContent = totalFazer; e.hidden = !totalFazer; });

  $("hFazer").textContent = String(totalFazer);
  const partesFazer = [
    quentesHoje.length && `${quentesHoje.length} ${quentesHoje.length === 1 ? "quente" : "quentes"}`,
    d.retornos.length && `${d.retornos.length} ${d.retornos.length === 1 ? "retorno" : "retornos"}`,
    d.sem_interesse.length && `${d.sem_interesse.length} sem interesse`,
  ].filter(Boolean);
  $("hFazerSub").textContent = partesFazer.length ? partesFazer.join(" · ") : (d.resumo.amanha ? `${d.resumo.amanha} para amanhã` : "Tudo zerado");

  $("hQuentes").textContent = String(d.quentes.length);
  const qNeg = d.quentes.filter(l => l.status === "negociando").length;
  const qInt = d.quentes.filter(l => l.status === "interessado").length;
  const qResp = d.quentes.filter(l => l.status === "respondeu").length;
  const partesQ = [qNeg && `${qNeg} negociando`, qInt && `${qInt} interessado`, qResp && `${qResp} respondeu`].filter(Boolean);
  $("hQuentesSub").textContent = partesQ.length ? partesQ.join(" · ") : "Nenhum lead quente ainda";

  $("hVend").textContent = reais(d.resumo.ganho_mes || 0);
  const qtdS = d.resumo.qtd_sites_mes || 0;
  $("hVendSub").textContent = `${qtdS} ${qtdS === 1 ? "site" : "sites"} · ${reais(d.resumo.mensalidades_ativas || 0)}/mês`;

  montarPendencias(d.pendencias || {});

  const disp = d.resumo.disparo || {};
  const corChip = disp.conexao === "open" ? "ok" : disp.conexao === "connecting" ? "medio" : "ruim";
  const txtChip = disp.conexao === "open" ? "Chip conectado" : disp.conexao === "connecting" ? "Chip conectando" : "Chip desconectado";
  const marcos = disp.marcos_retorno || d.marcos_retorno || [];
  const temSituacao = Object.keys(disp.situacoes || {}).length > 0;
  const modoFu = [temSituacao && "por situação", marcos.length && marcos.map(x => `${x}d`).join("/")].filter(Boolean).join(" + ") || "padrão";
  const txtFu = disp.auto_followup_ativo
    ? `follow-up auto (${modoFu}${disp.auto_followup_elegiveis ? ` · ${disp.auto_followup_elegiveis} pronto(s)` : ""})`
    : (marcos.length ? `retornos ${marcos.map(x => `${x}d`).join("/")} (desligado)` : "");
  const partesDisp = [
    disp.campanhas_ativas
      ? `${disp.campanhas_ativas} ${disp.campanhas_ativas === 1 ? "campanha ativa" : "campanhas ativas"} · ${disp.pendentes} na fila`
      : "Nenhuma campanha ativa",
    `${disp.enviados_hoje || 0}/${disp.limite_hoje || 0} hoje`,
    txtFu,
  ].filter(Boolean).join(" · ");
  const sitesTotal = d.resumo.sites_revisar_total || 0;
  const temMin = (d.resumo.min_nota || 0) > 0 || (d.resumo.min_avaliacoes || 0) > 0;
  const qtdNovos = temMin && d.resumo.novos_qualificados != null ? d.resumo.novos_qualificados : (d.resumo.novos_com_zap || 0);
  const txtNovos = temMin ? " qualificados c/ WhatsApp" : " novos c/ WhatsApp";
  const tipNovos = temMin
    ? `Nota > ${String(d.resumo.min_nota || 0).replace(".", ",")} e ≥ ${d.resumo.min_avaliacoes || 0} avaliações (${d.resumo.novos_com_zap || 0} novos no total)`
    : "";
  $("hojeBarra").replaceChildren(
    el("div", {className: "hoje-barra-grp"},
      el("span", {className: "ponto " + corChip, ariaHidden: "true"}),
      el("b", {textContent: txtChip}),
      el("span", {textContent: "· " + partesDisp}),
      el("button", {type: "button", className: "link", textContent: "Prospecção", onclick: () => irPara("prospeccao")})),
    el("div", {className: "hoje-barra-grp"},
      sitesTotal > 0 && el("button", {
        type: "button", className: "btn suave",
        textContent: `Revisar sites (${sitesTotal})`,
        title: "Abrir fila rápida para decidir quais empresas com site próprio entram no disparo",
        onclick: () => window.revisarTodosSites ? window.revisarTodosSites() : irPara("prospeccao"),
      }),
      el("span", {title: tipNovos}, el("b", {textContent: String(qtdNovos)}), txtNovos),
      el("button", {type: "button", className: "btn", textContent: "Próximo novo", onclick: iniciarFilaNovos})));

  const blocos = [];
  if (d.quentes.length) {
    blocos.push(el("section", {className: "bloco-hoje", id: "blocoQuentes"},
      el("div", {className: "bloco-topo"},
        el("h2", {}, el("span", {className: "dot quente"}), "Leads quentes"),
        el("span", {className: "qtd", textContent: String(d.quentes.length)}),
        el("span", {className: "dica", textContent: "Prioridade máxima — responda ou avance a negociação"})),
      el("div", {className: "lista-tarefas"}, ...d.quentes.map(l => cartaoTarefa(l, "quente")))));
  }
  if (d.retornos.length) {
    const dicaRet = d.followups?.ativo && (temSituacao || marcos.length)
      ? "Os marcados como Automático saem sozinhos pelo chip; os outros são com você"
      : marcos.length
      ? `Retornos por dia configurados: ${marcos.map(x => `${x}d`).join(", ")}`
      : modelosRetorno.length
        ? `Usando modelo "${modelosRetorno[0].nome}" no WhatsApp`
        : "Configure retornos de 3, 7, 15 e 30 dias na Biblioteca";
    blocos.push(el("section", {className: "bloco-hoje", id: "blocoRetornos"},
      el("div", {className: "bloco-topo"},
        el("h2", {}, el("span", {className: "dot retorno"}), "Follow-ups de hoje"),
        el("span", {className: "qtd", textContent: String(d.retornos.length)}),
        el("span", {className: "dica", textContent: dicaRet}),
        !marcos.length && !temSituacao && el("button", {type: "button", className: "link", textContent: "Configurar retornos", onclick: () => irPara("biblioteca")})),
      el("div", {className: "lista-tarefas"}, ...d.retornos.map(l => cartaoTarefa(l, "retorno")))));
  }
  if (d.sem_interesse.length) {
    const toggle = el("button", {
      type: "button", className: "link",
      textContent: esconderSemInteresseHoje ? `Mostrar (${d.sem_interesse.length})` : "Esconder",
      onclick: () => {
        esconderSemInteresseHoje = !esconderSemInteresseHoje;
        localStorage.setItem("esconderSemInteresse", esconderSemInteresseHoje ? "1" : "0");
        renderizarHoje(dadosHoje);
      },
    });
    blocos.push(el("section", {className: "bloco-hoje", id: "blocoFrios"},
      el("div", {className: "bloco-topo"},
        el("h2", {}, el("span", {className: "dot frio"}), "Sem interesse — follow-up"),
        el("span", {className: "qtd", textContent: String(d.sem_interesse.length)}),
        el("span", {className: "dica", textContent: "Separados para não misturar com leads quentes"}),
        toggle),
      !esconderSemInteresseHoje && el("div", {className: "lista-tarefas"}, ...d.sem_interesse.map(l => cartaoTarefa(l, "fria")))));
  }
  if (!totalFazer) {
    blocos.unshift(el("div", {className: "tudo-feito"},
      ico("ok"),
      el("h2", {textContent: "Tudo feito por hoje!"}),
      el("p", {
        textContent:
          (d.resumo.amanha ? `Você já tem ${d.resumo.amanha} ${d.resumo.amanha === 1 ? "retorno agendado" : "retornos agendados"} para amanhã. ` : "") +
          (d.resumo.novos_com_zap ? `Tem ${d.resumo.novos_com_zap} leads novos com WhatsApp prontos para prospectar.` : "Faça uma nova busca quando quiser trazer mais empresas."),
      }),
      el("div", {className: "botoes"},
        d.resumo.novos_com_zap && el("button", {type: "button", className: "btn primario", textContent: "Prospectar próximo novo", onclick: iniciarFilaNovos}),
        el("button", {type: "button", className: "btn", textContent: "Ver todos os leads", onclick: () => irPara("leads")}))));
  }
  const fu = blocoFollowups(d.followups);
  if (fu) blocos.push(fu);
  $("hojeBlocos").replaceChildren(...blocos);
}

window.carregarHoje = async function carregarHoje() {
  const pedido = ++pedidoHoje;
  try {
    const [d, followups] = await Promise.all([
      fetch("/api/hoje").then(r => r.json()),
      fetch("/api/followups").then(r => r.ok ? r.json() : null).catch(() => null),
      recarregarModelosRetorno(),
      carregarAbordados(),
    ]);
    if (pedido !== pedidoHoje) return;
    renderizarHoje({...d, followups});
  } catch {
    if (pedido === pedidoHoje) $("hojeSub").textContent = "Não foi possível carregar as tarefas de hoje.";
  }
};

window.iniciarFilaHoje = function iniciarFilaHoje() {
  const lista = tarefasDoDia();
  if (!lista.length) return iniciarFilaNovos();
  window.comecarFilaLista(lista);
};

$("hKpiVend").onclick = () => irPara("vendas");
$("hKpiQuentes").onclick = () => {
  const bloco = document.getElementById("blocoQuentes");
  if (bloco) bloco.scrollIntoView({behavior: "smooth", block: "start"});
  else { window.definirFiltroStatus("quentes"); irPara("leads"); }
};
$("hKpiFazer").onclick = () => iniciarFilaHoje();
$("btnFazerDia").onclick = () => iniciarFilaHoje();
$("btnNovaBuscaHoje").onclick = () => abrirBusca();
