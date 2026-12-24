/* LeadFlow: tela Buscar (filtros, tabela, etapas rápidas, busca Google Maps e progresso). */

// nova busca
SEGMENTOS.forEach(s => $("segs").append(el("label", {}, el("input", {type:"checkbox", value:s}), s)));
$("filtroSeg").oninput = () => {
  const t = $("filtroSeg").value.toLowerCase();
  $("segs").querySelectorAll("label").forEach(l => l.hidden = !l.textContent.includes(t));
};
UFS.forEach(u => $("uf").append(el("option", {value:u, textContent:u})));
$("uf").value = "SP";

const abrirBusca = () => {
  $("buscaErro").textContent = "";
  $("bNotaMin").value = minNotaCfg;
  $("bAvalMin").value = minAvalCfg;
  $("bQualif").checked = minNotaCfg > 0 || minAvalCfg > 0;
  estimar();
  $("busca").showModal();
};
$("novaBusca").onclick = abrirBusca;

async function carregarCidades() {
  $("cidade").replaceChildren(el("option", {textContent:"carregando…"}));
  const r = await fetch("/api/cidades?uf=" + $("uf").value);
  const lista = await r.json();
  if (!r.ok) { $("cidade").replaceChildren(el("option", {textContent:"erro: " + lista.erro})); return; }
  $("cidade").replaceChildren(el("option", {value:"*", textContent:`Todas (${lista.length})`}), ...lista.map(c => el("option", {value:c, textContent:c})));
  $("cidade").selectedIndex = 1;
  estimar();
}
$("uf").onchange = carregarCidades;

function segmentosEscolhidos() {
  const marcados = [...document.querySelectorAll("#segs input:checked")].map(i => i.value);
  return [...new Set([...marcados, ...$("segExtra").value.split(",").map(s => s.trim().toLowerCase()).filter(Boolean)])];
}
function estimar() {
  const nCid = $("cidade").value === "*" ? $("cidade").options.length - 1 : 1;
  const combos = segmentosEscolhidos().length * nCid;
  $("estimativa").textContent = !combos ? "" : `${combos} busca(s), até ${combos * 3} consultas ao Google.` +
    ($("refazer").checked ? " Buscas já feitas serão repetidas." : " Buscas já feitas não gastam nada.");
}
["segs","segExtra","cidade","refazer"].forEach(id => $(id).addEventListener("input", estimar));
$("segs").addEventListener("change", estimar);

$("buscar").onclick = async () => {
  const corpo = {segmentos: segmentosEscolhidos(), uf: $("uf").value, cidade: $("cidade").value, refazer: $("refazer").checked};
  if ($("bQualif").checked) {
    const nm = Number($("bNotaMin").value), am = Math.trunc(Number($("bAvalMin").value));
    if (Number.isFinite(nm) && nm > 0) corpo.nota_min = nm;
    if (Number.isInteger(am) && am > 0) corpo.avaliacoes_min = am;
  }
  if (corpo.cidade === "*" && !confirm("Buscar em todas as cidades do estado? " + $("estimativa").textContent)) return;
  const r = await fetch("/api/buscar", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify(corpo)});
  const d = await r.json();
  if (!r.ok) { $("buscaErro").textContent = d.erro; return; }
  $("refazer").checked = false;
  $("busca").close();
  if (tela !== "leads") irPara("leads");
  acompanhar();
};

let rodava = false;
async function acompanhar() {
  const p = await (await fetch("/api/progresso")).json();
  const uso = `Google este mês: ${p.uso_mes} de ${p.limite} consultas.` + (p.tem_chave ? "" : " Chave GOOGLE_MAPS_API_KEY não configurada.")
    + (p.tem_ia ? "" : " IA desligada: configure RIVER_API_KEY.");
  document.querySelectorAll(".uso").forEach(e => e.textContent = uso);
  $("buscar").disabled = p.rodando;
  if (p.total) {
    $("prog").replaceChildren(
      el("p", {textContent:`${p.feitas} de ${p.total} buscas, ${p.novos} empresas novas, ${p.pulados} já feitas antes. ${p.mensagem}` +
                 (p.rodando ? "" : ` ${plural(p.na_fila, "entrou", "entraram")} na fila de envio.`),
               className: /^(Erro|Parado)/.test(p.mensagem) ? "erro" : ""}),
      el("div", {className:"barra"}, el("div", {style:`width:${Math.round(100 * p.feitas / p.total)}%`})));
  }
  if (p.rodando) { rodava = true; atualizar(); setTimeout(acompanhar, 2500); }
  else if (rodava) { rodava = false; atualizar(); }
}

