/* LeadFlow: Biblioteca de mensagens (modelos + sequência de retornos por dia) e áudios (upload/player). */

let leadExemplo = null, editando = null, aoSalvarModelo = null;

async function exemploLead() {
  if (leadExemplo) return leadExemplo;
  try {
    const ls = await api("/api/leads?status=novo&nota_alta=1");
    leadExemplo = ls.find(l => l.whatsapp && l.cidade) || ls[0] || (await api("/api/leads"))[0] || null;
  } catch { leadExemplo = null; }
  return leadExemplo;
}

// a antiga mensagem fixa ficava só neste navegador: vai para a Biblioteca uma vez, sem perder o texto
async function migrarMensagemFixa() {
  const texto = (localStorage.getItem("msgFixa") || "").trim();
  if (texto) {
    const ativas = await api("/api/modelos?etapa=abordagem");
    const igual = ativas.find(m => m.texto.trim() === texto);
    const id = igual?.id ?? (await api("/api/modelos", {nome:`Mensagem do WhatsApp ${dataBr(dataHoje())}`, etapa:"abordagem", texto})).id;
    if (cfgProsp.modelo_whatsapp_id == null && await salvarConfig({modelo_whatsapp_id: id})) cfgProsp.modelo_whatsapp_id = id;
    await window.recarregarMensagens();
  }
  localStorage.removeItem("msgFixa");
  localStorage.removeItem("fixaNaBiblioteca");
}

const PASSO_SITUACAO_PADRAO = 3;
const passoSituacao = m => m.dias_situacao ?? PASSO_SITUACAO_PADRAO;
let passosPorSituacao = {};

// próximo prazo sugerido ao adicionar mais um follow-up na situação (3, 7, 15, 30...)
function sugerirPasso(contexto) {
  const usados = passosPorSituacao[contexto] || [];
  return [3, 7, 15, 30].find(d => !usados.includes(d)) ?? Math.max(...usados) + 15;
}

// um painel só: a linha da primeira mensagem conta em dias; áudio, prévia e proposta contam do próprio envio
function renderizarFollowups(ativos) {
  passosPorSituacao = {};
  const chip = (m, dias) => el("button", {type:"button", className:"seq-chip ativo", title:`Editar "${m.nome}"`,
    textContent: dias == null ? `✓ ${m.nome}` : `✓ ${dias}d`, onclick:() => editarModelo(m)});
  const novo = (texto, ...args) => el("button", {type:"button", className:"seq-chip", textContent:texto,
    title:"Criar follow-up", onclick:() => editarModelo(null, "retorno", ...args)});
  const linhaFu = (rotulo, ...chips) => el("div", {className:"seq-ret"}, el("span", {textContent:rotulo}), ...chips);
  const daPrimeira = ativos.filter(m => !m.contexto_retorno);
  const usados = new Set(daPrimeira.map(m => m.dias_retorno));
  const linhas = [linhaFu("Primeira mensagem",
    ...daPrimeira.map(m => chip(m, m.dias_retorno)),
    ...DIAS_RETORNO_PRESETS.filter(d => !usados.has(d)).map(d => novo(`+ ${d}d`, d)),
    novo("+ Outro dia", ""))];
  for (const [contexto, rotulo] of Object.entries(CONTEXTOS_RETORNO)) {
    const doCtx = ativos.filter(m => m.contexto_retorno === contexto).sort((a, b) => passoSituacao(a) - passoSituacao(b) || a.id - b.id);
    passosPorSituacao[contexto] = doCtx.map(passoSituacao);
    if (contexto === "abordagem" && !doCtx.length) continue;  // repetiria a linha da primeira mensagem
    linhas.push(linhaFu(rotulo, ...doCtx.map(m => chip(m, passoSituacao(m))), novo(`+ ${sugerirPasso(contexto)}d`, null, contexto)));
  }
  $("bFollowups").replaceChildren(
    el("h2", {textContent:"Follow-ups"}),
    el("p", {className:"sub"}, "Saem sozinhos se o cliente não responder, contando os dias depois de cada envio. ",
      cfgProsp.auto_followup_ativo ? "Ligado." : el("button", {type:"button", className:"link", textContent:"Está desligado: ligar", onclick: async () => { await guardarCfg({auto_followup_ativo:true}); carregarBiblioteca(); }})),
    ...linhas);
}

function formatarBytes(n) {
  if (!n || n < 1024) return `${n || 0} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1).replace(".", ",")} MB`;
}

