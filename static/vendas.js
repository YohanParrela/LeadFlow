/* LeadFlow: vendas — caixinha do valor, tela Vendas e linha da venda nos detalhes.
   Usa $, el, ico, aviso, dataBr, reais, HOJE e carregarResumo do index.html e api, comIcones de /static/prospeccao.js.
   Dinheiro chega e sai da API em centavos. */

// "1200", "1.200", "1200,50", "1.200,50" → centavos; vazio, negativo ou com letras → null
function paraCentavos(texto) {
  const t = String(texto ?? "").trim();
  if (!/^(\d{1,3}(\.\d{3})+|\d+)(,\d{1,2})?$/.test(t)) return null;
  const [inteiro, frac = ""] = t.replaceAll(".", "").split(",");
  return Number(inteiro) * 100 + Number(frac.padEnd(2, "0"));
}
const paraCampo = c => c ? (c / 100).toLocaleString("pt-BR", {minimumFractionDigits: c % 100 ? 2 : 0}) : "";
const textoVenda = v => reais(v.valor_site) + (v.mensalidade ? ` + ${reais(v.mensalidade)}/mês` : "");
const rotaLead = id => "/api/leads/" + encodeURIComponent(id);
const rotaVenda = id => "/api/vendas/" + encodeURIComponent(id);

// ---------- caixinha ----------
document.body.insertAdjacentHTML("beforeend", `
<dialog id="venda" aria-labelledby="vTitulo" aria-describedby="vSub"><form class="corpo" id="vForm" novalidate>
  <button class="btn icone fechar" type="button" data-fecha data-ico="x" aria-label="Fechar"></button>
  <h2 id="vTitulo">Venda</h2>
  <span class="sub" id="vSub">Quanto você cobrou? Entra no "Ganho este mês".</span>
  <div class="dupla-venda">
    <div><label for="vSite">Valor do site (R$)</label><input id="vSite" inputmode="decimal" autocomplete="off" placeholder="Ex.: 1.200"></div>
    <div><label for="vMensal">Mensalidade (R$)</label><input id="vMensal" inputmode="decimal" autocomplete="off" placeholder="Vazio se não tiver"></div>
  </div>
  <div id="vDataBloco" hidden><label for="vData">Data da venda</label><input type="date" id="vData"></div>
  <p id="vErro" class="erro" role="alert"></p>
  <div class="botoes">
    <button class="btn primario" type="submit">Salvar venda</button>
    <button class="btn" type="button" data-fecha>Cancelar</button>
  </div>
</form></dialog>`);
comIcones($("venda"));

let respostaVenda = null;
$("vForm").onsubmit = e => {
  e.preventDefault();
  const site = paraCentavos($("vSite").value);
  const mensal = $("vMensal").value.trim() ? paraCentavos($("vMensal").value) : 0;
  const erro = !site ? "Digite o valor do site, por exemplo 1.200 ou 1200,50."
    : mensal === null ? "Mensalidade inválida. Deixe vazio se não tiver."
    : !$("vDataBloco").hidden && !$("vData").value ? "Escolha a data da venda." : "";
  $("vErro").textContent = erro;
  if (erro) return;
  respostaVenda = {valor_site: site, mensalidade: mensal};
  if (!$("vDataBloco").hidden) respostaVenda.vendido_em = $("vData").value;
  $("venda").close();
};

// abre a caixinha; devolve {valor_site, mensalidade[, vendido_em]} ou null se cancelar
function pedirVenda(lead, venda = null, {comData = false} = {}) {
  respostaVenda = null;
  $("vTitulo").textContent = "Venda: " + lead.nome;
  $("vSite").value = venda ? paraCampo(venda.valor_site) : "";
  $("vMensal").value = venda ? paraCampo(venda.mensalidade) : "";
  $("vDataBloco").hidden = !comData;
  $("vData").value = venda?.vendido_em || HOJE;
  $("vData").max = HOJE;
  $("vErro").textContent = "";
  $("venda").showModal();
  $("vSite").focus();
  return new Promise(ok => $("venda").addEventListener("close", () => ok(respostaVenda), {once: true}));
}

// status → Vendido. Se o lead já teve venda, ela volta sem perguntar; senão pede o valor.
async function marcarVendido(l) {
  try {
    await api(rotaLead(l.place_id), {status: "vendido"});
    const v = (await api("/api/vendas")).vendas.find(x => x.place_id === l.place_id);
    if (v) aviso(`A venda voltou para a conta: ${textoVenda(v)}. Dá para editar em Vendas.`);
    return true;
  } catch (e) {
    if (e.codigo !== "venda_sem_valor") { aviso(e.message, {erro: true}); return false; }
  }
  const venda = await pedirVenda(l);
  if (!venda) return false;
  try {
    await api(rotaLead(l.place_id), {status: "vendido", venda});
    aviso(`Venda registrada: ${textoVenda(venda)}.`);
    return true;
  } catch (e) {
    aviso(e.message, {erro: true});
    return false;
  }
}

async function editarVenda(lead, venda) {
  const nova = await pedirVenda(lead, venda, {comData: true});
  if (!nova) return false;
  try {
    await api(rotaVenda(lead.place_id), nova);
  } catch (e) {
    aviso(e.message, {erro: true});
    return false;
  }
  aviso("Venda salva.");
  carregarResumo();
  return true;
}

