# API HTTP e Contratos

Todas as respostas de erro das duas portas seguem o formato padrão:

```json
{ "erro": "Mensagem legível em português.", "codigo": "codigo_estavel" }
```

Limites de payload (`leadflow/http/base.py`):
- JSON: até `1 MB` (`LIMITE_JSON = 1_048_576`), exige `Content-Length` único numérico e rejeita `Transfer-Encoding` (`400 json_invalido` / `413 grande_demais`).
- Upload binário de áudio (`application/octet-stream`): até `10 MB` (`audios.LIMITE_AUDIO = 10_485_760`).
- IDs inteiros na URL passam por `id_sqlite()` (máximo `2^63 - 1`); fora da faixa retornam `404`.

---

## 1. Porta 8000 — Painel Local (`leadflow/http/painel.py`)

**Segurança obrigatória:** toda requisição (`GET` ou `POST`) valida `origem_ok()`:
- `Host` deve estar em `{"127.0.0.1:<porta>", "localhost:<porta>"}`.
- Se `Origin` estiver presente, seu `netloc` também deve estar nesse conjunto.
- Falha retorna `403 {"erro": "Acesso bloqueado.", "codigo": "acesso_bloqueado"}`.

### 1.1 Assets e Páginas (`GET`)

| Rota | Resposta | Observações |
| --- | --- | --- |
| `GET /` | `200 text/html` | Serve `index.html` com `Cache-Control: no-store`. |
| `GET /static/<arquivo>` | `200` conforme MIME | Apenas arquivos presentes na allowlist `ESTATICOS` (`Cache-Control: no-store`). Qualquer outro caminho ou path traversal retorna `404`. |
| `GET /exemplo/<place_id>` | `200 text/html` | Gera site de demonstração grátis do lead (`leadflow/leads/exemplo.py`). `404 lead_inexistente`. |

### 1.2 Domínio Leads, Busca, Hoje, Vendas e IA (`rotas_leads.py`)

