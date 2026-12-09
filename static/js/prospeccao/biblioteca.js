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

// a mensagem fixa (Configurações, neste navegador) vira o primeiro modelo, uma vez só
async function garantirFixa() {
  if (localStorage.getItem("fixaNaBiblioteca")) return;
  const [ativos, arquivados] = await Promise.all([api("/api/modelos"), api("/api/modelos?arquivados=1")]);
  if (!ativos.length && !arquivados.length) {
    try {
      await api("/api/modelos", {nome:"Mensagem fixa", etapa:"abordagem", texto:$("msg").value});
      aviso('Sua mensagem fixa agora também está na Biblioteca, como "Mensagem fixa".');
    } catch (e) { if (e.codigo === "rede") throw e; }
  }
  localStorage.setItem("fixaNaBiblioteca", "1");
}

const PASSO_SITUACAO_PADRAO = 3;
const passoSituacao = m => m.dias_situacao ?? PASSO_SITUACAO_PADRAO;
let passosPorSituacao = {};

// próximo prazo sugerido ao adicionar mais um follow-up na situação (3, 7, 15, 30...)
function sugerirPasso(contexto) {
  const usados = passosPorSituacao[contexto] || [];
  return [3, 7, 15, 30].find(d => !usados.includes(d)) ?? Math.max(...usados) + 15;
}

function renderizarSequenciaRetornos(retornosAtivos) {
  passosPorSituacao = {};
  const chips = Object.entries(CONTEXTOS_RETORNO).flatMap(([contexto, rotulo]) => {
    const doCtx = retornosAtivos.filter(m => m.contexto_retorno === contexto)
      .sort((a, b) => passoSituacao(a) - passoSituacao(b) || a.id - b.id);
    passosPorSituacao[contexto] = doCtx.map(passoSituacao);
    return [
      ...doCtx.map(m => el("button", {
        type:"button", className:"seq-chip ativo",
        title:`Editar "${m.nome}" (sai ${passoSituacao(m)} dias depois, se não responder)`,
        textContent:`✓ ${rotulo} · ${passoSituacao(m)}d`,
        onclick:() => editarModelo(m),
      })),
      el("button", {
        type:"button", className:"seq-chip",
        title: doCtx.length ? `Adicionar mais um follow-up para ${rotulo}` : `Criar o follow-up de ${rotulo}`,
        textContent:`+ ${rotulo}`,
        onclick:() => editarModelo(null, "retorno", null, contexto),
      }),
    ];
  });
  $("bContextos").replaceChildren(el("span", {textContent:"Follow-ups por situação:"}), ...chips);
  const porDia = new Map();
  for (const m of retornosAtivos) {
    if (m.dias_retorno != null && !porDia.has(m.dias_retorno)) porDia.set(m.dias_retorno, m);
  }
  const dias = [...new Set([...DIAS_RETORNO_PRESETS, ...porDia.keys()])].sort((a, b) => a - b);
  $("bSequencia").replaceChildren(
    el("span", {textContent:"Retornos por dia:"}),
    ...dias.map(d => {
      const m = porDia.get(d);
      return el("button", {
        type:"button",
        className:"seq-chip" + (m ? " ativo" : ""),
        title: m ? `Editar "${m.nome}" (retorno de ${d} dias)` : `Criar mensagem de retorno para ${d} dias`,
        textContent: m ? `✓ ${d}d` : `+ ${d}d`,
        onclick: () => m ? editarModelo(m) : editarModelo(null, "retorno", d),
      });
    }),
    el("button", {
      type:"button", className:"seq-chip",
      title:"Criar retorno com outro número de dias (ex.: 45, 60)",
      textContent:"+ Outro dia",
      onclick: () => editarModelo(null, "retorno", ""),
    }),
  );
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
  $("bNovoAudioSec").disabled = true;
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
    $("bNovoAudioSec").disabled = false;
  }
}