async function mensalidadeFim(v, fim) {
  try {
    await api(rotaVenda(v.place_id), {mensalidade_fim: fim});
  } catch (e) {
    aviso(e.message, {erro: true});
    return;
  }
  aviso(fim ? `Mensalidade de ${v.nome} encerrada. Este mês ainda conta.` : `Mensalidade de ${v.nome} reaberta.`);
  carregarResumo();
  aoAbrirVendas();
}

// ---------- detalhes do lead ----------
function linhaVenda(l) {
  const p = el("p", {className: "venda-det", textContent: "Venda: carregando…"});
  api("/api/vendas").then(r => {
    const v = r.vendas.find(x => x.place_id === l.place_id);
    const editar = el("button", {className: "link", type: "button", textContent: v ? "Editar" : "Preencher valor",
      onclick: async () => { if (await editarVenda(l, v)) p.replaceWith(linhaVenda(l)); }});
    p.replaceChildren(v ? `Venda: ${textoVenda(v)} · ${dataBr(v.vendido_em)} ` : "Venda sem valor. ", editar);
  }).catch(() => p.remove());
  return p;
}

// ---------- tela Vendas ----------
$("telaVendas").innerHTML = `
  <header>
    <div class="titulo">
      <h1>Vendas</h1>
      <p class="lead-sub">Quanto os sites e as mensalidades já renderam. A mensalidade conta todo mês, a partir do mês seguinte à venda, até você encerrar.</p>
    </div>
  </header>
  <div class="kpis" id="vKpis"></div>
  <div id="vSemValor"></div>
  <div id="vLista"></div>`;

const kpi = (rotulo, valor, sub, icone, destaque = false) => el("div", {className: "kpi" + (destaque ? " destaque" : "")}, ico(icone),
  el("div", {}, el("span", {textContent: rotulo}), el("b", {textContent: valor}), sub && el("small", {textContent: sub})));

window.aoAbrirVendas = async function aoAbrirVendas() {
  let r;
  try {
    r = await api("/api/vendas");
  } catch (e) {
    $("vLista").replaceChildren(el("p", {className: "vazio-p erro", textContent: e.message}));
    return;
  }
  const n = (q, um, varios) => `${q} ${q === 1 ? um : varios}`;
  $("vKpis").replaceChildren(
    kpi("Este mês", reais(r.mes.total), `sites ${reais(r.mes.sites)} · mensalidades ${reais(r.mes.mensalidades)}`, "dinheiro", true),
    kpi("Total ganho", reais(r.total), n(r.vendas.length + r.sem_valor.length, "venda", "vendas") +
      (r.sem_valor.length ? ` (${r.sem_valor.length} sem valor)` : ""), "ok"),
    kpi("Mensalidades ativas", reais(r.ativas.valor) + "/mês", n(r.ativas.clientes, "cliente", "clientes"), "agenda"));
  $("vSemValor").replaceChildren(...r.sem_valor.length ? [el("div", {className: "sem-valor"},
    el("b", {textContent: "Vendas sem valor: "}), "estes leads já estavam como Vendido. Preencha para entrarem na soma.",
    el("ul", {}, ...r.sem_valor.map(s => el("li", {}, s.nome || "Sem nome", " ",
      el("button", {className: "link", type: "button", textContent: "Preencher",
        onclick: async () => { if (await editarVenda(s, null)) aoAbrirVendas(); }})))))] : []);
  if (!r.vendas.length) {
    $("vLista").replaceChildren(el("div", {className: "vazio-p"}, ico("dinheiro"),
      el("p", {textContent: "Nenhuma venda ainda. Quando você marcar um lead como Vendido, o valor do site e da mensalidade aparece aqui."})));
    return;
  }
  $("vLista").replaceChildren(el("div", {className: "tabela"}, el("table", {},
    el("thead", {}, el("tr", {}, ...["Empresa", "Data", "Site", "Mensalidade"].map(t => el("th", {textContent: t})),
      el("th", {}, el("span", {className: "sr", textContent: "Ações"})))),
    el("tbody", {}, ...r.vendas.map(linhaTabela)))));
};

// no celular a tabela vira cartão e cada célula mostra o rótulo (data-r) antes do valor
function celula(rotulo, conteudo) {
  const td = el("td", {}, conteudo);
  td.dataset.r = rotulo;
  return td;
}

function linhaTabela(v) {
  const mensal = !v.mensalidade ? "—"
    : v.mensalidade_fim ? el("span", {}, `${reais(v.mensalidade)}/mês `, el("span", {className: "sub",
        textContent: `encerrada em ${dataBr(v.mensalidade_fim)}`}),
        el("button", {className: "link", type: "button", textContent: "reabrir", onclick: () => mensalidadeFim(v, "")}))
    : `${reais(v.mensalidade)}/mês`;
  return el("tr", {},
    el("td", {className: "v-emp"}, el("b", {textContent: v.nome || "Sem nome"}), el("span", {className: "sub", textContent: v.cidade || ""})),
    celula("Data", dataBr(v.vendido_em)),
    celula("Site", reais(v.valor_site)),
    celula("Mensalidade", mensal),
    el("td", {className: "v-acoes"}, el("div", {className: "botoes-v"},
      el("button", {className: "btn", type: "button", textContent: "Editar",
        onclick: async () => { if (await editarVenda(v, v)) aoAbrirVendas(); }}),
      v.mensalidade > 0 && !v.mensalidade_fim && el("button", {className: "btn", type: "button", textContent: "Encerrar mensalidade",
        onclick: () => mensalidadeFim(v, HOJE)}))));
}
