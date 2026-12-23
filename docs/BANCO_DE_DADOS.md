# Banco de Dados (SQLite v12)

O LeadFlow armazena todo o estado persistente em um único arquivo SQLite local (`dados/leads.db`, ignorado no Git). Áudios ficam em `dados/audios/` e backups em `dados/backups/`. Na inicialização, `db.mover_dados_da_raiz()` move `leads.db` (com `-wal`/`-shm`), `audios/` e `backups/` da raiz antiga para `dados/`, sem sobrescrever nada que já exista lá.

---

## 1. Configuração de Conexão e Backups (`leadflow/db.py`)

Toda conexão criada por `db.conectar()` aplica nesta ordem:
1. `PRAGMA busy_timeout=5000` (espera até 5s em disputa entre threads HTTP, busca em background e n8n).
2. Se `leads.db` já existe e `PRAGMA user_version < migracoes.VERSAO_BANCO`, chama `backup_antes_de_migrar(con)` criando `dados/backups/leads.db.antes-v{VERSAO}` via `con.backup()` + `PRAGMA journal_mode=DELETE` (arquivo único sem `-wal`/`-shm`, publicado atomicamente com `os.link`).
3. Aplica `ESQUEMA_BASE` (`CREATE TABLE IF NOT EXISTS` para `leads`, `buscas`, `uso`, `mensagens`).
4. Ativa `PRAGMA journal_mode=WAL` e `PRAGMA foreign_keys=ON`.
5. Executa `migracoes.migrar(con, normalizar=classificacao.whatsapp)`.

Na inicialização (`leadflow/servidor.py`), `db.fazer_backup(manter=7)` cria `dados/backups/leads.db.AAAA-MM-DD` e mantém as sete cópias diárias mais recentes. A cópia inclui os dados confirmados no WAL, é feita em um diretório temporário dentro de `backups/` e recebe o nome definitivo em uma operação atômica depois de fechada e verificada. O backup do dia é reaproveitado quando contém as tabelas base e passa no `PRAGMA quick_check` como arquivo independente. Arquivos vazios ou incompletos são substituídos por uma cópia válida. Em caso de falha na cópia ou publicação, o diretório temporário é removido e a próxima inicialização pode tentar novamente.

---

## 2. Diagrama Entidade-Relacionamento (v12)

```mermaid
erDiagram
    leads ||--o{ mensagens : "place_id"
    leads ||--o{ fila : "place_id"
    leads ||--o| vendas : "place_id (UNIQUE)"
    destinatarios ||--o{ leads : "destinatario = telefone"
    modelos ||--o{ campanhas : "modelo_id"
    modelos ||--o{ fila : "modelo_id (followup)"
    audios ||--o{ campanhas : "audio_id"
    audios ||--o{ fila : "audio_id"
    campanhas ||--o{ fila : "campanha_id (NULL em followup)"

    leads {
        TEXT place_id PK
        TEXT nome
        TEXT segmento
        TEXT cidade
        TEXT uf
        TEXT telefone
        TEXT destinatario "55+DDD+9xxxxxxxx ou ''"
        TEXT site_atual
        TEXT tipo "sem_site | so_rede_social | site_ruim"
        TEXT site_decisao "'' | mandar | nao_mandar"
        REAL nota
        INTEGER avaliacoes
        TEXT status "7 valores em config.STATUS"
        TEXT ultimo_contato
        TEXT proximo_contato
        TEXT problemas
        TEXT observacao
        TEXT exemplo "JSON gerado pela IA"
    }
    destinatarios {
        TEXT telefone PK
        TEXT contato "desconhecida | concedida | negada"
        TEXT audio "nao_pedido | pedido | aceito | recusado"
        TEXT primeira_abordagem_em
        TEXT ultimo_envio_em
    }
    modelos {
        INTEGER id PK
        TEXT nome
        TEXT etapa "abordagem | pedido_audio | pos_audio | retorno | outra"
        TEXT texto
        INTEGER dias_retorno "1..365 ou NULL"
        TEXT contexto_retorno "abordagem | audio | previa | proposta | NULL"
        INTEGER dias_situacao "1..365 ou NULL (= 3); só com contexto_retorno"
        INTEGER arquivado
    }
    audios {
        INTEGER id PK
        TEXT nome
        TEXT arquivo UK
        TEXT formato "ogg | opus | mp3 | m4a | wav"
        INTEGER bytes
        TEXT sha256
        INTEGER arquivado
    }
    campanhas {
        INTEGER id PK
        TEXT nome
        INTEGER modelo_id FK
        INTEGER audio_id FK
        TEXT filtros "JSON"
        INTEGER limite_diario
        TEXT estado "ativa | pausada | encerrada"
        TEXT modo "manual | automatico"
        TEXT pausa_motivo
    }
    fila {
        INTEGER id PK
        INTEGER campanha_id FK "NULL em followup"
        TEXT place_id FK
        TEXT destinatario
        INTEGER ordem
        TEXT estado "pendente | aberto | enviado | pulado | bloqueado | incerto"
        TEXT motivo
        TEXT chave
        INTEGER automatico "0 ou 1"
        TEXT tipo "abordagem | followup | audio"
        INTEGER modelo_id FK
        INTEGER dias_retorno
        INTEGER audio_id FK
        INTEGER audio_preparado "0 ou 1"
        INTEGER rascunho_id FK "UK parcial, só em resposta da IA aprovada"
    }
    rascunhos {
        INTEGER id PK
        TEXT place_id FK
        TEXT destinatario
        INTEGER mensagem_id FK "UK, mensagem do cliente que gerou o rascunho"
        TEXT situacao
        TEXT texto "NULL quando só chama o usuário"
        TEXT resumo
        TEXT estado "aguardando | aprovado | vencido | chamou"
        INTEGER telegram_id
        INTEGER falha_avisada "0 ou 1"
        TEXT criado_em
        TEXT decidido_em
    }
    mensagens {
        INTEGER id PK
        TEXT place_id
        TEXT quando
        TEXT autor "eu | cliente"
        TEXT texto
        TEXT origem "legado | assistente | prospeccao | automatico | evolution | cliente"
        TEXT situacao "nao_confirmada | enviada | recebida | desfeita"
        TEXT canal "whatsapp_manual | evolution"
        TEXT tipo "texto | audio"
        TEXT chave UK "parcial WHERE chave IS NOT NULL"
        TEXT id_externo UK "parcial WHERE id_externo IS NOT NULL"
        INTEGER campanha_id
        INTEGER modelo_id
        INTEGER audio_id
        INTEGER dias_retorno
        TEXT etapa
    }
    vendas {
        INTEGER id PK
        TEXT place_id UK
        INTEGER valor_site "centavos > 0"
        INTEGER mensalidade "centavos >= 0"
        TEXT vendido_em "AAAA-MM-DD"
        TEXT mensalidade_fim "AAAA-MM-DD ou ''"
    }
```

