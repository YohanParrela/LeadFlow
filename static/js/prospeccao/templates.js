/* LeadFlow: marcação estrutural das telas Prospecção/Biblioteca e diálogos (#mDlg, #cDlg, #eDlg, #sDlg, #rDlg). */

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
  <div class="seq-ret" id="bContextos" role="group" aria-label="Modelos de follow-up por situação"></div>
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
  <div id="mContextoBox" hidden>
    <label for="mContexto">Situação do follow-up</label>
    <select id="mContexto"><option value="">Retorno por dia ou padrão</option></select>
    <div id="mPassoBox" hidden>
      <label for="mPasso">Enviar quantos dias depois, se o cliente não responder?</label>
      <input id="mPasso" type="number" min="1" max="365" value="3" style="max-width:120px">
      <span class="sub" style="margin-top:6px">Para mandar mais de um follow-up nessa situação, crie uma mensagem para cada prazo
        (ex.: <b>3, 7 e 15 dias</b>). Os dias contam a partir do envio que abriu a situação.</span>
    </div>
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
    <span class="sub" id="cAudioAjuda">Campanhas automáticas enviam este áudio como mensagem de voz assim que o lead responder à primeira mensagem (exceto recusas/descadastro). Formatos: OGG, OPUS, MP3, M4A ou WAV (até 10 MB).</span>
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
