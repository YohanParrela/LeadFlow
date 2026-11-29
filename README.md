# LeadFlow

Busca no Google Maps empresas **sem site**, **só com Instagram/Facebook/WhatsApp/Linktree** ou com **site ruim**, em qualquer cidade do Brasil, para oferecer landing pages. Uso pessoal, roda só no seu PC.

Só precisa do Python (sem instalar pacotes).

## 1. Pegar a chave do Google (uma vez)

1. Entre em <https://console.cloud.google.com/>, crie um projeto e ative o faturamento (pede cartão).
2. Em **APIs e serviços → Biblioteca**, ative **Places API (New)**.
3. Em **APIs e serviços → Credenciais**, crie uma **chave de API**. Restrinja a chave à *Places API (New)*.
4. **Limite o gasto** (importante): em **APIs e serviços → Places API (New) → Cotas**, defina um limite diário de requisições de *Text Search* (ex.: 30/dia). Em **Faturamento → Orçamentos e alertas**, crie um alerta de orçamento.
5. Confira na página de preços do Google quantas requisições gratuitas por mês o seu plano tem e ajuste `LIMITE_MENSAL` no topo do `app.py` (padrão: 900).

Cada busca "segmento + cidade" gasta de 1 a 3 requisições (até 60 empresas). Repetir uma busca já feita não gasta nada.

## 2. Configurar a chave no Windows (uma vez)

No PowerShell (troque pelo valor da sua chave), depois feche e abra o terminal:

```powershell
setx GOOGLE_MAPS_API_KEY "SUA_CHAVE_AQUI"
```

## 3. Rodar

```powershell
python app.py
```

Abra <http://127.0.0.1:8000>.

- Marque os segmentos, escolha o estado e a cidade (ou "todas") e clique **Buscar**.
- Na lista: botão **WhatsApp** abre a conversa com a mensagem pronta (só aparece para celular), mude o **status** e anote observações; salva sozinho.
- **Exportar CSV** abre no Excel com os filtros atuais.

Os dados ficam em `leads.db` nesta pasta. Faça cópia dele de vez em quando.

## Tipos de lead

- **Sem site**: não tem site no Google.
- **Só rede social**: o "site" é Instagram, Facebook, WhatsApp, Linktree etc.
- **Site ruim**: o app abre o site e marca o que encontra: fora do ar, sem HTTPS, não funciona bem no celular, desatualizado (copyright antigo) ou feito em plataforma gratuita. Sites sem problema são descartados. Confira o site antes de falar com o cliente: às vezes o site bloqueia robôs ou o ano de copyright só ficou esquecido.

A mensagem do WhatsApp é diferente para site ruim e pode usar `{problemas}`.

## Prioridade

Cada lead recebe uma nota de 0 a 100. Ela é maior quando a empresa tem muitas avaliações no Google, nota alta e celular para WhatsApp. Também conta o tipo: só rede social vale mais (já investe em presença online), depois site ruim, depois sem site. Dentro de cada segmento, a lista começa pelos de maior prioridade.

## Follow-up

- Ao clicar em **WhatsApp**, o lead vira "contatado", registra a data do último contato e agenda o próximo para daqui a 3 dias. Para mudar os 3 dias, altere `DIAS_FOLLOWUP` no topo do `app.py`.
- A data do próximo contato pode ser mudada em cada lead. Quando chega o dia, a data fica vermelha.
- O botão **Para hoje** mostra quem precisa de contato hoje ou está atrasado. Leads vendidos ou sem interesse saem da lista.

## Assistente de IA (opcional)

O botão **Assistente IA** em cada lead escreve uma primeira mensagem sob medida, analisa o site atual (só para site ruim) ou sugere uma resposta quando você cola o que o cliente mandou. Você sempre revisa o texto antes de mandar.

Usa a API da River (`IA_URL` e `IA_MODELO` no topo do `app.py`). Cada clique é uma chamada paga à API. Configure a chave uma vez, como fez com a do Google:

```powershell
setx RIVER_API_KEY "SUA_CHAVE_AQUI"
```

Os dados públicos da empresa (nome, segmento, cidade, nota, site e suas observações sobre ela) são enviados para a API. Não escreva nas observações nada que não queira mandar para lá.

## Refazer buscas

Buscas já feitas são puladas para não gastar consultas. Para repetir uma (achar empresas novas ou sites ruins), marque **Refazer buscas já feitas**. Leads que você já tem mantêm status e observações.

Depois de atualizar o código, pare o app (Ctrl+C) e rode `python app.py` de novo.

## Testes

```powershell
python -m unittest test_app.py
```

## Limites conhecidos

- O Google devolve no máximo 60 empresas por segmento + cidade. Em capitais é só uma parte; dá para buscar segmentos mais específicos (ex.: "dentista implante", "dentista infantil").
- Mande mensagens uma a uma. Disparo em massa pode bloquear seu WhatsApp.
