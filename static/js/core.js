/* LeadFlow: núcleo compartilhado do frontend (constantes, DOM, formatação, API, navegação e config). */

const SEGMENTOS = [
  // Segmentos originais (não renomeie: o histórico de buscas já feitas usa o texto exato)
  "dentista","advogado","clínica estética","academia","pet shop","clínica veterinária","oficina mecânica",
  "salão de beleza","barbearia","nutricionista","psicólogo","fisioterapeuta","contador","imobiliária","restaurante",
  "hamburgueria","pizzaria","padaria","confeitaria","escola de idiomas","autoescola","clínica médica",
  "dermatologista","ortopedista","pediatra","esteticista","manicure","estúdio de tatuagem","loja de roupas",
  "floricultura","marcenaria","vidraçaria","serralheria","eletricista","encanador","dedetizadora","lava jato",
  "borracharia","auto elétrica","chaveiro","gráfica","fotógrafo","buffet","espaço de eventos","personal trainer",
  "estúdio de pilates","ótica","despachante","arquiteto","engenheiro civil","estética automotiva",
  "assistência técnica celular","móveis planejados",
  // Beleza e bem-estar
  "design de sobrancelhas","extensão de cílios","depilação","micropigmentação","podólogo","massoterapeuta","spa",
  // Saúde
  "fonoaudiólogo","ortodontista","acupuntura","quiropraxia","laboratório de prótese dentária","terapeuta ocupacional",
  // Pets
  "banho e tosa","adestrador","hotel para cães","agropecuária",
  // Casa e reformas
  "pintor","gesseiro","instalação de ar condicionado","desentupidora","paisagismo","piscinas","energia solar",
  "calhas","toldos","portão automático","câmeras de segurança","marmoraria","material de construção","tapeçaria",
  "limpeza de estofados","lavanderia","conserto de eletrodomésticos",
  // Automotivo
  "funilaria","auto peças","alinhamento e balanceamento","som automotivo","insulfilm","oficina de motos","guincho",
  // Comida e bebida
  "açaí","sorveteria","marmitaria","doceria","lanchonete","pastelaria","cafeteria","churrascaria","açougue",
  "hortifruti","distribuidora de bebidas","adega","revenda de gás","distribuidora de água",
  // Educação e esporte
  "reforço escolar","escola de música","escola de dança","escola de natação","artes marciais","crossfit","creche",
  "curso profissionalizante",
  // Eventos
  "decoração de festas","aluguel de brinquedos","cerimonialista","aluguel de trajes","bolos personalizados","dj",
  // Outros serviços e comércio
  "costureira","sapateiro","relojoaria","bicicletaria","papelaria","assistência técnica de informática",
  "corretor de seguros","fretes e mudanças","transporte escolar","loja de móveis"
];
const UFS = "AC AL AP AM BA CE DF ES GO MA MT MS MG PA PB PR PE PI RJ RN RS RO RR SC SP SE TO".split(" ");
const STATUS = {"novo":"Novo", "contatado":"Contatado", "respondeu":"Respondeu", "interessado":"Interessado",
                "negociando":"Negociando", "vendido":"Vendido", "sem interesse":"Sem interesse", "descartado":"Descartado"};
const TIPOS = {sem_site:"Sem site", so_rede_social:"Só rede social", site_ruim:"Site ruim"};
const MSG = `Olá, tudo bem? Me chamo Yohan Parrela, sou desenvolvedor de sites aqui de Bauru.

Conheci a barbearia de vocês pelo Google e tive uma ideia de site profissional que valorizaria o trabalho de vocês, apresentando os serviços e facilitando os agendamentos pelo WhatsApp.

Posso preparar uma demonstração gratuita e enviar aqui para vocês conhecerem, sem compromisso?`;
const ICO = {
  logo:'<rect x="2" y="13" width="5.5" height="9" rx="2.75" fill="currentColor" stroke="none"/><rect x="9.25" y="7" width="5.5" height="15" rx="2.75" fill="currentColor" stroke="none"/><rect x="16.5" y="2" width="5.5" height="20" rx="2.75" fill="currentColor" stroke="none"/>',
  maleta:'<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M3 13h18"/>',
  agenda:'<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M8 3v4M16 3v4M3 10h18"/>',
  ajustes:'<path d="M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1"/><circle cx="15" cy="6" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="18" r="2"/>',
  busca:'<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
  baixar:'<path d="M12 3v12m-5-5 5 5 5-5M4 21h16"/>',
  predio:'<rect x="4" y="3" width="16" height="18" rx="1"/><path d="M9 7h1M14 7h1M9 11h1M14 11h1M9 15h1M14 15h1M10 21v-3h4v3"/>',
  conversa:'<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/><path d="M8.5 12h.01M12 12h.01M15.5 12h.01"/>',
  ok:'<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
  info:'<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/>',
  zap:'<path d="M3.5 20.5l1.3-4.2A8.5 8.5 0 1 1 7.9 19.4z"/><path d="M9 8.5c0 3.6 2.9 6.5 6.5 6.5l1-1.6-2.1-1-1 .9a4.6 4.6 0 0 1-2.6-2.6l.9-1-1-2.1z"/>',
  ia:'<path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"/><path d="M19 15l.7 2 2 .7-2 .7-.7 2-.7-2-2-.7 2-.7z"/>',
  mais:'<circle cx="5" cy="12" r="1.2" fill="currentColor"/><circle cx="12" cy="12" r="1.2" fill="currentColor"/><circle cx="19" cy="12" r="1.2" fill="currentColor"/>',
  x:'<path d="M6 6l12 12M18 6 6 18"/>',
  seta:'<path d="M5 12h14m-5-5 5 5-5 5"/>',
  alvo:'<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1" fill="currentColor"/>',
  dinheiro:'<rect x="2.5" y="6" width="19" height="12" rx="2"/><circle cx="12" cy="12" r="2.5"/><path d="M6 9.5v5M18 9.5v5"/>',
  lixeira:'<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
  livro:'<path d="M4 19V5a2 2 0 0 1 2-2h14v15H6a2 2 0 0 0-2 2 2 2 0 0 0 2 2h14"/><path d="M8 7h8"/>',
};

