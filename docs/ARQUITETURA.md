# Arquitetura do LeadFlow

Este documento descreve a organização de pastas, o grafo acíclico de dependências entre pacotes Python, a separação entre as duas portas HTTP e onde adicionar novo código sem degradar a arquitetura.

---

## 1. Visão Geral do Sistema

O LeadFlow roda localmente no PC do usuário via `python app.py`, usando **apenas biblioteca padrão do Python**, **SQLite local (`dados/leads.db`)** e **SPA HTML/CSS/JS puro** sem etapa de build. Quando `LEADFLOW_TOKEN` (>= 32 caracteres) está definido no ambiente, o mesmo processo sobe uma segunda porta HTTP (`127.0.0.1:8001`) dedicada exclusivamente aos workflows do n8n.

```mermaid
flowchart LR
    Browser["Navegador local (127.0.0.1:8000)"] -->|"GET / , /static/* , /api/* , POST /api/*"| Painel["leadflow.http.painel (Handler)"]
    N8N["n8n Docker (host.docker.internal:8001)"] -->|"POST /api/auto/* + X-LeadFlow-Token"| AutoAPI["leadflow.http.automacao_api (HandlerAuto)"]
    Evolution["Evolution API (WhatsApp Baileys)"] <-->|"Envio e webhook MESSAGES_UPSERT"| N8N

    Painel --> Leads["leadflow.leads"]
    Painel --> IA["leadflow.ia"]
    Painel --> Prosp["leadflow.prospeccao"]
    Painel --> Auto["leadflow.automacao"]
    Painel --> Vendas["leadflow.vendas"]

    AutoAPI --> Auto
    Auto --> Prosp
    Leads --> Prosp
    Leads --> Vendas
    Leads --> DB["leadflow.db + migracoes"]
    Prosp --> DB
    Auto --> DB
    DB --> SQLite[("leads.db (SQLite WAL v12)")]
```

---

## 2. Estrutura de Pastas