Tabelas auxiliares (sem FK):
- `buscas(segmento, cidade, uf, quando, qtd)` — PK composta `(segmento, cidade, uf)`: evita gastar consultas duplicadas no Google Places.
- `uso(mes, requisicoes)` — PK `mes` (`AAAA-MM`): controla `LIMITE_MENSAL` (900).
- `eventos(id, quando, place_id, destinatario, campanha_id, tipo, detalhe)` — trilha de auditoria (`abordado`, `retorno`, `pos_audio`, `respondeu`, `descadastro`, `audio_aceito`, `status`, `pulado`, `falha_envio`, `envio_desfeito`). Índice `idx_eventos_tipo_quando(tipo, quando)`.
- `config(chave, valor)` — chave-valor JSON para configurações (`CONFIG_PADRAO`) e estado interno da automação (`conexao_estado`, `conexao_em`, `proximo_envio_em`, `falhas_seguidas`, `auto_followup_pausa`).

---

## 3. Índices Únicos Críticos (Invariantes de Integridade)

| Índice | Definição | Garantia |
| --- | --- | --- |
| `idx_mensagens_chave` | `UNIQUE ON mensagens(chave) WHERE chave IS NOT NULL` | Impede gravar duas vezes o mesmo envio confirmado (idempotência de `/enviado`, `/confirmar` e `/api/auto/confirmar`). |
| `idx_mensagens_id_externo` | `UNIQUE ON mensagens(id_externo) WHERE id_externo IS NOT NULL` | Impede duplicar webhook `MESSAGES_UPSERT` da Evolution ou vincular o mesmo ID externo a dois envios. |
| `idx_fila_campanha_dest` | `UNIQUE ON fila(campanha_id, destinatario, tipo) WHERE campanha_id IS NOT NULL` | Garante no máximo 1 item de `abordagem` e 1 item de `audio` por telefone dentro da mesma campanha, permitindo `campanha_id IS NULL` para múltiplos follow-ups. |
| `idx_fila_campanha_estado` | `ON fila(campanha_id, estado, ordem)` | Acelera seleção do próximo item pendente ou aberto na fila. |
| `audios.arquivo` | `UNIQUE` | Um arquivo físico na pasta `dados/audios/` não pode ser cadastrado duas vezes. |
| `vendas.place_id` | `UNIQUE` | Cada lead tem no máximo um registro de venda editável. |

---