$("bNovoAudio").onclick = $("bNovoAudioSec").onclick = () => $("bArquivoAudio").click();
$("bArquivoAudio").onchange = () => {
  const arquivo = $("bArquivoAudio").files[0];
  $("bArquivoAudio").value = "";
  enviarAudioBiblioteca(arquivo);
};

async function carregarBiblioteca() {
  $("bDia").hidden = $("bEtapa").value !== "retorno";
  if ($("bEtapa").value !== "retorno") $("bDia").value = "";
  let modelos, retornosAtivos = [], audios = [];
  try {
    await garantirFixa();
    const q = new URLSearchParams({arquivados:$("bVer").value});
    if ($("bEtapa").value) q.set("etapa", $("bEtapa").value);
    if ($("bEtapa").value === "retorno" && $("bDia").value) q.set("dias_retorno", $("bDia").value);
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
  renderizarSequenciaRetornos(retornosAtivos);
  if (!modelos.length) {
    const arquivadas = $("bVer").value === "1";
    $("bLista").replaceChildren(el("div", {className:"vazio-p"}, ico("livro"),
      el("p", {textContent: arquivadas ? "Nenhuma mensagem arquivada." :
        "Nenhuma mensagem aqui ainda. Use os botões acima (+ 3d, + 7d, + 15d, + 30d) para montar seus retornos automáticos."}),
      !arquivadas && el("button", {className:"btn primario", type:"button", textContent:"Criar mensagem", onclick: () => editarModelo(null, $("bEtapa").value || "abordagem")})));
    return;
  }
  $("bLista").replaceChildren(...modelos.map(cartaoModelo));
}

function rotuloEtapaModelo(m) {
  if (m.contexto_retorno) return `Follow-up · ${CONTEXTOS_RETORNO[m.contexto_retorno]} · ${passoSituacao(m)} dias`;
  if (m.etapa === "retorno" && m.dias_retorno != null) return `Retorno · ${m.dias_retorno} ${m.dias_retorno === 1 ? "dia" : "dias"}`;
  return ETAPAS[m.etapa] || m.etapa;
}

function cartaoModelo(m) {
  const uso = !m.usos ? "Ainda não usada em envios confirmados." :
    `Usada em ${plural(m.usos, "envio confirmado", "envios confirmados")}. ` +
    `${plural(m.respostas, "respondeu", "responderam")} (${Math.round(100 * m.respostas / m.usos)}%).`;
  return el("article", {className:"cartao-p" + (m.arquivado ? " apagado" : "")},
    el("div", {className:"topo"}, el("h2", {textContent:m.nome}), el("span", {className:"selo etapa", textContent:rotuloEtapaModelo(m)})),
    el("p", {className:"texto-m", textContent:m.texto}),
    el("span", {className:"sub", textContent:uso}),
    el("div", {className:"botoes"},
      el("button", {className:"btn", type:"button", textContent:"Editar", ariaLabel:`Editar ${m.nome}`, onclick: () => editarModelo(m)}),
      el("button", {className:"btn", type:"button", textContent: m.arquivado ? "Restaurar" : "Arquivar",
        ariaLabel:`${m.arquivado ? "Restaurar" : "Arquivar"} ${m.nome}`, onclick: () => arquivarModelo(m, !m.arquivado)})));
}

async function arquivarModelo(m, arquivar) {
  try { await api(`/api/modelos/${m.id}`, {arquivado:arquivar}); }
  catch (e) { aviso(e.message, {erro:true}); return; }
  window.recarregarModelosRetorno?.();
  carregarBiblioteca();
  aviso(arquivar ? `"${m.nome}" foi arquivada.` : `"${m.nome}" voltou para as ativas.`,
        {acao:{rotulo:"Desfazer", fn: () => arquivarModelo(m, !arquivar)}});
}

function sincronizarDiasModelo() {
  const ehRetorno = $("mEtapa").value === "retorno";
  $("mContextoBox").hidden = !ehRetorno;
  $("mDiasBox").hidden = !ehRetorno || Boolean($("mContexto").value);
  $("mPassoBox").hidden = !ehRetorno || !$("mContexto").value;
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
    if (!editando && b.dataset.dia && (!$("mNome").value.trim() || /^Retorno \d+ dias?$/.test($("mNome").value.trim()))) {
      $("mNome").value = `Retorno ${b.dataset.dia} dias`;
    }
    sincronizarDiasModelo();
  };
});

