# Frontend (SPA HTML/CSS/JS Puro)

O frontend não usa bundler, transpilador nem framework. Toda edição em `index.html`, `static/css/*` ou `static/js/*` tem efeito imediato ao recarregar o navegador (`Cache-Control: no-store` em todas as rotas estáticas).

---

## 1. Estrutura de Arquivos e Ordem Determinística de Scripts

### CSS (`index.html` `<head>`)
1. `/static/css/base.css` — design tokens (`:root`), layout da sidebar, botões, KPIs, tabela de leads, diálogos (`#busca`, `#detalhe`, `#confirmar`, `#ia`), telas Início, Conversas, Ajustes e Vendas e responsividade.
2. `/static/css/prospeccao.css` — estilos das telas Campanhas e Textos, revisão de sites, modal de Prospecção Rápida e cartão do chip automático.

> **Nota sobre tokens CSS:** `--azul` (`#15803D`) e `--azul-claro` (`#E7F6EC`) guardam a cor **verde** de ação por compatibilidade histórica entre `base.css` e `prospeccao.css`. Não renomeie sem atualizar ambos.

### JavaScript (`index.html` — ordem obrigatória de `<script>`)

Os scripts compartilham o escopo global do documento (sem ES Modules). A ordem abaixo **não pode ser invertida**:

| Ordem | Arquivo | Responsabilidade |
| --- | --- | --- |
| 1 | `static/js/core.js` | Constantes (`SEGMENTOS`, `UFS`, `STATUS`, `TIPOS`, `ICO`), helpers DOM (`$`, `el`, `ico`, `comIcones`), `api()`, `aviso()`, formatação (`reais`, `quando`, `dataBr`), navegação (`irPara`), `salvar()`, `carregarConfig()`, **`abrirWhatsApp(alvo, texto)`** (unificado), controle de `abordados` e mínimos (`abaixoDoMinimo`, `confirmarMinimo`). |
| 2 | `static/js/leads.js` | Tela Buscar: modal `#busca`, seleção de segmentos/cidades, polling `acompanhar()`, etapas rápidas (`ETAPAS_LEADS`), `carregarResumo()`, `carregarLeads()`, exportação CSV e o botão de lixeira "Descartar" por linha (status `descartado`, filtros "Descartados" e "Arquivados" só aparecem quando há algum) e o botão "Arquivar todos". |
| 3 | `static/js/detalhe.js` | Gaveta `#detalhe`, histórico de conversa (`carregarConversa`), diálogo `#confirmar` (`pedirConfirmacao`, atalho `Enter`/`Esc`), desfazer envio manual, marcar prévia/proposta, botão de exemplo grátis e a caixa "Follow-up automático" (`window.carregarPrevisaoFollowup`, `GET /api/leads/<id>/followup`) com a frase do que vai acontecer e o botão de cancelar. |
| 4 | `static/js/ia.js` | Diálogo `#ia`: geração de primeira mensagem (3 versões), follow-up, análise de site e sugestão de resposta; controle de corrida com `iaPedido` + `AbortController`; link de site exemplo salvo por lead. |
| 5 | `static/js/hoje.js` | Tela Início (`#telaHoje`): o plano do disparo (`GET /api/inicio`), Iniciar/Pausar de todas as campanhas automáticas (`controlarDisparo`) e a lista "Precisa de você" (`itensParaVoce`). `carregarHoje` busca os dados da Início e de Conversas e se repete a cada 60 s com a Início aberta. Também guarda a escolha da mensagem do botão WhatsApp (`mensagemParaLead`, `window.recarregarMensagens`), `adiarLead`, `cancelarFollowup` e `window.atualizarCadenciaLocal`. |
| 6 | `static/js/conversas.js` | Tela Conversas (`#telaConversas`): "É com você", "A IA está cuidando" (`separarConversas`), retornos manuais e retornos automáticos (`blocoFollowups`, `GET /api/followups`). Atualiza o contador do menu. |
| 7 | `static/js/prospeccao/api.js` | Constantes da prospecção (`ETAPAS`, `FORA`, `PULAR`, `PAUSAS`, `CONEXAO`, `BLOQUEIOS`), estado `cfgProsp`, `preencher()` (prévia de variáveis) e `versoes()` (separador `---`). |
| 8 | `static/js/prospeccao/templates.js` | Injeta o HTML das seções `#telaProsp`, `#telaBiblio` e dos diálogos (`#mDlg`, `#cDlg`, `#eDlg`, `#sDlg`, `#rDlg`). |
| 9 | `static/js/prospeccao/biblioteca.js` | CRUD da Biblioteca de Mensagens e Áudios (upload binário `application/octet-stream`, player `<audio>`, renomear, arquivar, filtro por etapa), painel único de follow-ups (`renderizarFollowups`), mensagem do botão WhatsApp (`modelo_whatsapp_id`), tabela "Qual mensagem responde mais" e migração da antiga mensagem fixa (`migrarMensagemFixa`). |
| 10 | `static/js/prospeccao/campanhas.js` | Lista de campanhas, prévia e criação/edição (`#cDlg`), revisão de sites (`#sDlg`), enviados (`#eDlg`), painel do chip e resolução de incertos (`#pChip`), polling de `/api/automacao` (30s). |
| 11 | `static/js/prospeccao/rapida.js` | Modal de Prospecção Rápida (`#rDlg`): máquina de estados (`carregando | pronto | pular | aguardando | fim`), aviso de horário (usa `auto_dias` e `auto_janelas`), atalhos de teclado e retomada de texto aberto. |
| 12 | `static/js/prospeccao/config.js` | Tela Ajustes (`#telaConfig`), com cinco itens: mensagens por dia (grava `limite_global`, `auto_limite_diario` e o limite das campanhas automáticas), horário, textos, IA ligada ou desligada e perfil. As outras chaves de `/api/config` seguem valendo, sem tela. Define o roteador `window.aoAbrirTela`. |
| 13 | `static/js/vendas.js` | Tela Vendas (`#telaVendas`), modal `#venda` (`pedirVenda`, `marcarVendido`), `window.aoAbrirVendas` e encerramento de mensalidade (conversão reais ↔ centavos inteiros). |
| 14 | `static/js/init.js` | Bootstrap final determinístico: chama `carregarConfig()`, `migrarMensagemFixa()`, `carregarCidades()`, `carregarResumo()`, `acompanhar()`, `recarregarMensagens()` e `carregarHoje()`. |

