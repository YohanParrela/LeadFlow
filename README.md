# LeadFlow

Ferramenta para quem faz sites e procura clientes. Ela busca no Google Maps empresas de qualquer cidade do Brasil que:

- **não têm site**;
- têm **só Instagram, Facebook, WhatsApp ou Linktree**;
- têm um **site ruim** (fora do ar, sem HTTPS, que não funciona no celular, desatualizado ou feito em plataforma grátis).

Essas empresas aparecem numa lista organizada por segmento e por prioridade. Na lista dá para chamar a empresa no WhatsApp com a sua mensagem da Biblioteca ou uma escrita pela IA, marcar o andamento da negociação (novo, contatado, negociando, vendido) e agendar o próximo contato.

Outras ajudas:

- **Próximo lead:** abre um lead novo por vez, do mais promissor para o menos, para você mandar a mensagem ou pular.
- **Conversa:** o que você manda pelo LeadFlow e as respostas que cola no assistente ficam guardadas em cada lead. A IA lê essa conversa para sugerir a próxima resposta.
- **Qual mensagem responde mais:** na Biblioteca, cada tipo de primeira mensagem mostra quantas empresas receberam e quantas responderam.
- **Nota acima de 4,5:** a lista, a fila e o CSV vêm só com essas empresas, com as estrelas ao lado do nome. Desmarque a opção para ver todas. A tela "Para hoje" mostra os retornos com qualquer nota.
- **Vendas:** ao marcar um lead como Vendido, o app pergunta o valor do site e a mensalidade (se tiver). O cartão **Ganho este mês** e a tela **Vendas** (botão no topo de **Conversas**) mostram quanto entrou no mês, o total e as mensalidades ativas. A mensalidade conta todo mês, a partir do mês seguinte à venda, até você clicar em **Encerrar mensalidade**.
- **Exemplo grátis:** nos detalhes do lead, abre um site de demonstração com o nome, a nota, o telefone e o mapa da empresa. Tire um print e mande. Com a IA ligada, "Textos do exemplo com IA" escreve a frase de destaque e os cartões para aquele segmento.

Tudo roda no seu computador. Os dados ficam na pasta `dados/` do projeto (banco `leads.db`, áudios e backups).

## Sobre o projeto

**Tecnologias:** Python (só a biblioteca padrão, com servidor HTTP próprio), SQLite e Google Places API. Interface em HTML, CSS e JavaScript. A automação opcional usa n8n, Evolution API e Docker.

**Testes:** testes automatizados com `unittest` (`python -m unittest discover -v`).

**Como construí:** usei inteligência artificial na implementação do código. Fiquei responsável pela definição dos requisitos, pelos testes e pela publicação.

## Como deixar funcionando

### 1. Instale o Python

Baixe em <https://www.python.org/downloads/> (versão 3.10 ou mais nova). Na instalação, marque **"Add Python to PATH"**. Não precisa instalar mais nada.

### 2. Baixe o projeto

```powershell
git clone https://github.com/YohanParrela/LeadFlow.git
cd LeadFlow
```

Ou clique em **Code → Download ZIP** aqui no GitHub e extraia a pasta.

### 3. Pegue uma chave do Google

1. Entre em <https://console.cloud.google.com/>, crie um projeto e ative o faturamento. O Google pede cartão, mas tem uma cota grátis por mês.
2. Em **APIs e serviços → Biblioteca**, ative a **Places API (New)**.
3. Em **APIs e serviços → Credenciais**, clique em **Criar credenciais → Chave de API**.
4. Para não ter surpresa na fatura, crie um alerta em **Faturamento → Orçamentos e alertas**.

O app para sozinho ao chegar em 900 consultas no mês. Esse número fica em `LIMITE_MENSAL`, em `leadflow/config.py`.

### 4. Guarde a chave no Windows

No PowerShell, troque pelo valor da sua chave:

```powershell
setx GOOGLE_MAPS_API_KEY "SUA_CHAVE_AQUI"
```

### 5. Rode

Dentro da pasta do projeto:

```powershell
python app.py
```

Abra <http://127.0.0.1:8000> no navegador. Clique em **Nova busca**, escolha os segmentos, o estado e a cidade e clique em **Buscar empresas**.

Para fechar o app, aperte **Ctrl+C** no terminal.

## IA (para escrever as mensagens)

Em **Buscar**, clique em **Abrir** na empresa. O botão **WhatsApp** abre a conversa com a mensagem marcada como **No botão WhatsApp** em **Ajustes → Textos**. O botão **Assistente IA** abre o assistente, que escreve a primeira mensagem em 3 versões para você escolher, analisa o site ruim e sugere respostas para o cliente. Sem a chave, o resto do app funciona e o botão WhatsApp continua usando a mensagem da Biblioteca. Ele usa a API da River, que é compatível com a da OpenAI.

A IA segue um roteiro de vendas (diagnóstico antes do preço, uma pergunta por mensagem, quebra de objeções). Se você já montou um site exemplo para a empresa, marque **Já tenho um site exemplo pronto** no assistente, cole o link público (ou deixe vazio para só oferecer o print) e clique de novo no botão de escrever. A escolha fica salva neste navegador, por empresa.