```text
LeadFlow/
├── app.py                        # Entrypoint fino (chama leadflow.servidor.main)
├── index.html                    # Shell HTML da SPA + diálogos + ordem de <script>
├── docker-compose.yml            # Stack opcional: Postgres, Redis, Evolution API e n8n
├── .env.example                  # Modelo de variáveis do Docker / automação
├── dados/                        # LOCAL, fora do Git: leads.db, audios/, backups/ (config.DADOS)
├── AGENTS.md                     # Fonte única de verdade para agentes de IA
├── CLAUDE.md                     # Ponteiro fino -> AGENTS.md
├── .github/copilot-instructions.md  # Ponteiro fino -> AGENTS.md
├── .cursor/rules/leadflow.mdc    # Ponteiro fino -> AGENTS.md
├── docs/                         # Documentação modular por domínio
│   ├── ARQUITETURA.md
│   ├── BANCO_DE_DADOS.md
│   ├── API_E_CONTRATOS.md
│   ├── REGRAS_DE_NEGOCIO.md
│   ├── INTEGRACAO_N8N_EVOLUTION.md
│   ├── FRONTEND.md
│   └── TESTES_E_CONVENCOES.md
├── leadflow/                     # Pacote principal do backend (stdlib only)
│   ├── config.py                 # Constantes globais, caminhos (PASTA, DADOS, DB), status, domínios e chave()
│   ├── relogio.py                # Hook único de relógio: agora()
│   ├── db.py                     # Conexão WAL, ESQUEMA_BASE, backups, uso_mes(), mover_dados_da_raiz()
│   ├── migracoes.py              # VERSAO_BANCO = 9, ESQUEMA_V1..V9, migrar()
│   ├── vendas.py                 # Schema, validação e resumo de vendas (centavos)
│   ├── servidor.py               # main(): backup, porta 8000 e porta 8001
│   ├── leads/
│   │   ├── classificacao.py      # classificar(), checar_site(), whatsapp(), extrair_leads()
│   │   ├── busca.py              # Google Places API, cidades IBGE, thread executar_busca()
│   │   ├── repositorio.py        # filtrar_leads(), resumo(), atualizar_lead(), mensagens
│   │   ├── hoje.py               # painel_hoje() (central de ação diária)
│   │   └── exemplo.py            # pagina_exemplo() (demo HTML grátis do lead)
│   ├── ia/
│   │   ├── prompts.py            # Roteiro de vendas e montar_prompt()
│   │   └── cliente.py            # perguntar_ia() (River API), separar_versoes(), textos_exemplo()
│   ├── prospeccao/
│   │   ├── erros.py              # Exceções de domínio (ConflitoProspeccao, etc.)
│   │   ├── config.py             # CONFIG_PADRAO, ler/salvar_config, atende_minimo, eventos
│   │   ├── modelos.py            # Biblioteca de modelos, variáveis, variações e follow-up por situação ou dia
│   │   ├── audios.py             # Upload seguro, magic bytes, SHA-256 e leitura PTT
│   │   ├── fila.py               # Prioridade, confirmar/desfazer envio, máquina da fila manual
│   │   └── campanhas.py          # CRUD de campanhas, prévia, revisão de sites
│   ├── automacao/
│   │   ├── estado.py             # Estado do chip, janelas, incertos, pausas automáticas
│   │   ├── respostas.py          # Webhook de resposta, descadastro, JID BR e enfileiramento PTT
│   │   ├── conversa.py           # IA que continua a conversa: regras, rascunhos e reserva da resposta aprovada
│   │   ├── followup.py           # Quem recebe follow-up, quando e por quê: reserva, revalidação e previsão da tela
│   │   ├── plano.py              # O que o disparo vai fazer em seguida, para a tela Início (só leitura)
│   │   └── disparo.py            # reservar(), preparar_audio(), confirmar(), falhou(), resolver_incerto()
│   └── http/
│       ├── base.py               # ESTATICOS allowlist, LIMITE_JSON, ErroHTTP, BaseHandler
│       ├── rotas_leads.py        # Rotas /api/leads, /api/buscar, /api/hoje, /api/vendas, /api/ia, /exemplo
│       ├── rotas_prospeccao.py   # Rotas /api/config, /api/automacao, /api/modelos, /api/audios, /api/campanhas, /api/fila
│       ├── painel.py             # Handler da porta 8000 (orquestra SPA + rotas)
│       ├── telegram.py           # Aprovação das respostas da IA por long polling (sem porta aberta)
│       └── automacao_api.py      # HandlerAuto da porta 8001 + iniciar_servidor_auto()
├── n8n/
│   ├── disparo.json              # Workflow agendado (1 min): conexão -> reserva -> envio -> confirmação
│   └── respostas.json            # Workflow webhook: MESSAGES_UPSERT -> /api/auto/resposta
├── static/
│   ├── css/{base,prospeccao}.css
│   └── js/
│       ├── {core,leads,detalhe,ia,hoje,vendas,init}.js
│       └── prospeccao/{api,templates,biblioteca,campanhas,rapida,config}.js
└── tests/
    ├── test_app.py               # Leads, classificação, IA, Hoje e HTTP 8000/8001
    ├── test_prospeccao.py        # Migrações, config, modelos, campanhas, fila manual, HTTP
    ├── test_automacao.py         # Disparo automático, áudio PTT, follow-up, pausas, respostas
    ├── test_vendas.py            # Centavos, mensalidades, migração v4, HTTP de vendas
    └── test_arquitetura.py       # Guardrails automáticos (stdlib, allowlist, docs, n8n)
```

---

## 3. Direção de Dependências (Grafo Acíclico)

As camadas internas **nunca** importam camadas superiores:

