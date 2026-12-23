# Testes, Guardrails e Convenções de Código

---

## 1. Como Rodar os Testes

O projeto usa apenas `unittest` da biblioteca padrão do Python:

```powershell
# Suíte completa (recomendado antes de finalizar qualquer tarefa)
python -m unittest discover -v

# Arquivo específico
python -m unittest tests/test_automacao.py -v
python -m unittest tests/test_arquitetura.py -v

# Sintaxe dos 13 módulos JS do frontend (opcional, requer Node)
Get-ChildItem static\js -Recurse -Filter *.js | ForEach-Object { node --check $_.FullName }
```

### Mapa da Suíte (`tests/`)
- `tests/test_app.py`: classificação de sites, normalização WhatsApp, busca Google Maps (mockada), IA/prompts, painel Hoje, follow-up/prioridade e integração HTTP das portas `8000` e `8001`.
- `tests/test_prospeccao.py`: migrações v1..v11, backup pré-migração, config, biblioteca de modelos, campanhas, revisão de sites, fila manual, desfazer envio e rotas HTTP.
- `tests/test_automacao.py`: reserva automática, prioridades (`audio > abordagem > followup`), janelas, limites, pausas por desconexão/erros/descadastros, fluxo PTT com SHA-256, follow-up por situação e por marcos, proteção contra confirmação tardia e `sem interesse` (30d), e validação do `n8n/disparo.json`.
- `tests/test_conversa.py`: IA que continua a conversa: regras fixas, aprovação pelo Telegram (mockado), envio único, conversa que andou e migração v10.
- `tests/test_previa.py`: link da prévia do site e variável `{previa}`.
- `tests/test_vendas.py`: validação em centavos, contagem de meses de mensalidade, encerramento, migração v4 e rotas HTTP de vendas.
- `tests/test_arquitetura.py`: guardrails automáticos que impedem deriva arquitetural:
  - zero imports externos em `app.py` e `leadflow/` (apenas `sys.stdlib_module_names` + `leadflow`);
  - `app.py` permanece entrypoint fino (< 50 linhas);
  - sincronismo 100% entre `ESTATICOS`, `static/` em disco e `<link>`/`<script>` de `index.html`;
  - integridade da documentação (`AGENTS.md`, ponteiros multi-IA e links `docs/*.md`);
  - `n8n/disparo.json` mantém `retryOnFail == False` nos nós de envio.

---

## 2. Regra de Ouro para Monkeypatch e Isolamento

Os testes **nunca** podem tocar no `dados/leads.db` real nem na pasta `dados/audios/` real. Eles redirecionam estado usando `unittest.mock.patch` / `patch.object`.

Para que `patch.object` funcione em qualquer lugar do código, **sempre acesse hooks configuráveis pelo módulo** — nunca por import direto do valor:

| Correto (permite `patch.object`) | Errado (quebra testes) |
| --- | --- |
| `from leadflow import config` → `config.DB`, `config.PASTA`, `config.LIMITE_MENSAL`, `config.chave(...)` | `from leadflow.config import DB, chave` |
| `from leadflow import relogio` → `relogio.agora()` | `from leadflow.relogio import agora` |
| `from leadflow import migracoes` → `migracoes.VERSAO_BANCO`, `migracoes.migrar(...)` | `from leadflow.migracoes import VERSAO_BANCO` |
| `from leadflow.prospeccao import audios` → `audios.PASTA_AUDIOS`, `audios.LIMITE_AUDIO` | `from leadflow.prospeccao.audios import PASTA_AUDIOS` |
| `from leadflow.prospeccao import config as cfg_prosp` → `cfg_prosp.ler_config`, `cfg_prosp.registrar_evento` | `from leadflow.prospeccao.config import ler_config` |
| `from leadflow.leads import classificacao, busca` → `classificacao.whatsapp`, `busca.chamar_google` | `from leadflow.leads.busca import chamar_google` |
| `from leadflow.ia import cliente as ia_cliente` → `ia_cliente.IA_URL`, `ia_cliente.perguntar_ia` | `from leadflow.ia.cliente import IA_URL` |

### Alvos de Patch Mais Comuns nos Testes
- Banco temporário: `mock.patch.object(config, "DB", Path(tmp) / "leads.db")`
- Relógio determinístico: `mock.patch.object(relogio, "agora", return_value=datetime(...))`
- Pasta de áudios temporária: `mock.patch.object(audios, "PASTA_AUDIOS", Path(tmp) / "audios")`
- Chaves de API sem ler o ambiente/registro do Windows: `mock.patch.object(config, "chave", side_effect=...)`

---

## 3. Convenções de Código

- **Idioma:** identificadores de domínio, rotas, erros, comentários e documentação em **Português (BR)** (seguindo o padrão existente do repositório).
- **Transações SQLite:** qualquer escrita multi-etapa ou leitura seguida de escrita usa `with con:` + `con.execute("BEGIN IMMEDIATE")` (ou respeita transação já aberta com `nullcontext() if con.in_transaction else con`).
- **SQL seguro:** sempre use placeholders `?`. Quando nomes de colunas/tabelas forem interpolados (ex.: `repositorio.filtrar_leads`, `vendas.gravar`), eles **devem** vir de tuplas/dicionários constantes fixos no código, nunca de entrada do usuário.
- **Validação estrita de tipos:** em Python `isinstance(True, int)` é `True`! Por isso validações de inteiros e booleanos usam `type(valor) is int` e `type(valor) is bool` (não `isinstance`).
- **Sem acoplamento circular:** siga o grafo acíclico descrito em [ARQUITETURA.md](ARQUITETURA.md).
- **Documentos vivos:** alterou tabela, rota, regra de negócio ou arquivo estático? Atualize o `docs/*.md` correspondente na mesma entrega.