Para ativar, guarde a chave:

```powershell
setx RIVER_API_KEY "SUA_CHAVE_AQUI"
```

Depois preencha **"Seu perfil"** em Ajustes: seu nome, cidade, o que você oferece e, se quiser, preço e prazo. Cada clique no botão é uma chamada paga à API. Leia o texto antes de enviar.

## Disparo automático (opcional)

Uma campanha pode ser **automática**: o LeadFlow manda sozinho a primeira mensagem curta (por exemplo, "Oi! Aqui é o Yohan. Falo com o responsável pela {empresa}?") pelo WhatsApp de um **chip só para isso**, de segunda a sexta, no horário que você escolher em Ajustes. As empresas de cada busca entram sozinhas na fila, e nada sai até você clicar em **Iniciar** na tela **Início**, que mostra o que será enviado. Quem responder aparece em **Conversas**, e você atende pelo celular desse chip.

**Risco:** o envio usa a Evolution API, que conecta o WhatsApp como se fosse o WhatsApp Web. Não é oficial e vai contra os termos do WhatsApp. Mensagem para quem não conhece o número pode levar ao bloqueio do chip. Por isso: **nunca use seu número principal**, comece com poucos envios por dia e aumente aos poucos.

Como funciona: o n8n roda um fluxo a cada minuto. Ele confere se o chip está conectado, pede ao LeadFlow o próximo lead, manda a mensagem pela Evolution e avisa o LeadFlow do resultado. As regras (horário, intervalo, limite, quem pode receber, nunca repetir) ficam no LeadFlow. Se o chip desconectar ou der 3 erros seguidos, as campanhas automáticas pausam e só voltam quando você clicar em **Iniciar**. Se um envio ficar sem confirmação por 10 minutos, ele aparece em **Precisa de você**, na tela Início, para você conferir no celular do chip. O LeadFlow nunca reenvia sozinho.

### 1. Instale o Docker Desktop

Baixe em <https://www.docker.com/products/docker-desktop/> e instale com a opção WSL 2. Abra o Docker Desktop e espere ele dizer que está rodando.

### 2. Crie o arquivo `.env`

Na pasta do projeto, copie o exemplo:

```powershell
Copy-Item .env.example .env
```

Abra o `.env` e troque cada `troque-por...` por um valor aleatório. Para gerar um:

```powershell
python -c "import secrets; print(secrets.token_hex(24))"
```

Guarde o mesmo `LEADFLOW_TOKEN` no Windows e feche e abra o terminal depois:

```powershell
setx LEADFLOW_TOKEN "O_MESMO_VALOR_DO_ENV"
```

### 3. Suba a Evolution e o n8n

```powershell
docker compose up -d
```

Na primeira vez ele baixa as imagens (alguns minutos). Depois disso, o Docker Desktop religa tudo sozinho quando o PC liga. A Evolution fica em <http://127.0.0.1:8080> e o n8n em <http://127.0.0.1:5679>, só neste PC.

### 4. Conecte o chip

Troque `5514999999999` pelo número do chip (55 + DDD + número) e `SUA_EVOLUTION_API_KEY` pelo valor do `.env`:

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8080/instance/create -Headers @{apikey="SUA_EVOLUTION_API_KEY"} -ContentType "application/json" -Body '{"instanceName":"leadflow","integration":"WHATSAPP-BAILEYS","qrcode":true,"number":"5514999999999"}' | Select-Object -ExpandProperty qrcode | Select-Object pairingCode
```

No celular do chip: WhatsApp → **Aparelhos conectados** → **Conectar aparelho** → **Conectar com número de telefone**, e digite o código de 8 letras. Ele vence em poucos minutos. Se vencer, ou se o chip desconectar um dia, apague a instância e rode o comando de cima de novo:

```powershell
Invoke-RestMethod -Method Delete -Uri http://127.0.0.1:8080/instance/delete/leadflow -Headers @{apikey="SUA_EVOLUTION_API_KEY"}
```

### 5. Ligue os fluxos no n8n

```powershell
docker compose exec n8n n8n import:workflow --input=/fluxos/disparo.json
docker compose exec n8n n8n import:workflow --input=/fluxos/respostas.json
```

Abra <http://127.0.0.1:5679>, crie seu usuário do n8n (fica só no seu PC), abra **LeadFlow · Disparo** e **LeadFlow · Respostas** e ative os dois.

Para a Evolution avisar o n8n quando um cliente responder (colocando o lead automaticamente em **Respondeu** na tela **Conversas**, salvando na conversa e detectando pedidos de descadastro), rode uma vez trocando `SUA_EVOLUTION_API_KEY`:

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8080/webhook/set/leadflow -Headers @{apikey="SUA_EVOLUTION_API_KEY"} -ContentType "application/json" -Body '{"webhook":{"enabled":true,"url":"http://n8n:5678/webhook/leadflow-respostas","byEvents":false,"base64":false,"events":["MESSAGES_UPSERT"]}}'
```