// etapas rápidas e resumo
const ETAPAS_LEADS = [
  ["", "Todos"],
  ["novo", "Novos"],
  ["quentes", "Quentes"],
  ["contatado", "Contatados"],
  ["sem interesse", "Sem interesse"],
  ["vendido", "Vendidos"],
  ["descartado", "Descartados"],
  ["arquivado", "Arquivados"],
];
function marcarEtapas() {
  $("etapasLeads").querySelectorAll(".etapa-btn").forEach(b => b.setAttribute("aria-pressed", b.dataset.st === filtroStatus));
}
window.definirFiltroStatus = v => { filtroStatus = v; marcarEtapas(); };

function montarEtapasLeads(r) {
  const st = r.status || {};
  const quentes = (st.respondeu || 0) + (st.interessado || 0) + (st.negociando || 0);
  const contagens = {"": r.total || 0, novo: st.novo || 0, quentes, contatado: st.contatado || 0,
    "sem interesse": st["sem interesse"] || 0, vendido: st.vendido || 0, descartado: st.descartado || 0, arquivado: st.arquivado || 0};
  $("arquivarTodos").hidden = !(contagens[""] - contagens.vendido);
  $("etapasLeads").replaceChildren(...ETAPAS_LEADS.filter(([valor]) => !["descartado", "arquivado"].includes(valor) || contagens[valor] || filtroStatus === valor).map(([valor, rotulo]) => {
    const b = el("button", {type:"button", className:"etapa-btn", onclick: () => {
      filtroStatus = valor;
      marcarEtapas();
      carregarLeads();
    }}, rotulo, el("span", {textContent: String(contagens[valor] || 0)}));
    b.dataset.st = valor;
    b.setAttribute("aria-pressed", filtroStatus === valor);
    return b;
  }));
}

async function carregarResumo() {
  const r = await (await fetch("/api/resumo")).json();
  montarEtapasLeads(r);
  opcoes($("fSeg"), "Segmento", r.segmento, cap);
  opcoes($("fCidade"), "Cidade", r.cidade || {});
  const vs = Object.entries(r.versoes || {}).sort((a, b) => b[1].enviadas - a[1].enviadas);
  $("versoes").replaceChildren(
    !vs.length
      ? el("p", {className:"vazio-conv", textContent:"Ainda não há mensagens registradas. Elas passam a contar a partir de agora."})
      : el("table", {className:"tab-versoes"},
          el("thead", {}, el("tr", {}, ...["Mensagem", "Enviadas", "Pessoas responderam", "Interessados"].map(t => el("th", {textContent:t})))),
          el("tbody", {}, ...vs.map(([v, n]) => el("tr", {},
            el("td", {textContent:v}), el("td", {textContent:n.enviadas}),
            ...[n.respostas, n.interessados].map(q => el("td", {textContent:`${q} (${Math.round(100 * q / n.enviadas)}%)`})))))),
  );
}

// filtros e ações por linha
function filtros() {
  const q = new URLSearchParams();
  if ($("fNota").checked) q.set("min_nota", String(minNotaCfg || 4.5));
  if ($("fAval").checked) q.set("min_avaliacoes", String(minAvalCfg > 0 ? minAvalCfg : 50));
  if ($("fZap").checked) q.set("com_whatsapp", "1");
  if (filtroStatus) q.set("status", filtroStatus);
  [["segmento","fSeg"],["cidade","fCidade"],["tipo","fTipo"],["texto","fTexto"]]
    .forEach(([k, id]) => { const v = $(id).value.trim(); if (v) q.set(k, v); });
  return q;
}

