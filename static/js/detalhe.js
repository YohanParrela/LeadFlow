/* LeadFlow: detalhes do lead, histórico de conversa, confirmação "Você enviou?", desfazer envio e modo fila. */

// "Sim, enviei" clicado por engano: a mensagem deixa de contar e, se era o único envio, o lead volta a Novo e para a fila
async function desfazerEnvio(chave) {
  try {
    const r = await fetch("/api/envios/desfazer", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({chave})});
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { aviso(d.erro || `Não foi possível desfazer (erro ${r.status}).`, {erro: true}); return null; }
    atualizar();
    return d;
  } catch {
    aviso("Não foi possível desfazer: o LeadFlow parou de responder.", {erro: true});
    return null;
  }
}
const avisoDesfeito = (nome, d) => aviso(`Envio para ${nome} desfeito.` +
  (d.status === "novo" ? " O lead voltou a Novo" + (d.voltou_para_fila ? " e para a fila." : ".") : ""));

// abrir o WhatsApp não é enviar: o LeadFlow pergunta "Você enviou?" e só registra com o "Sim"
let envio = null, confirmando = false;
function pedirConfirmacao(l, texto, versao, modeloId = null, {trocarModelo = false} = {}) {
  envio = {l, versao, modelo_id: modeloId, chave: crypto.randomUUID(), deFila: !!fila};  // mesma chave em cada tentativa: nunca grava duas vezes
  if ($("detalhe").open) { confirmando = true; $("detalhe").close(); }
  $("confSub").textContent = `Para ${l.nome}${versao ? " · " + versao : ""}. Só conta como enviada depois que você confirmar aqui.`;
  const modelos = (trocarModelo && l.status !== "novo" && window.modelosRetornoAtivos?.()) || [];
  $("confModeloBox").hidden = !modelos.length;
  if (modelos.length) {
    $("confModelo").replaceChildren(...modelos.map(m => el("option", {
      value: String(m.id),
      textContent: m.dias_retorno != null ? `${m.nome} (${m.dias_retorno}d)` : m.nome,
    })));
    if (modeloId) $("confModelo").value = String(modeloId);
  }
  $("confTexto").value = texto;
  $("confErro").textContent = "";
  $("confirmar").returnValue = "";
  $("confirmar").showModal();
  $("confSim").focus();
}
$("confModelo").onchange = () => {
  if (!envio || !window.mensagemParaLead) return;
  const msg = window.mensagemParaLead(envio.l, Number($("confModelo").value));
  envio.versao = msg.versao;
  envio.modelo_id = msg.modelo_id;
  $("confTexto").value = msg.texto;
  $("confSub").textContent = `Para ${envio.l.nome} · ${msg.versao}. Só conta como enviada depois que você confirmar aqui.`;
};
$("confReabrir").onclick = () => {
  if (envio?.l?.whatsapp) abrirWhatsApp(envio.l, $("confTexto").value);
};
$("confSim").onclick = async () => {
  const e = envio, texto = $("confTexto").value.trim();
  if (!e || $("confSim").disabled) return;
  if (!texto) { $("confErro").textContent = "Escreva o texto que você enviou."; return; }
  $("confSim").disabled = $("confNao").disabled = true;
  try {
    const corpo = {chave: e.chave, texto, versao: e.versao};
    if (e.modelo_id != null) corpo.modelo_id = e.modelo_id;
    const r = await fetch(`/api/leads/${encodeURIComponent(e.l.place_id)}/enviado`, {
      method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify(corpo),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { $("confErro").textContent = d.erro || `Não foi possível registrar (erro ${r.status}). Tente de novo.`; return; }
    envio = null;
    $("confirmar").close("sim");
    const desfazer = {rotulo:"Desfazer", fn: async () => { const x = await desfazerEnvio(e.chave); if (x) avisoDesfeito(e.l.nome, x); }};
    if (d.aviso === "descadastrado") aviso("Envio registrado, mas este número pediu para não receber mais mensagens.", {erro: true, acao: desfazer});
    else aviso(d.proximo_contato ? `Envio registrado. Retorno marcado para ${dataBr(d.proximo_contato)}.` : "Envio registrado. Sequência de retornos concluída.", {acao: desfazer, segundos: 10});
    atualizar();
    if (e.deFila) proximoDaFila();
  } catch {
    $("confErro").textContent = "O LeadFlow parou de responder. Confira o terminal e tente de novo.";
  } finally { $("confSim").disabled = $("confNao").disabled = false; }
};
$("confNao").onclick = () => $("confirmar").close("nao");
$("confirmar").addEventListener("cancel", ev => {
  if ($("confSim").disabled) ev.preventDefault();
});
$("confirmar").addEventListener("close", () => {  // "Não enviei", Esc ou fechar: nada é registrado
  if ($("confirmar").returnValue === "sim" || !envio) return;
  const e = envio; envio = null;
  aviso("Nada foi registrado.");
  if (e.deFila) abrirDetalhe(e.l);  // na fila, volta para o mesmo lead
});

function botoesMarcarEnvio(l, prox, conversa) {
  const acoes = el("div", {className:"botoes"});
  if (!l.whatsapp || l.descadastrado) return acoes;
  const marcar = (etapa, rotulo) => {
    let chave;
    return el("button", {type:"button", className:"btn", textContent:`Marcar ${rotulo} como enviada`,
      onclick: async () => {
        if (!confirm(`Você já enviou a ${rotulo} para ${l.nome} pelo WhatsApp?`)) return;
        const botoes = [...acoes.querySelectorAll("button")];
        botoes.forEach(b => { b.disabled = true; });
        chave ??= crypto.randomUUID();
        try {
          const d = await api(`/api/leads/${encodeURIComponent(l.place_id)}/enviado`, {chave, etapa});
          const chaveRegistrada = chave;
          chave = null;
          prox.value = l.proximo_contato = d.proximo_contato;
          if (l.status === "novo") {
            l.status = "contatado";
            if (prox.isConnected) $("detStatus").value = $("detStatus").dataset.v = l.status;
          }
          carregarConversa(l, conversa);
          carregarPrevisaoFollowup(l);
          atualizar();
          const acao = {rotulo:"Desfazer", fn: async () => {
            const x = await desfazerEnvio(chaveRegistrada);
            if (!x) return;
            l.status = x.status;
            if (x.proximo_contato !== undefined) prox.value = l.proximo_contato = x.proximo_contato;
            if (prox.isConnected) $("detStatus").value = $("detStatus").dataset.v = x.status;
            carregarConversa(l, conversa);
            carregarPrevisaoFollowup(l);
            avisoDesfeito(l.nome, x);
          }};
          aviso(d.proximo_contato ? `Envio registrado. Follow-up a partir de ${dataBr(d.proximo_contato)}.` :
            "Envio registrado no histórico.", {acao, segundos:10});
        } catch (e) {
          aviso(e.message, {erro:true});
        } finally {
          botoes.forEach(b => { b.disabled = false; });
        }
      }});
  };
  acoes.append(marcar("previa_enviada", "prévia"), marcar("proposta_enviada", "proposta"));
  return acoes;
}

// caixa "Follow-up automático" do detalhe: o que o disparo fará com este lead e por quê
let pedidoPrevisao = 0;
window.carregarPrevisaoFollowup = async function carregarPrevisaoFollowup(l) {
  const box = document.getElementById("detFu");
  if (!box || detLead !== l) return;
  const pedido = ++pedidoPrevisao;
  let p;
  try {
    p = await api(`/api/leads/${encodeURIComponent(l.place_id)}/followup`);
  } catch {
    if (pedido === pedidoPrevisao) box.replaceChildren(el("span", {className:"sub", textContent:"Não foi possível carregar a previsão do follow-up."}));
    return;
  }
  if (pedido !== pedidoPrevisao || detLead !== l) return;
  const atencao = ["sem_modelo", "campo_faltando"].includes(p.motivo);
  box.className = "fu-previsao " + (p.vai ? "vai" : atencao ? "atencao" : "nao");
  const botoes = [];
  if (p.vai) {
    botoes.push(el("button", {type:"button", className:"btn suave", textContent:"Cancelar follow-up automático",
      title:"O lead fica Sem retorno: nenhum follow-up automático sai até você escolher uma data",
      onclick: async () => {
        const antes = l.proximo_contato || "";
        if (!await salvar(l.place_id, {proximo_contato: ""})) return;
        l.proximo_contato = "";
        if ($("detProx")) $("detProx").value = "";
        aviso(`Follow-up automático de ${l.nome} cancelado.`, {acao: {rotulo:"Desfazer", fn: async () => {
          if (!await salvar(l.place_id, {proximo_contato: antes})) return;
          l.proximo_contato = antes;
          if (detLead === l && $("detProx")) $("detProx").value = antes;
          carregarPrevisaoFollowup(l);
          atualizar();
        }}, segundos: 10});
        carregarPrevisaoFollowup(l);
        atualizar();
      }}));
  } else if (atencao || ["sem_cadencia", "sem_marco_frio"].includes(p.motivo)) {
    botoes.push(el("button", {type:"button", className:"btn suave", textContent:"Abrir Biblioteca",
      onclick: () => { $("detalhe").close(); irPara("biblioteca"); }}));
  }
  box.replaceChildren(...[
    el("span", {textContent: p.texto}),
    !p.ativo && el("span", {className:"sub", textContent:"O follow-up automático está desligado em Ajustes: nada sai sozinho até você ligar."}),
    p.motivo === "sem_retorno" && el("span", {className:"sub", textContent:"Para voltar a receber, escolha uma data em Próximo contato."}),
    botoes.length && el("div", {className:"botoes"}, ...botoes),
  ].filter(Boolean));
};

// detalhes do lead
let detLead = null, obsOriginal = "";
function abrirDetalhe(l) {
  detLead = l;
  const obs = el("textarea", {id:"detObs", value:l.observacao || ""});
  const prox = el("input", {type:"date", id:"detProx", value:l.proximo_contato || ""});
  prox.onchange = async () => {
    const antes = l.proximo_contato;
    l.proximo_contato = prox.value;
    if (!await salvar(l.place_id, {proximo_contato: prox.value})) { prox.value = l.proximo_contato = antes; return; }
    carregarPrevisaoFollowup(l);
    atualizar();
  };
  const st = seletorStatus(l); st.id = "detStatus";
  const links = [];
  if (l.maps_url) links.push(el("a", {href:l.maps_url, target:"_blank", rel:"noopener", textContent:"Ver no Google Maps"}));
  if (/^https?:\/\//i.test(l.site_atual)) links.push(el("a", {href:l.site_atual, target:"_blank", rel:"noopener",
    textContent: l.tipo === "site_ruim" ? "Abrir site atual" : "Abrir rede social"}));
  links.push(el("a", {href:"/exemplo/" + encodeURIComponent(l.place_id), target:"_blank", rel:"noopener",
    title:"Site de demonstração com os dados desta empresa, para tirar print e mandar", textContent:"Exemplo grátis"}));
  links.push(botaoExemplo(l));
  const conversa = el("ul", {className:"conversa", id:"detConversa"});
  const avisoFila = !fila ? ""
    : fila.modo === "hoje"
      ? el("p", {className:"fila-aviso", textContent:`Tarefa ${fila.idx} de ${fila.lista.length} · ${STATUS[l.status]}${l.proximo_contato ? " · " + quando(l.proximo_contato) : ""}`})
      : el("p", {className:"fila-aviso", textContent:`Fila de novos: lead ${fila.vistos.size}. Mande a mensagem ou pule para o próximo.`});
  $("detCorpo").replaceChildren(
    avisoFila,
    el("div", {className:"emp"}, avatar(l), el("div", {},
      el("h2", {id:"detTitulo", textContent:l.nome}),
      el("span", {className:"sub", textContent:`${cap(l.segmento)} · ${l.cidade}, ${l.uf}`}))),
    el("div", {className:"selos"}, selo(l.tipo), `Prioridade ${l.prioridade} de 100`),
    l.problemas ? el("p", {className:"probs", textContent:"Problemas no site: " + l.problemas}) : "",
    el("dl", {className:"dados"},
      el("dt", {textContent:"Telefone"}), el("dd", {textContent:l.telefone || "Não informado"}),
      el("dt", {textContent:"Nota no Google"}), el("dd", {}, estrelas(l)),
      el("dt", {textContent:"Último contato"}), el("dd", {textContent: dataBr(l.ultimo_contato) || "Nenhum"}),
      el("dt", {textContent:"Toques enviados"}), el("dd", {textContent: l.toques ? `${l.toques} ${l.toques === 1 ? "mensagem" : "mensagens"}` : "Nenhum"}),
      el("dt", {textContent:"Endereço"}), el("dd", {textContent:l.endereco || "—"})),
    links.length ? el("div", {className:"links"}, ...links) : "",
    el("label", {htmlFor:"detStatus", textContent:"Status"}), st,
    l.status === "vendido" ? linhaVenda(l) : "",
    el("label", {htmlFor:"detProx", textContent:"Próximo contato"}), prox,
    el("label", {id:"detFuRot", textContent:"Follow-up automático"}),
    el("div", {id:"detFu", className:"fu-previsao nao", role:"status"},
      el("span", {className:"sub", textContent:"Calculando…"})),
    el("label", {htmlFor:"detObs", textContent:"Observação"}), obs,
    el("label", {htmlFor:"detConversa", textContent:"Conversa"}), conversa,
    botoesMarcarEnvio(l, prox, conversa),
    el("div", {className:"botoes"}, botaoZap(l), botaoIA(l, "Assistente IA"),
      fila?.modo === "hoje" && (() => {
        const passo = window.diasCadenciaLead ? window.diasCadenciaLead(l) : 3;
        return el("button", {type:"button", className:"btn", textContent:`Adiar +${passo}d`,
          onclick: async () => { if (await window.adiarLead(l, passo)) { avancar = true; $("detalhe").close(); } }});
      })(),
      fila && el("button", {type:"button", className:"btn", style:"margin-left:auto", textContent:"Pular",
        onclick: () => { avancar = true; $("detalhe").close(); }})));
  obsOriginal = obs.value;
  $("detalhe").showModal();
  carregarConversa(l, conversa);
  carregarPrevisaoFollowup(l);
}