```mermaid
flowchart TD
    Base["config.py | relogio.py | vendas.py"]
    Mig["migracoes.py"] --> Base
    DB["db.py"] --> Mig
    DB --> Classif["leads/classificacao.py"]
    Classif --> Base

    Prosp["leadflow/prospeccao/*"] --> Base
    Auto["leadflow/automacao/*"] --> Prosp
    Auto --> Base

    Leads["leadflow/leads/{busca,repositorio,hoje,exemplo}"] --> Classif
    Leads --> Prosp
    Leads --> Auto
    Leads --> DB

    IA["leadflow/ia/*"] --> Base

    HTTP["leadflow/http/*"] --> Leads
    HTTP --> IA
    HTTP --> Prosp
    HTTP --> Auto
    HTTP --> DB

    Srv["leadflow/servidor.py"] --> HTTP
    Srv --> DB
    App["app.py"] --> Srv
```

Regras de acoplamento:
- `leadflow/http/*` trata exclusivamente transporte HTTP (parse, validação de formato, status codes, serialização JSON/CSV/HTML) e delega toda regra de negócio aos pacotes de domínio.
- `leadflow/prospeccao/*` e `leadflow/automacao/*` recebem `con: sqlite3.Connection` como primeiro argumento — **não** abrem conexões próprias, o que facilita transações atômicas e testes isolados.
- `leadflow/prospeccao/__init__.py` e `leadflow/automacao/__init__.py` reexportam a API pública dos subpacotes (fachada estável para callers e testes).

---

## 4. Separação das Portas HTTP (8000 vs 8001)

| Aspecto | Porta `8000` (`Handler`) | Porta `8001` (`HandlerAuto`) |
| --- | --- | --- |
| Bind padrão | `127.0.0.1:8000` (`config.PORTA`) | `127.0.0.1:8001` (`LEADFLOW_AUTO_HOST` / `LEADFLOW_AUTO_PORTA`) |
| Quando liga | Sempre ao rodar `python app.py` | Somente se `LEADFLOW_TOKEN` existir com >= 32 caracteres |
| Autenticação | `Host` e `Origin` em `{127.0.0.1:<porta>, localhost:<porta>}` | Header único `X-LeadFlow-Token` via `hmac.compare_digest` |
| Métodos aceitos | `GET` e `POST` | Apenas `POST` (outros retornam `404 nao_encontrado`) |
| Superfície | SPA (`/`), `/static/*` (allowlist), `/exemplo/<id>`, `/api/*` | Somente as 6 rotas `/api/auto/*` |

Essa separação impede que qualquer página maliciosa aberta no navegador do usuário acione rotas de disparo automático, e impede que um token vazado do n8n acesse o painel ou dados fora do contrato de automação.

Ambas as portas usam `leadflow.http.base.ServidorLocal`, que no Windows desabilita `SO_REUSEADDR` e ativa `SO_EXCLUSIVEADDRUSE` para impedir duas instâncias simultâneas de `python app.py` disputando silenciosamente a mesma porta (exibindo erro claro se a porta já estiver em uso).

---

## 5. Onde Colocar Novo Código

| Tipo de mudança | Destino correto |
| --- | --- |
| Nova constante global, status ou domínio de rede/plataforma | `leadflow/config.py` |
| Nova tabela ou coluna no SQLite | Nova versão `ESQUEMA_V10+` em `leadflow/migracoes.py` + incrementar `VERSAO_BANCO` |
| Regra de classificação de site, busca Google Maps ou painel Hoje | `leadflow/leads/` |
| Novo prompt ou ajuste na API River | `leadflow/ia/prompts.py` ou `leadflow/ia/cliente.py` |
| Regra de modelo, áudio, campanha ou fila manual | `leadflow/prospeccao/` |
| Regra de reserva automática, janela, pausa ou webhook de resposta | `leadflow/automacao/` |
| Cálculo financeiro de venda/mensalidade | `leadflow/vendas.py` |
| Nova rota HTTP do painel | `leadflow/http/rotas_leads.py` ou `leadflow/http/rotas_prospeccao.py` |
| Novo arquivo estático CSS/JS | `static/css/` ou `static/js/` + registrar em `leadflow/http/base.py` (`ESTATICOS`) + tag em `index.html` |
