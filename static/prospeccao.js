/* LeadFlow: Prospecção (campanhas), Prospecção rápida e Biblioteca de mensagens.
   Roda depois do script do index.html e usa as funções dele:
   $, el, ico, aviso, cap, dataBr, estrelas, selo, nivel, avatar, opcoes, salvarConfig, irPara, TIPOS, tela.
   Regra do módulo: abrir o WhatsApp ou copiar nunca contam como envio. Só conta o "Sim, enviei". */

const ETAPAS = {abordagem:"Primeira abordagem", pedido_audio:"Pedido de áudio", pos_audio:"Depois do áudio",
                retorno:"Retorno", outra:"Outra"};
const DIAS_RETORNO_PRESETS = [3, 5, 7, 15, 30];
const VARIAVEIS = ["empresa", "nome", "segmento", "cidade", "nota", "avaliacoes"];
const FORA = {descadastrado:["descadastrado", "descadastrados"], ja_abordado:["já abordado", "já abordados"],
              sem_celular:["sem celular", "sem celular"], repetido:["telefone repetido", "telefones repetidos"],
              em_outra_campanha:["em outra campanha", "em outra campanha"], status:["fora do status Novo", "fora do status Novo"]};
// ja_falei não é motivo da rota de pular: marca o lead como Contatado (ver jaFalei)
const PULAR = [["numero_errado", "Número errado"], ["fora_do_perfil", "Não é o perfil"], ["depois", "Depois"],
               ["ja_falei", "Já falei com ele antes"]];
const ESTADOS = {ativa:"Ativa", pausada:"Pausada", encerrada:"Encerrada"};
// por que uma campanha automática parou (campanhas.pausa_motivo)
const PAUSAS = {manual:"Pausada por você.", desconectado:"Pausada: o chip desconectou. Conecte de novo e clique em Iniciar.",
                erros:"Pausada: 3 falhas de envio seguidas. Confira o chip e clique em Iniciar.",
                descadastros:"Pausada: muitos pedidos para parar hoje.",
                arquivo_audio:"Pausada: confira o arquivo original na pasta audios e clique em Iniciar."};
const CONEXAO = {open:["Conectado", "ok"], connecting:["Conectando…", "medio"], close:["Desconectado", "ruim"]};
// a fila recusou o item por uma regra: ele sai da fila e vem o próximo
const BLOQUEIOS = ["descadastrado", "ja_abordado", "sem_celular", "status", "lead_inexistente", "numero_alterado", "item_finalizado"];

let cfgProsp = {limite_global:30, horario_inicio:"08:00", horario_fim:"18:00", dias_uteis:"1-6", abrir_em:"desktop"};
const plural = (n, um, varios) => `${n} ${n === 1 ? um : varios}`;

// fetch com o formato de erro das rotas ({erro, codigo}); a mensagem do erro já vem pronta para a tela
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

// mesmo preenchimento do servidor (prospeccao.renderizar), só para as prévias
function preencher(texto, l) {
  const nota = l?.nota == null ? null : (Number.isInteger(l.nota) ? l.nota.toFixed(1) : String(l.nota)).replace(".", ",");
  const valores = {empresa:l?.nome, nome:l?.nome, segmento:(l?.segmento || "").toLowerCase(), cidade:l?.cidade, nota, avaliacoes:l?.avaliacoes};
  const faltando = [], desconhecidas = [];
  const pronto = texto.replace(/\{([^{}]*)\}/g, (campo, v) => {
    if (!(v in valores)) { if (!desconhecidas.includes(campo)) desconhecidas.push(campo); return campo; }
    const x = valores[v];
    if (x != null && String(x).trim()) return String(x);
    if (!faltando.includes(v)) faltando.push(v);
    return "";
  });
  return {pronto, faltando, desconhecidas};
}
const chaves = vs => vs.map(v => `{${v}}`).join(", ");
// mesma divisão do servidor (prospeccao.versoes_modelo): linhas só com --- separam as versões
const versoes = t => t.split(/^[ 	]*---[ 	]*$/m).map(v => v.trim()).filter(Boolean);

function comIcones(raiz) {
  raiz.querySelectorAll("[data-ico]").forEach(e => e.prepend(ico(e.dataset.ico)));
  raiz.querySelectorAll("[data-fecha]").forEach(b => b.onclick = () => b.closest("dialog").close());
}

// ---------- estrutura das telas e diálogos (texto fixo; dados entram sempre por textContent) ----------
const ABAS_PROSP = ativa => `
  <div class="abas-sub" role="tablist" aria-label="Seções de prospecção">
    <button type="button" role="tab" aria-selected="${ativa === "prospeccao"}" data-ir="prospeccao">Campanhas</button>
    <button type="button" role="tab" aria-selected="${ativa === "biblioteca"}" data-ir="biblioteca">Biblioteca de mensagens e áudios</button>
  </div>`;

$("telaProsp").innerHTML = `
  <header>
    <div class="titulo">
      <h1>Prospecção</h1>
      <p class="lead-sub">Primeira mensagem para leads novos. Nas campanhas manuais você envia pelo seu WhatsApp e confirma aqui; nas automáticas o chip conectado envia sozinho, no horário configurado.</p>
    </div>
    <div class="acoes-topo">
      <button class="btn" id="pRevisar" type="button" hidden>Revisar sites</button>
      <button class="btn primario" id="pNova" data-ico="alvo">Nova campanha</button>
    </div>
  </header>
  ${ABAS_PROSP("prospeccao")}
  <section class="chip" id="pChip" aria-label="Chip do envio automático" hidden></section>
  <div class="grade" id="pLista"></div>`;