function cartaoAudio(a) {
  const info = [a.formato && a.formato.toUpperCase(), a.bytes && formatarBytes(a.bytes)].filter(Boolean).join(" · ");
  return el("article", {className:"cartao-p audio-card" + (a.arquivado ? " apagado" : "")},
    el("div", {className:"topo"},
      el("h3", {textContent:a.nome}),
      info && el("span", {className:"selo etapa", textContent:info})),
    el("audio", {className:"audio-player", controls:true, preload:"none", src:`/api/audios/${a.id}/arquivo`}),
    el("div", {className:"botoes"},
      el("button", {className:"btn", type:"button", textContent:"Renomear", onclick: () => renomearAudio(a)}),
      el("button", {className:"btn", type:"button", textContent:a.arquivado ? "Restaurar" : "Arquivar",
        onclick: () => arquivarAudio(a, !a.arquivado)})));
}

async function renomearAudio(a) {
  const novo = prompt("Novo nome para o áudio:", a.nome);
  if (novo === null || !novo.trim() || novo.trim() === a.nome) return;
  try { await api(`/api/audios/${a.id}`, {nome:novo.trim()}); }
  catch (e) { aviso(e.message, {erro:true}); return; }
  aviso(`Áudio renomeado para "${novo.trim()}".`);
  carregarBiblioteca();
}

async function arquivarAudio(a, arquivar) {
  try { await api(`/api/audios/${a.id}`, {arquivado:arquivar}); }
  catch (e) { aviso(e.message, {erro:true}); return; }
  carregarBiblioteca();
  aviso(arquivar ? `Áudio "${a.nome}" arquivado.` : `Áudio "${a.nome}" restaurado.`,
        {acao:{rotulo:"Desfazer", fn: () => arquivarAudio(a, !arquivar)}});
}

function renderizarAudiosBiblioteca(audios) {
  const arquivados = $("bVer").value === "1";
  $("bAudiosSec").hidden = !audios.length;  // nunca usou áudio: não ocupa a tela
  if (!audios.length) {
    $("bAudiosLista").replaceChildren(el("div", {className:"vazio-audio"},
      el("span", {className:"sub", textContent: arquivados
        ? "Nenhum áudio arquivado."
        : "Nenhum áudio anexado ainda. Clique em \"Anexar áudio\" para subir seu arquivo (.ogg, .mp3, .m4a ou .wav)."})));
    return;
  }
  $("bAudiosLista").replaceChildren(...audios.map(cartaoAudio));
}

async function enviarAudioBiblioteca(arquivo) {
  if (!arquivo) return;
  const estado = $("bAudioEstado");
  if (!arquivo.size || arquivo.size > 10 * 1024 * 1024) {
    estado.textContent = "Escolha um arquivo de áudio de até 10 MB.";
    return;
  }
  $("bNovoAudio").disabled = true;
  estado.textContent = `Enviando "${arquivo.name}"…`;
  try {
    const audio = await api(`/api/audios?${new URLSearchParams({arquivo:arquivo.name})}`, arquivo);
    estado.textContent = "";
    aviso(`Áudio "${audio.nome}" anexado! Agora você já pode escolher ele em qualquer campanha.`);
    if ($("bVer").value === "1") $("bVer").value = "0";
    carregarBiblioteca();
  } catch (e) {
    estado.textContent = e.message;
    aviso(e.message, {erro:true});
  } finally {
    $("bNovoAudio").disabled = false;
  }
}

$("bNovoAudio").onclick = () => $("bArquivoAudio").click();
$("bArquivoAudio").onchange = () => {
  const arquivo = $("bArquivoAudio").files[0];
  $("bArquivoAudio").value = "";
  enviarAudioBiblioteca(arquivo);
};

async function carregarBiblioteca() {
  let modelos, retornosAtivos = [], audios = [];
  try {
    const q = new URLSearchParams({arquivados:$("bVer").value});
    if ($("bEtapa").value) q.set("etapa", $("bEtapa").value);
    [modelos, retornosAtivos, audios] = await Promise.all([
      api("/api/modelos?" + q),
      api("/api/modelos?etapa=retorno"),
      api(`/api/audios?arquivados=${$("bVer").value}`),
    ]);
  } catch (e) {
    $("bLista").replaceChildren(el("p", {className:"vazio-p erro", textContent:e.message}));
    return;
  }
  renderizarAudiosBiblioteca(audios);
  renderizarFollowups(retornosAtivos);
  if (!modelos.length) {
    const arquivadas = $("bVer").value === "1";
    $("bLista").replaceChildren(el("div", {className:"vazio-p"}, ico("livro"),
      el("p", {textContent: arquivadas ? "Nenhuma mensagem arquivada." :
        "Nenhuma mensagem aqui ainda."}),
      !arquivadas && el("button", {className:"btn primario", type:"button", textContent:"Criar mensagem", onclick: () => editarModelo(null, $("bEtapa").value || "abordagem")})));
    return;
  }
  const ordem = Object.keys(ETAPAS);
  modelos.sort((a, b) => ordem.indexOf(a.etapa) - ordem.indexOf(b.etapa));
  $("bLista").replaceChildren(...modelos.map(cartaoModelo));
}

