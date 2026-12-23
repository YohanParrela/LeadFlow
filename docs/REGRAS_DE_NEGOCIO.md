# Regras de Negócio e Invariantes Críticas

Este é o documento mais importante para evitar regressões graves (duplicidade de envios, banimento de chip, perda de faturamento ou quebra de cadência). **Leia a seção correspondente antes de alterar qualquer lógica.**

---

## 1. Busca, Classificação de Leads e Prioridade

### Busca no Google Places (`leadflow/leads/busca.py`)

- A busca envia `minRating` arredondado para baixo em passos de 0,5. O filtro local só aceita notas estritamente acima do mínimo informado e contagens de avaliações iguais ou superiores ao mínimo. [Google Places API](https://developers.google.com/maps/documentation/places/web-service/text-search#minrating)
- Cada página recebida com sucesso entra no contador mensal antes da classificação e da gravação dos leads. O contador permanece registrado se uma dessas etapas falhar.

### Classificação de presença online
- Apenas empresas com `businessStatus == "OPERATIONAL"` (ou ausente) são importadas.
- Sem `websiteUri` → `sem_site`.
- Domínio em `config.REDES_SOCIAIS` (Instagram, Facebook, WhatsApp, Linktree, TikTok, etc.) → `so_rede_social`, inclusive com porta explícita.
- Outro domínio → `checar_site()` baixa o HTML (até 300 KB, fallback SSL sem verificação se `SSLError`):
  - HTTP `401`, `403`, `429`, `503` são tratados como bloqueio anti-robô (retorna lista vazia = empresa descartada para não gerar falso positivo).
  - Outros erros HTTP, falha de rede ou endereço inválido → `fora do ar`, só depois de três tentativas (o endereço, a variante com ou sem `www` e o endereço de novo).
  - HTML analisado por `analisar_html()`: sem HTTPS (`http://` e o mesmo endereço com `https://` também não abre seguro), sem `<meta name="viewport">`, copyright com ano `<= ano_atual - 3`, ou hospedado em `config.PLATAFORMAS_GRATIS` (Wix, Blogspot, Netlify, Vercel, etc.).
  - Se houver 1+ problemas → `site_ruim`; se 0 problemas → empresa ignorada na busca.

### Normalização de WhatsApp (`classificacao.whatsapp`)
- Remove não-dígitos; remove prefixo `55` se tiver 12 ou 13 dígitos; remove zeros à esquerda.
- Retorna `"55" + d` para celular (`len(d) == 11` e `d[2] == "9"`) e para fixo (`len(d) == 10` e `d[2]` de 2 a 5), porque muita empresa usa WhatsApp no fixo. O resto retorna `None` (armazenado como `destinatario = ''`).
- No disparo automático, a Evolution confere se o número tem WhatsApp antes de enviar; fixo sem WhatsApp é marcado como sem WhatsApp. Só celular ganha os pontos de WhatsApp na prioridade.

### Fórmula de Prioridade (0 a 100)
```text
pontos = min(log10(avaliacoes + 1) / log10(301), 1) * 40
       + (15 se nota >= 4.5 else 8 se nota >= 4.0 else 0)
       + (25 se tem_whatsapp else 0)
       + {so_rede_social: 20, site_ruim: 15, sem_site: 10}[tipo]
```

### Filtro de Qualificação Mínima (`cfg_prosp.atende_minimo`)
- `min_nota` (padrão `4.5`): comparação **estritamente maior** (`nota > min_nota`). Nota igual a `4.5` ou `None` **não passa**.
- `min_avaliacoes` (padrão `50`): comparação **maior ou igual** (`avaliacoes >= min_avaliacoes`).
- No disparo automático, leads abaixo do mínimo são **pulados sem bloqueio definitivo** (caso o usuário reduza o mínimo depois, voltam a ficar elegíveis).

---

## 2. Ciclo de Vida do Lead (`config.STATUS`)

Valores válidos: `novo`, `contatado`, `respondeu`, `interessado`, `negociando`, `vendido`, `sem interesse`, `descartado`, `arquivado`.

**Descartado** = lead tirado da lista (ex.: o Instagram já mostra um site no Linktree). Não é apagado, para a próxima busca não trazê-lo de volta (`INSERT OR IGNORE`). Ele some de `/api/leads` (só aparece com `status=descartado`), dos totais de `/api/resumo` e das revisões de site; o descarte zera `proximo_contato`; sai da fila por `motivo_bloqueio` = `status` (só `novo` entra) e nenhum follow-up cobre esse status. Voltar o status para `novo` recupera o lead.

**Arquivado** = lead guardado para recomeçar a prospecção do zero. Segue as regras do descartado (`config.FORA_DA_LISTA`), com duas diferenças: se o cliente escrever, vira `respondeu` e volta para a lista; se nunca foi abordado e aparecer em uma nova busca, volta como `novo`. O botão **Arquivar todos** (`repositorio.arquivar_todos`) arquiva tudo menos vendidos e descartados, encerra todas as campanhas, bloqueia os itens pendentes da fila e limpa `buscas`, para as mesmas cidades poderem ser buscadas de novo. Mensagens, vendas e `destinatarios.primeira_abordagem_em` ficam, então número já abordado continua bloqueado. É recusado com um envio `aberto`. O status anterior fica no evento `status` com `origem: "arquivar_todos"`.

Leads quentes (`STATUS_QUENTES`): `negociando`, `interessado`, `respondeu`.

Transições automáticas importantes:
- **Confirmação de envio (`confirmar_envio`):** apenas `novo → contatado`; outros status permanecem inalterados. Atualiza `ultimo_contato = hoje` e recalcula `proximo_contato`.
- **Desfazer envio manual (`desfazer_envio`):** se não sobrar outro envio confirmado e o número deixar de estar abordado e `status == 'contatado'`, volta para `novo` e limpa `ultimo_contato`/`proximo_contato`.
- **Resposta recebida (`/api/auto/resposta`):**
  - Se for **descadastro** (`eh_descadastro()`): grava `destinatarios.contato = 'negada'`, bloqueia itens pendentes (e áudios abertos com `audio_preparado=0`), e se `status != 'vendido'` muda para `sem interesse` com `proximo_contato = ''` ("Sem retorno").
  - Se **não** for descadastro: promove `novo | contatado | sem interesse → respondeu`, puxa `proximo_contato = hoje` (se não for `vendido` e estiver vazio ou no futuro) e bloqueia itens pendentes de `abordagem` desse destinatário.
  - **Classificação pela IA (opcional, `ia_classificar_respostas`, padrão desligado, exige `RIVER_API_KEY`):** quando a resposta de texto deixa o lead em `respondeu`, uma thread em segundo plano (`automacao_api.classificar_resposta`) manda as últimas 12 mensagens para a IA, que devolve `interessado`, `sem_interesse` ou `neutro` (na dúvida, `neutro`). `interessado → interessado`; `sem_interesse → sem interesse` com retorno agendado como na marcação manual; `neutro` ou formato inválido não muda nada. A mudança só é aplicada se o lead continua em `respondeu` e nenhuma mensagem nova chegou ou saiu depois (`respostas.aplicar_classificacao`), e gera evento `status` com `origem: "ia"`. Falha da IA é ignorada: a resposta já ficou registrada. Descadastro continua sendo detectado só pelas palavras-chave.
  - **IA que continua a conversa (opcional, `ia_conversa`, padrão desligado, exige `RIVER_API_KEY`; no modo com aprovação, também `TELEGRAM_BOT_TOKEN` e `TELEGRAM_CHAT_ID`):** substitui a classificação acima quando está ligada. Espera 20 segundos para juntar mensagens seguidas, lê a conversa e devolve uma situação; a ação de cada situação é fixa em `conversa.SITUACOES`:
    - `dono`, `atendente`, `quem_e`, `explicar`, `robo`, `insistir` e `recusa`: guarda um rascunho (`rascunhos.estado='aguardando'`) e pede aprovação no Telegram, ou aprova sozinha com `ia_sozinha` (**Enviar**, **Corrigir** ou **Eu respondo**). `recusa` também marca `sem interesse`. "É caro", "não dá retorno" e "já tentei" vão para o usuário como `outro`. A IA não oferece ligação.
    - `insistir`: no primeiro "não" ou objeção do dono ("já tenho Instagram", "já tenho site", "sem tempo", "vou pensar"), oferece mandar a prévia sem compromisso e o status continua `respondeu`. É **uma vez por número**: se uma insistência já saiu, o código troca por `recusa` com texto fixo (`conversa.ENCERRAMENTO`). Toda `recusa` usa esse texto fixo. Pedido para parar é descadastro, nunca insistência.
    - `preco`, `pediu_exemplo` e `fechar`: marca `interessado`, chama o usuário e não escreve mais nessa conversa. Exceção: com `LEADFLOW_PREVIA` configurada, `pediu_exemplo` responde uma vez com o texto fixo `conversa.PREVIA` e o link da prévia; a resposta seguinte do cliente vai para o usuário. `outro` (reclamação, dúvida, caso incerto) também chama.
    - `automatica` (robô da empresa): não faz nada.
    - `dono`: só depois que a pessoa confirma ser o responsável; cumprimento ou "qual o assunto?" é `quem_e`, que diz o que o usuário faz e pergunta se fala com o responsável. A mensagem diz o nome e que o usuário faz sites, mostra uma cena imaginada ("Imagina…") de um cliente do segmento que desiste por causa da situação online, com a nota real quando houver, e oferece montar uma prévia do site. Sai **uma vez por número**: depois dela, nova leitura `dono` vai para o usuário.
    - `explicar`: quem não entendeu a apresentação ("mas você faz o quê?") recebe uma explicação direta, **uma vez por número**; depois disso a dúvida vai para o usuário. O código troca `quem_e` por `explicar` depois que uma `dono` ou `quem_e` saiu, e o contrário antes disso.
    - A mensagem de `dono` não diz que falta endereço, telefone ou horário, porque o Google já mostra.
    - **Conversas antigas:** a IA só escreve quando a primeira mensagem da conversa saiu do disparo automático depois de `ia_conversa` ser ligada (`config.ia_desde`, gravado ao ligar; desligar e religar renova a data). Sem essa data, ou em conversa anterior, manual ou começada pelo cliente, chama o usuário e só atualiza o status, se `ia_classificar_respostas` estiver ligada.
    - `robo`: texto fixo (`conversa.SOU_ROBO`), que diz ser um assistente virtual. Texto que nega ser robô ou diz ser humano é descartado em qualquer situação, e o usuário é chamado.
    - A IA também não escreve quando a resposta é áudio ou mídia, quando o lead saiu de `respondeu`, quando há mensagem manual do usuário registrada no LeadFlow depois da primeira resposta, depois de `MAX_RESPOSTAS_IA` (4) mensagens ou quando o texto cita preço, prazo, desconto, garantia, link, exemplo já pronto ou deixa lacuna (`texto_permitido`). Se a IA falhar, tenta mais uma vez; se falhar de novo, chama o usuário.
    - **Aprovação:** com `ia_sozinha` desligada, nada sai sem o usuário aprovar. Com `ia_sozinha` ligada, a sugestão que passa nas regras fixas é aprovada na hora, sem Telegram. O aprovado entra na `fila` (`tipo='followup'`, `rascunho_id`) e usa a mesma reserva, confirmação e regra de `incerto`. Sai antes dos outros envios, só na janela do chip, sem depender de campanha ativa, intervalo ou limite diário. Se a conversa andou depois da aprovação, o item vira `pulado` (`conversa_andou`) e o usuário é avisado.
    - **Desligar:** gravar `ia_conversa` ou `ia_sozinha` como falso cancela as respostas que ainda não saíram (`pulado`, `ia_desligada`); religar não as solta.
    - **Usuário no celular:** o que ele escreve direto no chip chega por `/api/auto/resposta` com `propria: true` e é guardado como `origem='celular'`, só em conversa que o cliente já respondeu. A IA para nessa conversa. O eco dos envios do próprio LeadFlow é ignorado (mesmo `id_externo`, ou mesmo texto de um item `aberto`/`incerto`). Saudação ou ausência automática do WhatsApp Business também conta como mensagem do usuário.
    - Depois que uma `recusa` saiu, a IA não escreve mais nesse número. A tela Conversas mostra em cada lead quente se a conversa está com a IA ou com o usuário (`conversa.situacao_na_tela`).
- **Mudança manual para `sem interesse` (`atualizar_lead`):** se o payload não trouxer `proximo_contato` explícito e o lead estiver sem retorno ou vencido, agenda automaticamente via `dias_proximo_followup`. Passar `proximo_contato: ""` explicitamente desativa retornos futuros ("Sem retorno").
- **Mudança para `vendido` (`atualizar_lead`):** exige `venda` válida no payload ou registro prévio em `vendas`; caso contrário levanta `VendaInvalida("venda_sem_valor")` sem alterar o status.

---

## 3. Regra de Ouro de Envio e Anti-Duplicação

1. **Abrir WhatsApp ou copiar texto NUNCA conta como envio:**
   - No modo manual (WhatsApp / Assistente IA / Prospecção rápida), abrir o link gera apenas intenção; o banco só marca `situacao='enviada'` e `destinatarios.primeira_abordagem_em` quando o usuário clica **"Sim, enviei"** (`confirmar_envio` / `confirmar_item`).
   - Mensagens salvas pelo rascunho do assistente entram com `origem='assistente', situacao='nao_confirmada'`.
2. **Idempotência obrigatória:**
   - `confirmar_envio` verifica `mensagens.chave` antes de inserir; chamada repetida com a mesma `chave` retorna `repetida: True` sem duplicar linha, evento ou contador.
   - `id_externo` é único globalmente (`idx_mensagens_id_externo`); tentar associar o mesmo `id_externo` a outra `chave` retorna `409 id_externo`.
3. **Bloqueio de reabordagem por número (`destinatarios`):**
   - A trava é por **telefone normalizado (`destinatario`)**, não apenas por `place_id`. Se duas empresas compartilham o mesmo celular, abordar uma bloqueia automaticamente itens `pendente` de `abordagem` em outras campanhas (`motivo='ja_abordado'`).
   - Nenhum destinatário com item `aberto` ou `incerto` em qualquer campanha recebe nova reserva (manual ou automática).
4. **Proibição de desfazer envios da Evolution:**
   - `desfazer_envio` filtra `canal IS NOT 'evolution'`. Envios automáticos já saíram pelo chip e jamais podem ser desfeitos como se não tivessem ocorrido.

---

## 4. Máquina de Estados da Fila (`fila`)

```mermaid
stateDiagram-v2
    [*] --> pendente
    pendente --> aberto : "abrir_item (manual) / reservar (auto)"
    pendente --> pulado : "pular_item (numero_errado | fora_do_perfil)"
    pendente --> bloqueado : "motivo_bloqueio | site_recusado | dados_incompletos | descadastro | resposta"

    aberto --> enviado : "confirmar_item / confirmar (auto)"
    aberto --> pendente : "desistir_item (manual) | erro_envio (auto abordagem/audio) | audio nao preparado > 10m"
    aberto --> pulado : "pular_item (manual) | erro_envio (auto followup)"
    aberto --> bloqueado : "sem_whatsapp | audio_indisponivel | descadastro (se audio_preparado=0)"
    aberto --> incerto : "auto aberto ha >= 10 min (exceto audio nao preparado)"

    incerto --> enviado : "confirmar tardio / resolver_incerto(saiu=True)"
    incerto --> pendente : "resolver_incerto(saiu=False) em abordagem/audio"
    incerto --> pulado : "resolver_incerto(saiu=False) em followup"

    enviado --> pendente : "desfazer_envio (SOMENTE manual, campanha nao encerrada)"
    enviado --> bloqueado : "desfazer_envio (manual, campanha encerrada)"
```

Regras da revisão de site (`site_ruim`):
- Leads `site_ruim` entram na fila com `site_decisao = ''`.
- O disparo automático **pula** (não bloqueia) enquanto `site_decisao == ''`.
- Se `site_decisao == 'nao_mandar'`, bloqueia o item com `motivo = 'site_recusado'`.
- Só dispara quando `site_decisao == 'mandar'`.
- **Mandar falando do site:** a decisão `mandar` pode levar uma `mensagem`, gravada em `leads.site_mensagem`. Ela troca, só para esse lead, a primeira mensagem das campanhas automáticas (menos as de pedido de áudio) e aceita as mesmas variáveis dos modelos. A sugestão (`campanhas.mensagem_do_site`) sai do problema encontrado e do campo `vendedor`, e cita só o que o cliente consegue conferir.
- **Site fora do ar:** antes de mandar a mensagem sobre um site `fora do ar`, o LeadFlow testa o site de novo (`automacao_api.conferir_sites`, em segundo plano, com campanha ativa e dentro da janela). O teste vale 24 h. Enquanto não testa, o disparo pula o lead. Se o site voltou, a decisão é apagada e o lead retorna para a revisão com os problemas de agora.

---

## 5. Disparo Automático: Prioridade, Limites, Janelas e Pausas (`leadflow/automacao/`)

### Busca põe os leads na fila (`campanhas.enfileirar_novos`)
Ao terminar uma busca, `atualizar_fila` roda em toda campanha automática não encerrada. Se sobrarem candidatos e nenhuma delas aceitar todos os leads (filtros vazios), nasce a campanha "Novos leads". Ela nasce pausada, a não ser que já exista uma campanha automática ativa. Sem modelo de primeira mensagem, a busca avisa e nada entra na fila.

### Ordem exata de `automacao.reservar(con, instante, rng)`
1. `marcar_incertos(con, instante)`: itens `automatico=1, estado='aberto'` com `aberto_em < instante - 10 min`:
   - Se `tipo='audio'` e `audio_preparado=0` → **volta para `pendente`** (o arquivo ainda não foi entregue ao n8n, certeza de que não saiu).
   - Todos os outros → viram **`incerto`** (aparecem em "Não sei se saiu" para conferência manual; **nunca** reenviados automaticamente).
2. Checa conexão do chip (`conexao_estado`):
   - `connecting` por `< 5 min` → `{ nada: true, motivo: "conectando" }` (HTTP traduz para `"desconectado"`).
   - `connecting` por `>= 5 min` → pausa campanhas automáticas (se `pausar_ao_desconectar`) e retorna `desconectado`.
   - `!= "open"` → `desconectado`.
3. Carrega campanhas `modo='automatico' AND estado='ativa'`, ordenadas por menor quantidade de envios hoje (rodízio justo) e `c.id`. Verifica se há campanha ativa ou `auto_followup_ativo` configurado (`sem_campanha`).
4. Checa janela (`auto_dias` e `auto_janelas`, `inicio <= hora < fim` → `fora_da_janela`). Feriado nacional de data fixa (`estado.FERIADOS`) também fica fora da janela. As respostas da IA têm horário próprio (`estado.ia_pode_responder`): nos mesmos dias, do início da primeira janela até `ia_ate` (padrão 20:00), sem pausa de almoço.
5. Checa intervalo sorteado (`proximo_envio_em > instante` → `intervalo`).
6. Checa concorrência: se existir item `tipo='audio'` aberto → `envio_em_andamento`.
7. **Prioridade 1 — Áudio PTT (`_reservar_audio`):**
   - **Ignora o limite diário de abordagens frias** (é resposta a um lead que acabou de responder).
   - Se já houver outro item aberto (`abertos`), espera (`envio_em_andamento`).
   - Seleciona o primeiro `fila.tipo='audio', estado='pendente'` com campanha ativa, áudio não arquivado, `destinatarios.contato <> 'negada'`, `destinatarios.audio = 'aceito'`, lead não vendido e sem item `aberto`/`incerto` para o telefone.
8. **Limite diário do chip (`_envios_do_chip_hoje` >= `auto_limite_diario`):**
   - Conta `fila` com `automatico=1, tipo<>'audio', estado IN ('aberto','incerto','enviado')` do dia **+** eventos órfãos de campanhas excluídas (`campanha_id IS NULL AND tipo IN ('abordado','retorno')` com `reserva_em` no dia e sem item correspondente na `fila`).
   - Áudios **não** consomem esse limite.
9. **Prioridade 2 — Abordagem de campanha (`_reserva_campanha`):**
   - Filtra campanhas com saldo (`_limite_fila` respeita `campanha.limite_diario` e `config.limite_global`).
   - Pula leads abaixo de `atende_minimo` ou `site_ruim` sem aprovação; bloqueia por `motivo_bloqueio`, `site_recusado` ou `dados_incompletos` (variável faltando no modelo).
10. **Prioridade 3 — Follow-up automático (`_reservar_followup`):**
    - Só roda quando `auto_followup_ativo == True` e nenhuma abordagem saiu na rodada.

### Gatilhos de Pausa Automática (`pausar_automaticas`)

| Gatilho | `pausa_motivo` | Também desliga `auto_followup_ativo`? |
| --- | --- | --- |
| `conexao_estado == 'close'` (se `pausar_ao_desconectar=True`) | `desconectado` | Não |
| `conexao_estado == 'connecting'` por `>= 5 min` (se `pausar_ao_desconectar=True`) | `desconectado` | Não |
| `falhas_seguidas >= 3` em `falhou(motivo='erro_envio')` | `erros` | **Sim** (`auto_followup_pausa='erros'`) |
| `>= 3` destinatários distintos com evento `descadastro` no mesmo dia | `descadastros` | **Sim** (`auto_followup_pausa='descadastros'`) |
| Arquivo de áudio ausente ou alterado (bytes/SHA-256) em `preparar_audio` | `arquivo_audio` (só na campanha afetada) | Não |

Nota: qualquer confirmação nova em `automacao.confirmar()` zera `falhas_seguidas = 0`. Retomar campanha exige ação explícita do usuário (`Iniciar`) e chip `open`.

---

## 6. Fluxo Completo de Áudio PTT (`audios.py`, `respostas.py`, `disparo.py`)

1. **Cadastro / Upload:** apenas extensões `ogg`, `opus`, `mp3`, `m4a`, `wav`, tamanho `1 byte .. 10 MB`, com validação obrigatória de *magic bytes* (`OggS`, `RIFF/WAVE`, `ftyp`, `ID3` ou frame sync MP3). Grava nome aleatório em `dados/audios/` + `bytes` + `sha256`.
2. **Primeira abordagem com áudio vinculado:** quando a campanha automática tem `audio_id` ativo, a confirmação da abordagem grava `mensagens.etapa = 'pedido_audio'` e `destinatarios.audio = 'pedido'`.
3. **Resposta do cliente (`_registrar_resposta_audio`):**
   - Ignora se último envio já foi `tipo='audio'` ou `etapa='pos_audio'`.
   - Se a resposta casar integralmente com `_RECUSA_AUDIO` (ex.: "não obrigado", "prefiro texto", "sem interesse") → marca `destinatarios.audio = 'recusado'` e bloqueia item `audio` pendente/aberto não preparado.
   - Caso contrário (qualquer resposta positiva/neutra à primeira abordagem de campanha automática com áudio ativo, e sem descadastro) → insere item `tipo='audio'` na `fila` (`ON CONFLICT DO NOTHING`), marca `destinatarios.audio = 'aceito'` e registra evento `audio_aceito`.
4. **Preparo (`preparar_audio`):**
   - Precisa ocorrer em **menos de 2 minutos** após `aberto_em` e com `audio_preparado == 0`.
   - Revalida campanha ativa, conexão `open`, destinatário `aceito`, lead não vendido e integridade SHA-256 + bytes do arquivo em disco.
   - Se o arquivo mudou/sumiu: devolve item à fila, pausa a campanha (`arquivo_audio`) e lança `409 audio_indisponivel`.
   - Se válido: marca `audio_preparado = 1` e devolve `{ "audio": "<base64>" }`.
5. **Confirmação:** exige `audio_preparado == 1` (salvo se já `enviado`), grava `mensagens.tipo = 'audio'`, `etapa = 'pos_audio'`, `audio_id` e evento `pos_audio`.

---

## 7. Cadência e Follow-up Automático (`automacao/followup.py`, `modelos.py`, `disparo.py`)

Uma única avaliação (`automacao/followup.py`) decide a reserva do disparo, a revalidação antes do envio
e a previsão mostrada na tela (`GET /api/followups`, `GET /api/leads/<id>/followup`). Por isso o que a
tela diz que vai sair hoje é exatamente o que o disparo reserva; `test_previsao_bate_com_o_que_o_disparo_reserva_a_cada_dia`
garante isso.

### Follow-up por situação

- Situações: primeira mensagem (`abordagem`), áudio confirmado (`audio`), prévia marcada (`previa`) e proposta marcada (`proposta`).
- **Vários follow-ups por situação:** cada modelo da situação tem `dias_situacao` (em quantos dias depois do envio que abriu a situação ele sai; vazio = 3). Ex.: modelos de proposta com 3, 7 e 15 dias mandam três follow-ups. O próximo passo é o menor prazo maior que o último já enviado; depois do último, `proximo_contato` fica vazio e a sequência acaba.
- **Data prevista** = o maior entre: envio de origem + passo, `proximo_contato` (adiar empurra a data) e o dia seguinte ao `ultimo_contato` (nunca dois toques no mesmo dia). Se o passo anterior saiu atrasado, o próximo mantém a distância entre os dois (do dia 3 para o dia 7: 4 dias).
- **Só abre a situação quem tem modelo:** a primeira mensagem e o áudio só registram `contexto_followup` quando existe modelo ativo daquela situação. Sem modelo, o envio segue a cadência por dia ou o modelo padrão. Prévia e proposta são sempre registradas.
- **Status permitido por situação:** primeira mensagem → só `contatado` (mudar o status na mão, ex.: para Interessado depois de uma ligação, encerra a espera); áudio → `contatado` ou `respondeu`; prévia e proposta → `contatado`, `respondeu`, `interessado` ou `negociando`.
- Uma resposta registrada ou um novo envio (que não seja o próprio follow-up) encerra a situação anterior. Quando uma resposta ou um avanço chega durante uma reserva de abordagem/áudio, a confirmação tardia preserva o andamento da conversa.
- O follow-up usa um modelo ativo do passo. Versões que usam um dado que o lead não tem (`{cidade}` vazio, por exemplo) ficam de fora; se nenhuma serve, o lead aparece em "deviam receber, mas não vão" na tela Conversas (`campo_faltando`) e não conta como pronto.
- Se a situação ficar sem nenhum modelo ativo (arquivado), o lead volta para os retornos por dia/modelo padrão quando eles o cobrem; se não cobrem, aparece como `sem_modelo` na tela Conversas.
- **Situação em andamento** = aberta (nenhuma resposta nem envio novo depois dela), com modelo ativo e com o lead num status que ela atende. Só enquanto está em andamento ela tira o lead dos retornos por dia/modelo padrão. Por isso: quem ficou **Sem interesse** (por resposta ou marcando na mão) volta a receber o retorno frio de `auto_followup_sem_interesse_min_dias`; e uma mensagem manual sua depois da primeira mensagem encerra a situação e o lead segue os retornos por dia (`followup._numeros_em_situacao`).
- A reserva só é liberada uma vez, após conferir de novo que o mesmo passo continua devido e que o texto continua valendo, imediatamente antes do envio.
- Reserva incerta exige resolução manual. Uma reserva cancelada antes da liberação, uma falha conhecida antes de enviar ou a confirmação manual de que o envio incerto não saiu permitem nova reserva do mesmo passo quando a situação continuar devida. Número sem WhatsApp trava a situação.
- A data prevista mostrada na tela é sempre um dia de envio: pula fim de semana e feriado (`estado.proximo_dia_de_envio`).
- `Sem retorno` (cancelar na tela Conversas ou no detalhe do lead), descadastro, status fora do permitido, nota/avaliações mínimas, limites e pausas do chip impedem o envio.

### Retornos por dia e modelo padrão (leads sem situação com modelo)

Na Biblioteca, a linha "Primeira mensagem" cria retornos por dia (`dias_retorno`). O modelo por situação `abordagem` e o modelo padrão continuam funcionando para quem já usa, mas a tela não oferece criar novos.

Para envios anteriores ao follow-up por situação, e para situações sem modelo ativo, a automação usa um dos dois modos abaixo.

### Modo 1 — Marcos por dia (preferencial, quando existem modelos `etapa='retorno'` ativos com `dias_retorno`)
- Ex.: modelos cadastrados para `3`, `5`, `7`, `15`, `30` dias.
- Conta dias a partir de `data_primeira_abordagem(con, place_id, destinatario)`.
- Elegíveis: `status='contatado'` (sem nenhuma mensagem recebida do cliente) ou `status='sem interesse'` (quando `auto_followup_sem_interesse=True`).
- Vale para quem não tem situação em andamento (ver acima). Os toques contam as mensagens enviadas para o mesmo número, mesmo em outro lead.
- **Travas obrigatórias:**
  - `proximo_contato <> ''` e `proximo_contato <= hoje` ("Sem retorno" e adiamentos bloqueiam o envio).
  - `destinatarios.contato <> 'negada'` e `atende_minimo(lead, config)`.
  - Nunca dispara duas vezes no mesmo dia (`ultimo_contato >= hoje`).
  - Para `status == 'sem interesse'`, só considera marcos `>= auto_followup_sem_interesse_min_dias` (padrão **30 dias**).
  - Escolhe o **maior** marco vencido (`max(devidos)`), evitando spam de marcos atrasados, e exige intervalo mínimo `gap_min = min(2, marco - max_enviado)` dias desde o último contato. A previsão da tela mostra esse mesmo marco (o maior já vencido na data prevista). Para Sem interesse sem nenhum marco `>=` o mínimo, a tela explica o motivo (`sem_marco_frio`) em vez de dizer que acabou.
- Ao confirmar envio, `confirmar_envio()` agenda o próximo marco automaticamente (ou limpa `proximo_contato = ''` após o último marco).

### Modo 2 — Fallback (modelo único `auto_followup_modelo_id`)
- Usado apenas se não houver nenhum modelo com `dias_retorno`.
- Exige `toques < auto_followup_max_toques`, `proximo_contato <= hoje` e `ultimo_contato <= hoje - auto_followup_dias`. Para lead sem interesse, exige também o mínimo configurado desde o último contato.

---

## 8. Vendas e Mensalidades (`leadflow/vendas.py`)

- **Unidade monetária:** sempre `int` em centavos (`valor_site >= 1`, `mensalidade >= 0`).
- **Criação vs Edição:** primeira gravação exige `valor_site`; atualizações subsequentes são parciais.
- **Data da venda:** aceite `vendido_em` até o dia atual. Vendas futuras de versões anteriores seguem visíveis e entram nos totais, nas receitas do mês e nas mensalidades ativas a partir da data registrada.
- **Contagem de mensalidades (`meses_de_mensalidade`):**
  - Começa a contar no **mês seguinte** a `vendido_em` (no mês da venda entra só `valor_site`).
  - O mês de `mensalidade_fim` **ainda conta** no total e no mês corrente.
  - Se encerrada no mesmo mês da venda → `0` meses pagos.
  - Mensalidades com `mensalidade_fim` preenchido **saem imediatamente de `ativas`** (MRR recorrente), mesmo que ainda paguem o mês atual.
- Apenas leads com `leads.status == 'vendido'` entram nos cálculos de `vendas.resumo()`. Leads vendidos antigos sem linha em `vendas` aparecem em `sem_valor`.

---

## 9. Assistente de IA (`leadflow/ia/`)

- `prompts.py` injeta o perfil do vendedor, dados do lead, histórico recente (até 10 mensagens, excluindo `desfeita`), regras anti-alucinação (não inventar endereço/preço/prazo), diagnóstico antes do preço, uma pergunta por mensagem e opção de site exemplo pronto (`site_exemplo`).
- `acao == 'exemplo'` persiste o JSON validado em `leads.exemplo` para que abrir `/exemplo/<place_id>` várias vezes não faça novas chamadas pagas à API River.
- **Teste de mensagens (`repositorio.resultado_versoes`):** um modelo com versões separadas por `---` sorteia uma por lead. Ao confirmar uma abordagem da fila, `modelos.versao_enviada` grava em `mensagens.versao` o texto da versão (sem preencher as variáveis; vazio se o texto foi editado). A tabela da Biblioteca mostra, por versão: enviadas, pessoas que responderam (resposta da Evolution em até 15 s é tratada como automática e não conta) e interessados (status ou evento `interessado`, `negociando` ou `vendido`, que sobrevive ao arquivamento). Envios antigos, sem versão gravada, aparecem como "Outra".
- Se a primeira mensagem já traz "faço sites", a IA da conversa trata como "Já disse o que faz: sim" e não se apresenta de novo. Se o cliente só cumprimentar ("bom dia", "como posso ajudar?"), sai o texto fixo `conversa.CONFIRMAR_DONO`.
- **Prévia do site (`prospeccao/previa.py`):** a variável `{previa}` vira um link para a página estática de `LEADFLOW_PREVIA`, com nome, segmento, cidade, telefone e nota depois do `#`. O navegador não envia essa parte ao servidor, e o painel nunca é exposto. Sem `LEADFLOW_PREVIA`, a variável fica vazia. A página precisa dizer que não é o site oficial.
- O cartão do modelo na Biblioteca também ignora a resposta automática (até 15 s, `config.SEGUNDOS_RESPOSTA_AUTOMATICA`).
- `separar_versoes()` divide respostas com marcador `===` (para `mensagem`, `followup`, `resposta`).
- **No frontend (`static/js/ia.js`):** chamadas concorrentes são protegidas contra race condition por contador sequencial `iaPedido` e `AbortController` (`iaControle`) — respostas antigas de outro lead ou clique anterior são canceladas/descartadas.