$("telaBiblio").innerHTML = `
  <header>
    <div class="titulo">
      <h1>Prospecção</h1>
      <p class="lead-sub">Mensagens e áudios prontos para as campanhas e os retornos.</p>
    </div>
    <div class="acoes-topo">
      <button class="btn" id="bNovoAudio" type="button">Anexar áudio</button>
      <input id="bArquivoAudio" type="file" accept=".ogg,.opus,.mp3,.m4a,.wav" hidden>
      <button class="btn primario" id="bNova" data-ico="livro">Nova mensagem</button>
    </div>
  </header>
  ${ABAS_PROSP("biblioteca")}
  <section class="audios-sec" id="bAudiosSec" aria-label="Áudios das campanhas">
    <div class="audios-topo">
      <div>
        <h2>Áudios para envio automático</h2>
        <p class="sub">Anexe seu áudio (.ogg, .opus, .mp3, .m4a ou .wav até 10 MB) e depois selecione ele na campanha. Ele sai como mensagem de voz nativa no WhatsApp.</p>
      </div>
      <button class="btn" id="bNovoAudioSec" type="button">Anexar áudio</button>
    </div>
    <p class="sub" id="bAudioEstado" role="status"></p>
    <div class="grade-audios" id="bAudiosLista"></div>
  </section>
  <div class="seq-ret" id="bSequencia" aria-label="Sequência de retornos por dia"></div>
  <div class="ferramentas">
    <select id="bEtapa" aria-label="Etapa"><option value="">Todas as etapas</option></select>
    <select id="bDia" aria-label="Dia do retorno" hidden>
      <option value="">Todos os dias</option>
      ${DIAS_RETORNO_PRESETS.map(d => `<option value="${d}">${d} dias</option>`).join("")}
    </select>
    <select id="bVer" aria-label="Mostrar"><option value="0">Ativas</option><option value="1">Arquivadas</option></select>
  </div>
  <div class="grade" id="bLista"></div>`;
document.querySelectorAll("[data-ir]").forEach(b => b.onclick = () => irPara(b.dataset.ir));