A partir da v8, os novos registros em `mensagens` guardam o número no momento da conversa.
`contexto_followup` identifica o envio que abre a situação de follow-up, `proximo_contato_anterior`
permite restaurar a data ao desfazer uma marcação e `followup_encerrado` registra que a conversa
avançou enquanto a confirmação automática estava em trânsito. Em `fila`, `followup_origem_id`
vincula a reserva ao envio que a originou, `followup_liberado` controla a autorização única
antes do disparo e `conversa_ate_id` registra o histórico conhecido ao reservar abordagem ou áudio.

A partir da v9, uma situação pode ter vários follow-ups: `modelos.dias_situacao` guarda em quantos dias
depois do envio de origem cada modelo sai (NULL vale 3) e a reserva grava esse passo em `fila.dias_retorno`.
O índice único `idx_fila_followup_origem_passo (followup_origem_id, dias_retorno)` impede reservar o mesmo
passo duas vezes; o maior passo com `estado='enviado'` diz em que ponto da sequência a situação está.

## 4. Histórico de Migrações (`leadflow/migracoes.py`)

| Versão (`PRAGMA user_version`) | Mudanças aplicadas |
| --- | --- |
| `0` (base) | `leads`, `buscas`, `uso`, `mensagens` (colunas originais). |
| `1` | Colunas legadas em `leads` (`problemas`, `proximo_contato`, `ultimo_contato`, `exemplo`, `destinatario`), normalização de telefones e backfill de `destinatarios`; criação de `destinatarios`, `modelos`, `audios`, `campanhas`, `fila`, `eventos`, `config`; colunas de rastreio e `idx_mensagens_chave` em `mensagens`. |
| `2` | `campanhas.modo`, `campanhas.pausa_motivo`, `mensagens.id_externo` (`UNIQUE`), recriação de `fila` com estado `incerto`, `automatico` e `texto`. |
| `3` | `leads.site_decisao`; libera itens `bloqueado` com `motivo='tem_site'` de volta para `pendente` (agora passam pela revisão de site). |
| `4` | Criação da tabela `vendas` (`leadflow/vendas.py:ESQUEMA`). |
| `5` | Recriação de `fila` permitindo `campanha_id NULL`, adicionando `tipo IN ('abordagem','followup')` e `modelo_id`, e trocando constraint para índice único parcial `WHERE campanha_id IS NOT NULL`. |
| `6` | `dias_retorno` em `modelos`, `fila` e `mensagens` (follow-up por marcos de dias). |
| `7` | Recriação de `fila` adicionando `tipo='audio'`, `audio_id`, `audio_preparado` e atualizando `idx_fila_campanha_dest` para `(campanha_id, destinatario, tipo)`; adiciona `mensagens.etapa`. |
| `8` | Modelos por situação, referência do envio de origem e checagem de follow-up antes do disparo. Registros antigos conservam a cadência anterior. |
| `9` | `modelos.dias_situacao` (vários follow-ups por situação); reservas por situação já existentes recebem o passo 3; `idx_fila_followup_origem` vira `idx_fila_followup_origem_passo (followup_origem_id, dias_retorno)`. |
| `10` | Tabela `rascunhos` (respostas sugeridas pela IA) e `fila.rascunho_id` com índice único parcial `idx_fila_rascunho`: cada rascunho aprovado gera no máximo um envio. |
| `11` | Só dados: preenche `leads.destinatario` dos leads com telefone fixo e cria o `destinatarios` correspondente, mantendo bloqueado quem já foi abordado. |
| `12` | `leads.site_mensagem` (primeira mensagem que fala do site do lead) e `leads.site_conferido_em` (último teste do site fora do ar). |

---

## 5. Como Adicionar uma Nova Migração (v13+) com Segurança

1. **Nunca edite `ESQUEMA_V1`..`ESQUEMA_V10`, `_migrar_v11`** nem funções de migrações já publicadas.
2. Crie `ESQUEMA_V13 = """..."""` em `leadflow/migracoes.py` e incremente `VERSAO_BANCO = 13`.
3. Em `migrar()`, adicione um bloco idêntico aos existentes:
   ```python
   if versao < 13 <= VERSAO_BANCO:
       with con:
           con.execute("BEGIN IMMEDIATE")
           if con.execute("PRAGMA user_version").fetchone()[0] < 13:
               _aplicar_esquema(con, ESQUEMA_V13)
               con.execute("PRAGMA user_version=13")
   ```
4. **Atenção:** `_aplicar_esquema()` divide por `;` e executa instrução a instrução dentro da transação `BEGIN IMMEDIATE` (porque `con.executescript()` faria `COMMIT` implícito antes de rodar). Nunca coloque `;` dentro de literais SQL em `ESQUEMA_V*`.
5. Sempre adicione teste em `tests/test_prospeccao.py` (ou teste do domínio) migrando a partir de um banco da versão anterior e verificando preservação de dados.
