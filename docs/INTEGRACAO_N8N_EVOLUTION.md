# Integração n8n + Evolution API (Disparo Automático e Respostas)

O disparo automático é **opcional** e roda via Docker (`docker-compose.yml`), enquanto o LeadFlow continua rodando nativamente fora do Docker (`python app.py`). **Toda regra de negócio, limite, janela, idempotência e trava anti-duplicação fica no LeadFlow** — o n8n apenas orquestra chamadas HTTP entre Evolution API e LeadFlow.

---

## 1. Serviços Docker e Variáveis de Ambiente

Definidos em `docker-compose.yml` (tudo exposto apenas em `127.0.0.1`):

| Serviço | Imagem | Porta local | Função |
| --- | --- | --- | --- |
| `postgres` | `postgres:16` | interna `5432` | Armazena apenas a sessão do chip (`DATABASE_SAVE_DATA_INSTANCE=true`, mensagens/contatos/chats desabilitados) |
| `redis` | `redis:7` | interna `6379` | Cache da Evolution API |
| `evolution` | `evoapicloud/evolution-api:v2.3.8` | `127.0.0.1:8080` | Conecta o chip WhatsApp (Baileys) |
| `n8n` | `n8nio/n8n:2.50.6` | `127.0.0.1:5679` | Executa `disparo.json` e `respostas.json` (montados em `/fluxos:ro`) |

Variáveis de `.env` (modelo em `.env.example`):
- `EVOLUTION_API_KEY`: autenticação na Evolution API.
- `POSTGRES_PASSWORD`: senha do Postgres da Evolution.
- `N8N_ENCRYPTION_KEY`: chave de criptografia interna do n8n (não alterar após iniciar uso).
- `LEADFLOW_TOKEN`: segredo (>= 32 chars) compartilhado entre o `.env` do Docker e a variável de ambiente do Windows (`setx LEADFLOW_TOKEN ...`). Liga a porta `8001` no LeadFlow.
- `LEADFLOW_URL`: padrão `http://host.docker.internal:8001`.
- `EVOLUTION_INSTANCIA`: padrão `leadflow`.

---

## 2. Fluxo 1 — `n8n/disparo.json` ("LeadFlow · Disparo")

Roda a cada 1 minuto (`Schedule Trigger`, ou manualmente via `Testar agora`).

Em instalações existentes, atualize e ative os workflows `LeadFlow · Disparo` e
`LeadFlow · Respostas` a partir dos dois JSON deste repositório. Mantenha só um agendamento e
um webhook ativos. O Disparo atualizado pede reservas com `followup_contextual: true`
e revalida cada follow-up por situação antes de chamar a Evolution. O workflow anterior
continua atendendo campanhas e retornos legados.

```mermaid
flowchart TD
    T["A cada minuto"] --> C1["GET Evolution /instance/connectionState"]
    C1 --> C2["POST LeadFlow /api/auto/conexao"]
    C2 --> R["POST LeadFlow /api/auto/reservar"]
    R --> M["Marcar hora da reserva (Date.now())"]
    M --> Q1{"Tem lead agora? (!!$json.item)"}
    Q1 -->|Não| END1["Fim (espera próximo minuto)"]
    Q1 -->|Sim| W["POST Evolution /chat/whatsappNumbers"]
    W -->|Erro| F2
    W --> Q2{"Existe? ($json.exists === true)"}
    Q2 -->|Não| F1["POST LeadFlow /api/auto/falhou (sem_whatsapp)"]
    Q2 -->|Sim| Q3{"Reserva ainda vale? (< 120s)"}
    Q3 -->|Não| END2["Abortar (protege contra Retry tardio)"]
    Q3 -->|Sim| Q4{"É áudio? (tipo === 'audio')"}
    Q4 -->|Sim| PA["POST LeadFlow /api/auto/preparar-audio"]
    PA --> SA["POST Evolution /message/sendWhatsAppAudio (retryOnFail: false)"]
    Q4 -->|Não| FU{"Follow-up por situação?"}
    FU -->|Sim| V["POST LeadFlow /api/auto/reservar com item_id e chave"]
    V -->|enviar = true| ST["POST Evolution /message/sendText (retryOnFail: false)"]
    V -->|enviar = false| END2
    FU -->|Não| ST
    SA -->|Sucesso| OK["POST LeadFlow /api/auto/confirmar (id_externo = key.id)"]
    ST -->|Sucesso| OK
    SA -->|Erro| ERR["Erro foi antes de sair?"]
    ST -->|Erro| ERR
    ERR --> Q5{"Devolver para a fila? (antes_de_sair)"}
    Q5 -->|Sim| F2["POST LeadFlow /api/auto/falhou (erro_envio)"]
    Q5 -->|Não| END3["Não chama falhou -> vira 'incerto' após 10 min"]
```

