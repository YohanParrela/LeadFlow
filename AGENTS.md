# AGENTS.md — LeadFlow (Fonte Única de Verdade para IAs)

> Leia este arquivo inteiro antes de editar qualquer código. Ponteiros em `CLAUDE.md`, `.github/copilot-instructions.md` e `.cursor/rules/leadflow.mdc` apenas redirecionam para cá — **nunca duplique regras nesses arquivos**.

## 1. O que é o LeadFlow

Ferramenta local (rodando no PC do usuário) para prospectar empresas no Google Maps sem site, só com rede social ou com site ruim, organizar abordagem manual e disparo automático via WhatsApp (Evolution API + n8n), acompanhar follow-ups, gerar textos com IA (API River) e registrar vendas/mensalidades.

- **Backend:** Python 3.10+ (**100% biblioteca padrão**, zero pacotes pip). Entrada única: `python app.py`.
- **Banco de dados:** SQLite local (`dados/leads.db`, versão `PRAGMA user_version = 12`, WAL, `foreign_keys = ON`).
- **Frontend:** SPA em HTML/CSS/JS puros (`index.html`, `static/css/*`, `static/js/*`), **sem build step / bundler / framework**.
- **Automação opcional:** Docker (`docker-compose.yml`) com Evolution API + n8n (`n8n/disparo.json`, `n8n/respostas.json`) chamando o LeadFlow na porta `8001`.

---

## 2. Regras Invioláveis (NUNCA quebre)

1. **Zero dependências Python externas:** `app.py` e todo `leadflow/` usam apenas a stdlib. Não adicione `requirements.txt`, `requests`, `flask`, `fastapi` etc.
2. **Entrada simples e compatível:** `python app.py` deve continuar subindo o servidor local em `127.0.0.1:8000` (e `8001` se `LEADFLOW_TOKEN` tiver >= 32 chars). `app.py` é apenas o entrypoint fino.
3. **Frontend sem build e allowlist obrigatória:** todo arquivo em `static/` servido ao navegador precisa estar listado em `leadflow.http.base.ESTATICOS` e respeitar a ordem determinística de `<script>` em `index.html`.
4. **Compatibilidade total com `leads.db` (v12):** nunca edite migrações já aplicadas (`v1..v12`). Toda mudança de schema exige nova versão `v13+` em `leadflow/migracoes.py`, preservando `backup_antes_de_migrar()` e transações `BEGIN IMMEDIATE`.
5. **Segregação rígida entre porta 8000 e porta 8001:**
   - Porta `8000` (`Handler`): só aceita `Host` e `Origin` locais (`127.0.0.1:<porta>` / `localhost:<porta>`). **Nunca** expõe rotas `/api/auto/*`.
   - Porta `8001` (`HandlerAuto`): só aceita `POST` nas 6 rotas de `HandlerAuto.ROTAS` com `X-LeadFlow-Token` validado por `hmac.compare_digest`.
6. **Abrir WhatsApp ou copiar texto NUNCA conta como envio:** apenas confirmação explícita (`confirmar_envio`, `confirmar_item`, `/api/auto/confirmar`) grava `situacao='enviada'`, marca `destinatarios.primeira_abordagem_em` e avança `novo → contatado`.
7. **Anti-duplicação e segurança no disparo automático:**
   - Nunca reenvie itens `incerto` automaticamente; itens `aberto` > 10 min viram `incerto` (exceto `tipo='audio'` com `audio_preparado=0`, que volta a `pendente`).
   - `desfazer_envio` **nunca** desfaz envios `canal='evolution'`.
   - `n8n/disparo.json` deve manter `retryOnFail: false` em `Enviar mensagem` e `Enviar áudio de voz`.
   - Prioridade de reserva: `audio` (não consome limite diário de abordagens frias) → `abordagem` (rodízio por menor uso diário) → `followup` (respeita `auto_followup_sem_interesse_min_dias = 30` e `proximo_contato=''`).
   - Áudio PTT exige validação de cabeçalho + integridade SHA-256/bytes antes de enviar (`preparar-audio` dentro de 2 min da reserva); divergência pausa a campanha com `pausa_motivo='arquivo_audio'`.
8. **Dinheiro sempre em centavos inteiros:** em `leadflow/vendas.py` e `vendas`, `valor_site > 0` e `mensalidade >= 0` são `int` em centavos. Nunca use `float` para dinheiro.
9. **Monkeypatch seguro nos testes:** acesse configurações/hooks por referência ao módulo (`config.DB`, `relogio.agora()`, `audios.PASTA_AUDIOS`, `cfg_prosp.ler_config`), nunca por `from leadflow.config import DB`.
10. **Nunca toque em dados pessoais do usuário:** a pasta `dados/` (`leads.db`, `audios/`, `backups/`) e o `.env` são locais (`.gitignore`). Caminhos sempre via `config.DADOS` / `config.DB`; `db.mover_dados_da_raiz()` migra o layout antigo (dados na raiz) na inicialização. Em testes e smoke tests, use sempre diretórios temporários.