function rotuloEtapaModelo(m) {
  if (m.contexto_retorno) return `Follow-up · ${CONTEXTOS_RETORNO[m.contexto_retorno]} · ${plural(passoSituacao(m), "dia", "dias")}`;
  if (m.etapa === "retorno" && m.dias_retorno != null) return `Follow-up · Primeira mensagem · ${plural(m.dias_retorno, "dia", "dias")}`;
  return ETAPAS[m.etapa] || m.etapa;
}

function cartaoModelo(m) {
  const uso = !m.usos ? "Ainda não usada em envios confirmados." :
    `Usada em ${plural(m.usos, "envio confirmado", "envios confirmados")}. ` +
    `${plural(m.respostas, "respondeu", "responderam")} (${Math.round(100 * m.respostas / m.usos)}%).`;
  const abordagem = m.etapa === "abordagem" && !m.arquivado, noZap = abordagem && modeloDoWhatsApp()?.id === m.id;
  return el("article", {className:"cartao-p" + (m.arquivado ? " apagado" : "")},
    el("div", {className:"topo"}, el("h2", {textContent:m.nome}), el("div", {className:"selos"},
      noZap && el("span", {className:"selo ativa", textContent:"No botão WhatsApp", title:"É a mensagem que o botão WhatsApp abre para lead Novo"}),
      el("span", {className:"selo etapa", textContent:rotuloEtapaModelo(m)}))),
    el("p", {className:"texto-m", textContent:m.texto}),
    el("span", {className:"sub", textContent:uso}),
    el("div", {className:"botoes"},
      el("button", {className:"btn", type:"button", textContent:"Editar", ariaLabel:`Editar ${m.nome}`, onclick: () => editarModelo(m)}),
      abordagem && !noZap && el("button", {className:"btn", type:"button", textContent:"Usar no botão WhatsApp", onclick: async () => {
        if (!await salvarConfig({modelo_whatsapp_id: m.id})) return;
        cfgProsp.modelo_whatsapp_id = m.id;
        carregarBiblioteca();
      }}),
      el("button", {className:"btn", type:"button", textContent: m.arquivado ? "Restaurar" : "Arquivar",
        ariaLabel:`${m.arquivado ? "Restaurar" : "Arquivar"} ${m.nome}`, onclick: () => arquivarModelo(m, !m.arquivado)})));
}

async function arquivarModelo(m, arquivar) {
  try { await api(`/api/modelos/${m.id}`, {arquivado:arquivar}); }
  catch (e) { aviso(e.message, {erro:true}); return; }
  await window.recarregarMensagens();
  carregarBiblioteca();
  aviso(arquivar ? `"${m.nome}" foi arquivada.` : `"${m.nome}" voltou para as ativas.`,
        {acao:{rotulo:"Desfazer", fn: () => arquivarModelo(m, !arquivar)}});
}

function sincronizarDiasModelo() {
  const ehRetorno = $("mEtapa").value === "retorno";
  $("mContextoBox").hidden = !ehRetorno;
  $("mDiasBox").hidden = !ehRetorno;
  // follow-up sem dia ("Geral") e o da primeira mensagem por situação só aparecem para quem já usa
  $("mGeral").hidden = !(editando?.etapa === "retorno" && !editando.contexto_retorno && editando.dias_retorno == null);
  $("mContexto").querySelector('[value="abordagem"]').hidden = $("mContexto").value !== "abordagem";
  const val = $("mDias").value.trim();
  $("mDiasChips").querySelectorAll("button[data-dia]").forEach(b => {
    b.setAttribute("aria-pressed", b.dataset.dia === val);
  });
}
for (const [value, textContent] of Object.entries(CONTEXTOS_RETORNO)) {
  $("mContexto").append(el("option", {value, textContent}));
}
$("mContexto").onchange = sincronizarDiasModelo;
$("mEtapa").onchange = sincronizarDiasModelo;
$("mDias").oninput = sincronizarDiasModelo;
$("mDiasChips").querySelectorAll("button[data-dia]").forEach(b => {
  b.onclick = () => {
    $("mDias").value = b.dataset.dia;
    if (!editando && b.dataset.dia && (!$("mNome").value.trim() || /^Follow-up \d+ dias?$/.test($("mNome").value.trim()))) {
      $("mNome").value = `Follow-up ${b.dataset.dia} dias`;
    }
    sincronizarDiasModelo();
  };
});

