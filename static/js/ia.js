/* LeadFlow: assistente de IA comercial (diálogo #ia, controle de abort/corrida e versões). */

let leadIA = null, iaVersao = "";
// cada pedido à IA tem um número; abrir outro lead ou fechar cancela o pedido em andamento
let iaPedido = 0, iaControle = null;

function cancelarIA() {
  iaPedido++;
  iaControle?.abort();
  iaControle = null;
  document.querySelectorAll("#ia [data-acao]").forEach(x => x.disabled = false);
}
$("ia").addEventListener("close", cancelarIA);

// o que sai do assistente vai para o histórico: mensagem do cliente e texto enviado (análise não é mensagem)
function mensagensIA() {
  const ms = [];
  if ($("iaCliente").value.trim()) ms.push({autor:"cliente", texto:$("iaCliente").value});
  if (iaVersao !== "Análise" && $("iaTexto").value.trim()) ms.push({autor:"eu", texto:$("iaTexto").value, versao:iaVersao || "Escrita à mão"});
  return ms;
}

function abrirIA(l) {
  cancelarIA();
  leadIA = l; iaVersao = "";
  $("iaTitulo").textContent = l.nome;
  $("iaSub").textContent = `${cap(l.segmento)}, ${l.cidade} - ${l.uf}. ${TIPOS[l.tipo] || ""}` + (l.toques ? ` · ${plural(l.toques, "mensagem enviada", "mensagens enviadas")}` : "");
  $("iaAnalise").hidden = l.tipo !== "site_ruim";
  const ehNovo = l.status === "novo";
  $("iaMsg").classList.toggle("primario", ehNovo);
  $("iaFollowup").classList.toggle("primario", !ehNovo);
  $("iaFollowup").textContent = l.status === "sem interesse" ? "Escrever follow-up de reabordagem" : "Escrever follow-up";
  $("iaCliente").value = ""; $("iaTexto").value = ""; $("iaStatus").className = ""; $("iaVersoes").replaceChildren();
  $("iaStatus").textContent = $("vendedor").value.trim() ? "" : "Dica: preencha \"Seu perfil para a IA\" em Configurações para a mensagem se apresentar com seu nome.";
  $("iaZap").hidden = !l.whatsapp;
  const site = localStorage.getItem("siteExemplo:" + l.place_id);  // null = não tem
  $("iaTemSite").checked = site !== null; $("iaSite").value = site || ""; $("iaSite").hidden = site === null;
  $("ia").showModal();
  if (ehNovo) pedirIA("mensagem");  // lead novo: já traz a primeira abordagem pronta
}

const NOMES_VERSOES = ["Natural e consultiva", "Curta e direta", "Informal e personalizada"];
function mostrarVersoes(versoesLista = []) {
  const botoes = versoesLista.length > 1 ? versoesLista.map((v, i) => el("button", {textContent: NOMES_VERSOES[i] || `Versão ${i + 1}`})) : [];
  botoes.forEach((b, i) => {
    b.setAttribute("aria-pressed", i === 0);
    b.onclick = () => {
      $("iaTexto").value = versoesLista[i];
      if (!["Resposta", "Follow-up"].includes(iaVersao)) iaVersao = NOMES_VERSOES[i] || "";
      botoes.forEach((x, j) => x.setAttribute("aria-pressed", j === i));
    };
  });
  $("iaVersoes").replaceChildren(...botoes);
}

function guardarSite() {
  const tem = $("iaTemSite").checked, chaveLocal = "siteExemplo:" + leadIA.place_id;
  $("iaSite").hidden = !tem;
  tem ? localStorage.setItem(chaveLocal, $("iaSite").value.trim()) : localStorage.removeItem(chaveLocal);
}
$("iaTemSite").onchange = $("iaSite").oninput = guardarSite;

// a resposta colada do cliente já chegou: grava agora; o seu texto só conta depois do "Sim, enviei"
$("iaZap").onclick = () => {
  const l = leadIA, texto = $("iaTexto").value, versao = iaVersao || "Escrita à mão";
  if (jaAbordado(l) && !confirm(AVISO_REPETIDO)) return;
  if (!confirmarMinimo(l)) return;
  const cliente = mensagensIA().filter(m => m.autor === "cliente");
  if (cliente.length && iaVersao === "Resposta") salvar(l.place_id, {mensagens: cliente});
  if (!abrirWhatsApp(l, texto)) return;
  $("ia").close();
  pedirConfirmacao(l, texto, versao, null, {trocarModelo: false});
};
$("iaFechar").onclick = () => $("ia").close();

// copiar não é enviar: só a mensagem colada do cliente vai para a conversa
$("iaCopiar").onclick = async () => {
  await navigator.clipboard.writeText($("iaTexto").value);
  $("iaStatus").className = "";
  $("iaStatus").textContent = "Copiado. Copiar não conta como mensagem enviada.";
  const ms = mensagensIA().filter(m => m.autor === "cliente");
  if (ms.length && await salvar(leadIA.place_id, {mensagens: ms}) && $("detalhe").open) carregarConversa(leadIA, $("detConversa"));
};

document.querySelectorAll("#ia [data-acao]").forEach(b => b.onclick = () => pedirIA(b.dataset.acao));

async function pedirIA(acao) {
  cancelarIA();
  const pedido = iaPedido, lead = leadIA, controle = iaControle = new AbortController();
  const vale = () => pedido === iaPedido && lead === leadIA;
  const botoes = document.querySelectorAll("#ia [data-acao]");
  botoes.forEach(x => x.disabled = true);
  $("iaStatus").className = ""; $("iaStatus").textContent = "A IA está escrevendo…";
  try {
    const r = await fetch("/api/ia", {
      method:"POST", headers:{"Content-Type":"application/json"}, signal: controle.signal,
      body: JSON.stringify({
        place_id: lead.place_id, acao, texto: $("iaCliente").value, vendedor: $("vendedor").value,
        site_exemplo: $("iaTemSite").checked ? $("iaSite").value : null,
      }),
    });
    const d = await r.json();
    if (!vale() || (d.place_id && d.place_id !== lead.place_id)) return;
    if (!r.ok) throw new Error(d.erro);
    iaVersao = acao === "resposta" ? "Resposta" : acao === "followup" ? "Follow-up" : acao === "analise" ? "Análise" : NOMES_VERSOES[0];
    $("iaTexto").value = d.texto;
    $("iaStatus").textContent = "";
    mostrarVersoes(d.versoes);
  } catch (e) {
    if (!vale()) return;  // cancelado de propósito: não é erro
    $("iaStatus").className = "erro"; $("iaStatus").textContent = e.message;
  } finally {
    if (vale()) { botoes.forEach(x => x.disabled = false); iaControle = null; }
  }
}
