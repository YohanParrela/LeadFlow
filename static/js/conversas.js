/* LeadFlow: tela Conversas (o que está com você, o que está com a IA e os retornos). Usa os dados de carregarHoje(). */

// a IA só cuida de quem está em "Respondeu"; nos outros status quentes a conversa já é do usuário (conversa.preparar)
const comIa = l => l.status === "respondeu" && l.ia && !l.ia.com_voce;

function separarConversas(d) {
  const automaticos = new Set(d.followups.ativo ? d.followups.proximos.map(p => p.place_id) : []);
  return {
    voce: d.quentes.filter(l => !comIa(l)),
    ia: d.quentes.filter(comIa),
    retornos: [...d.retornos, ...d.sem_interesse].filter(l => !automaticos.has(l.place_id)),
  };
}

function cartaoConversa(l, retorno = false) {
  const passo = diasCadenciaLead(l), nota = l.ia?.texto || l.observacao;
  return el("article", {className: "tarefa" + (retorno || comIa(l) ? "" : " quente")},
    el("div", {className: "emp tarefa-info"}, avatar(l), el("div", {className: "tarefa-info"},
      el("button", {className: "nome", textContent: l.nome, title: "Ver a conversa", onclick: () => abrirDetalhe(l)}),
      el("span", {className: "sub", textContent: `${cap(l.segmento)}, ${l.cidade}`}),
      nota && el("span", {className: "tarefa-nota", textContent: nota}),
      retorno && el("span", {className: "tarefa-toques", textContent: resumoToques(l)}))),
    el("div", {className: "tarefa-meta"}, seletorStatus(l)),
    el("div", {className: "acoes"},
      retorno && el("button", {type: "button", className: "btn suave", textContent: `Adiar ${plural(passo, "dia", "dias")}`, onclick: () => adiarLead(l, passo)}),
      retorno && el("button", {type: "button", className: "btn suave", textContent: "Não mandar", onclick: () => cancelarFollowup(l)}),
      !retorno && el("button", {type: "button", className: "btn suave", textContent: "Vendi",
        ariaLabel: `Marcar ${l.nome} como vendido`, onclick: async () => { if (await marcarVendido(l)) atualizar(); }}),
      el("button", {type: "button", className: "btn suave", textContent: "Ver conversa", ariaLabel: `Ver a conversa com ${l.nome}`, onclick: () => abrirDetalhe(l)}),
      // conversa em andamento: abre sem texto pronto; o retorno leva a mensagem e pergunta se foi enviada
      retorno ? botaoZap(l) : l.whatsapp && el("button", {type: "button", className: "btn zap", title: "Abrir a conversa no WhatsApp",
        onclick: () => abrirWhatsApp(l, "")}, ico("zap"), "WhatsApp")));
}

function blocoConversas(titulo, dica, leads, retorno) {
  return leads.length > 0 && el("section", {className: "bloco-hoje"},
    el("div", {className: "bloco-topo"}, el("h2", {textContent: titulo}),
      el("span", {className: "qtd", textContent: String(leads.length)}), el("span", {className: "dica", textContent: dica})),
    el("div", {className: "lista-tarefas"}, ...leads.map(l => cartaoConversa(l, retorno))));
}

function renderizarConversas(d) {
  const {voce, ia, retornos} = separarConversas(d);
  document.querySelectorAll(".conta-conversas").forEach(e => { e.textContent = voce.length; e.hidden = !voce.length; });
  $("convSub").textContent = voce.length ? `${plural(voce.length, "cliente espera", "clientes esperam")} você.` : "Nenhum cliente esperando você.";
  const blocos = [
    blocoConversas("É com você", "A IA não mexe nestas conversas.", voce),
    blocoConversas("A IA está cuidando", "Se você escrever pelo celular, ela para.", ia),
    blocoConversas("Retornos para você mandar", "Estes não saem sozinhos.", retornos, true),
    blocoFollowups(d.followups),
  ].filter(Boolean);
  $("convBlocos").replaceChildren(...(blocos.length ? blocos : [el("div", {className: "vazio-p"}, ico("conversa"),
    el("p", {textContent: "Quando um cliente responder, a conversa aparece aqui."}))]));
}

// ---- follow-ups automáticos: quem vai receber, quando e por quê (GET /api/followups)
const ROTULO_SITUACAO = {abordagem: "1ª mensagem", audio: "Áudio", previa: "Prévia", proposta: "Proposta"};
let mostrarTodosFollowups = false, followupsAbertos = false;

function etiquetaFollowup(p) {
  if (p.sistema === "situacao") {
    const ordem = p.total > 1 ? ` · ${p.indice}º de ${p.total}` : "";
    return `${ROTULO_SITUACAO[p.situacao] || p.situacao} + ${p.passo}d${ordem}`;
  }
  if (p.sistema === "marcos") return `1ª mensagem + ${p.passo}d`;
  return "Follow-up padrão";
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
          onclick: () => cancelarFollowup(l)})
      : el("button", {type: "button", className: "btn suave", textContent: "Textos",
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
  return el("details", {className: "bloco-hoje fu-bloco", open: followupsAbertos, ontoggle: e => { followupsAbertos = e.target.open; }},
    el("summary", {}, `Retornos automáticos (${proximos.length})`),
    el("p", {className: "sub", textContent: fu.ativo
      ? `O que sai sozinho nos próximos ${fu.dias} dias, se o cliente não responder antes.`
      : "O retorno automático está desligado: nada disso sai sozinho."}),
    atencao.length && el("div", {className: "pendencias fu-atencao"},
      el("div", {className: "pendencias-tit"},
        `${atencao.length} ${atencao.length === 1 ? "empresa devia receber retorno, mas não vai" : "empresas deviam receber retorno, mas não vão"}`),
      el("ul", {className: "fu-lista"}, ...atencao.map(linhaFollowup))),
    ...[...porDia].map(([dia, itens]) => el("div", {className: "fu-dia"},
      el("h3", {className: "fu-dia-tit", textContent: `${quando(dia)} · ${itens.length}`}),
      el("ul", {className: "fu-lista"}, ...itens.map(linhaFollowup)))),
    proximos.length > visiveis.length && el("button", {type: "button", className: "link",
      textContent: `Mostrar todos (${proximos.length})`,
      onclick: () => { mostrarTodosFollowups = true; renderizarConversas(dadosHoje); }}));
}