---

## 3. Roteador de Leitura (leia ANTES de mexer)

| Vai trabalhar em... | Leia primeiro |
| --- | --- |
| Visão geral, dependências entre pacotes, onde colocar novo código | [docs/ARQUITETURA.md](docs/ARQUITETURA.md) |
| Tabelas SQLite, índices únicos, migrações v1..v12, backups WAL | [docs/BANCO_DE_DADOS.md](docs/BANCO_DE_DADOS.md) |
| Rotas HTTP (8000 e 8001), payloads, auth, códigos de erro | [docs/API_E_CONTRATOS.md](docs/API_E_CONTRATOS.md) |
| Regras de negócio: fila, prioridade, áudio PTT, follow-up (quem recebe, quando e por quê), pausas, vendas, IA | [docs/REGRAS_DE_NEGOCIO.md](docs/REGRAS_DE_NEGOCIO.md) |
| Docker, Evolution API, `n8n/disparo.json`, `n8n/respostas.json`, JID BR | [docs/INTEGRACAO_N8N_EVOLUTION.md](docs/INTEGRACAO_N8N_EVOLUTION.md) |
| `index.html`, `static/css/*`, `static/js/*`, ordem de scripts, globais | [docs/FRONTEND.md](docs/FRONTEND.md) |
| Como rodar testes, mocks (`relogio`, `config.DB`), guardrails e estilo | [docs/TESTES_E_CONVENCOES.md](docs/TESTES_E_CONVENCOES.md) |

---

## 4. Mapa Compacto do Código

| Domínio | Backend (`leadflow/`) | Frontend (`static/`) | Testes (`tests/`) |
| --- | --- | --- | --- |
| Entrypoint & config | `app.py`, `leadflow/servidor.py`, `config.py`, `relogio.py` | `index.html`, `js/core.js`, `js/init.js` | `test_arquitetura.py` |
| Banco & migrações | `leadflow/db.py`, `leadflow/migracoes.py` | — | `test_prospeccao.py` |
| Leads, Busca & Hoje | `leadflow/leads/{classificacao,busca,repositorio,hoje,exemplo}.py` | `js/leads.js`, `js/detalhe.js`, `js/hoje.js`, `js/conversas.js` | `test_app.py` |
| Assistente de IA | `leadflow/ia/{prompts,cliente}.py` | `js/ia.js` | `test_app.py` |
| Prospecção manual | `leadflow/prospeccao/{erros,config,modelos,audios,fila,campanhas}.py` | `js/prospeccao/{api,templates,biblioteca,campanhas,rapida,config}.js` | `test_prospeccao.py` |
| Disparo automático & follow-up | `leadflow/automacao/{estado,respostas,disparo,followup,conversa,plano}.py` | `js/prospeccao/{campanhas,config}.js` | `test_automacao.py`, `test_conversa.py`, `test_app.py` |
| Vendas | `leadflow/vendas.py` | `js/vendas.js` | `test_vendas.py` |
| Camada HTTP | `leadflow/http/{base,rotas_leads,rotas_prospeccao,painel,automacao_api,telegram}.py` | `css/{base,prospeccao}.css` | `test_app.py`, `test_prospeccao.py` |

---

## 5. Comandos Essenciais (Windows / PowerShell)

```powershell
# Rodar o aplicativo localmente
python app.py

# Rodar toda a suíte de testes (incluindo guardrails de arquitetura)
python -m unittest discover -v

# Checar sintaxe JS de todos os módulos do frontend (se Node estiver instalado)
Get-ChildItem static\js -Recurse -Filter *.js | ForEach-Object { node --check $_.FullName }
```

---

## 6. Checklist Obrigatório Antes de Encerrar Qualquer Tarefa

- [ ] Nenhuma dependência externa adicionada ao Python ou build step adicionado ao frontend.
- [ ] Novo arquivo em `static/` foi registrado em `leadflow/http/base.py` (`ESTATICOS`) e carregado na ordem correta em `index.html`.
- [ ] Alteração de schema criou migração incremental (`VERSAO_BANCO += 1`) sem editar versões antigas.
- [ ] `python -m unittest discover -v` passou 100% (incluindo `tests/test_arquitetura.py`).
- [ ] Se a tarefa alterou rota, tabela, regra de negócio ou módulo, o `docs/*.md` correspondente (e este `AGENTS.md`, se aplicável) foi atualizado no mesmo PR/commit.