const $ = id => document.getElementById(id);
const el = (tag, props = {}, ...filhos) => {
  const e = Object.assign(document.createElement(tag), props);
  e.append(...filhos.filter(Boolean));
  return e;
};
function ico(nome) {
  const t = document.createElement("template");
  t.innerHTML = `<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${ICO[nome]}</svg>`;
  return t.content.firstChild;
}
function comIcones(raiz) {
  raiz.querySelectorAll("[data-ico]").forEach(e => e.prepend(ico(e.dataset.ico)));
  raiz.querySelectorAll("[data-fecha]").forEach(b => b.onclick = () => b.closest("dialog").close());
}
comIcones(document);
// clicar fora fecha a busca e os detalhes (no IA não, para não perder o texto)
for (const d of [$("busca"), $("detalhe")]) d.addEventListener("click", e => { if (e.target === d) d.close(); });

// fetch com o formato padrão de erro das rotas ({erro, codigo})
async function api(url, corpo) {
  let r;
  try {
    const envio = corpo instanceof File
      ? {headers:{"Content-Type":"application/octet-stream"}, body:corpo}
      : {headers:{"Content-Type":"application/json"}, body:JSON.stringify(corpo)};
    r = await fetch(url, corpo === undefined ? {} : {method:"POST", ...envio});
  } catch {
    throw Object.assign(new Error("O LeadFlow parou de responder. Ele está aberto no terminal?"), {codigo:"rede"});
  }
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(d.erro || `Algo deu errado (erro ${r.status}).`), {codigo:d.codigo || "", status:r.status});
  return d;
}

// estado de navegação e formatação
let tela = "hoje";  // hoje | leads | config | prospeccao | biblioteca | vendas
const TELAS = {hoje:"telaHoje", leads:"telaLeads", config:"telaConfig", prospeccao:"telaProsp", biblioteca:"telaBiblio", vendas:"telaVendas"};
let filtroStatus = "";  // "" | "novo" | "quentes" | "contatado" | "sem interesse" | "vendido"
const dataHoje = () => new Date().toLocaleDateString("sv");  // AAAA-MM-DD no fuso local
const dataBr = s => s ? s.split("-").reverse().join("/") : "";
const somarDias = (iso, dias) => { const d = new Date(iso + "T00:00"); d.setDate(d.getDate() + dias); return d.toLocaleDateString("sv"); };
const dataExtenso = iso => {
  const d = new Date(iso + "T00:00");
  return cap(d.toLocaleDateString("pt-BR", {weekday:"long", day:"2-digit", month:"long"}));
};
// centavos → "R$ 1.200" ou "R$ 1.200,50"
const reais = c => "R$ " + (c / 100).toLocaleString("pt-BR", {minimumFractionDigits: c % 100 ? 2 : 0, maximumFractionDigits: 2});
const cap = s => s ? s.charAt(0).toUpperCase() + s.slice(1) : "";
const DIAS = ["Dom","Seg","Ter","Qua","Qui","Sex","Sáb"], MESES = "jan fev mar abr mai jun jul ago set out nov dez".split(" ");
function quando(s) {
  if (!s) return "—";
  const d = new Date(s + "T00:00"), dif = Math.round((d - new Date(dataHoje() + "T00:00")) / 864e5);
  if (dif === 0) return "Hoje";
  if (dif === 1) return "Amanhã";
  if (dif === -1) return "Ontem";
  return `${DIAS[d.getDay()]}, ${String(d.getDate()).padStart(2, "0")} ${MESES[d.getMonth()]}`;
}
const iniciais = n => (n || "?").split(/\s+/).filter(w => w.length > 2 || /^\p{Lu}/u.test(w))
  .slice(0, 2).map(w => w[0]).join("").toUpperCase() || "?";