Para ativar o **follow-up automático** (opcional, desligado por padrão), abra **Ajustes → Textos → Criar, arquivar e ver qual responde mais**, crie os retornos (ex.: 3, 7 e 15 dias) e clique em **Está desligado: ligar**. Ele só envia para leads em **Contatado** que ainda não responderam e respeita o limite diário do chip.

**Nunca use "Retry" numa execução que falhou nem ligue "Retry On Fail" no nó de envio:** repetir pode mandar a mesma mensagem duas vezes. Se o envio der erro sem a certeza de que a mensagem não saiu (tempo esgotado, rede caída), o fluxo não devolve o lead para a fila. Depois de 10 minutos ele aparece em **Precisa de você**, na tela Início, para você conferir no celular do chip.

### 6. Rode o LeadFlow

```powershell
python app.py
```

O terminal deve mostrar `Disparo automático ligado em http://127.0.0.1:8001`. Crie a primeira mensagem em **Ajustes**, faça uma busca e clique em **Iniciar** na tela **Início**. Ela mostra se está enviando, se o chip desconectou, quem são os próximos e quantas mensagens já saíram hoje.

Para escrever várias versões da mensagem, separe-as na Biblioteca com uma linha só com `---`. Cada envio sorteia uma.

O sistema mostra que usa a Evolution API (condição da licença dela) no fim da tela Ajustes.

### Áudio nas campanhas automáticas

O painel não tem tela para isso: o áudio é enviado por `POST /api/audios` e ligado à campanha pelo campo
`audio_id` de `POST /api/campanhas/<id>` (veja `docs/API_E_CONTRATOS.md`). Use OGG, OPUS, MP3, M4A ou WAV de até 10 MB.
O LeadFlow salva o arquivo na pasta `dados/audios/`.

Assim que o lead responder à primeira mensagem da campanha (exceto descadastro ou recusa explícita
como “Não, obrigado” ou “Prefiro texto”), o áudio entra na fila e é enviado como mensagem de voz nativa
(PTT), respeitando o intervalo do chip e sem consumir o limite diário de primeiras abordagens.
Quando a Evolution retorna o ID da mensagem de voz, o histórico registra o envio na etapa **Depois do áudio**.

Para testar, reimporte `disparo.json`, ative o fluxo atualizado e use uma campanha com um número
de teste que você controla. Responda à primeira mensagem e confira a mensagem de voz após o intervalo configurado.
Se o arquivo sumir ou mudar após o cadastro, restaure o original na pasta `dados/audios/` e clique em **Iniciar**
para liberar o envio pendente.

### IA que continua a conversa (com a sua aprovação)

Quando alguém responde, a IA lê a conversa e sugere a próxima mensagem no seu Telegram, com os botões **Enviar**, **Corrigir** e **Eu respondo**. Nada sai sem o seu toque. Se a pessoa pergunta preço, quer fechar, pede o exemplo, reclama ou manda áudio, a IA só avisa você e para.

1. No Telegram, crie um bot com o **@BotFather** e mande "oi" para ele.
2. Guarde `TELEGRAM_BOT_TOKEN` e `TELEGRAM_CHAT_ID` (o número da sua conta) do mesmo jeito que a `RIVER_API_KEY` e reinicie o LeadFlow.
3. Preencha **"Seu perfil para a IA"** com seu nome e o que você faz.
4. Envie `{"ia_conversa": true, "ia_sozinha": false}` para `POST /api/config` do painel. A tela Ajustes só oferece a IA respondendo sozinha ou desligada.

Use um bot só para isso. Se você responder direto no celular do chip, toque também em **Eu respondo**: o LeadFlow não vê o que é digitado no celular.

## Bom saber

- Cada busca de "segmento + cidade" traz até 60 empresas e gasta de 1 a 3 consultas. Repetir uma busca já feita não gasta nada. Para buscar de novo, marque **Refazer buscas já feitas**.
- Antes de falar com uma empresa marcada como "site ruim", abra o site: às vezes ele só bloqueia robôs.
- Mande as mensagens uma por vez. Disparo em massa pode bloquear seu WhatsApp.
- Toda vez que o app abre, ele guarda uma cópia do `leads.db` do dia na pasta `dados/backups` e mantém as 7 mais recentes. Nem o banco nem as cópias vão para o GitHub. Para ter uma cópia fora do PC, copie a pasta `dados/` inteira para outro lugar.
- Nunca escreva suas chaves dentro dos arquivos do projeto.

## Arquitetura e desenvolvimento (para humanos e IAs)

O código está organizado em módulos por domínio (`leadflow/` no backend, `static/css/` e `static/js/` no frontend, `tests/` para testes unitários). Para entender a arquitetura, o schema do banco, as rotas HTTP e as regras de negócio antes de modificar o projeto, comece por:

- [AGENTS.md](AGENTS.md) — guia principal, regras invioláveis e roteador de leitura;
- [docs/ARQUITETURA.md](docs/ARQUITETURA.md) — estrutura de pastas, dependências e portas HTTP (`8000` e `8001`).

Testes: `python -m unittest discover -v`