document.body.insertAdjacentHTML("beforeend", `
<dialog id="mDlg" aria-labelledby="mTitulo"><form class="corpo" id="mForm" novalidate>
  <button class="btn icone fechar" type="button" data-fecha data-ico="x" aria-label="Fechar"></button>
  <h2 id="mTitulo">Nova mensagem</h2>
  <div class="dupla2">
    <div><label for="mNome">Nome</label><input id="mNome" maxlength="80" placeholder="Ex.: Abordagem curta"></div>
    <div><label for="mEtapa">Etapa</label><select id="mEtapa"></select></div>
  </div>
  <div class="dias-box" id="mDiasBox" hidden>
    <label for="mDias">Disparar retorno com quantos dias (após a 1ª mensagem)?</label>
    <div class="dias-linha" id="mDiasChips">
      ${DIAS_RETORNO_PRESETS.map(d => `<button type="button" data-dia="${d}">${d} dias</button>`).join("")}
      <button type="button" data-dia="">Geral</button>
      <input id="mDias" type="number" min="1" max="365" placeholder="Outro dia" aria-label="Outro número de dias">
    </div>
    <span class="sub" style="margin-top:6px">Ex.: <b>3, 7, 15 e 30 dias</b>. A automação envia cada mensagem quando o lead completar esses dias desde o 1º contato.</span>
  </div>
  <label for="mTexto">Texto</label>
  <div class="vars" role="group" aria-label="Inserir variável no texto"></div>
  <textarea id="mTexto" maxlength="4000" aria-describedby="mConta mVersoes"></textarea>
  <span class="sub" id="mConta"></span>
  <span class="sub" id="mVersoes">Para variar o texto, escreva versões separadas por uma linha só com <code>---</code>. Cada envio sorteia uma.</span>
  <label id="mPreviaRot">Prévia</label>
  <p class="previa" id="mPrevia" aria-labelledby="mPreviaRot"></p>
  <p class="alerta" id="mAlerta" hidden></p>
  <p class="erro" id="mErro" role="alert"></p>
  <div class="botoes">
    <button class="btn primario" id="mSalvar" type="submit">Salvar <kbd>Ctrl+Enter</kbd></button>
    <button class="btn" type="button" data-fecha>Cancelar</button>
  </div>
</form></dialog>

<dialog id="cDlg" aria-labelledby="cTitulo"><form class="corpo" id="cForm" novalidate>
  <button class="btn icone fechar" type="button" data-fecha data-ico="x" aria-label="Fechar"></button>
  <h2 id="cTitulo">Nova campanha</h2>
  <span class="sub">Entram só leads com status Novo e celular, que nunca receberam uma primeira mensagem.</span>
  <label for="cNome">Nome</label>
  <input id="cNome" maxlength="80" placeholder="Ex.: Barbearias de Bauru">
  <label for="cModo">Envio</label>
  <select id="cModo" aria-describedby="cModoSub"><option value="manual">Manual: eu envio e confirmo</option><option value="automatico">Automático: o chip envia sozinho</option></select>
  <span class="sub" id="cModoSub"></span>
  <fieldset class="quem" id="cQuem"><legend>Quem entra</legend>
    <div class="seg-topo">
      <label id="cSegRot">Segmentos <span class="sub" id="cSegInfo">(todos)</span></label>
      <div class="seg-acoes">
        <button type="button" id="cSegTodos">Marcar todos</button>
        <button type="button" id="cSegLimpar">Limpar</button>
      </div>
    </div>
    <div id="cSegLista" class="seg-lista" role="group" aria-labelledby="cSegRot"></div>
    <div class="dupla-filtros">
      <div><label for="cCid">Cidade</label><select id="cCid"></select></div>
      <div><label for="cTipo">Tipo</label><select id="cTipo"><option value="">Todos os tipos</option></select></div>
    </div>
    <div class="qualif-linha">
      <label class="marcar"><input type="checkbox" id="cNota"> Só nota acima de 4,5</label>
      <label class="qualif-aval">Mínimo de avaliações: <input id="cMinAval" type="number" min="0" max="100000" value="50"></label>
    </div>
  </fieldset>
  <p class="sub" id="cFixos" hidden>Os filtros ficam como na criação. Para incluir leads novos que passaram a se encaixar, use Atualizar fila no cartão da campanha.</p>
  <div class="linha-rot"><label for="cModelo">Mensagem de abordagem</label><button type="button" id="cNovaMsg">Nova mensagem</button></div>
  <select id="cModelo"></select>
  <div class="audio-box">
    <label for="cAudio">Áudio da campanha (enviado como mensagem de voz)</label>
    <div class="audio-linha">
      <select id="cAudio" aria-describedby="cAudioAjuda"></select>
      <button type="button" class="btn" id="cEnviarAudio">Anexar áudio</button>
    </div>
    <input id="cArquivoAudio" type="file" accept=".ogg,.opus,.mp3,.m4a,.wav" hidden>
    <audio id="cAudioPlayer" class="audio-player" controls preload="none" hidden></audio>
    <span class="sub" id="cAudioAjuda">Campanhas automáticas perguntam se podem mandar áudio e enviam como mensagem de voz assim que o lead aceitar. Formatos: OGG, OPUS, MP3, M4A ou WAV (até 10 MB).</span>
    <span class="sub" id="cAudioEstado" role="status"></span>
  </div>
  <label id="cPreviaRot">Prévia</label>
  <p class="previa" id="cPrevia" aria-labelledby="cPreviaRot"></p>
  <label for="cLimite">Limite de primeiras mensagens por dia</label>
  <input id="cLimite" type="number" min="1" max="500" aria-describedby="cLimiteSub">
  <span class="sub" id="cLimiteSub"></span>
  <p class="contagem" id="cConta" role="status"></p>
  <p class="erro" id="cErro" role="alert"></p>
  <div class="botoes">
    <button class="btn primario" id="cSalvar" type="submit">Criar campanha</button>
    <button class="btn" type="button" data-fecha>Cancelar</button>
  </div>
</form></dialog>

<dialog id="eDlg" aria-labelledby="eTitulo"><div class="corpo">
  <button class="btn icone fechar" type="button" data-fecha data-ico="x" aria-label="Fechar"></button>
  <h2 id="eTitulo">Envios confirmados</h2>
  <span class="sub">Confirmou um envio por engano? Use "Não enviei": a mensagem deixa de contar e o lead volta para a fila.</span>
  <ul class="enviados" id="eLista"></ul>
</div></dialog>

<dialog id="sDlg" aria-labelledby="sTitulo"><div class="corpo">
  <button class="btn icone fechar" type="button" data-fecha data-ico="x" aria-label="Fechar"></button>
  <h2 id="sTitulo">Revisar sites</h2>
  <span class="sub">Essas empresas já têm site. Abra o site e decida: só recebem a mensagem automática se você mandar. Enquanto isso, o disparo segue com os outros.</span>
  <ul class="enviados sites" id="sLista"></ul>
</div></dialog>

<dialog id="rDlg" class="foco" aria-labelledby="rCampRot"><div class="corpo" id="rCorpo" tabindex="-1">
  <button class="btn icone fechar" type="button" data-fecha data-ico="x" aria-label="Fechar a Prospecção rápida"></button>
  <div class="r-topo">
    <span id="rCampRot">Campanha: <b id="rCamp"></b></span>
    <span class="sub" id="rCont"></span>
    <button class="btn icone" type="button" id="rAjudaBtn" aria-label="Atalhos do teclado" title="Atalhos (?)"><kbd>?</kbd></button>
  </div>
  <p class="alerta" id="rHorario" hidden></p>
  <div class="r-painel" id="rAtalhos" hidden>
    <h3>Atalhos</h3>
    <dl class="atalhos-lista">
      <dt><kbd>Enter</kbd></dt><dd>Abrir no WhatsApp. Depois, confirmar que enviou.</dd>
      <dt><kbd>Esc</kbd></dt><dd>Não enviei, voltar ou fechar.</dd>
      <dt><kbd>P</kbd></dt><dd>Pular: <kbd>1</kbd> número errado, <kbd>2</kbd> não é o perfil, <kbd>3</kbd> depois, <kbd>4</kbd> já falei com ele antes (sai de todas as campanhas).</dd>
      <dt><kbd>Ctrl+Enter</kbd></dt><dd>Editar o texto. Dentro do texto, abrir no WhatsApp.</dd>
      <dt><kbd>E</kbd></dt><dd>Abrir o Exemplo grátis do lead.</dd>
      <dt><kbd>D</kbd></dt><dd>Mostrar ou esconder os detalhes do lead.</dd>
      <dt><kbd>?</kbd></dt><dd>Mostrar ou esconder esta ajuda.</dd>
    </dl>
  </div>
  <p class="carregando" id="rCarregando">Carregando o próximo lead…</p>
  <div id="rTrabalho" hidden>
    <div class="r-lead" id="rLead"></div>
    <label for="rTexto" id="rTextoRot">Mensagem</label>
    <textarea id="rTexto" maxlength="4000"></textarea>
    <p class="alerta forte" id="rFalta" hidden></p>
    <p class="alerta" id="rNomeLongo" hidden></p>
    <div class="teclas" id="rTeclas">
      <button class="btn primario" type="button" id="rAbrir" data-ico="zap">Abrir no WhatsApp <kbd>Enter</kbd></button>
      <button class="btn" type="button" id="rPularBtn">Pular <kbd>P</kbd></button>
      <button class="btn" type="button" id="rEditar">Editar texto <kbd>Ctrl+Enter</kbd></button>
      <button class="btn" type="button" id="rExemplo">Exemplo grátis <kbd>E</kbd></button>
      <button class="btn" type="button" id="rDetBtn" aria-expanded="false">Detalhes <kbd>D</kbd></button>
    </div>
    <div class="r-painel" id="rPular" hidden>
      <h3>Por que pular este lead?</h3>
      <div class="botoes" id="rMotivos"></div>
    </div>
    <div class="r-painel conf" id="rConf" hidden>
      <h3 id="rConfTitulo">Você enviou a mensagem?</h3>
      <span class="sub" id="rConfSub"></span>
      <div class="botoes">
        <button class="btn primario" type="button" id="rSim">Sim, enviei <kbd>Enter</kbd></button>
        <button class="btn" type="button" id="rNao">Não enviei <kbd>Esc</kbd></button>
        <button class="btn" type="button" id="rReabrir" style="margin-left:auto">Abrir o WhatsApp de novo</button>
      </div>
    </div>
  </div>
  <div class="r-fim" id="rFim" hidden>
    <h3 id="rFimTitulo"></h3>
    <p id="rFimTexto"></p>
    <p id="rFimResumo"></p>
    <div class="botoes"><button class="btn primario" type="button" id="rFimFechar">Fechar <kbd>Enter</kbd></button></div>
  </div>
</div></dialog>`);