function editarModelo(m = null, etapa = "abordagem", diaPreset = null, contexto = "") {
  editando = m;
  $("mTitulo").textContent = m ? "Editar mensagem" : "Nova mensagem";
  $("mEtapa").value = m?.etapa || etapa;
  $("mContexto").value = m?.contexto_retorno || contexto;
  const diaIni = m ? (m.dias_retorno ?? "") : (diaPreset ?? "");
  $("mDias").value = diaIni === "" || diaIni == null ? "" : String(diaIni);
  const passoIni = m ? passoSituacao(m) : contexto ? sugerirPasso(contexto) : PASSO_SITUACAO_PADRAO;
  $("mPasso").value = String(passoIni);
  $("mNome").value = m?.nome || (contexto ? `Follow-up · ${CONTEXTOS_RETORNO[contexto]} · ${passoIni}d` : (diaIni ? `Retorno ${diaIni} dias` : ""));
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
  if (l && faltando.length) alertas.push(`Este lead não tem ${chaves(faltando)}, então o espaço fica vazio. Na Prospecção rápida o LeadFlow avisa antes de abrir.`);
  $("mAlerta").textContent = alertas.join(" ");
  $("mAlerta").hidden = !alertas.length;
}

for (const v of VARIAVEIS) $("mDlg").querySelector(".vars").append(el("button", {type:"button", textContent:`{${v}}`,
  title: v === "empresa" || v === "nome" ? "Nome da empresa no Google" : "",
  onclick: () => { const t = $("mTexto"); t.setRangeText(`{${v}}`, t.selectionStart, t.selectionEnd, "end"); t.focus(); previaModelo(); }}));
$("mTexto").oninput = previaModelo;
$("mDlg").addEventListener("keydown", ev => { if (ev.key === "Enter" && ev.ctrlKey) { ev.preventDefault(); $("mForm").requestSubmit(); } });
$("mDlg").addEventListener("close", () => { aoSalvarModelo = null; });

$("mForm").onsubmit = async ev => {
  ev.preventDefault();
  const dados = {nome:$("mNome").value.trim(), etapa:$("mEtapa").value, texto:$("mTexto").value};
  dados.contexto_retorno = dados.etapa === "retorno" ? $("mContexto").value || null : null;
  if (dados.etapa === "retorno" && !dados.contexto_retorno) {
    const rawDia = $("mDias").value.trim();
    if (rawDia) {
      const n = Number(rawDia);
      if (!Number.isInteger(n) || n < 1 || n > 365) {
        $("mErro").textContent = "Informe o dia do retorno como inteiro entre 1 e 365 (ou deixe em branco para Geral).";
        $("mDias").focus();
        return;
      }
      dados.dias_retorno = n;
    } else {
      dados.dias_retorno = null;
    }
  } else {
    dados.dias_retorno = null;
  }
  dados.dias_situacao = null;
  if (dados.contexto_retorno) {
    const passo = Number($("mPasso").value);
    if (!Number.isInteger(passo) || passo < 1 || passo > 365) {
      $("mErro").textContent = "Informe em quantos dias o follow-up sai, entre 1 e 365.";
      $("mPasso").focus();
      return;
    }
    dados.dias_situacao = passo;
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
  window.recarregarModelosRetorno?.();
  if (tela === "biblioteca") carregarBiblioteca();
  if (tela === "config") carregarModelosFollowupAuto();
  depois?.(id, dados.etapa);
};
$("bNova").onclick = () => editarModelo();
$("bEtapa").onchange = $("bDia").onchange = $("bVer").onchange = carregarBiblioteca;