| Método e Rota | Entrada (Query / Body) | Resposta / Códigos de Erro |
| --- | --- | --- |
| `GET /api/cidades?uf=SP` | `uf` (2 letras) | Lista ordenada de cidades do IBGE (cache em memória). `400 uf_invalida`. |
| `GET /api/progresso` | — | Estado da busca atual (inclui `na_fila`: quantos leads entraram na fila) + `uso_mes`, `limite`, `tem_chave`, `tem_ia`. |
| `GET /api/leads` | `status` (`quentes` ou valor de `STATUS`), `uf`, `cidade`, `segmento`, `tipo`, `texto`, `nota_alta`, `min_nota`, `min_avaliacoes`, `com_whatsapp`, `hoje` | Lista até 2000 fichas de leads ordenadas por `(segmento, -prioridade, nome)`, com `whatsapp`, `prioridade` e `toques`. |
| `GET /api/export.csv` | Mesmos filtros de `/api/leads` | Todos os leads filtrados em CSV UTF-8 com BOM (`\ufeff`) e delimitador `;`. |
| `GET /api/resumo` | — | Totais por `status`, `tipo`, `segmento`, `cidade`, `hoje`, `hoje_sem_interesse`, `versoes` e bloco `ganho`. |
| `GET /api/inicio` | — | Plano do disparo, só leitura (`automacao.plano_disparo`): `automaticas`, `rodando`, `conexao`, `enviadas_hoje`, `limite`, `prontos`, `proximos`, `agora`, `data`, `inicio`, `fim`, `quantas`, `intervalo`, `ia`, `ia_ate`, `followup`. Com tudo pausado, calcula como se tivesse sido iniciado. |
| `GET /api/hoje` | — | Central do dia: `quentes`, `retornos`, `sem_interesse`, `pendencias`, `resumo` (inclui estado do disparo e follow-up automático). |
| `GET /api/followups` | — | Previsão do follow-up automático: `{ hoje, dias, ativo, pausa, proximos: [...], atencao: [...] }`. `proximos` = leads que vão receber nos próximos 30 dias (ordenados por `data`); `atencao` = leads que deviam receber mas não vão (`motivo` `sem_modelo` ou `campo_faltando`). Cada item traz `place_id`, `nome`, `estado` (`pronto`/`agendado`/`bloqueado`/`concluido`), `vai`, `data`, `motivo`, `texto` (frase pronta para a tela), `sistema` (`situacao`/`marcos`/`padrao`), `situacao`, `passo`, `indice`, `total`, `modelos` e `lead` (ficha para abrir o detalhe). |
| `GET /api/leads/<place_id>/followup` | — | A mesma previsão para um lead, com `ativo`/`pausa`. `404 lead_inexistente`. |
| `GET /api/leads/<place_id>/mensagens` | — | Últimas 50 mensagens em ordem cronológica (exclui `situacao='desfeita'`). |
| `GET /api/vendas` | — | `{ mes, total, ativas, vendas, sem_valor }` (valores em centavos). Vendas futuras já registradas aparecem na lista e entram nos cálculos a partir de `vendido_em`. |
| `POST /api/buscar` | `{ segmentos: [str], uf, cidade ("*" ou nome), refazer?, nota_min?, avaliacoes_min? }` | Inicia thread daemon `executar_busca`; ao terminar, os leads novos entram na fila (`campanhas.enfileirar_novos`). Erros: `400 google_sem_chave`, `uf_invalida`, `busca_invalida`; `409 busca_em_andamento`. |
| `POST /api/arquivar-leads` | `{}` | Arquiva todos os leads (menos vendidos e descartados) e encerra as campanhas. Devolve `{ ok, arquivados }`. `409 item_aberto` com envio em andamento. |
| `POST /api/leads/<place_id>` | `{ status?, venda?, observacao?, proximo_contato?, mensagens? }` | Atualiza lead. `status: "descartado"` ou `"arquivado"` tira o lead das listas e zera o retorno (volta com outro status). Mudar para `vendido` exige `venda` ou venda prévia (`400 venda_sem_valor` / `venda_invalida`). `proximo_contato` aceita uma data válida `AAAA-MM-DD` ou `""` para cancelar o retorno (`400 proximo_contato_invalido`). `404 lead_inexistente`. |
| `POST /api/leads/<place_id>/enviado` | `{ chave (8..64 chars [A-Za-z0-9_-]), texto, versao?, modelo_id? }` | Confirma envio manual fora da fila de campanha (idempotente por `chave`). Retorna `{ ok, proximo_contato, aviso? }`. `400 chave/texto_invalido/versao_invalida/modelo_invalido`, `404 lead_inexistente`, `409 sem_celular`. |
| `POST /api/leads/<place_id>/site` | `{ decisao: "" \| "mandar" \| "nao_mandar", mensagem? }` | Grava revisão do site (`site_decisao`); com `mandar`, `mensagem` troca a primeira mensagem só para esse lead. `400 decisao_invalida`, `404 lead_inexistente`. |
| `POST /api/vendas/<place_id>` | `{ valor_site?, mensalidade?, vendido_em?, mensalidade_fim? }` | Cria (exige `valor_site > 0`) ou edita parcialmente venda do lead. `vendido_em` aceita uma data `AAAA-MM-DD` até hoje, inclusive. `400 venda_sem_valor/venda_invalida`, `404 lead_inexistente`. |
| `POST /api/ia` | `{ acao: "mensagem"\|"analise"\|"resposta"\|"followup"\|"exemplo", place_id, texto?, vendedor?, site_exemplo? }` | Chama API River (`IA_URL`). Retorna `{ exemplo }` (para `exemplo`, já salvo em `leads.exemplo`), `{ texto }` (para `analise`) ou `{ texto, versoes }`. Erros: `400 ia_sem_chave/acao_invalida/sem_site/sem_resposta`, `404 lead_inexistente`, `502 ia_recusou/ia_sem_resposta/ia_formato`. |

A listagem de leads inclui `descadastrado`, consultado pelo número do contato.
O endpoint `POST /api/leads/<id>/enviado` também aceita `{ chave, etapa }` para as etapas
`previa_enviada` e `proposta_enviada`. Nesses casos, o LeadFlow registra um rótulo no histórico
e devolve a data prevista do follow-up. Ao desfazer uma dessas marcações, o retorno pode incluir
`proximo_contato` restaurado.

### 1.3 Domínio Prospecção, Biblioteca, Campanhas e Fila (`rotas_prospeccao.py`)

