# LeadFlow

Ferramenta para quem faz sites e procura clientes. Ela busca no Google Maps empresas de qualquer cidade do Brasil que:

- **não têm site**;
- têm **só Instagram, Facebook, WhatsApp ou Linktree**;
- têm um **site ruim** (fora do ar, sem HTTPS, que não funciona no celular, desatualizado ou feito em plataforma grátis).

Essas empresas aparecem numa lista organizada por segmento e por prioridade. Na lista dá para chamar a empresa no WhatsApp com a sua mensagem fixa ou uma escrita pela IA, marcar o andamento da negociação (novo, contatado, negociando, vendido) e agendar o próximo contato.

Outras ajudas:

- **Próximo lead:** abre um lead novo por vez, do mais promissor para o menos, para você mandar a mensagem ou pular.
- **Conversa:** o que você manda pelo LeadFlow e as respostas que cola no assistente ficam guardadas em cada lead. A IA lê essa conversa para sugerir a próxima resposta.
- **O que está funcionando:** em Configurações, cada tipo de primeira mensagem mostra quantas empresas receberam e quantas responderam.
- **Nota acima de 4,5:** a lista, a fila e o CSV vêm só com essas empresas, com as estrelas ao lado do nome. Desmarque a opção para ver todas. A tela "Para hoje" mostra os retornos com qualquer nota.
- **Exemplo grátis:** nos detalhes do lead, abre um site de demonstração com o nome, a nota, o telefone e o mapa da empresa. Tire um print e mande. Com a IA ligada, "Textos do exemplo com IA" escreve a frase de destaque e os cartões para aquele segmento.

Tudo roda no seu computador. Os dados ficam no arquivo `leads.db`, na pasta do projeto.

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

O app para sozinho ao chegar em 900 consultas no mês. Esse número fica em `LIMITE_MENSAL`, no começo do `app.py`.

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

O botão **WhatsApp** abre a conversa com a sua mensagem fixa, que você edita em Configurações. O botão **IA** abre o assistente, que escreve a primeira mensagem em 3 versões para você escolher, analisa o site ruim e sugere respostas para o cliente. Sem a chave, o resto do app funciona e o botão WhatsApp continua usando a mensagem fixa. Ele usa a API da River, que é compatível com a da OpenAI.

A IA segue um roteiro de vendas (diagnóstico antes do preço, uma pergunta por mensagem, quebra de objeções). Se você já montou um site exemplo para a empresa, marque **Já tenho um site exemplo pronto** no assistente, cole o link público (ou deixe vazio para só oferecer o print) e clique de novo no botão de escrever. A escolha fica salva neste navegador, por empresa.

Para ativar, guarde a chave:

```powershell
setx RIVER_API_KEY "SUA_CHAVE_AQUI"
```

Depois preencha **"Seu perfil para a IA"** na barra lateral: seu nome, cidade, o que você oferece e, se quiser, preço e prazo. Cada clique no botão é uma chamada paga à API. Leia o texto antes de enviar.

## Bom saber

- Cada busca de "segmento + cidade" traz até 60 empresas e gasta de 1 a 3 consultas. Repetir uma busca já feita não gasta nada. Para buscar de novo, marque **Refazer buscas já feitas**.
- Antes de falar com uma empresa marcada como "site ruim", abra o site: às vezes ele só bloqueia robôs.
- Mande as mensagens uma por vez. Disparo em massa pode bloquear seu WhatsApp.
- Toda vez que o app abre, ele guarda uma cópia do `leads.db` do dia na pasta `backups` e mantém as 7 mais recentes. Nem o banco nem as cópias vão para o GitHub. Para ter uma cópia fora do PC, copie essa pasta para outro lugar.
- Nunca escreva suas chaves dentro dos arquivos do projeto.

Testes: `python -m unittest test_app.py`
