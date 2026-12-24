/* LeadFlow: marcação estrutural da tela Textos e dos diálogos (#mDlg, #sDlg, #iDlg). */

const VOLTAR = (tela, nome) => `<button type="button" class="link voltar" data-ir="${tela}">Voltar para ${nome}</button>`;

$("telaBiblio").innerHTML = `
  ${VOLTAR("config", "Ajustes")}
  <header>
    <div class="titulo">
      <h1>Textos</h1>
      <p class="lead-sub">Tudo que o LeadFlow manda: a primeira mensagem e os retornos.</p>
    </div>
    <div class="acoes-topo">
      <button class="btn primario" id="bNova" data-ico="livro">Nova mensagem</button>
    </div>
  </header>
  <section class="cartao fu-painel" id="bFollowups" aria-label="Follow-ups"></section>
  <div class="ferramentas">
    <select id="bEtapa" aria-label="Etapa"><option value="">Todas as etapas</option></select>
    <select id="bVer" aria-label="Mostrar"><option value="0">Ativas</option><option value="1">Arquivadas</option></select>
  </div>
  <div class="grade" id="bLista"></div>
  <section class="cartao" aria-label="Qual mensagem responde mais">
    <h2>Qual mensagem responde mais</h2>
    <p class="sub">Para comparar duas mensagens, escreva as duas no mesmo modelo, separadas por uma linha com ---. Cada lead recebe uma, no sorteio. Resposta automática (até 15 segundos) não conta. Espere umas 100 de cada antes de escolher.</p>
    <div id="versoes"></div>
  </section>`;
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
    <label for="mContexto">Enviar se o cliente não responder depois de</label>
    <select id="mContexto"><option value="">Primeira mensagem</option></select>
  </div>
  <div class="dias-box" id="mDiasBox" hidden>
    <label for="mDias">Quantos dias depois?</label>
    <div class="dias-linha" id="mDiasChips">
      ${DIAS_RETORNO_PRESETS.map(d => `<button type="button" data-dia="${d}">${d} dias</button>`).join("")}
      <button type="button" data-dia="" id="mGeral" hidden>Geral</button>
      <input id="mDias" type="number" min="1" max="365" placeholder="Outro dia" aria-label="Outro número de dias">
    </div>
    <span class="sub" style="margin-top:6px">Para mandar mais de um follow-up, crie uma mensagem para cada prazo (ex.: <b>3, 7 e 15 dias</b>).</span>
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

<dialog id="sDlg" aria-labelledby="sTitulo"><div class="corpo">
  <button class="btn icone fechar" type="button" data-fecha data-ico="x" aria-label="Fechar"></button>
  <h2 id="sTitulo">Revisar sites</h2>
  <span class="sub">Essas empresas já têm site. Abra o site e decida: só recebem a mensagem automática se você mandar. Enquanto isso, o disparo segue com os outros.</span>
  <ul class="enviados sites" id="sLista"></ul>
</div></dialog>

<dialog id="iDlg" aria-labelledby="iTitulo"><div class="corpo">
  <button class="btn icone fechar" type="button" data-fecha data-ico="x" aria-label="Fechar"></button>
  <h2 id="iTitulo">Não sei se saiu</h2>
  <span class="sub">O envio começou e não teve confirmação. Confira no WhatsApp do chip se a mensagem está lá. O LeadFlow nunca reenvia sozinho.</span>
  <ul class="enviados sites" id="iLista"></ul>
</div></dialog>`);

for (const id of ["telaBiblio", "mDlg", "sDlg", "iDlg"]) comIcones($(id));
for (const [v, t] of Object.entries(ETAPAS)) {
  $("bEtapa").append(el("option", {value:v, textContent:t}));
  $("mEtapa").append(el("option", {value:v, textContent:t}));
}