---

## 2. Regra Obrigatória da Allowlist `ESTATICOS`

O servidor da porta `8000` **não** serve arquivos arbitrários da pasta `static/`. Ele só responde para caminhos listados explicitamente em `leadflow/http/base.py` (`ESTATICOS`).

Ao adicionar ou renomear qualquer `.css` ou `.js`:
1. Atualize `ESTATICOS` em `leadflow/http/base.py`.
2. Atualize a tag `<link>` ou `<script>` em `index.html`.
3. Rode `python -m unittest discover -v` — `tests/test_arquitetura.py` garante sincronismo bidirecional entre `ESTATICOS`, `index.html` e os arquivos em disco.

---

## 3. Contratos Globais e Armazenamento

### Contrato de `abrirWhatsApp(alvo, texto)` (`core.js`)
Definida em um único lugar (`core.js`). Aceita tanto:
- uma string de número normalizado (`"5514999999999"`), usada em `prospeccao/rapida.js`, quanto
- um objeto `lead` (`alvo?.whatsapp`), usado em `leads.js`, `detalhe.js`, `ia.js` e `hoje.js`.

**Nunca** crie uma segunda definição global `abrirWhatsApp` em outro script.

### `localStorage` vs `/api/config` (Banco SQLite)

| Onde fica | Chaves | Uso |
| --- | --- | --- |
| Banco (`GET/POST /api/config`) | `vendedor`, `abrir_em`, `min_nota`, `min_avaliacoes`, `limite_global`, `modelo_whatsapp_id`, `cadencia_followup`, `auto_*`, `pausar_ao_desconectar`, `ia_classificar_respostas`, `ia_conversa`, `ia_sozinha`, `ia_ate` | Persiste no `leads.db` entre navegadores/reinícios. (`vendedor` antigo no `localStorage` é migrado automaticamente no primeiro `carregarConfig()`.) |
| `localStorage` (só neste navegador) | `msgRetorno`, `msgRetornoFrio` | Fallbacks locais de follow-up (quando não há modelo na Biblioteca). A antiga `msgFixa` é movida para a Biblioteca na primeira abertura. |
| `localStorage` | `notaAlta`, `minAvaliacoes`, `soWhatsapp`, `esconderAbordados`, `esconderSemInteresse` | Preferências visuais de filtros/exibição. |
| `localStorage` | `siteExemplo:<place_id>` | Se o usuário marcou "Já tenho um site exemplo pronto" e o link dele. |
| `localStorage` | `textoAberto:<item_id>` | Rascunho do texto aberto na Prospecção Rápida (apagado ao confirmar/desistir/pular). |

---

## 4. Atalhos de Teclado

- **Diálogo `#confirmar` (`detalhe.js`):** `Enter` (fora de `<textarea>`) confirma "Sim, enviei"; `Esc` fecha ("Não enviei").
- **Prospecção Rápida (`prospeccao/rapida.js`):**
  - Estado `pronto`: `Enter` abre WhatsApp, `P` abre motivos de pular, `D` alterna detalhes do lead, `Ctrl+Enter` foca editor de texto, `?` exibe ajuda de atalhos.
  - Estado `aguardando`: `Enter` confirma envio ("Sim, enviei"), `Esc` desiste (volta para `pendente`).
  - Estado `pular`: `1`..`4` seleciona o motivo (`numero_errado`, `fora_do_perfil`, `depois`, `ja_falei`).

## Follow-ups por situação

Em **Ajustes → Textos**, clique em **Criar, arquivar e ver qual responde mais**. Os retornos ficam no
topo da tela Textos, em **Follow-ups**. Nos detalhes de um lead com WhatsApp,
os botões de prévia e proposta registram um envio feito manualmente.

## Segmentos de busca (`SEGMENTOS` em `core.js`)

- Lista agrupada por comentários (beleza, saúde, pets, casa, automotivo, comida, educação, eventos, outros). O diálogo **Nova busca** mostra todos como checkboxes roláveis, com o campo de filtro.
- Sempre em minúsculas e sem repetição (guardrail em `tests/test_arquitetura.py`).
- **Nunca renomeie nem remova um segmento existente:** `buscas` e `leads.segmento` guardam o texto exato, e renomear faz a busca "já feita" ser refeita (gastando consultas) e divide os leads em dois grupos. Só acrescente.