function botaoZap(l) {
  return l.whatsapp && el("button", {type:"button", className:"btn zap",
    title: l.status === "novo" ? "Abrir WhatsApp com primeira abordagem" : "Abrir WhatsApp com mensagem de follow-up",
    onclick: () => {
      if (jaAbordado(l) && !confirm(AVISO_REPETIDO)) return;
      if (!confirmarMinimo(l)) return;
      const msg = window.mensagemParaLead(l);
      if (!msg) {
        aviso("Crie a primeira mensagem em Ajustes para usar este botão.",
          {erro: true, acao: {rotulo: "Abrir textos", fn: () => { $("detalhe").close(); irPara("biblioteca"); }}});
        return;
      }
      if (!abrirWhatsApp(l, msg.texto)) return;
      pedirConfirmacao(l, msg.texto, msg.versao, msg.modelo_id, {trocarModelo: true});
    }}, ico("zap"), "WhatsApp");
}
function botaoDescartar(l) {
  if (l.status === "descartado") return null;
  return el("button", {type:"button", className:"btn icone", ariaLabel:"Descartar " + l.nome,
    title:"Tirar da lista (descartar)", onclick: async () => {
      if (!confirm(`Tirar "${l.nome}" da lista?

Ele some das listas e não volta em novas buscas. Para recuperar, abra o filtro "Descartados" e mude o status.`)) return;
      if (await salvar(l.place_id, {status: "descartado"})) { aviso("Lead descartado."); atualizar(); }
    }}, ico("lixeira"));
}
const botaoIA = (l, rotulo = "IA") => el("button", {className:"btn ia", title:"Assistente de IA", onclick: () => abrirIA(l)}, ico("ia"), rotulo);

function seletorStatus(l) {
  const st = el("select", {className:"status", ariaLabel:"Status de " + l.nome},
    ...Object.entries(STATUS).map(([v, t]) => el("option", {value:v, textContent:t})));
  st.value = st.dataset.v = l.status;
  st.onchange = async () => {
    const antes = l.status;
    st.dataset.v = l.status = st.value;
    // Vendido pede o valor (marcarVendido vem de /static/js/vendas.js); cancelou ou não gravou: volta
    const ok = st.value === "vendido" ? await marcarVendido(l) : await salvar(l.place_id, {status: st.value});
    if (!ok) { st.value = st.dataset.v = l.status = antes; return; }
    const hoje = dataHoje();
    if (st.value === "sem interesse" && (!l.proximo_contato || l.proximo_contato <= hoje)) {
      const passo = window.diasCadenciaLead ? window.diasCadenciaLead({toques: Math.max(0, (l.toques || 1) - 1)}) : 3;
      l.proximo_contato = somarDias(hoje, passo);
      if (detLead === l && $("detProx")) $("detProx").value = l.proximo_contato;
      aviso(`Follow-up marcado para ${dataBr(l.proximo_contato)} (+${passo}d).`);
    }
    if (detLead === l) window.carregarPrevisaoFollowup?.(l);
    atualizar();
  };
  return st;
}

function linha(l) {
  const ativo = l.status !== "vendido", d = l.proximo_contato;
  const hoje = dataHoje();
  const atraso = !ativo || !d ? "" : d < hoje ? " atrasado" : d === hoje ? " hoje" : "";
  return el("tr", {},
    el("td", {className:"t-emp"}, el("div", {className:"emp"}, avatar(l), el("div", {},
      el("button", {className:"nome", textContent:l.nome, title:l.nome, onclick: () => abrirDetalhe(l)}),
      el("span", {className:"sub", textContent:`${l.cidade}, ${l.uf}`}),
      estrelas(l),
      l.problemas && el("span", {className:"probs", textContent:l.problemas})))),
    el("td", {className:"t-tipo"}, selo(l.tipo)),
    el("td", {className:"t-prio c"}, el("span", {className:"prio " + nivel(l.prioridade), title:"Prioridade de 0 a 100", style:`--p:${l.prioridade}%`}, String(l.prioridade), el("i", {ariaHidden:"true"}))),
    el("td", {className:"t-st"}, seletorStatus(l)),
    el("td", {className:"t-quando quando" + atraso, textContent:quando(d), title: atraso === " atrasado" ? "Retorno atrasado" : ""}),
    el("td", {className:"t-acoes"}, el("div", {className:"acoes"}, botaoDescartar(l),
      el("button", {className:"btn suave", textContent:"Abrir", ariaLabel:"Abrir " + l.nome, onclick: () => abrirDetalhe(l)}))));
}