for (const id of ["telaProsp", "telaBiblio", "mDlg", "cDlg", "eDlg", "sDlg", "rDlg"]) comIcones($(id));
for (const [v, t] of Object.entries(ETAPAS)) {
  $("bEtapa").append(el("option", {value:v, textContent:t}));
  $("mEtapa").append(el("option", {value:v, textContent:t}));
}
for (const [v, t] of Object.entries(TIPOS)) $("cTipo").append(el("option", {value:v, textContent:t}));

// ---------- Biblioteca: mensagens ----------
let leadExemplo = null, editando = null, aoSalvarModelo = null;

// um lead real para as prévias: novo, bem avaliado e com cidade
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
    } catch (e) { if (e.codigo === "rede") throw e; }  // texto inválido: segue sem o modelo
  }
  localStorage.setItem("fixaNaBiblioteca", "1");
}

function renderizarSequenciaRetornos(retornosAtivos) {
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
  $("mDiasBox").hidden = !ehRetorno;
  const val = $("mDias").value.trim();
  $("mDiasChips").querySelectorAll("button[data-dia]").forEach(b => {
    b.setAttribute("aria-pressed", b.dataset.dia === val);
  });
}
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

function editarModelo(m = null, etapa = "abordagem", diaPreset = null) {
  editando = m;
  $("mTitulo").textContent = m ? "Editar mensagem" : "Nova mensagem";
  $("mEtapa").value = m?.etapa || etapa;
  const diaIni = m ? (m.dias_retorno ?? "") : (diaPreset ?? "");
  $("mDias").value = diaIni === "" || diaIni == null ? "" : String(diaIni);
  $("mNome").value = m?.nome || (diaIni ? `Retorno ${diaIni} dias` : "");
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
  if (dados.etapa === "retorno") {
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

// ---------- Prospecção: campanhas ----------
let campEditada = null, previaPedido = 0, atrasoPrevia, modelosAbordagem = [], exemploCamp = null;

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
    await garantirFixa().catch(() => {});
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
  // encerrada também: um envio "Não sei se saiu" dela precisa continuar visível para ser resolvido
  carregarChip(campanhas.some(c => c.modo === "automatico") || !!cfgProsp.auto_followup_ativo);
}

// ---------- cartão do chip (envio automático) ----------
let temAutomatica = false, relogioChip = null;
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
  // à mostra só a ação do momento, Editar e Revisar sites; o resto fica no menu "⋯"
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
  } else if (c.pendentes) {  // encerrada com um item que ficou aberto: falta dizer se a mensagem foi enviada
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

// menu "⋯" com ações menos usadas; fecha ao escolher, com Esc ou clicando fora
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

// campanhas automáticas: Iniciar confere se o chip está conectado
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

// apaga a campanha e a fila; os envios confirmados ficam no histórico dos leads (para desfazer um envio, use Ver enviados)
async function excluirCampanha(c) {
  const envios = c.funil.abordados;
  if (!confirm(`Excluir a campanha "${c.nome}"? A fila dela é apagada e isso não pode ser desfeito.` +
    (envios ? `\n\n${plural(envios, "envio confirmado continua", "envios confirmados continuam")} no histórico dos leads e esses números seguem como já abordados. Se algum foi confirmado por engano, cancele e use "Ver enviados" antes.` : ""))) return;
  try { await api(`/api/campanhas/${c.id}/excluir`, {}); }
  catch (e) { aviso(e.message, {erro:true}); return; }
  aviso(`Campanha "${c.nome}" excluída.`);
  carregarCampanhas();
}

// envios confirmados da campanha; "Não enviei" desfaz um "Sim, enviei" dado por engano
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

// leads com site próprio esperam o Yohan olhar o site; só "Mandar" libera o disparo automático para eles.
// A decisão fica na linha com "Desfazer" (o aviso flutuante fica atrás da janela e não recebe clique).
function mostrarModalSites(titulo, lista) {
  $("sTitulo").textContent = titulo;
  $("sLista").replaceChildren(...lista.map(s => {
    const acoes = el("div", {className:"acoes"});
    const decidir = async decisao => {
      try { await api(`/api/leads/${encodeURIComponent(s.place_id)}/site`, {decisao}); }
      catch (e) { aviso(e.message, {erro:true}); return; }
      mostrar(decisao);
      if (tela === "prospeccao") carregarCampanhas();
      else if (tela === "hoje") window.carregarHoje?.();
    };
    const mostrar = decisao => acoes.replaceChildren(...(decisao ? [
      el("span", {className:"decidido", textContent:decisao === "mandar" ? "Vai receber" : "Não vai receber"}),
      el("button", {className:"btn", type:"button", textContent:"Desfazer", ariaLabel:`Desfazer a decisão sobre ${s.nome}`, onclick: () => decidir("")})
    ] : [
      el("button", {className:"btn", type:"button", textContent:"Não mandar", ariaLabel:`Não mandar para ${s.nome}`, onclick: () => decidir("nao_mandar")}),
      el("button", {className:"btn primario", type:"button", textContent:"Mandar", ariaLabel:`Mandar para ${s.nome}`, onclick: () => decidir("mandar")})
    ]));
    mostrar("");
    return el("li", {},
      el("div", {},
        el("b", {}, s.nome, s.em_campanha && el("span", {className:"selo etapa", style:"margin-left:8px", textContent:"Na fila"})),
        el("span", {className:"sub", textContent:[s.segmento && cap(s.segmento), s.cidade, s.nota != null && `★${String(s.nota).replace(".", ",")} (${s.avaliacoes || 0})`].filter(Boolean).join(" · ")}),
        el("a", {className:"site", href:s.site_atual, target:"_blank", rel:"noopener noreferrer", textContent:s.site_atual.replace(/^https?:\/\/(www\.)?/, "").replace(/\/$/, "") + " ↗"}),
        s.problemas && el("span", {className:"sub", textContent:`Problemas: ${s.problemas}`})),
      acoes);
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
    [res, audios] = await Promise.all([api("/api/resumo"), api("/api/audios"), carregarModelosAbordagem(),
                                     exemploLead(), api("/api/config").then(x => cfgProsp = x)]);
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
    ? "O chip conectado manda sozinho, nos dias, horários e intervalos de Configurações → Envio automático. Quem responder, você atende pelo celular do chip."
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
    if (pedido !== previaPedido) return;  // o filtro mudou enquanto contava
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
  const pedirAudio = $("cModo").value === "automatico" && $("cAudio").value &&
    !$("cAudio").selectedOptions[0]?.disabled && m.etapa !== "pedido_audio";
  $("cPreviaRot").textContent = l ? `Prévia com ${l.nome}` : "Prévia";
  $("cPrevia").textContent = preencher(vs[0] || "", l).pronto +
    (pedirAudio ? "\n\nPosso enviar um áudio?" : "") +
    (vs.length > 1 ? `

(+ ${plural(vs.length - 1, "outra versão", "outras versões")}: cada envio sorteia uma)` : "");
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
      if ($("cModelo").value) dados.modelo_id = Number($("cModelo").value);  // vazio = manter a mensagem atual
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

// ---------- Prospecção rápida ----------
// estados: carregando | pronto | pular | aguardando | fim
const R = {camp:null, item:null, lead:null, texto:"", faltando:[], chave:null, estado:"", ocupado:false,
           enviados:0, pulados:0, hoje:0, limite:0, falhou:null, detalhes:false};

function diasTrabalho(texto) {
  const dias = new Set();
  for (const parte of String(texto || "1-6").split(",")) {
    const [a, b = a] = parte.split("-").map(Number);
    for (let d = a; d <= b; d++) dias.add(d % 7);  // 1 = segunda ... 7 = domingo; getDay() usa 0 para domingo
  }
  return dias;
}
function avisoHorario() {
  const agora = new Date(), hm = agora.toTimeString().slice(0, 5);
  const fora = !diasTrabalho(cfgProsp.dias_uteis).has(agora.getDay()) || hm < cfgProsp.horario_inicio || hm >= cfgProsp.horario_fim;
  const dias = {"1-5":"de segunda a sexta", "1-6":"de segunda a sábado", "1-7":"todos os dias"}[cfgProsp.dias_uteis] || "nos dias configurados";
  $("rHorario").textContent = `Fora do horário comercial (${dias}, das ${cfgProsp.horario_inicio} às ${cfgProsp.horario_fim}). Você pode enviar, mas a mensagem pode chegar numa hora ruim.`;
  $("rHorario").hidden = !fora;
}

function estado(nome) {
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
  try { cfgProsp = await api("/api/config"); } catch { /* fica a última configuração lida */ }
  avisoHorario();
  estado("carregando");
  $("rDlg").showModal();
  carregarProximo();
}

async function carregarProximo() {
  estado("carregando");
  let d;
  try { d = await api(`/api/campanhas/${R.camp.id}/proximo`); }
  catch (e) { fim("erro", e.message); return; }
  if (d.fim) { fim(d.motivo); return; }
  // proteção: o mesmo item recusado de novo pararia a tela num laço
  if (R.falhou === d.item.id && d.item.estado !== "aberto") {
    fim("erro", "Este lead não pode ser aberto agora e a fila não conseguiu passar para o próximo. Feche e confira a campanha.");
    return;
  }
  Object.assign(R, {item:d.item, lead:d.lead, texto:d.texto, faltando:d.faltando, chave:d.item.chave || null, hoje:d.hoje, limite:d.limite});
  $("rCont").textContent = `Hoje ${d.hoje} de ${d.limite} · ${plural(d.restantes, "lead", "leads")} na fila`;
  mostrarLead(d.lead);
  $("rTexto").value = d.texto;
  avisosTexto();
  if (d.item.estado !== "aberto") { estado("pronto"); return; }
  $("rTexto").value = localStorage.getItem(chaveTexto(d.item.id)) || d.texto;  // o texto que foi aberto, se editado
  // ficou aberto da última vez (LeadFlow fechado no meio): pergunta antes de seguir
  if (!R.chave) {
    try { R.chave = (await api(`/api/fila/${d.item.id}/abrir`, {texto:d.texto})).chave; }
    catch (e) { R.falhou = d.item.id; aviso(e.message + " Pule este lead (P) para seguir.", {erro:true}); estado("pronto"); return; }
  }
  $("rConfTitulo").textContent = `Você enviou a mensagem para ${d.lead.nome}?`;
  $("rConfSub").textContent = "Você abriu o WhatsApp para este lead e não confirmou. Só conta como enviada se você confirmar aqui.";
  estado("aguardando");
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

// variável vazia bloqueia até editar; nome comprido do Google só avisa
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

// abre a conversa no app do computador ou no WhatsApp Web (Configurações); nada é enviado sozinho
function abrirWhatsApp(numero, texto) {
  const t = encodeURIComponent(texto);
  if (cfgProsp.abrir_em === "web") window.open(`https://web.whatsapp.com/send?phone=${numero}&text=${t}`, "leadflowWhatsApp");
  else location.href = `whatsapp://send?phone=${numero}&text=${t}`;
}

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
  localStorage.setItem(chaveTexto(R.item.id), texto);  // se o LeadFlow fechar antes da confirmação
  abrirWhatsApp(R.lead.whatsapp, texto);
  $("rConfTitulo").textContent = `Você enviou a mensagem para ${R.lead.nome}?`;
  $("rConfSub").textContent = "Envie no WhatsApp e volte aqui. Abrir a conversa não conta: só conta se você confirmar.";
  estado("aguardando");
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
  // Enter a mais por engano: dá para desfazer por 10 segundos (depois, em "Ver enviados" no cartão da campanha)
  const desfazer = {rotulo:"Desfazer", fn: async () => {
    const x = await desfazerEnvio(chave);
    if (!x) return;
    R.enviados--; R.hoje--;
    avisoDesfeito(nome, x);
    if (["pronto", "fim"].includes(R.estado)) carregarProximo();  // a vaga do limite voltou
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
  estado("pronto");
}

// já falei com ele fora do LeadFlow: o lead vira Contatado. Na volta, a fila o bloqueia por status
// e nenhuma campanha o inclui de novo. Não conta como envio nem entra no limite do dia.
async function jaFalei() {
  if (R.ocupado || !["pular", "pronto"].includes(R.estado)) return;
  R.ocupado = true;
  try {
    if (R.chave || R.item.estado === "aberto") await api(`/api/fila/${R.item.id}/desistir`, {});
    await api(`/api/leads/${encodeURIComponent(R.lead.place_id)}`, {status:"contatado"});
  } catch (e) { aviso(e.message, {erro:true}); estado("pronto"); return; }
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
  catch (e) { aviso(e.message, {erro:true}); estado("pronto"); return; }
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
  estado("fim");
}

PULAR.forEach(([motivo, rotulo], i) => $("rMotivos").append(
  el("button", {className:"btn", type:"button", onclick: () => pularItem(motivo)}, el("kbd", {textContent:i + 1}), " " + rotulo)));
$("rMotivos").append(el("button", {className:"btn", type:"button", style:"margin-left:auto", onclick: () => estado("pronto")},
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
$("rPularBtn").onclick = () => estado("pular");
$("rEditar").onclick = editarTexto;
$("rExemplo").onclick = abrirExemplo;
$("rDetBtn").onclick = alternarDetalhes;
$("rAjudaBtn").onclick = alternarAjuda;
$("rSim").onclick = confirmarItem;
$("rNao").onclick = desistirItem;
$("rReabrir").onclick = () => abrirWhatsApp(R.lead.whatsapp, $("rTexto").value.trim());
$("rFimFechar").onclick = () => $("rDlg").close();

// atalhos: valem fora dos campos de texto, exceto Esc e Ctrl+Enter
$("rDlg").addEventListener("cancel", ev => ev.preventDefault());  // o Esc é tratado abaixo
$("rDlg").addEventListener("keydown", ev => {
  const campo = ev.target.matches("textarea, input, select");
  if (ev.key === "Escape") {
    ev.preventDefault();
    if (!$("rAtalhos").hidden) return alternarAjuda();
    if (campo) return $("rCorpo").focus();
    if (R.estado === "aguardando") return desistirItem();
    if (R.estado === "pular") return estado("pronto");
    return $("rDlg").close();
  }
  if (ev.key === "Enter" && ev.ctrlKey) {
    ev.preventDefault();
    if (R.estado === "aguardando") return confirmarItem();
    if (R.estado === "pronto") return campo ? abrirItem() : editarTexto();
    return;
  }
  if (campo || ev.ctrlKey || ev.altKey || ev.metaKey) return;
  if (ev.key === "Enter" && ev.target.matches("button, a")) return;  // o botão em foco faz a ação dele
  const k = ev.key.toLowerCase();
  // "?" no teclado americano e no ABNT2 (Shift + a tecla ao lado do Shift direito)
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
  const acoes = {p: () => estado("pular"), e: abrirExemplo, d: alternarDetalhes};
  if (acoes[k]) { ev.preventDefault(); acoes[k](); }
});
$("rDlg").addEventListener("close", () => {
  if (R.estado === "aguardando")
    aviso(`${R.lead.nome} ficou aguardando confirmação. Na próxima vez, a fila pergunta por ele primeiro.`);
  R.estado = "";
  if (tela === "prospeccao") carregarCampanhas();
});

// ---------- Configurações: limite, horário e onde abrir o WhatsApp ----------
const cartaoCfg = el("div", {className:"cartao"});
cartaoCfg.innerHTML = `
  <h2>Prospecção</h2>
  <span class="sub">Vale para todas as campanhas e para os envios fora delas.</span>
  <div class="cfg-grade">
    <div><label for="cfgLimite">Limite de primeiras mensagens por dia</label><input id="cfgLimite" type="number" min="1" max="500"></div>
    <div><label for="cfgAbrir">Abrir as conversas no</label>
      <select id="cfgAbrir"><option value="desktop">WhatsApp do computador</option><option value="web">WhatsApp Web</option></select></div>
    <div><label for="cfgDias">Dias de trabalho</label>
      <select id="cfgDias"><option value="1-5">Segunda a sexta</option><option value="1-6">Segunda a sábado</option><option value="1-7">Todos os dias</option></select></div>
    <div><label for="cfgIni">Horário comercial</label>
      <div class="horas"><input id="cfgIni" type="time" aria-label="Início do horário comercial"> às <input id="cfgFim" type="time" aria-label="Fim do horário comercial"></div></div>
    <div><label for="cfgMinNota">Nota mínima (acima de)</label>
      <input id="cfgMinNota" type="number" min="0" max="5" step="0.1" placeholder="4.5">
      <span class="sub">Ex.: <b>4,5</b> aborda só empresas acima de 4,5★ (0 = sem mínimo).</span></div>
    <div><label for="cfgMinAval">Mínimo de avaliações</label>
      <input id="cfgMinAval" type="number" min="0" max="100000" placeholder="50">
      <span class="sub">O disparo automático pula empresas abaixo desses mínimos.</span></div>
    <div style="grid-column:1/-1"><label for="cfgCadencia">Cadência padrão de follow-up (usada quando não houver modelos por dia)</label>
      <input id="cfgCadencia" placeholder="3,7,15,30">
      <span class="sub">Quando você configura retornos por dia na Biblioteca (3d, 5d, 7d, 15d, 30d), as datas são contadas automaticamente a partir da 1ª mensagem.</span></div>
  </div>
  <p class="sub">Fora do horário, a Prospecção rápida avisa, mas não impede o envio.</p>`;
$("telaConfig").querySelector(".cartao").before(cartaoCfg);

const cartaoAuto = el("div", {className:"cartao"});
cartaoAuto.innerHTML = `
  <h2>Envio automático (chip)</h2>
  <span class="sub">Vale para todas as campanhas automáticas, somadas. O limite geral de cima também conta.</span>
  <div class="cfg-grade">
    <div><label for="aDias">Dias de envio</label>
      <select id="aDias"><option value="1-5">Segunda a sexta</option><option value="1-6">Segunda a sábado</option><option value="1-7">Todos os dias</option></select></div>
    <div><label for="aLimite">Mensagens por dia pelo chip</label><input id="aLimite" type="number" min="1" max="500"></div>
    <div><label for="aJanelas">Horários de envio</label><input id="aJanelas" placeholder="09:00-12:00,14:00-17:00" aria-describedby="aJanelasSub">
      <span class="sub" id="aJanelasSub">Um ou mais períodos, separados por vírgula.</span></div>
    <div><label for="aMin">Intervalo entre envios (minutos)</label>
      <div class="horas"><input id="aMin" type="number" min="1" max="120" aria-label="Intervalo mínimo em minutos"> a <input id="aMax" type="number" min="1" max="120" aria-label="Intervalo máximo em minutos"></div></div>
  </div>
  <label class="marcar"><input type="checkbox" id="aPausar"> Pausar as campanhas automáticas se o chip desconectar</label>
  <hr style="border:0;border-top:1px solid var(--linha);margin:18px 0 14px">
  <h3 style="margin:0 0 4px;font-size:15.5px;font-weight:700">Follow-up automático por dia (3, 5, 7, 15, 30…)</h3>
  <p class="sub" style="margin:0 0 10px">Dispara a mensagem de cada dia da Biblioteca contado a partir da <b>1ª mensagem</b>, respeitando o limite diário do chip, o mínimo de nota/avaliações e pedidos de descadastro.</p>
  <div id="aFuSeq" class="sub" style="margin:0 0 10px"></div>
  <label class="marcar"><input type="checkbox" id="aFuAtivo"> Ligar follow-up automático pelo chip</label>
  <div class="marcar" style="margin-top:6px;flex-wrap:wrap"><label style="display:inline-flex;align-items:center;gap:6px;margin:0;cursor:pointer"><input type="checkbox" id="aFuSemInt"> Enviar também para leads <b>Sem interesse</b></label> a partir de <input id="aFuSemIntMin" type="number" min="0" max="365" aria-label="Dias mínimos para leads sem interesse" style="width:66px;padding:3px 6px"> dias (pula descadastrados e "Sem retorno")</div>
  <div class="cfg-grade" style="margin-top:6px">
    <div style="grid-column:1/-1"><label for="aFuModelo">Modelo padrão (opcional — só usado se não houver retornos por dia)</label>
      <select id="aFuModelo"><option value="">Usar os retornos por dia da Biblioteca</option></select></div>
    <div><label for="aFuMax">Máximo de mensagens (só modo padrão)</label><input id="aFuMax" type="number" min="2" max="10"></div>
    <div><label for="aFuDias">Esperar no mínimo em dias (só modo padrão)</label><input id="aFuDias" type="number" min="1" max="90"></div>
  </div>
  <p class="sub" style="margin-top:14px">Comece com poucas mensagens por dia e aumente aos poucos: o chip pode ser bloqueado. Envio via <b>Evolution API</b>.</p>`;
cartaoCfg.after(cartaoAuto);

let temRetornoPorDia = false;
async function carregarModelosFollowupAuto() {
  try {
    const lista = await api("/api/modelos?etapa=retorno");
    const porDia = lista.filter(m => m.dias_retorno != null).sort((a, b) => a.dias_retorno - b.dias_retorno);
    temRetornoPorDia = porDia.length > 0;
    const diasUnicos = [...new Set(porDia.map(m => m.dias_retorno))];
    $("aFuSeq").replaceChildren(
      temRetornoPorDia
        ? `Sequência configurada: ${diasUnicos.map(d => `${d}d ✓`).join(" · ")} — `
        : "Nenhum retorno por dia configurado ainda — ",
      el("button", {type:"button", className:"link", textContent:"Configurar na Biblioteca", onclick: () => irPara("biblioteca")}),
    );
    const sel = $("aFuModelo");
    sel.replaceChildren(
      el("option", {value:"", textContent: temRetornoPorDia ? "Usar a sequência por dia da Biblioteca" : (lista.length ? "Escolha um modelo de retorno…" : "Nenhum modelo de retorno ativo (crie na Biblioteca)")}),
      ...lista.map(m => el("option", {value:String(m.id), textContent: m.dias_retorno != null ? `${m.nome} (${m.dias_retorno}d)` : m.nome})),
    );
    sel.value = cfgProsp.auto_followup_modelo_id != null ? String(cfgProsp.auto_followup_modelo_id) : "";
  } catch { /* mantém opções atuais */ }
}

function mostrarCfgAuto() {
  if (![...$("aDias").options].some(o => o.value === cfgProsp.auto_dias))
    $("aDias").append(el("option", {value:cfgProsp.auto_dias, textContent:cfgProsp.auto_dias}));
  $("aDias").value = cfgProsp.auto_dias; $("aLimite").value = cfgProsp.auto_limite_diario;
  $("aJanelas").value = cfgProsp.auto_janelas; $("aMin").value = cfgProsp.auto_intervalo_min; $("aMax").value = cfgProsp.auto_intervalo_max;
  $("aPausar").checked = !!cfgProsp.pausar_ao_desconectar;
  $("aFuAtivo").checked = !!cfgProsp.auto_followup_ativo;
  $("aFuSemInt").checked = cfgProsp.auto_followup_sem_interesse !== false;
  $("aFuSemIntMin").value = cfgProsp.auto_followup_sem_interesse_min_dias ?? 30;
  $("aFuSemIntMin").disabled = !$("aFuSemInt").checked;
  $("aFuMax").value = cfgProsp.auto_followup_max_toques ?? 2;
  $("aFuDias").value = cfgProsp.auto_followup_dias ?? 3;
  $("aFuModelo").value = cfgProsp.auto_followup_modelo_id != null ? String(cfgProsp.auto_followup_modelo_id) : "";
}
$("aDias").onchange = () => guardarCfg({auto_dias:$("aDias").value});
$("aLimite").onchange = () => guardarCfg({auto_limite_diario:Number($("aLimite").value)});
$("aJanelas").onchange = () => guardarCfg({auto_janelas:$("aJanelas").value.replace(/\s+/g, "")});
$("aMin").onchange = $("aMax").onchange = () => guardarCfg({auto_intervalo_min:Number($("aMin").value), auto_intervalo_max:Number($("aMax").value)});
$("aPausar").onchange = () => guardarCfg({pausar_ao_desconectar:$("aPausar").checked});
$("aFuAtivo").onchange = () => {
  const modelo = $("aFuModelo").value ? Number($("aFuModelo").value) : null;
  if ($("aFuAtivo").checked && !temRetornoPorDia && !modelo) {
    aviso("Crie ao menos uma mensagem de Retorno por dia (ex.: 3, 7, 15, 30) na Biblioteca antes de ligar.", {erro:true});
    $("aFuAtivo").checked = false;
    return;
  }
  guardarCfg({auto_followup_ativo:$("aFuAtivo").checked, auto_followup_modelo_id:modelo});
};
$("aFuSemInt").onchange = () => guardarCfg({auto_followup_sem_interesse:$("aFuSemInt").checked});
$("aFuSemIntMin").onchange = () => guardarCfg({auto_followup_sem_interesse_min_dias:Math.trunc(Number($("aFuSemIntMin").value))});
$("aFuModelo").onchange = () => {
  const modelo = $("aFuModelo").value ? Number($("aFuModelo").value) : null;
  const dados = {auto_followup_modelo_id:modelo};
  if (modelo === null && !temRetornoPorDia && cfgProsp.auto_followup_ativo) dados.auto_followup_ativo = false;
  guardarCfg(dados);
};
$("aFuMax").onchange = () => guardarCfg({auto_followup_max_toques:Number($("aFuMax").value)});
$("aFuDias").onchange = () => guardarCfg({auto_followup_dias:Number($("aFuDias").value)});

function mostrarCfg() {
  $("cfgLimite").value = cfgProsp.limite_global;
  $("cfgAbrir").value = cfgProsp.abrir_em;
  $("cfgMinNota").value = cfgProsp.min_nota ?? 4.5;
  $("cfgMinAval").value = cfgProsp.min_avaliacoes ?? 50;
  window.setAbrirEmZap?.(cfgProsp.abrir_em);
  window.setMinimos?.(cfgProsp.min_nota ?? 4.5, cfgProsp.min_avaliacoes ?? 50);
  if (cfgProsp.cadencia_followup) {
    $("cfgCadencia").value = cfgProsp.cadencia_followup;
    window.atualizarCadenciaLocal?.(cfgProsp.cadencia_followup);
  }
  if (![...$("cfgDias").options].some(o => o.value === cfgProsp.dias_uteis))
    $("cfgDias").append(el("option", {value:cfgProsp.dias_uteis, textContent:cfgProsp.dias_uteis}));
  $("cfgDias").value = cfgProsp.dias_uteis;
  $("cfgIni").value = cfgProsp.horario_inicio; $("cfgFim").value = cfgProsp.horario_fim;
  if ("auto_dias" in cfgProsp) mostrarCfgAuto();
}
async function guardarCfg(dados) {
  if (await salvarConfig(dados)) {
    Object.assign(cfgProsp, dados);
    if ("abrir_em" in dados) window.setAbrirEmZap?.(dados.abrir_em);
    if ("min_nota" in dados || "min_avaliacoes" in dados)
      window.setMinimos?.(cfgProsp.min_nota ?? 4.5, cfgProsp.min_avaliacoes ?? 50);
    if ("cadencia_followup" in dados) window.atualizarCadenciaLocal?.(dados.cadencia_followup);
    mostrarCfg();
    aviso("Configuração salva.");
  }
  else mostrarCfg();  // não gravou: volta ao valor salvo
}
$("cfgMinNota").onchange = () => guardarCfg({min_nota:Number($("cfgMinNota").value)});
$("cfgMinAval").onchange = () => guardarCfg({min_avaliacoes:Math.trunc(Number($("cfgMinAval").value))});
$("cfgCadencia").onchange = () => guardarCfg({cadencia_followup:$("cfgCadencia").value.replace(/\s+/g, "")});
$("cfgLimite").onchange = () => {
  const n = Number($("cfgLimite").value);
  if (!Number.isInteger(n) || n < 1 || n > 500) { aviso("O limite por dia vai de 1 a 500.", {erro:true}); mostrarCfg(); return; }
  guardarCfg({limite_global:n});
};
$("cfgAbrir").onchange = () => guardarCfg({abrir_em:$("cfgAbrir").value});
$("cfgDias").onchange = () => guardarCfg({dias_uteis:$("cfgDias").value});
$("cfgIni").onchange = $("cfgFim").onchange = () => {
  if (!$("cfgIni").value || !$("cfgFim").value || $("cfgIni").value >= $("cfgFim").value) {
    aviso("O horário de início precisa vir antes do fim.", {erro:true}); mostrarCfg(); return;
  }
  guardarCfg({horario_inicio:$("cfgIni").value, horario_fim:$("cfgFim").value});
};
api("/api/config").then(c => { cfgProsp = c; mostrarCfg(); }).catch(() => mostrarCfg());

// ---------- troca de tela (chamado por irPara no index.html) ----------
window.aoAbrirTela = v => {
  if (v !== "prospeccao") clearTimeout(relogioChip);
  if (v === "prospeccao") carregarCampanhas();
  else if (v === "biblioteca") carregarBiblioteca();
  else if (v === "vendas") window.aoAbrirVendas?.();  // /static/vendas.js
  else if (v === "config") {
    api("/api/config").then(c => { cfgProsp = c; mostrarCfg(); return carregarModelosFollowupAuto(); }).catch(() => {});
  }
};