const nivel = p => p >= 80 ? "alta" : p >= 50 ? "media" : "baixa";
const selo = t => el("span", {className:"selo " + t, textContent:TIPOS[t] || t});
const avatar = l => el("span", {className:"avatar", ariaHidden:"true", textContent:iniciais(l.nome)});

function estrelas(l) {
  if (!l.nota) return el("span", {className:"nota-g", textContent:"Sem avaliações"});
  const s = el("span", {className:"estrelas", ariaHidden:"true", textContent:"★★★★★"});
  s.style.setProperty("--p", l.nota * 20 + "%");
  return el("span", {className:"nota-g"}, s, `${l.nota.toFixed(1).replace(".", ",")} (${l.avaliacoes} avaliações)`);
}

function opcoes(sel, todos, contagem, rotulo = s => s) {
  const atual = sel.value;
  sel.replaceChildren(
    el("option", {value:"", textContent:todos}),
    ...Object.entries(contagem).filter(([k]) => k && k !== "null").map(([k, n]) => el("option", {value:k, textContent:`${rotulo(k)} (${n})`})),
  );
  sel.value = atual;
  if (sel.selectedIndex < 0) sel.value = "";
}

// preferências de filtro e mínimos de qualificação
$("fNota").checked = localStorage.getItem("notaAlta") !== "0";
$("fAval").checked = localStorage.getItem("minAvaliacoes") !== "0";
$("fZap").checked = localStorage.getItem("soWhatsapp") === "1";
$("fAbordados").checked = localStorage.getItem("esconderAbordados") === "1";
let abrirEmZap = "desktop", minNotaCfg = 4.5, minAvalCfg = 50;
window.setAbrirEmZap = v => { abrirEmZap = v === "web" ? "web" : "desktop"; };
window.setMinimos = (nota, aval) => {
  minNotaCfg = Number.isFinite(Number(nota)) ? Number(nota) : 4.5;
  minAvalCfg = Number.isInteger(Number(aval)) ? Number(aval) : 50;
  $("fNotaTxt").textContent = minNotaCfg > 0 ? `Só nota acima de ${String(minNotaCfg).replace(".", ",")}` : "Só nota acima de 4,5";
  $("fAvalTxt").textContent = minAvalCfg > 0 ? `Mín. ${minAvalCfg} avaliações` : "Mín. 50 avaliações";
  if ($("bNotaMin")) $("bNotaMin").value = minNotaCfg;
  if ($("bAvalMin")) $("bAvalMin").value = minAvalCfg;
};
function abaixoDoMinimo(l) {
  if (l.status !== "novo") return false;
  if (minNotaCfg > 0 && (l.nota == null || Number(l.nota) <= minNotaCfg)) return true;
  if (minAvalCfg > 0 && (Number(l.avaliacoes) || 0) < minAvalCfg) return true;
  return false;
}
function confirmarMinimo(l) {
  if (!abaixoDoMinimo(l)) return true;
  const notaTxt = l.nota != null ? String(l.nota).replace(".", ",") : "sem nota";
  const avalTxt = l.avaliacoes || 0;
  return confirm(`${l.nome} tem nota ${notaTxt} e ${avalTxt} avaliações (abaixo do mínimo de > ${String(minNotaCfg).replace(".", ",")} e ${minAvalCfg} avaliações). Abrir o WhatsApp mesmo assim?`);
}

// navegação
function irPara(v) {
  tela = v;
  const navAlvo = v === "biblioteca" ? "prospeccao" : v;
  document.querySelectorAll(".nav").forEach(b => b.dataset.view === navAlvo ? b.setAttribute("aria-current", "page") : b.removeAttribute("aria-current"));
  for (const [nome, id] of Object.entries(TELAS)) $(id).hidden = nome !== v;
  if (v === "hoje") { window.carregarHoje?.(); return; }
  if (v === "leads") { carregarResumo(); carregarLeads(); carregarAbordados(); return; }
  window.aoAbrirTela?.(v);
}
document.querySelectorAll(".nav").forEach(b => b.onclick = () => irPara(b.dataset.view));

