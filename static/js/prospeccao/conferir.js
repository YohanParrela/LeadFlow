/* LeadFlow: diálogos de conferência abertos pela tela Início: envios sem confirmação e revisão de sites. */

window.conferirIncertos = async function conferirIncertos() {
  let lista;
  try { lista = (await api("/api/automacao")).incertos; }
  catch (e) { aviso(e.message, {erro:true}); return; }
  $("iLista").replaceChildren(...lista.map(i => el("li", {},
    el("div", {}, el("b", {textContent:i.empresa}),
      el("span", {className:"sub", textContent:`${i.telefone} · ${dataBr(i.aberto_em.slice(0, 10))} às ${i.aberto_em.slice(11, 16)}`}),
      el("p", {className:"texto-m", textContent:i.texto || ""})),
    el("div", {className:"acoes"},
      el("button", {className:"btn", type:"button", textContent:"Não saiu", ariaLabel:`A mensagem para ${i.empresa} não saiu`, onclick: () => resolverIncerto(i, false)}),
      el("button", {className:"btn primario", type:"button", textContent:"Saiu", ariaLabel:`A mensagem para ${i.empresa} saiu`, onclick: () => resolverIncerto(i, true)})))));
  if (!lista.length) $("iLista").append(el("li", {className:"sub", textContent:"Nenhuma mensagem esperando conferência."}));
  if (!$("iDlg").open) $("iDlg").showModal();
};

async function resolverIncerto(i, saiu) {
  if (!saiu && !confirm(`Confirma que a mensagem para ${i.empresa} NÃO está no WhatsApp do chip? A empresa volta para a fila e pode receber a mensagem depois.`)) return;
  try { await api(`/api/fila/${i.item_id}/incerto`, {saiu}); }
  catch (e) { aviso(e.message, {erro:true}); return; }
  aviso(saiu ? `Envio para ${i.empresa} registrado.` : `${i.empresa} voltou para a fila.`);
  window.conferirIncertos();
  window.carregarHoje?.();
}

function mostrarModalSites(titulo, lista) {
  $("sTitulo").textContent = titulo;
  $("sLista").replaceChildren(...lista.map(s => {
    const acoes = el("div", {className:"acoes"});
    const texto = el("textarea", {rows:3, maxLength:4000, value:s.mensagem_site, ariaLabel:`Mensagem falando do site de ${s.nome}`});
    const decidir = async (decisao, mensagem) => {
      try { await api(`/api/leads/${encodeURIComponent(s.place_id)}/site`, {decisao, mensagem}); }
      catch (e) { aviso(e.message, {erro:true}); return; }
      texto.disabled = !!decisao;
      mostrar(decisao, mensagem);
      if (tela === "hoje") window.carregarHoje?.();
    };
    const mostrar = (decisao, mensagem) => acoes.replaceChildren(...(decisao ? [
      el("span", {className:"decidido", textContent:decisao !== "mandar" ? "Não vai receber" : mensagem ? "Vai receber a mensagem sobre o site" : "Vai receber a mensagem normal"}),
      el("button", {className:"btn", type:"button", textContent:"Desfazer", ariaLabel:`Desfazer a decisão sobre ${s.nome}`, onclick: () => decidir("")}),
    ] : [
      el("button", {className:"btn", type:"button", textContent:"Não mandar", ariaLabel:`Não mandar para ${s.nome}`, onclick: () => decidir("nao_mandar")}),
      el("button", {className:"btn", type:"button", textContent:"Mandar normal", ariaLabel:`Mandar a mensagem normal para ${s.nome}`, onclick: () => decidir("mandar")}),
      el("button", {className:"btn primario", type:"button", textContent:"Mandar falando do site", ariaLabel:`Mandar a mensagem sobre o site para ${s.nome}`, onclick: () => decidir("mandar", texto.value)}),
    ]));
    mostrar("");
    return el("li", {},
      el("div", {},
        el("b", {}, s.nome, s.em_campanha && el("span", {className:"selo etapa", style:"margin-left:8px", textContent:"Na fila"})),
        el("span", {className:"sub", textContent:[s.segmento && cap(s.segmento), s.cidade, s.nota != null && `★${String(s.nota).replace(".", ",")} (${s.avaliacoes || 0})`].filter(Boolean).join(" · ")}),
        el("a", {className:"site", href:s.site_atual, target:"_blank", rel:"noopener noreferrer", textContent:s.site_atual.replace(/^https?:\/\/(www\.)?/, "").replace(/\/$/, "") + " ↗"}),
        s.problemas && el("span", {className:"sub", textContent:`Problemas: ${s.problemas}`})),
      texto, acoes);
  }));
  if (!lista.length) $("sLista").append(el("li", {className:"sub", textContent:"Nenhum site esperando revisão."}));
  if (!$("sDlg").open) $("sDlg").showModal();
}

window.revisarTodosSites = async function revisarTodosSites() {
  let lista;
  try { lista = await api("/api/sites/revisar"); }
  catch (e) { aviso(e.message, {erro:true}); return; }
  mostrarModalSites(`Revisar sites (${lista.length})`, lista);
};