// a IA escreve a frase do topo e os 3 cartões do exemplo; o texto fica salvo no lead
function botaoExemplo(l) {
  const rotulo = () => l.exemplo ? "Gerar textos de novo com IA" : "Textos do exemplo com IA";
  const b = el("button", {type:"button", className:"link", textContent:rotulo(),
    title:"A IA escreve a frase de destaque e os cartões do Exemplo grátis, sem inventar fatos do negócio"});
  b.onclick = async () => {
    b.disabled = true; b.textContent = "A IA está escrevendo…";
    try {
      const r = await fetch("/api/ia", {method:"POST", headers:{"Content-Type":"application/json"},
        body: JSON.stringify({place_id: l.place_id, acao: "exemplo"})});
      const d = await r.json();
      if (!r.ok) throw new Error(d.erro);
      l.exemplo = JSON.stringify(d.exemplo);
      b.textContent = "Pronto. Abra o Exemplo grátis";
    } catch (e) { b.textContent = rotulo(); alert(e.message); }
    finally { b.disabled = false; }
  };
  return b;
}

async function carregarConversa(l, lista) {
  let ms;
  try {
    ms = await api(`/api/leads/${encodeURIComponent(l.place_id)}/mensagens`);
  } catch (e) {
    lista.replaceChildren(el("li", {className:"vazio-conv", textContent:e.message}));
    return;
  }
  const naoEnviei = m => m.autor === "eu" && m.situacao === "enviada" && m.canal !== "evolution" && m.chave && el("button", {type:"button", className:"desfazer",
    textContent:"Não enviei", title:"Confirmou este envio por engano? Desfaz: deixa de contar e o lead volta para a fila",
    onclick: async () => {
      if (!confirm(`Desfazer o envio para ${l.nome}? A mensagem deixa de contar como enviada.`)) return;
      const d = await desfazerEnvio(m.chave);
      if (!d) return;
      avisoDesfeito(l.nome, d);
      l.status = d.status;
      if (d.status === "novo") l.proximo_contato = l.ultimo_contato = "";
      if (d.proximo_contato !== undefined) l.proximo_contato = d.proximo_contato;
      if (detLead === l) {
        $("detStatus").value = $("detStatus").dataset.v = d.status;
        $("detProx").value = l.proximo_contato;
      }
      carregarConversa(l, lista);
      carregarPrevisaoFollowup(l);
    }});
  lista.replaceChildren(...ms.map(m => el("li", {className:m.autor},
    el("span", {className:"sub"}, `${dataBr(m.quando.slice(0, 10))} ${m.quando.slice(11, 16)} · ${m.autor === "eu" ? "Você" : "Cliente"}${m.versao ? " (" + m.versao + ")" : ""}`, naoEnviei(m)),
    m.texto)));
  if (!ms.length) lista.append(el("li", {className:"vazio-conv",
    textContent:"Nenhuma mensagem registrada. Confirme o envio no LeadFlow para adicioná-lo ao histórico."}));
}