// avisos rápidos (popover acima de diálogos abertos)
function aviso(texto, {erro = false, acao = null, segundos = erro ? 8 : 5} = {}) {
  const caixa = $("avisos");
  const item = el("div", {className: "aviso" + (erro ? " erro" : ""), role: erro ? "alert" : "status"}, el("span", {textContent: texto}));
  const tirar = () => { item.remove(); if (!caixa.children.length && caixa.matches(":popover-open")) caixa.hidePopover(); };
  if (acao) item.append(el("button", {type:"button", textContent:acao.rotulo, onclick: () => { tirar(); acao.fn(); }}));
  caixa.append(item);
  if (caixa.matches(":popover-open")) caixa.hidePopover();
  caixa.showPopover();
  setTimeout(tirar, segundos * 1000);
}

// gravação de lead e configurações
async function salvar(id, dados) {
  try {
    const r = await fetch("/api/leads/" + encodeURIComponent(id), {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify(dados)});
    if (r.ok) return true;
    const d = await r.json().catch(() => ({}));
    aviso(d.erro || `Não foi possível salvar (erro ${r.status}). Tente de novo.`, {erro: true});
  } catch {
    aviso("Não foi possível salvar: o LeadFlow parou de responder. Ele está aberto no terminal?", {erro: true});
  }
  return false;
}

$("msg").value = localStorage.getItem("msgFixa") || MSG;
$("msg").oninput = () => localStorage.setItem("msgFixa", $("msg").value);

async function salvarConfig(dados) {
  try {
    const r = await fetch("/api/config", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify(dados)});
    if (r.ok) return true;
    aviso((await r.json().catch(() => ({}))).erro || `Não foi possível salvar as configurações (erro ${r.status}).`, {erro: true});
  } catch { aviso("Não foi possível salvar as configurações: o LeadFlow parou de responder.", {erro: true}); }
  return false;
}

async function carregarConfig() {
  const local = localStorage.getItem("vendedor") || "";
  $("vendedor").value = local;
  try {
    const r = await fetch("/api/config");
    if (!r.ok) return;
    const cfg = await r.json();
    if (cfg.abrir_em) abrirEmZap = cfg.abrir_em;
    if ("min_nota" in cfg || "min_avaliacoes" in cfg) window.setMinimos(cfg.min_nota ?? 4.5, cfg.min_avaliacoes ?? 50);
    if (cfg.cadencia_followup) window.atualizarCadenciaLocal?.(cfg.cadencia_followup);
    if (!cfg.vendedor && local) {
      if (await salvarConfig({vendedor: local})) localStorage.removeItem("vendedor");
    } else {
      $("vendedor").value = cfg.vendedor;
      localStorage.removeItem("vendedor");
    }
  } catch { /* sem resposta: fica o valor deste navegador */ }
}
let atrasoPerfil;
$("vendedor").oninput = () => { clearTimeout(atrasoPerfil); atrasoPerfil = setTimeout(() => salvarConfig({vendedor: $("vendedor").value}), 600); };

// renderização e abertura do WhatsApp (aceita objeto lead ou string de número; nunca conta como envio)
function renderizarModelo(texto, l) {
  const nota = l.nota != null ? String(l.nota).replace(".", ",") : "";
  const vals = {
    empresa: l.nome || "", nome: l.nome || "", segmento: (l.segmento || "").toLowerCase(),
    cidade: l.cidade || "", nota, avaliacoes: l.avaliacoes != null ? String(l.avaliacoes) : "",
  };
  return String(texto || "").replace(/\{([^{}]*)\}/g, (m, k) => (k in vals ? vals[k] : m));
}
function abrirWhatsApp(alvo, texto) {
  if (alvo?.descadastrado) {
    aviso("Este número pediu para não receber mais mensagens.", {erro:true});
    return false;
  }
  const numero = typeof alvo === "string" ? alvo : alvo?.whatsapp;
  if (!numero) return false;
  const t = encodeURIComponent((texto || "").trim());
  if (abrirEmZap === "web") window.open(`https://web.whatsapp.com/send?phone=${numero}&text=${t}`, "leadflowWhatsApp");
  else location.href = `whatsapp://send?phone=${numero}&text=${t}`;
  return true;
}
const textoFixo = l => renderizarModelo($("msg").value, l);

// celulares que já receberam abordagem: alerta antes de reabordar outro lead com o mesmo celular
let abordados = new Set();
async function carregarAbordados() {
  try {
    const ls = await (await fetch("/api/leads")).json();
    abordados = new Set(ls.filter(x => x.status !== "novo" && x.whatsapp).map(x => x.whatsapp));
  } catch { /* sem a lista, o aviso só não aparece; o servidor continua registrando certo */ }
}
const jaAbordado = l => l.status === "novo" && abordados.has(l.whatsapp);
const AVISO_REPETIDO = "Este celular já recebeu uma abordagem por outra empresa da lista. Abrir o WhatsApp mesmo assim?";