| Método e Rota | Entrada | Resposta / Códigos de Erro |
| --- | --- | --- |
| `GET /api/config` | — | Todas as chaves de `CONFIG_PADRAO`. |
| `POST /api/config` | Subconjunto de `CONFIG_PADRAO` | Valida e grava; ligar `auto_followup_ativo` limpa `auto_followup_pausa`. `400 config_invalida`. |
| `GET /api/automacao` | — | Marca incertos > 10 min e retorna `{ conexao, conexao_em, dentro_da_janela, proximo_envio_em, hoje, limite, incertos }`. |
| `GET /api/modelos` | `?etapa=&arquivados=1&dias_retorno=` | Lista modelos com contagem `usos` e `respostas`. `400 modelo_invalido`. |
| `POST /api/modelos` | `{ nome, etapa, texto, dias_retorno?, contexto_retorno?, dias_situacao? }` | Cria modelo -> `{ id }`. `400 modelo_invalido`, `409 modelo_duplicado`. |
| `POST /api/modelos/<id>` | `{ nome?, etapa?, texto?, arquivado?, dias_retorno?, contexto_retorno?, dias_situacao? }` | Edita/arquiva modelo. `404 modelo_inexistente`, `409 modelo_duplicado`. |
| `GET /api/audios` | `?arquivados=1` | Lista áudios ativos ou arquivados. |
| `GET /api/audios/<id>/arquivo` | — | Stream dos bytes com MIME (`audio/ogg`, `audio/mpeg`, `audio/mp4`, `audio/wav`) e `Cache-Control: no-store`. Valida SHA-256 (`409 arquivo_audio`, `404 audio_inexistente`). |
| `POST /api/audios` | `Content-Type: application/octet-stream` (`?arquivo=&nome=`) **ou** JSON `{ nome, arquivo }` | Faz upload (magic bytes + limite 10 MB) ou cadastra arquivo já existente em `dados/audios/`. `400 audio_invalido`, `413 grande_demais`. |
| `POST /api/audios/<id>` | `{ nome?, arquivado? }` | Renomeia ou arquiva áudio. `404 audio_inexistente`. |
| `GET /api/campanhas` | — | Lista campanhas com contagens por estado da fila, `aguardando_revisao`, `enviados_hoje`, `pausa_motivo`, áudio e modelo. |
| `POST /api/campanhas/previa` | `{ filtros }` | `{ entram, ficam_fora: { descadastrado, ja_abordado, sem_celular, repetido, em_outra_campanha, status }, exemplo_lead }`. |
| `POST /api/campanhas` | `{ nome, modelo_id, audio_id?, filtros, limite_diario, modo? ("manual"\|"automatico") }` | Cria campanha ativa e popula `fila`. `400 campanha_invalida`, `409 ConflitoProspeccao`. |
| `POST /api/campanhas/<id>` | `{ nome?, modelo_id?, audio_id?, limite_diario?, estado?, modo? }` | Edita campanha; mudar `estado='encerrada'` bloqueia pendentes e abertos. |
| `POST /api/campanhas/<id>/atualizar-fila` | `{}` | Reaplica filtros salvos e adiciona novos leads elegíveis -> `{ adicionados }`. |
| `POST /api/campanhas/<id>/iniciar` | `{}` | Ativa campanha (automática exige `conexao_estado == 'open'`, senão `409 desconectado`). `409 encerrada`. |
| `POST /api/campanhas/<id>/pausar` | `{}` | Pausa campanha (`pausa_motivo='manual'`). `409 encerrada`. |
| `POST /api/campanhas/<id>/excluir` | `{}` | Exclui campanha e sua fila (preserva `mensagens` e `eventos`; bloqueia se houver item `aberto` ou `incerto`). |
| `GET /api/campanhas/<id>/proximo` | — | Próximo item da fila manual (ou `{ fim: true, motivo }`). Campanha automática retorna `{ fim: true, motivo: "automatica" }`. |
| `GET /api/campanhas/<id>/enviados` | — | Envios confirmados da campanha (para conferência e desfazer manual). |
| `GET /api/campanhas/<id>/revisar` | — | Leads `site_ruim` sem `site_decisao` na fila dessa campanha, com a sugestão `mensagem_site`. |
| `GET /api/sites/revisar` | — | Todos os leads `site_ruim` sem `site_decisao` (e não vendidos) na base, com a sugestão `mensagem_site`. |
| `POST /api/fila/<id>/abrir` | `{ texto }` | Reserva item manual e gera `chave` (`{ chave }`). |
| `POST /api/fila/<id>/confirmar` | `{ chave, texto }` | Confirma envio manual na fila -> `{ ok, proximo_contato, aviso? }`. |
| `POST /api/fila/<id>/desistir` | `{}` | Devolve item manual `aberto` para `pendente`. |
| `POST /api/fila/<id>/pular` | `{ motivo: "numero_errado"\|"fora_do_perfil"\|"depois" }` | `depois` subtrai 1000 da `ordem`; demais marcam `pulado`. |
| `POST /api/fila/<id>/incerto` | `{ saiu: bool }` | Resolve manualmente item automático em `incerto` (sim confirma envio; não devolve à fila ou marca follow-up como `pulado`). |
| `POST /api/envios/desfazer` | `{ chave }` | Desfaz confirmação manual equivocada (`situacao='desfeita'`). **Nunca** desfaz `canal='evolution'` (`404 envio_inexistente`). |