const esconderAbordados = () => $("fAbordados").checked && (!filtroStatus || filtroStatus === "novo");
const foiAbordado = l => l.status !== "novo" || abordados.has(l.whatsapp);
const linhasPorSegmento = ls => Object.entries(Object.groupBy(ls, l => l.segmento)).flatMap(([seg, grupo]) => [
  ...($("fSeg").value ? [] : [el("tr", {className:"grupo"}, el("th", {colSpan:6, scope:"colgroup"}, cap(seg),
    el("span", {textContent:`${plural(grupo.length, "empresa", "empresas")}`})))]),
  ...grupo.map(linha),
]);

// os filtros ficam recolhidos: o número evita achar que a lista está completa
function contarFiltros() {
  const n = ["fNota", "fAval", "fZap", "fAbordados"].filter(id => $(id).checked).length + ($("fTipo").value ? 1 : 0);
  $("fMais").textContent = n ? `Mais filtros (${plural(n, "ligado", "ligados")})` : "Mais filtros";
}

let pedidoLista = 0;  // trocar filtro ou tela rápido: só a resposta do último pedido preenche a lista
async function carregarLeads() {
  const pedido = ++pedidoLista;
  contarFiltros();
  const [todos] = await Promise.all([fetch("/api/leads?" + filtros()).then(r => r.json()), esconderAbordados() && carregarAbordados()]);
  if (pedido !== pedidoLista) return;
  const leads = esconderAbordados() ? todos.filter(l => !foiAbordado(l)) : todos;
  const escondidos = todos.length - leads.length;
  $("total").textContent = plural(leads.length, "empresa", "empresas")
    + (escondidos ? `, ${plural(escondidos, "já abordada escondida", "já abordadas escondidas")}` : "")
    + (todos.length >= 2000 ? ", mostrando os 2000 primeiros" : "");
  if (!leads.length) {
    $("lista").replaceChildren(el("tr", {className:"vazio-tr"}, el("td", {colSpan:6, className:"vazio",
      textContent: escondidos ? "Todos os leads com esses filtros já foram abordados. Desmarque \"Esconder já abordados\" para vê-los." :
        "Nenhuma empresa com esses filtros. Clique em Nova busca ou limpe os filtros."})));
    return;
  }
  $("lista").replaceChildren(...linhasPorSegmento(leads));
}

function atualizar() {
  carregarResumo();
  if (tela === "hoje" || tela === "conversas") window.carregarHoje?.();
  else if (tela === "leads") { carregarLeads(); carregarAbordados(); }
}

let atraso;
$("fTexto").addEventListener("input", () => { clearTimeout(atraso); atraso = setTimeout(carregarLeads, 300); });
["fSeg","fCidade","fTipo"].forEach(id => $(id).addEventListener("change", () => carregarLeads()));
$("fNota").onchange = () => { localStorage.setItem("notaAlta", $("fNota").checked ? "1" : "0"); carregarLeads(); };
$("fAval").onchange = () => { localStorage.setItem("minAvaliacoes", $("fAval").checked ? "1" : "0"); carregarLeads(); };
$("fZap").onchange = () => { localStorage.setItem("soWhatsapp", $("fZap").checked ? "1" : "0"); carregarLeads(); };
$("fAbordados").onchange = () => { localStorage.setItem("esconderAbordados", $("fAbordados").checked ? "1" : "0"); carregarLeads(); };
$("arquivarTodos").onclick = async () => {
  if (!confirm(`Arquivar todos os leads e começar do zero?

Os leads saem das listas (menos os vendidos) e todas as campanhas são encerradas. Nada é apagado: eles ficam no filtro "Arquivados", e quem já recebeu mensagem não é abordado de novo.`)) return;
  try {
    const r = await api("/api/arquivar-leads", {});
    aviso(`${r.arquivados} lead(s) arquivado(s).`);
    window.definirFiltroStatus("");
    atualizar();
  } catch (e) { aviso(e.message, {erro: true}); }
};
$("exportar").onclick = () => location.href = "/api/export.csv?" + filtros();

// menu "⋯" do topo: fecha ao clicar fora, ao escolher uma ação ou com Esc
document.addEventListener("click", e => {
  document.querySelectorAll("details.mais[open]").forEach(m => { if (!m.contains(e.target) || e.target.closest(".mais-lista button")) m.open = false; });
});
document.addEventListener("keydown", e => {
  const menu = e.key === "Escape" && document.querySelector("details.mais[open]");
  if (menu) { menu.open = false; menu.querySelector("summary").focus(); }
});