$("detalhe").addEventListener("close", async () => {
  const obs = $("detObs").value;
  if (obs !== obsOriginal && await salvar(detLead.place_id, {observacao: obs})) detLead.observacao = obsOriginal = obs;
  if (confirmando) confirmando = false;  // fechou para perguntar "Você enviou?": a fila continua
  else if (fila && avancar) proximoDaFila(); else fila = null;
  avancar = false;
  atualizar();
});

// modo fila: pode percorrer as tarefas de Hoje ("hoje") ou leads novos com WhatsApp ("novos")
let fila = null, avancar = false;
async function proximoDaFila() {
  if (!fila) return;
  if (fila.modo === "hoje") {
    if (fila.idx >= fila.lista.length) {
      fila = null;
      aviso("Você passou por todas as tarefas de hoje!");
      atualizar();
      return;
    }
    const l = fila.lista[fila.idx++];
    abrirDetalhe(l);
    return;
  }
  const qFila = new URLSearchParams({status:"novo", com_whatsapp:"1"});
  if ($("fNota").checked) {
    if (minNotaCfg > 0 && minNotaCfg !== 4.5) qFila.set("min_nota", String(minNotaCfg));
    else qFila.set("nota_alta", "1");
  }
  if ($("fAval").checked) qFila.set("min_avaliacoes", String(minAvalCfg > 0 ? minAvalCfg : 50));
  const [leads] = await Promise.all([fetch("/api/leads?" + qFila).then(r => r.json()), carregarAbordados()]);
  const l = leads.filter(x => x.whatsapp && !fila.vistos.has(x.place_id) && !abordados.has(x.whatsapp))
    .sort((a, b) => b.prioridade - a.prioridade)[0];
  if (!l) { fila = null; aviso("Fila vazia: nenhum lead novo dentro do mínimo com WhatsApp."); return; }
  fila.vistos.add(l.place_id);
  abrirDetalhe(l);
}
function iniciarFilaNovos() { fila = {modo:"novos", vistos:new Set()}; proximoDaFila(); }
window.comecarFilaLista = lista => { fila = {modo:"hoje", lista, idx:0}; proximoDaFila(); };
$("fila").onclick = iniciarFilaNovos;