### Regras Invioláveis de `n8n/disparo.json`
1. **`retryOnFail: false` obrigatório nos nós de envio** (`Enviar mensagem` e `Enviar áudio de voz`, além de `Preparar áudio` e `Pedir lead ao LeadFlow`):
   - Retentar um envio que deu timeout pode mandar **duas vezes** a mesma mensagem ao cliente.
   - `tests/test_arquitetura.py` e `tests/test_automacao.py` validam que `retryOnFail` permanece `False`.
2. **Proteção contra Retry manual no editor do n8n:**
   - O nó `Marcar hora da reserva` salva `reservado_em = Date.now()`.
   - O nó `Reserva ainda vale?` bloqueia qualquer envio se `Date.now() - reservado_em >= 120000` (2 minutos).
   - No backend, `/api/auto/preparar-audio` também rejeita reservas com mais de 2 minutos.
3. **Classificação conservadora de erro (`Erro foi antes de sair?`):**
   - Só devolve o item à fila (`/api/auto/falhou` com `motivo: 'erro_envio'`) quando há certeza de que a Evolution recusou **antes** de transmitir: HTTP `400`, `401`, `403`, ou HTTP `500` contendo `"Connection Closed"`.
   - Erro na conferência do número (`Número tem WhatsApp?`) também devolve o item: nada foi enviado até ali.
   - Para timeout (`90000ms`), queda de rede ou qualquer outro erro: o fluxo **não** devolve o lead para a fila. Após 10 minutos, o LeadFlow marca o item como `incerto` ("Não sei se saiu") para conferência manual no celular do chip.
4. **Contrato de envio de áudio PTT:**
   - `/api/auto/preparar-audio` devolve `{ "audio": "<base64>" }`.
   - Evolution recebe `{ number, audio, delay: 2000, encoding: true }` em `/message/sendWhatsAppAudio/{instancia}`.

---

## 3. Fluxo 2 — `n8n/respostas.json` ("LeadFlow · Respostas")

Webhook `POST /webhook/leadflow-respostas` configurado na Evolution para o evento `MESSAGES_UPSERT`.

1. **Filtro (`É mensagem de conversa?`):** aceita apenas `event == 'messages.upsert'` (ou ausente), não-grupo (`!endsWith('@g.us')`) e não-status (`!== 'status@broadcast'`). Caso contrário responde `200 { ok: true, ignorado: true }`.
2. **Extração (`Extrair dados`):**
   - `telefone`: usa o JID de telefone (`@s.whatsapp.net` ou `@c.us`) entre `key.remoteJidAlt` e `key.remoteJid`. Ignora identificadores `@lid` sem JID de telefone associado.
   - `texto`: lê `conversation`, `extendedTextMessage.text`, legendas de mídia ou resposta de botão/lista.
   - `tipo`: identifica áudio, imagem, vídeo, documento, figurinha ou texto. Uma mídia sem legenda conta como resposta e aparece como rótulo no histórico.
   - `id_externo`: `key.id`.
   - `propria`: `key.fromMe === true`, mensagem que saiu do próprio chip. O LeadFlow separa o que o usuário digitou do eco dos envios automáticos.
3. **Validação:** exige telefone com pelo menos 10 dígitos e texto preenchido ou mídia reconhecida.
4. **Envio ao LeadFlow (`Avisar resposta ao LeadFlow`):**
   - Chama `POST /api/auto/resposta` com `X-LeadFlow-Token`.
   - **Por que `retryOnFail: true` (3 tentativas, 5s) é seguro aqui:** `/api/auto/resposta` é 100% idempotente por `id_externo` (`idx_mensagens_id_externo`). Em caso de falha persistente, responde `502` à Evolution (`saveDataErrorExecution: "all"`).

---

## 4. Normalização do 9º Dígito em JIDs Brasileiros (`respostas.py`)

O WhatsApp/Baileys às vezes entrega JIDs brasileiros **sem o 9º dígito** (`55 + DDD + 8 dígitos`, inclusive nas faixas `91xxx–95xxx`), enquanto o LeadFlow salva celulares com 13 dígitos (`55 + DDD + 9xxxxxxxx`).

`_candidatos_telefone(telefone, normalizar)` gera até duas variações candidatas:
1. O número normalizado diretamente via `classificacao.whatsapp`.
2. Se tiver 12 dígitos começando com `55` (ou 10 dígitos sem `55`) e o 1º dígito local não for `0`, injeta `"9"` após o DDD (`digitos[:4] + "9" + digitos[4:]`).

A consulta em `leads` busca `WHERE destinatario IN (...)`, priorizando leads já abordados (`status <> 'novo'`) e mais recentes.