function editarModelo(m = null, etapa = "abordagem", diaPreset = null, contexto = "") {
  editando = m;
  $("mTitulo").textContent = m ? "Editar mensagem" : "Nova mensagem";
  $("mEtapa").value = m?.etapa || etapa;
  $("mContexto").value = m?.contexto_retorno || contexto;
  const diaIni = m ? (m.contexto_retorno ? passoSituacao(m) : m.dias_retorno ?? "") : contexto ? sugerirPasso(contexto) : (diaPreset ?? "");
  $("mDias").value = diaIni === "" || diaIni == null ? "" : String(diaIni);
  $("mNome").value = m?.nome || (contexto ? `Follow-up · ${CONTEXTOS_RETORNO[contexto]} · ${diaIni}d` : (diaIni ? `Follow-up ${diaIni} dias` : ""));
  $("mTexto").value = m?.texto || "";
  $("mErro").textContent = "";
  sincronizarDiasModelo();
  previaModelo();
  $("mDlg").showModal();
  (m || diaIni ? $("mTexto") : $("mNome")).focus();
  exemploLead().then(previaModelo);
}

function previaModelo() {
  const texto = $("mTexto").value, l = leadExemplo;
  $("mConta").textContent = `${texto.length} de 4000 caracteres`;
  $("mPreviaRot").textContent = l ? `Prévia com ${l.nome}` : "Prévia";
  const {pronto, faltando, desconhecidas} = preencher(texto, l);
  $("mPrevia").textContent = pronto.trim() ? pronto : "";
  const alertas = [];
  if (desconhecidas.length) alertas.push(`Esta variável não existe: ${desconhecidas.join(", ")}. Use os botões acima do texto.`);
  if (l && faltando.length) alertas.push(`Este lead não tem ${chaves(faltando)}, então o espaço fica vazio. Confira o texto antes de enviar.`);
  $("mAlerta").textContent = alertas.join(" ");
  $("mAlerta").hidden = !alertas.length;
}

for (const v of VARIAVEIS) $("mDlg").querySelector(".vars").append(el("button", {type:"button", textContent:`{${v}}`,
  title: v === "previa" ? "Link da prévia do site com o nome da empresa" : v === "empresa" || v === "nome" ? "Nome da empresa no Google" : "",
  onclick: () => { const t = $("mTexto"); t.setRangeText(`{${v}}`, t.selectionStart, t.selectionEnd, "end"); t.focus(); previaModelo(); }}));
$("mTexto").oninput = previaModelo;
$("mDlg").addEventListener("keydown", ev => { if (ev.key === "Enter" && ev.ctrlKey) { ev.preventDefault(); $("mForm").requestSubmit(); } });
$("mDlg").addEventListener("close", () => { aoSalvarModelo = null; });

$("mForm").onsubmit = async ev => {
  ev.preventDefault();
  const dados = {nome:$("mNome").value.trim(), etapa:$("mEtapa").value, texto:$("mTexto").value};
  dados.contexto_retorno = dados.etapa === "retorno" ? $("mContexto").value || null : null;
  dados.dias_retorno = dados.dias_situacao = null;
  if (dados.etapa === "retorno") {
    const dia = $("mDias").value.trim(), n = Number(dia);
    if (dia ? !Number.isInteger(n) || n < 1 || n > 365 : $("mGeral").hidden || dados.contexto_retorno) {
      $("mErro").textContent = "Informe em quantos dias o follow-up sai, entre 1 e 365.";
      $("mDias").focus();
      return;
    }
    if (dia) dados[dados.contexto_retorno ? "dias_situacao" : "dias_retorno"] = n;
  }
  if (!dados.nome) { $("mErro").textContent = "Dê um nome para a mensagem."; $("mNome").focus(); return; }
  if (!dados.texto.trim()) { $("mErro").textContent = "Escreva o texto da mensagem."; $("mTexto").focus(); return; }
  $("mSalvar").disabled = true;
  let id = editando?.id;
  try {
    if (editando) await api(`/api/modelos/${editando.id}`, dados);
    else id = (await api("/api/modelos", dados)).id;
  } catch (e) { $("mErro").textContent = e.message; return; }
  finally { $("mSalvar").disabled = false; }
  const depois = aoSalvarModelo;
  $("mDlg").close();
  aviso("Mensagem salva.");
  await window.recarregarMensagens();
  if (tela === "biblioteca") carregarBiblioteca();
  if (tela === "config") carregarTextos();
  depois?.(id, dados.etapa);
};
$("bNova").onclick = () => editarModelo();
$("bEtapa").onchange = $("bVer").onchange = carregarBiblioteca;