---

## 2. Porta 8001 — Automação n8n (`leadflow/http/automacao_api.py`)

**Segurança obrigatória:**
- Somente `POST` em uma das 6 rotas abaixo; qualquer outro método ou caminho retorna `404 nao_encontrado`.
- Header único `X-LeadFlow-Token` deve bater com `LEADFLOW_TOKEN` via `hmac.compare_digest` (`401 token`).

| Rota (`POST`) | Request JSON | Response JSON (`200`) | Erros principais |
| --- | --- | --- | --- |
| `/api/auto/conexao` | `{ "estado": "open" \| "connecting" \| "close" }` | `{ "ok": true, "pausou": [ids], "avisar": bool }` | `400 auto_invalido` |
| `/api/auto/reservar` | `{ followup_contextual?: bool }` | Reserva: `{ "item": { "id", "chave" }, "telefone", "texto", "campanha_id", "tipo"?, "dias_retorno"?, "contexto_retorno"? }` (`tipo: "resposta"` = resposta da IA aprovada, sai como texto)<br>Sem envio: `{ "nada": true, "motivo": "desconectado"\|"sem_campanha"\|"fora_da_janela"\|"intervalo"\|"envio_em_andamento"\|"limite"\|"revisar"\|"vazia" }` *(Nota: `"conectando"` interno é traduzido para `"desconectado"` na resposta HTTP.)* | — |
| `/api/auto/preparar-audio` | `{ "item_id": int, "chave": str }` | `{ "audio": "<base64>" }` (marca `audio_preparado=1`) | `404 item_inexistente`, `409 chave/item_manual/audio_indisponivel` |
| `/api/auto/confirmar` | `{ "item_id": int, "chave": str, "texto": str, "id_externo": str }` | `{ "ok": true }` (idempotente por `chave`; zera `falhas_seguidas`) | `400 auto_invalido`, `404 item_inexistente`, `409 chave/item_manual/item_finalizado/audio_indisponivel/id_externo` |
| `/api/auto/falhou` | `{ "item_id": int, "chave": str, "motivo": "sem_whatsapp"\|"erro_envio", "detalhe"?: str }` | `{ "ok": true }` | `400 auto_invalido`, `404 item_inexistente`, `409 chave/item_manual/item_finalizado` |
| `/api/auto/resposta` | `{ "telefone": str, "texto": str, "tipo"?: str, "id_externo"?: str\|null, "propria"?: bool }` (com `propria: true`, `id_externo` é obrigatório e devolve `{ "ok": true, "registrada": bool }`) | `{ "ok": true, "encontrado": bool, "repetida": bool, "place_id"?, "mensagem_id"?, "status"?, "descadastro"?, "pausou"? }` | `400 auto_invalido` |

### Revalidação de follow-up

O workflow atualizado pede reservas com `followup_contextual: true`. Para uma reserva com
`contexto_retorno`, chama novamente `POST /api/auto/reservar` com `{ item_id, chave }` e só
envia quando recebe `{ "enviar": true }`. A liberação vale uma vez. A confirmação de uma
reserva contextual sem liberação retorna `409 followup_nao_liberado`.

Os modelos por situação usam `etapa: "retorno"` e `contexto_retorno` igual a `abordagem`,
`audio`, `previa` ou `proposta`. Use `dias_retorno: null` para esses modelos.
O webhook de resposta aceita `tipo: texto | audio | imagem | video | documento | figurinha`.
Para mídia, `texto` pode ser vazio e o histórico guarda um rótulo.
