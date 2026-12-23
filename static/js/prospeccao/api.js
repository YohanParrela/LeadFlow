/* LeadFlow: constantes e utilitários compartilhados do módulo Prospecção. */

const ETAPAS = {
  abordagem: "Primeira mensagem",
  pedido_audio: "Pedido de áudio",
  pos_audio: "Depois do áudio",
  retorno: "Follow-up",
  outra: "Outra",
};
const CONTEXTOS_RETORNO = {
  abordagem: "Primeira mensagem (só leads novos)",
  audio: "Áudio enviado",
  previa: "Prévia enviada",
  proposta: "Proposta enviada",
};
const DIAS_RETORNO_PRESETS = [3, 5, 7, 15, 30];
const VARIAVEIS = ["empresa", "nome", "segmento", "cidade", "nota", "avaliacoes", "previa"];
const FORA = {
  descadastrado: ["descadastrado", "descadastrados"],
  ja_abordado: ["já abordado", "já abordados"],
  sem_celular: ["sem telefone", "sem telefone"],
  repetido: ["telefone repetido", "telefones repetidos"],
  em_outra_campanha: ["em outra campanha", "em outra campanha"],
  status: ["fora do status Novo", "fora do status Novo"],
};
// ja_falei não é motivo da rota de pular: marca o lead como Contatado (ver jaFalei)
const PULAR = [
  ["numero_errado", "Número errado"],
  ["fora_do_perfil", "Não é o perfil"],
  ["depois", "Depois"],
  ["ja_falei", "Já falei com ele antes"],
];
const ESTADOS = {ativa: "Ativa", pausada: "Pausada", encerrada: "Encerrada"};
// por que uma campanha automática parou (campanhas.pausa_motivo)
const PAUSAS = {
  manual: "Pausada por você.",
  desconectado: "Pausada: o chip desconectou. Conecte de novo e clique em Iniciar.",
  erros: "Pausada: 3 falhas de envio seguidas. Confira o chip e clique em Iniciar.",
  descadastros: "Pausada: muitos pedidos para parar hoje.",
  arquivo_audio: "Pausada: confira o arquivo original na pasta audios e clique em Iniciar.",
};
const CONEXAO = {open: ["Conectado", "ok"], connecting: ["Conectando…", "medio"], close: ["Desconectado", "ruim"]};
// a fila recusou o item por uma regra: ele sai da fila e vem o próximo
const BLOQUEIOS = ["descadastrado", "ja_abordado", "sem_celular", "status", "lead_inexistente", "numero_alterado", "item_finalizado"];

let cfgProsp = {limite_global: 30, auto_dias: "1-5", auto_janelas: "09:00-12:00,14:00-17:00", abrir_em: "desktop"};
const plural = (n, um, varios) => `${n} ${n === 1 ? um : varios}`;

// mesmo preenchimento do servidor (leadflow.prospeccao.modelos.renderizar), só para as prévias
function preencher(texto, l) {
  const nota = l?.nota == null ? null : (Number.isInteger(l.nota) ? l.nota.toFixed(1) : String(l.nota)).replace(".", ",");
  const valores = {
    empresa: l?.nome, nome: l?.nome, segmento: (l?.segmento || "").toLowerCase(),
    cidade: l?.cidade, nota, avaliacoes: l?.avaliacoes, previa: l?.previa,
  };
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
// mesma divisão do servidor (versoes_modelo): linhas só com --- separam as versões
const versoes = t => t.split(/^[ \t]*---[ \t]*$/m).map(v => v.trim()).filter(Boolean);
