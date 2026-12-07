"""LeadFlow: busca empresas sem site (ou com site ruim) no Google Maps. Rode: python app.py e abra http://127.0.0.1:8000"""
import csv
import html
import hmac
import http.client
import io
import json
import os
import random
import re
import sqlite3
import ssl
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, timedelta
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import automacao
import prospeccao
import vendas

LIMITE_MENSAL = 900  # requisições ao Google por mês; ajuste conforme sua cota grátis
PORTA = 8000
PASTA = Path(__file__).parent
DB = PASTA / "leads.db"
PLACES_URL = "https://places.googleapis.com/v1/places:searchText"
CAMPOS = ",".join([
    "places.id", "places.displayName", "places.formattedAddress", "places.nationalPhoneNumber",
    "places.websiteUri", "places.rating", "places.userRatingCount", "places.googleMapsUri",
    "places.businessStatus", "nextPageToken",
])
REDES_SOCIAIS = ("instagram.com", "facebook.com", "fb.com", "wa.me", "whatsapp.com", "linktr.ee",
                 "linkin.bio", "beacons.ai", "business.site", "tiktok.com", "bio.link", "taplink.cc", "taplink.at")
PLATAFORMAS_GRATIS = ("wixsite.com", "sites.google.com", "negocio.site", "blogspot.com", "wordpress.com",
                      "webnode.page", "webnode.com.br", "godaddysites.com", "ueniweb.com", "site123.me", "jimdosite.com",
                      "weebly.com", "yolasite.com", "webflow.io", "netlify.app", "vercel.app")
NAVEGADOR = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                           "Chrome/130.0 Safari/537.36", "Accept-Language": "pt-BR,pt;q=0.9"}
STATUS = ("novo", "contatado", "respondeu", "interessado", "negociando", "vendido", "sem interesse")
STATUS_QUENTES = ("negociando", "interessado", "respondeu")
DIAS_FOLLOWUP = prospeccao.DIAS_FOLLOWUP
IA_URL = "https://api.river.ai/v1/chat/completions"
IA_MODELO = "deepseek-ai/DeepSeek-V4.1-Flash-1017"
SITUACAO = {"sem_site": "não tem site", "so_rede_social": "só tem rede social, sem site próprio",
            "site_ruim": "tem site, mas com problemas"}
SISTEMA_IA = """Você é um especialista em prospecção comercial B2B, vendas consultivas, copywriting e comunicação pelo WhatsApp. Escreve para um profissional brasileiro que vende sites e soluções digitais para pequenos negócios locais; o que ele oferece de fato está no perfil do profissional. O objetivo é iniciar conversas naturais com os donos desses negócios e gerar oportunidades de venda. O leitor é o dono: ocupado, desconfiado de vendedor e recebendo a mensagem de um número que não conhece.

Regras:
- Português do Brasil, humano, natural e profissional. Nada robótico, genérico ou formal demais. Sem bajulação ("fiquei impressionado", "trabalho incrível") e sem gírias ("rapidinho", "show").
- Mensagens curtas, próprias do WhatsApp: parágrafos de 1 a 2 frases. Nada de markdown, asteriscos ou listas.
- Personalize com os dados reais da empresa. Use só os fatos fornecidos: nunca invente informações, nomes, problemas, preços, prazos, resultados, benefícios garantidos ou que um exemplo já foi feito.
- Não critique diretamente o negócio. Mostre o que falta como oportunidade, não como defeito.
- O dono não compra site: compra cliente novo, agenda cheia e menos tempo perdido no WhatsApp. Fale do problema dele, não do serviço ("faço sites" é genérico).
- Entregue valor antes de pedir algo (um diagnóstico, um print, uma sugestão): ele deve ganhar algo só por responder.
- Valor antes do preço: primeiro o dono entende o que está perdendo, depois vem o investimento.
- Uma única pergunta por mensagem, fácil de responder. Nada de textão.
- A conversa anda sempre para um próximo passo concreto (ver o exemplo, ligação, reunião, proposta). Nunca "qualquer coisa me chama" nem "o que você achou?". Para marcar horário, ofereça duas opções (ex.: amanhã de manhã ou à tarde).
- Não afirme o que não está nos dados: média da região, concorrentes, posts do Instagram, tempo de carregamento, quantidade de cliques ou clientes perdidos.
- Destaque benefícios concretos para o dono, não características técnicas. Fale a língua dele: "site profissional" ou "página da barbearia", nunca "landing page", "HTTPS", "responsivo", "SEO", "conversão" ou "converter". Traduza: sem HTTPS = "o navegador avisa que o site não é seguro"; não adaptado ao celular = "o site fica difícil de usar no celular".
- Sem pressão comercial, exageros ou urgência artificial. No máximo um emoji, e só se fizer sentido.
- Adapte o tom ao perfil da empresa e ao que já foi conversado.
- Se o perfil do profissional tiver nome, apresente-se por ele; se não tiver, não invente um nome.
- Fale de preço ou prazo só se estiverem no perfil do profissional.
- Responda só com o que foi pedido, sem comentários antes ou depois."""
VERSOES = """

Gere três versões diferentes, nesta ordem: natural e consultiva; curta e direta; informal e personalizada. Separe as versões com uma linha contendo apenas ---. Não coloque título, número nem rótulo nas versões."""
SISTEMA_EXEMPLO = """Você escreve os textos de um site de demonstração para um pequeno negócio local brasileiro. Um profissional vai mostrar esse exemplo ao dono para oferecer um site de verdade. Escreva como se fosse o próprio negócio falando com os clientes dele: português do Brasil, frases curtas, tom acolhedor e próprio do segmento, sem jargão técnico (nunca "landing page", "SEO", "responsivo", "conversão").

Regra principal: não invente nada sobre o negócio. Nada de serviços específicos, preços, horários, anos de experiência, prêmios, nomes de pessoas, depoimentos ou números. Use só o nome, o segmento e a cidade; das anotações do vendedor, aproveite apenas fatos sobre o que o negócio oferece e ignore o resto. Não cite a nota do Google: o site já mostra. Fale do que o cliente ganha com esse tipo de serviço e com o site (chamar no WhatsApp, achar o endereço, conhecer antes de ir), de um jeito que valha para qualquer negócio desse segmento.

Responda só com um JSON válido, sem texto antes ou depois, neste formato:
{"chamada": "frase para o topo do site, até 90 caracteres", "cartoes": [{"titulo": "até 30 caracteres", "texto": "até 110 caracteres"}, {"titulo": "...", "texto": "..."}, {"titulo": "...", "texto": "..."}]}"""


def chave(nome):
    """Lê a variável; no Windows também pega a salva com setx, sem precisar reabrir o terminal."""
    valor = os.environ.get(nome)
    if not valor and os.name == "nt":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                valor = winreg.QueryValueEx(k, nome)[0]
        except OSError:
            pass
    return valor or None


def classificar(website):
    if not website:
        return "sem_site"
    return "so_rede_social" if no_dominio(website, REDES_SOCIAIS) else "tem_site"


def no_dominio(url, dominios):
    host = urllib.parse.urlparse(url if "//" in url else "//" + url).netloc.lower()
    return any(host == d or host.endswith("." + d) for d in dominios)


def analisar_html(url_final, html):
    """Problemas visíveis de um site já baixado."""
    problemas = []
    if url_final.lower().startswith("http://"):
        problemas.append("sem HTTPS")
    if not re.search(r"<meta[^>]+name=[\"']?viewport", html, re.I):
        problemas.append("não funciona bem no celular")
    anos = [int(a) for trecho in re.findall(r"(?:©|&copy;|&#169;|copyright)(.{0,40})", html, re.I | re.S)
            for a in re.findall(r"\b(?:19|20)\d\d\b", trecho)]
    if anos and max(anos) <= datetime.now().year - 3:
        problemas.append(f"desatualizado (© {max(anos)})")
    if no_dominio(url_final, PLATAFORMAS_GRATIS):
        problemas.append("site gratuito/amador")
    return problemas


def baixar(url, timeout=10):
    """(url_final, html) do site. Levanta erro se não abrir."""
    url = url if "//" in url else "http://" + url
    sem_verificar = ssl.create_default_context()
    sem_verificar.check_hostname = False
    sem_verificar.verify_mode = ssl.CERT_NONE
    for ctx in (None, sem_verificar):  # erro de certificado: o Python falha onde o navegador abre; tenta de novo
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=NAVEGADOR), timeout=timeout, context=ctx) as r:
                return r.geturl(), r.read(300_000).decode("utf-8", "replace")
        except urllib.error.URLError as e:
            if ctx or isinstance(e, urllib.error.HTTPError) or not isinstance(e.reason, ssl.SSLError):
                raise


def checar_site(url, timeout=10):
    """Lista de problemas do site; vazia = site ok ou inconclusivo."""
    try:
        return analisar_html(*baixar(url, timeout))
    except urllib.error.HTTPError as e:
        e.close()
        # 401/403/429/503 costumam ser bloqueio anti-robô, não site quebrado
        return [] if e.code in (401, 403, 429, 503) else [f"fora do ar (erro {e.code})"]
    except (OSError, http.client.HTTPException):
        return ["fora do ar"]


def texto_do_site(url):
    """Texto visível do site (para a IA analisar)."""
    try:
        html = baixar(url)[1]
    except (OSError, http.client.HTTPException):
        return "(o site não abriu: está fora do ar ou muito lento)"
    html = re.sub(r"<(script|style|noscript)\b.*?</\1>", " ", html, flags=re.S | re.I)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()[:4000]


def prioridade(l):
    return prospeccao.prioridade(l, bool(whatsapp(l["telefone"])))


def montar_prompt(l, acao, extra="", vendedor="", historico=(), site_exemplo=None):
    # site_exemplo: None = ainda não existe; "" = pronto, sem link; texto = pronto, com esse link
    if acao == "exemplo":  # o site fala pelo negócio: perfil do vendedor e problemas do site atual não entram
        return [{"role": "system", "content": SISTEMA_EXEMPLO}, {"role": "user", "content":
                f"Empresa: {l['nome']}\nSegmento: {l['segmento']}\nCidade: {l['cidade']} - {l['uf']}"
                + (f"\nAnotações do vendedor: {l['observacao']}" if l["observacao"] else "")}]
    ficha = (f"Perfil do profissional: {vendedor.strip() or 'não informado'}\n\n"
             f"Empresa: {l['nome']}\nSegmento: {l['segmento']}\nCidade: {l['cidade']} - {l['uf']}\n"
             f"Nota no Google: {str(l['nota']).replace('.', ',') if l['nota'] else 'sem nota'} ({l['avaliacoes'] or 0} avaliações)\n"
             f"Situação online: {SITUACAO.get(l['tipo'], l['tipo'])}" + (f" ({l['site_atual']})" if l["site_atual"] else ""))
    if l["problemas"]:
        ficha += f"\nProblemas encontrados no site: {l['problemas']}"
    if l["observacao"]:
        ficha += f"\nAnotações do vendedor: {l['observacao']}"
    if historico and acao in ("resposta", "followup"):
        ficha += "\n\nConversa até agora, da mais antiga para a mais recente:\n" + "\n".join(
            f"{'Profissional' if m['autor'] == 'eu' else 'Cliente'}: {m['texto']}" for m in historico)
    if site_exemplo is not None and acao in ("mensagem", "resposta", "followup"):
        ficha += "\nSite exemplo: o profissional JÁ MONTOU um exemplo de página para essa empresa. " + (
            f"Link: {site_exemplo} (se enviar o link, copie exatamente como está)." if site_exemplo else
            "Não há link: ofereça mandar o print.")
    if acao == "mensagem":
        passo = ("Proponha montar um rascunho gratuito da página e mandar o print, em forma de pergunta. Não diga que "
                 "o rascunho já existe." if site_exemplo is None else
                 "Conte que já montou um rascunho de página para a empresa, envie o link e faça uma pergunta fácil sobre "
                 "o que o dono vai ver." if site_exemplo else
                 "Conte que já montou um rascunho de página para a empresa e pergunte se pode mandar o print.")
        pedido = f"""Escreva a primeira abordagem para essa empresa, cada versão com até 600 caracteres. O objetivo é só \
conseguir uma resposta, não vender. A mensagem leva 1 elogio real, 1 problema concreto e 1 oportunidade:
1. Cumprimente pelo nome do negócio (use o nome curto, sem descrições do Google) e apresente o profissional em uma frase.
2. Elogio real: a boa reputação no Google (cite nota e avaliações só se forem boas).
3. Problema concreto, conforme a situação online: sem site = quem pesquisa o segmento na cidade não tem uma página da \
empresa para conhecer; só rede social = o link leva para a rede social, sem página explicando os serviços; site com \
problemas = cite até 2 dos problemas encontrados e o que o cliente sente no celular.
4. Oportunidade, com um benefício específico desse segmento (ex.: barbearia e salão = agendar pelo WhatsApp; \
restaurante = cardápio e pedidos; clínica e consultório = passar confiança e marcar consulta).
5. {passo}
Nunca escreva abordagem genérica como "somos uma agência e criamos sites, tem interesse?".
Não cite preço nem prazo nesta primeira mensagem, mesmo que estejam no perfil: primeiro desperte o interesse.""" + VERSOES
    elif acao == "analise":
        pedido = ("Abaixo está o texto do site atual. Para o profissional usar na conversa, liste de 3 a 5 pontos que "
                  "podem estar fazendo a empresa perder clientes, cada um com como um site novo resolveria. Linguagem "
                  "simples, um ponto por linha começando com hífen.\n\n"
                  f"Texto do site:\n{extra}")
    elif acao == "followup":
        ld = dict(l)
        status_lead = ld.get("status") or "contatado"
        toques = sum(1 for m in (historico or []) if m.get("autor") == "eu")
        ultimo = ld.get("ultimo_contato") or "desconhecido"
        if status_lead == "sem interesse":
            pedido = f"""Essa empresa foi marcada como "sem interesse" anteriormente (mensagens já enviadas: {toques}; \
último contato: {ultimo}).
Escreva uma mensagem de reabordagem/follow-up MUITO curta (até 350 caracteres), leve, educada e sem pressão:
- Não discuta, não insista e não repita o textão da primeira abordagem.
- Pergunte com naturalidade se algo mudou ou traga um ângulo simples de valor (ex.: mostrar um rascunho pronto rápido, sem compromisso).
- Deixe super fácil responder "sim" ou "não".
- Se houver instrução extra do vendedor, considere: {extra or "nenhuma"}.""" + VERSOES
        else:
            pedido = f"""Essa empresa já recebeu {toques or 1} mensagem(ns) anterior(es) (último contato: {ultimo}; \
status atual: {status_lead}) e precisa de um follow-up porque ainda não respondeu ou a conversa parou.
Escreva um follow-up curto e natural (até 350 caracteres):
- A conversa já começou: não se apresente do zero nem repita a primeira mensagem inteira.
- Nunca cobre nem dê bronca por não ter respondido ("vi que visualizou", "só confirmando se recebeu").
- Retome com leveza, traga 1 benefício prático ou o exemplo grátis e termine com 1 pergunta simples de responder.
- Se houver observação extra do vendedor, considere: {extra or "nenhuma"}.""" + VERSOES
    else:
        pedido = f"""O cliente respondeu no WhatsApp:
"{extra}"

Escreva a próxima mensagem do profissional, curta, que responda exatamente o que o cliente disse e avance um passo \
na venda. A conversa já começou: não cumprimente de novo nem se apresente outra vez. Orientações:
- Objeção não é "não": concorde, faça uma pergunta e reposicione. Nunca discuta.
- Pergunta de preço: se ainda não se falou do que o dono ganha, diga isso em uma frase antes. Se o perfil tiver preço, \
informe em uma frase com o que está incluído (se houver pacotes, do mais caro ao mais barato, e pergunte qual faz mais \
sentido); se não tiver, diga que depende do que o negócio precisa e pergunte quanto vale um cliente novo para ele ou o \
que mais trava hoje.
- "Tá caro": pergunte "caro comparado com o quê?". Se o cliente já disse quanto vale um cliente dele, mostre com \
quantos clientes o projeto se paga. Se insistir, ofereça opção menor ou parcelamento só se estiver no perfil: corte \
escopo, nunca dê desconto no mesmo pacote.
- "Vou pensar": pergunte o que ficou em dúvida (o valor, o momento ou se vai funcionar). Se já souber, combine dia e hora.
- "Já tenho Instagram": concorde que é ótimo para quem já segue; o site é para quem ainda não conhece e está \
pesquisando no Google.
- "Meu sobrinho ou um amigo faz": elogie e pergunte se essa pessoa vai cuidar do Google, da velocidade no celular e de \
transformar visita em mensagem no WhatsApp.
- "Sem tempo": o profissional cuida de tudo e precisa só de 30 minutos para pegar as informações.
- "Não é o momento": concorde e diga que dá para preparar agora e lançar quando o dono quiser.
- "Já tentei e não funcionou": pergunte o que foi feito na época. Site bonito sem caminho para o WhatsApp não traz cliente.
- "Manda a proposta que eu vejo": aceite mandar e proponha revisar juntos em 10 minutos, com duas opções de horário.
- Aceitou fechar: confirme e diga o próximo passo (contrato, entrada de 50% antes de começar e conversa de briefing).
- Recusa clara ou sem interesse: respeite e encerre com cordialidade, em no máximo 2 frases, sem dizer seu nome de novo. Agradeça e diga que \
fica à disposição se mudarem de ideia. Não repita a oferta, não cite preço e não argumente.
- Interesse: proponha o próximo passo concreto (ex.: mandar o exemplo, pedir logo e fotos ou marcar uma ligação).""" + VERSOES
    return [{"role": "system", "content": SISTEMA_IA}, {"role": "user", "content": ficha + "\n\n" + pedido}]


def perguntar_ia(mensagens):
    req = urllib.request.Request(IA_URL, data=json.dumps({"model": IA_MODELO, "messages": mensagens}).encode(),
                                 method="POST", headers={"Content-Type": "application/json",
                                                         "Authorization": "Bearer " + chave("RIVER_API_KEY")})
    with urllib.request.urlopen(req, timeout=90) as r:
        texto = json.load(r)["choices"][0]["message"]["content"] or ""
    return re.sub(r"<think>.*?</think>", "", texto, flags=re.S).strip()  # alguns modelos devolvem o raciocínio junto


def textos_exemplo(resposta):
    """Lê o JSON que a IA devolve para o exemplo grátis; corta os tamanhos e recusa formato errado."""
    erro = "a IA não devolveu os textos do exemplo no formato esperado. Tente de novo."
    m = re.search(r"\{.*\}", resposta, re.S)  # o modelo às vezes embrulha em ```json ou põe texto antes
    try:
        d = json.loads(m.group(0)) if m else {}
    except (ValueError, RecursionError):
        raise ValueError(erro) from None
    if not isinstance(d.get("cartoes"), list):
        raise ValueError(erro)
    cartoes = [{"titulo": str(c.get("titulo", "")).strip()[:40], "texto": str(c.get("texto", "")).strip()[:160]}
               for c in d.get("cartoes", []) if isinstance(c, dict)][:3]
    chamada = str(d.get("chamada", "")).strip()[:120]
    if not chamada or len(cartoes) < 3 or not all(c["titulo"] and c["texto"] for c in cartoes):
        raise ValueError(erro)
    return {"chamada": chamada, "cartoes": cartoes}


def separar_versoes(texto):
    """Divide a resposta da IA nas versões separadas por '---' e tira rótulos que o modelo insista em pôr."""
    partes = (re.sub(r"^\W*(vers[aã]o|op[cç][aã]o)\s*\d[^\n]*\n", "", p.strip(), flags=re.I).strip()
              for p in re.split(r"^\s*-{3,}\s*$", texto, flags=re.M))
    return [p for p in partes if p] or [texto]


def whatsapp(telefone):
    """Número para wa.me (55 + DDD + 9xxxxxxxx) ou None se não for celular."""
    d = re.sub(r"\D", "", telefone or "")
    if d.startswith("55") and len(d) in (12, 13):
        d = d[2:]
    d = d.lstrip("0")
    if len(d) == 11 and d[2] == "9":
        return "55" + d
    return None


def extrair_leads(resposta, checar=checar_site):
    """Da resposta do Google, devolve empresas abertas sem site, só com rede social ou com site ruim."""
    abertos = [p for p in resposta.get("places", []) if p.get("businessStatus", "OPERATIONAL") == "OPERATIONAL"]
    com_site = [p for p in abertos if classificar(p.get("websiteUri")) == "tem_site"]
    with ThreadPoolExecutor(8) as ex:
        problemas = dict(zip([p["id"] for p in com_site], ex.map(lambda p: checar(p["websiteUri"]), com_site)))
    leads = []
    for p in abertos:
        tipo = classificar(p.get("websiteUri"))
        if tipo == "tem_site":
            if not problemas[p["id"]]:
                continue
            tipo = "site_ruim"
        leads.append({
            "place_id": p["id"],
            "nome": p.get("displayName", {}).get("text", ""),
            "endereco": p.get("formattedAddress", ""),
            "telefone": p.get("nationalPhoneNumber", ""),
            "site_atual": p.get("websiteUri", ""),
            "tipo": tipo,
            "nota": p.get("rating"),
            "avaliacoes": p.get("userRatingCount", 0),
            "maps_url": p.get("googleMapsUri", ""),
            "problemas": ", ".join(problemas.get(p["id"], [])),
        })
    return leads


def conectar():
    banco_existia = DB.exists()
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA busy_timeout=5000")
        if banco_existia and con.execute("PRAGMA user_version").fetchone()[0] < prospeccao.VERSAO_BANCO:
            backup_antes_de_migrar(con)
        con.executescript("""
        CREATE TABLE IF NOT EXISTS leads (
            place_id TEXT PRIMARY KEY, nome TEXT, segmento TEXT, cidade TEXT, uf TEXT, endereco TEXT,
            telefone TEXT, site_atual TEXT, tipo TEXT, nota REAL, avaliacoes INTEGER, maps_url TEXT,
            status TEXT DEFAULT 'novo', observacao TEXT DEFAULT '', criado_em TEXT);
        CREATE TABLE IF NOT EXISTS buscas (
            segmento TEXT, cidade TEXT, uf TEXT, quando TEXT, qtd INTEGER, PRIMARY KEY (segmento, cidade, uf));
        CREATE TABLE IF NOT EXISTS uso (mes TEXT PRIMARY KEY, requisicoes INTEGER);
        CREATE TABLE IF NOT EXISTS mensagens (
            id INTEGER PRIMARY KEY, place_id TEXT, quando TEXT, autor TEXT, texto TEXT, versao TEXT DEFAULT '');
        """)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA foreign_keys=ON")
        prospeccao.migrar(con, normalizar=whatsapp)
    except Exception:
        con.close()
        raise
    return con


def backup_antes_de_migrar(con):
    pasta = DB.parent / "backups"
    destino = pasta / f"leads.db.antes-v{prospeccao.VERSAO_BANCO}"
    if destino.exists():
        return
    pasta.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=pasta) as temporaria:
        arquivo = Path(temporaria) / destino.name
        with closing(sqlite3.connect(arquivo)) as copia:
            con.backup(copia)
            copia.execute("PRAGMA journal_mode=DELETE")  # cópia num arquivo só, sem -wal/-shm
        # Publica a cópia completa sem substituir a de outra conexão.
        try:
            os.link(arquivo, destino)
        except FileExistsError:
            pass


def fazer_backup(manter=7):
    """Uma cópia por dia do banco em backups/, guardando as últimas `manter`."""
    if not DB.exists():
        return
    pasta = DB.parent / "backups"
    pasta.mkdir(exist_ok=True)
    destino = pasta / f"leads.db.{date.today().isoformat()}"
    if not destino.exists():
        origem, copia = conectar(), sqlite3.connect(destino)
        origem.backup(copia)  # API do SQLite: cópia consistente mesmo com o banco aberto
        copia.execute("PRAGMA journal_mode=DELETE")  # cópia num arquivo só, sem -wal/-shm
        copia.close()
        origem.close()
    for velho in sorted(pasta.glob("leads.db.????-??-??"))[:-manter]:  # nomes com AAAA-MM-DD ordenam por data
        for arquivo in (velho, velho.with_name(velho.name + "-wal"), velho.with_name(velho.name + "-shm")):
            arquivo.unlink(missing_ok=True)


def mes_atual():
    return datetime.now().strftime("%Y-%m")


def uso_mes(con):
    r = con.execute("SELECT requisicoes FROM uso WHERE mes=?", (mes_atual(),)).fetchone()
    return r[0] if r else 0


def chamar_google(chave, texto, page_token=None, *, min_rating=None):
    corpo = {"textQuery": texto, "languageCode": "pt-BR", "regionCode": "BR", "pageSize": 20}
    if page_token:
        corpo["pageToken"] = page_token
    if min_rating is not None and min_rating > 0:
        # Google Places API (New) arredonda minRating em passos de 0.5 (ex.: 4.5 traz >= 4.5)
        corpo["minRating"] = min(5.0, float(min_rating))
    req = urllib.request.Request(PLACES_URL, data=json.dumps(corpo).encode(), method="POST", headers={
        "Content-Type": "application/json", "X-Goog-Api-Key": chave, "X-Goog-FieldMask": CAMPOS})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


_cidades = {}


def cidades(uf):
    uf = uf.upper()
    if not re.fullmatch(r"[A-Z]{2}", uf):
        raise ValueError("UF inválida")
    if uf not in _cidades:
        url = f"https://servicodados.ibge.gov.br/api/v1/localidades/estados/{uf}/municipios"
        with urllib.request.urlopen(url, timeout=30) as r:
            _cidades[uf] = sorted(m["nome"] for m in json.load(r))
    return _cidades[uf]


progresso = {"rodando": False, "feitas": 0, "total": 0, "novos": 0, "pulados": 0, "mensagem": ""}
trava = threading.Lock()


def executar_busca(segmentos, uf, lista_cidades, refazer=False, nota_min=None, avaliacoes_min=0):
    chave_google = chave("GOOGLE_MAPS_API_KEY")
    con = conectar()
    descartados = 0
    try:
        for seg in segmentos:
            for cidade in lista_cidades:
                progresso["mensagem"] = f"{seg} em {cidade} - {uf}"
                if not refazer and con.execute("SELECT 1 FROM buscas WHERE segmento=? AND cidade=? AND uf=?",
                               (seg, cidade, uf)).fetchone():
                    progresso["pulados"] += 1
                    progresso["feitas"] += 1
                    continue
                token, achados = None, 0
                for _ in range(3):  # Google entrega no máximo 3 páginas de 20
                    if uso_mes(con) >= LIMITE_MENSAL:
                        progresso["mensagem"] = f"Parado: limite de {LIMITE_MENSAL} requisições do mês atingido."
                        return
                    if nota_min is not None and nota_min > 0:
                        resp = chamar_google(chave_google, f"{seg} em {cidade} - {uf}", token, min_rating=nota_min)
                    else:
                        resp = chamar_google(chave_google, f"{seg} em {cidade} - {uf}", token)
                    leads = extrair_leads(resp)
                    if (nota_min is not None and nota_min > 0) or (avaliacoes_min and avaliacoes_min > 0):
                        filtro_cfg = {"min_nota": nota_min or 0, "min_avaliacoes": avaliacoes_min or 0}
                        filtrados = [l for l in leads if prospeccao.atende_minimo(l, filtro_cfg)]
                        descartados += len(leads) - len(filtrados)
                        leads = filtrados
                    novos = 0
                    with con:
                        con.execute("INSERT INTO uso VALUES (?,1) ON CONFLICT(mes) DO UPDATE SET requisicoes=requisicoes+1",
                                    (mes_atual(),))
                        for l in leads:
                            destinatario = whatsapp(l["telefone"]) or ""
                            cur = con.execute(
                                "INSERT OR IGNORE INTO leads (place_id,nome,segmento,cidade,uf,endereco,telefone,site_atual,"
                                "tipo,nota,avaliacoes,maps_url,problemas,criado_em,destinatario) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                (l["place_id"], l["nome"], seg, cidade, uf, l["endereco"], l["telefone"], l["site_atual"],
                                 l["tipo"], l["nota"], l["avaliacoes"], l["maps_url"], l["problemas"],
                                 datetime.now().isoformat(" ", "seconds"), destinatario))
                            novos += cur.rowcount
                            if cur.rowcount and destinatario:
                                con.execute("INSERT OR IGNORE INTO destinatarios (telefone) VALUES (?)", (destinatario,))
                    progresso["novos"] += novos
                    achados += novos
                    token = resp.get("nextPageToken")
                    if not token:
                        break
                con.execute("INSERT OR REPLACE INTO buscas VALUES (?,?,?,?,?)",
                            (seg, cidade, uf, datetime.now().isoformat(" ", "seconds"), achados))
                con.commit()
                progresso["feitas"] += 1
        progresso["mensagem"] = (f"Concluído. {descartados} fora do mínimo ignorado(s)." if descartados else "Concluído.")
    except urllib.error.HTTPError as e:
        progresso["mensagem"] = f"Erro do Google ({e.code}): {e.read().decode(errors='replace')[:300]}"
    except Exception as e:  # mostra na página em vez de morrer calado
        progresso["mensagem"] = f"Erro: {e}"
    finally:
        con.close()
        progresso["rodando"] = False


def filtrar_leads(con, q, *, limite=2000):
    sql, args = "SELECT * FROM leads WHERE 1=1", []
    for campo in ("status", "uf", "cidade", "segmento", "tipo"):
        valor = q.get(campo)
        if valor:
            if campo == "status" and valor == "quentes":
                sql += " AND status IN ('respondeu','interessado','negociando')"
            elif campo == "segmento" and isinstance(valor, (list, tuple)):
                itens = [str(v).strip() for v in valor if str(v).strip()]
                if itens:
                    sql += f" AND segmento IN ({','.join('?' * len(itens))})"
                    args.extend(itens)
            else:
                sql += f" AND {campo}=?"  # campo vem da tupla fixa acima, não do usuário
                args.append(valor)
    if q.get("texto"):
        sql += " AND (nome LIKE ? OR endereco LIKE ? OR observacao LIKE ?)"
        args += [f"%{q['texto']}%"] * 3
    if q.get("nota_alta"):
        sql += " AND nota > 4.5"
    elif q.get("min_nota"):
        try:
            mn = float(q["min_nota"])
            if 0 < mn <= 5:
                sql += " AND nota > ?"
                args.append(mn)
        except ValueError:
            pass
    if q.get("min_avaliacoes"):
        try:
            ma = int(q["min_avaliacoes"])
            if ma > 0:
                sql += " AND COALESCE(avaliacoes, 0) >= ?"
                args.append(ma)
        except ValueError:
            pass
    if q.get("com_whatsapp"):
        sql += " AND destinatario<>''"
    if q.get("hoje"):
        sql += " AND " + PARA_HOJE
        args.append(date.today().isoformat())
    toques = prospeccao.mapa_toques(con)
    leads = [prospeccao.ficha_lead(r, whatsapp) | {"toques": toques.get(r["place_id"], 0)}
             for r in con.execute(sql, args)]
    leads.sort(key=lambda l: (l["segmento"] or "", -l["prioridade"], l["nome"] or ""))
    return leads[:limite]


PARA_HOJE = "proximo_contato<>'' AND proximo_contato<=? AND status<>'vendido'"


def painel_hoje(con):
    """Central de ação do dia: leads quentes, retornos de hoje/atrasados, sem interesse e pendências do sistema."""
    hoje = date.today()
    hoje_iso = hoje.isoformat()
    amanha_iso = (hoje + timedelta(days=1)).isoformat()
    ordem_quente = {s: i for i, s in enumerate(STATUS_QUENTES)}
    cfg = prospeccao.ler_config(con)
    toques = prospeccao.mapa_toques(con)
    marcos = prospeccao.marcos_retorno(con)
    min_dias_frio = int(cfg.get("auto_followup_sem_interesse_min_dias") or 0)
    marcos_frio = [m for m in marcos if m >= min_dias_frio]
    com_info = lambda r: (
        prospeccao.ficha_lead(r, whatsapp)
        | {"toques": toques.get(r["place_id"], 0)}
        | prospeccao.info_retorno_lead(
            con, r["place_id"], r["destinatario"] or "", hoje,
            marcos_frio if r["status"] == "sem interesse" else marcos,
        )
    )

    quentes = [com_info(r) for r in con.execute(
        "SELECT * FROM leads WHERE status IN ('respondeu','interessado','negociando')")]
    quentes.sort(key=lambda l: (
        0 if l["proximo_contato"] and l["proximo_contato"] <= hoje_iso else 1,
        ordem_quente.get(l["status"], 9),
        l["proximo_contato"] or "9999-99-99",
        -l["prioridade"],
    ))

    retornos = [com_info(r) for r in con.execute(
        "SELECT * FROM leads WHERE " + PARA_HOJE
        + " AND status NOT IN ('respondeu','interessado','negociando','sem interesse')", (hoje_iso,))]
    retornos.sort(key=lambda l: (l["proximo_contato"], -l["prioridade"], l["nome"] or ""))

    sem_interesse = [com_info(r) for r in con.execute(
        "SELECT * FROM leads WHERE " + PARA_HOJE + " AND status='sem interesse'", (hoje_iso,))]
    sem_interesse.sort(key=lambda l: (l["proximo_contato"], -l["prioridade"], l["nome"] or ""))

    cadencia = prospeccao.cadencia_config(cfg["cadencia_followup"])
    agora_inst = prospeccao.agora()
    auto = automacao.estado_automacao(con, agora_inst)
    followup_elegiveis = automacao.contar_elegiveis_followup(con, agora_inst)
    sites_revisar_total = con.execute(
        "SELECT COUNT(*) FROM leads WHERE tipo='site_ruim' AND site_decisao='' AND status<>'vendido'"
    ).fetchone()[0]
    campanhas_auto = con.execute("""
        SELECT id, nome, estado, pausa_motivo FROM campanhas
        WHERE modo='automatico' AND estado IN ('ativa', 'pausada') ORDER BY id
    """).fetchall()
    ativas_auto = [c for c in campanhas_auto if c["estado"] == "ativa"]
    pausadas_problema = [{"id": c["id"], "nome": c["nome"], "motivo": c["pausa_motivo"]}
                         for c in campanhas_auto if c["estado"] == "pausada" and c["pausa_motivo"] not in ("", "manual")]
    followup_pausa = automacao.ler_estado(con, "auto_followup_pausa", "")
    sites_revisar = [{"campanha_id": r["id"], "campanha": r["nome"], "qtd": r["qtd"]} for r in con.execute(f"""
        SELECT c.id, c.nome, COUNT(*) AS qtd
        FROM fila f JOIN leads l ON l.place_id=f.place_id JOIN campanhas c ON c.id=f.campanha_id
        WHERE c.estado IN ('ativa', 'pausada') AND f.estado='pendente' AND {prospeccao.AGUARDA_REVISAO}
        GROUP BY c.id ORDER BY c.id
    """)]
    pendentes_auto = con.execute("""
        SELECT COUNT(*) FROM fila f JOIN campanhas c ON c.id=f.campanha_id
        WHERE c.modo='automatico' AND c.estado='ativa' AND f.estado='pendente'
    """).fetchone()[0]
    novos_linhas = con.execute("""
        SELECT nota, avaliacoes FROM leads
        WHERE status='novo' AND destinatario<>''
          AND destinatario NOT IN (SELECT destinatario FROM leads WHERE status<>'novo' AND destinatario<>'')
    """).fetchall()
    novos_com_zap = len(novos_linhas)
    novos_qualificados = sum(1 for r in novos_linhas if prospeccao.atende_minimo(r, cfg))
    amanha = con.execute("SELECT COUNT(*) FROM leads WHERE proximo_contato=? AND status<>'vendido'",
                         (amanha_iso,)).fetchone()[0]
    ganho = vendas.resumo(con, hoje)
    return {
        "data": hoje_iso,
        "cadencia": cadencia,
        "marcos_retorno": marcos,
        "quentes": quentes,
        "retornos": retornos,
        "sem_interesse": sem_interesse,
        "pendencias": {
            "chip_desconectado": bool((ativas_auto or cfg.get("auto_followup_ativo")) and auto["conexao"] != "open"),
            "campanhas_pausadas": pausadas_problema,
            "auto_followup_pausa": followup_pausa if not cfg.get("auto_followup_ativo") else "",
            "incertos": len(auto["incertos"]),
            "sites_revisar": sites_revisar,
            "vendas_sem_valor": len(ganho["sem_valor"]),
        },
        "resumo": {
            "novos_com_zap": novos_com_zap,
            "novos_qualificados": novos_qualificados,
            "min_nota": cfg["min_nota"],
            "min_avaliacoes": cfg["min_avaliacoes"],
            "sites_revisar_total": sites_revisar_total,
            "amanha": amanha,
            "ganho_mes": ganho["mes"]["total"],
            "qtd_sites_mes": ganho["mes"]["qtd_sites"],
            "mensalidades_ativas": ganho["ativas"]["valor"],
            "disparo": {
                "campanhas_ativas": len(ativas_auto),
                "auto_followup_ativo": bool(cfg.get("auto_followup_ativo")),
                "auto_followup_sem_interesse": bool(cfg.get("auto_followup_sem_interesse", True)),
                "auto_followup_elegiveis": followup_elegiveis,
                "marcos_retorno": marcos,
                "enviados_hoje": auto["hoje"],
                "limite_hoje": auto["limite"],
                "pendentes": pendentes_auto,
                "conexao": auto["conexao"],
                "dentro_da_janela": auto["dentro_da_janela"],
            },
        },
    }


def resumo(con):
    contar = lambda campo: {r[0]: r[1] for r in con.execute(
        f"SELECT {campo}, COUNT(*) FROM leads GROUP BY {campo} ORDER BY COUNT(*) DESC, {campo}")}
    porstatus = contar("status")
    hoje_iso = date.today().isoformat()
    hoje = con.execute("SELECT COUNT(*) FROM leads WHERE " + PARA_HOJE, (hoje_iso,)).fetchone()[0]
    hoje_sem_interesse = con.execute(
        "SELECT COUNT(*) FROM leads WHERE " + PARA_HOJE + " AND status='sem interesse'", (hoje_iso,)).fetchone()[0]
    ganho = vendas.resumo(con, date.today())
    return {"total": sum(porstatus.values()), "status": porstatus, "tipo": contar("tipo"), "segmento": contar("segmento"),
            "cidade": contar("cidade"), "hoje": hoje, "hoje_sem_interesse": hoje_sem_interesse,
            "versoes": resultado_versoes(con),
            "ganho": {"mes": ganho["mes"]["total"], "qtd_sites": ganho["mes"]["qtd_sites"], "ativas": ganho["ativas"]["valor"],
                      "sem_valor": len(ganho["sem_valor"])}}


def resultado_versoes(con):
    """Por versão da primeira mensagem enviada: quantos leads receberam e quantos responderam ou avançaram."""
    primeira, respondeu = {}, set()
    for m in con.execute("""
        SELECT place_id, autor, versao FROM mensagens
        WHERE (autor='eu' AND situacao='enviada') OR (autor='cliente' AND situacao='recebida')
        ORDER BY id
    """):
        pid = m["place_id"]
        if pid not in primeira:
            # histórico que começa pelo cliente: o primeiro contato foi antes do registro, não entra na conta
            primeira[pid] = (m["versao"] or "Outra") if m["autor"] == "eu" else None
        elif m["autor"] == "cliente":
            respondeu.add(pid)
    avancou = {r[0] for r in con.execute("SELECT place_id FROM leads WHERE status IN ('negociando','vendido')")}
    total = {}
    for pid, versao in primeira.items():
        if versao:
            t = total.setdefault(versao, {"enviadas": 0, "respostas": 0})
            t["enviadas"] += 1
            t["respostas"] += pid in respondeu or pid in avancou
    return total


def mensagens_do_lead(con, place_id, limite=50):
    # envio desfeito (confirmado por engano) não aparece na conversa nem vai para a IA
    rs = con.execute("SELECT * FROM (SELECT * FROM mensagens WHERE place_id=? AND situacao IS NOT 'desfeita' "
                     "ORDER BY id DESC LIMIT ?) ORDER BY id", (place_id, limite))
    return [dict(r) for r in rs]


def atualizar_lead(con, place_id, d) -> bool:
    with con:
        if not con.in_transaction:
            con.execute("BEGIN IMMEDIATE")
        lead = con.execute("SELECT status, destinatario, proximo_contato FROM leads WHERE place_id=?", (place_id,)).fetchone()
        if lead is None:
            return False
        status = d.get("status")
        if status in STATUS and status != lead["status"]:
            if status == "vendido":
                if "venda" in d:
                    vendas.gravar(con, place_id, d["venda"], date.today())
                elif not vendas.existe(con, place_id):
                    raise vendas.VendaInvalida("venda_sem_valor")
            con.execute("UPDATE leads SET status=? WHERE place_id=?", (status, place_id))
            prospeccao.registrar_evento(con, "status", place_id, lead["destinatario"] or None,
                                        detalhe={"de": lead["status"], "para": status})
            if status == "sem interesse" and "proximo_contato" not in d:
                hoje = date.today().isoformat()
                if not lead["proximo_contato"] or lead["proximo_contato"] <= hoje:
                    dias = prospeccao.dias_proximo_followup(con, max(1, prospeccao.contar_toques(con, place_id)))
                    retorno = (date.today() + timedelta(days=dias)).isoformat()
                    con.execute("UPDATE leads SET proximo_contato=? WHERE place_id=?", (retorno, place_id))
        if "observacao" in d:
            con.execute("UPDATE leads SET observacao=? WHERE place_id=?", (str(d["observacao"])[:2000], place_id))
        if "proximo_contato" in d and re.fullmatch(r"(\d{4}-\d\d-\d\d)?", str(d["proximo_contato"])):
            con.execute("UPDATE leads SET proximo_contato=? WHERE place_id=?", (d["proximo_contato"], place_id))
        mensagens = d.get("mensagens")
        if isinstance(mensagens, list):
            for m in mensagens:
                if not isinstance(m, dict) or m.get("autor") not in ("eu", "cliente"):
                    continue
                texto = m.get("texto")
                if not isinstance(texto, str) or not texto.strip():
                    continue
                texto = texto.strip()[:4000]
                autor = m["autor"]
                origem, situacao = ("assistente", "nao_confirmada") if autor == "eu" else ("cliente", "recebida")
                if con.execute("SELECT 1 FROM mensagens WHERE place_id=? AND autor=? AND texto=? AND situacao=?",
                               (place_id, autor, texto, situacao)).fetchone():
                    continue
                con.execute("INSERT INTO mensagens (place_id, quando, autor, texto, versao, origem, situacao) "
                            "VALUES (?,?,?,?,?,?,?)",
                            (place_id, datetime.now().isoformat(" ", "seconds"), autor, texto,
                             str(m.get("versao", ""))[:40], origem, situacao))
    return True


CORES_EXEMPLO = ("#2557E6", "#0F766E", "#B42318", "#7C3AED", "#C2410C", "#1E293B")
CARTOES_EXEMPLO = [
    {"titulo": "Agende pelo WhatsApp", "texto": "Um toque e o cliente já cai na conversa com vocês."},
    {"titulo": "Fácil de encontrar", "texto": "Endereço, mapa e telefone sempre à mão, no celular ou no computador."},
    {"titulo": "Mais confiança", "texto": "Uma página com a cara do negócio passa credibilidade para quem ainda não conhece."}]


def pagina_exemplo(l):
    """Site de demonstração com os dados reais do lead, para tirar print e mandar como "exemplo grátis"."""
    e = lambda v: html.escape(str(v or ""))
    zap = whatsapp(l["telefone"])
    contato = f"https://wa.me/{zap}" if zap else "tel:" + re.sub(r"\D", "", l["telefone"] or "")
    cor = CORES_EXEMPLO[sum(map(ord, l["segmento"] or "")) % len(CORES_EXEMPLO)]
    nota = ""
    if l["nota"] and l["nota"] >= 4:
        nota = f'<p class="nota">★ {str(l["nota"]).replace(".", ",")} no Google · {l["avaliacoes"] or 0} avaliações</p>'
    mapa = ""
    if l["endereco"]:
        q = urllib.parse.quote(l["endereco"])
        mapa = f'<iframe title="Mapa" loading="lazy" src="https://maps.google.com/maps?q={q}&output=embed"></iframe>'
    como_chegar = f'<a class="btn claro" href="{e(l["maps_url"])}">Como chegar</a>' if l["maps_url"] else ""
    ia = json.loads(l["exemplo"]) if l["exemplo"] else {}  # textos da IA, já validados por textos_exemplo()
    chamada = f'<p class="chamada">{e(ia["chamada"])}</p>' if ia else ""
    cartoes = "\n".join(f'<div class="card"><b>{e(c["titulo"])}</b>{e(c["texto"])}</div>'
                        for c in ia.get("cartoes") or CARTOES_EXEMPLO)
    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{e(l["nome"])}</title>
<style>
*{{box-sizing:border-box}} body{{margin:0;font:17px/1.5 "Segoe UI",system-ui,sans-serif;color:#111827;background:#fff}}
header{{display:flex;justify-content:space-between;align-items:center;padding:18px 6vw;font-weight:700;font-size:20px}}
header a{{font-size:15px;color:{cor};text-decoration:none;font-weight:600}}
.hero{{padding:72px 6vw 88px;background:linear-gradient(135deg,{cor},#0b1220);color:#fff}}
.hero small{{text-transform:uppercase;letter-spacing:.12em;opacity:.8;font-weight:600}}
.hero h1{{font-size:clamp(36px,6vw,64px);line-height:1.05;margin:10px 0 12px;max-width:16ch}}
.hero p{{margin:0 0 6px;opacity:.9}} .nota{{font-weight:600}}
.hero .chamada{{font-size:clamp(19px,2.4vw,24px);max-width:34ch;margin-bottom:14px;opacity:1}}
.btns{{display:flex;gap:12px;flex-wrap:wrap;margin-top:28px}}
.btn{{display:inline-block;padding:14px 26px;border-radius:999px;background:#25D366;color:#06301a;font-weight:700;text-decoration:none}}
.btn.claro{{background:rgba(255,255,255,.14);color:#fff;border:1px solid rgba(255,255,255,.4)}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:18px;padding:56px 6vw}}
.card{{border:1px solid #e5e7eb;border-radius:16px;padding:24px}} .card b{{display:block;font-size:19px;margin-bottom:6px;color:{cor}}}
.contato{{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:28px;padding:0 6vw 64px;align-items:start}}
.contato h2{{font-size:30px;margin:0 0 12px}} iframe{{width:100%;height:300px;border:0;border-radius:16px}}
footer{{padding:24px 6vw;background:#f3f4f6;color:#6b7280;font-size:14px}}
</style></head><body>
<header>{e(l["nome"])}<a href="#contato">Contato</a></header>
<section class="hero"><small>{e(l["segmento"])} em {e(l["cidade"])}</small><h1>{e(l["nome"])}</h1>
{chamada}<p>{e(l["cidade"])} - {e(l["uf"])}</p>{nota}
<div class="btns"><a class="btn" href="{e(contato)}">Chamar no WhatsApp</a>{como_chegar}</div></section>
<section class="cards">
{cartoes}
</section>
<section class="contato" id="contato"><div><h2>Fale com a gente</h2>
<p>{e(l["telefone"]) or "Telefone a combinar"}</p><p>{e(l["endereco"])}</p>
<a class="btn" href="{e(contato)}">Chamar no WhatsApp</a></div>{mapa}</section>
<footer>© {date.today().year} {e(l["nome"])}</footer>
</body></html>"""


ESTATICOS = {"prospeccao.js": "text/javascript; charset=utf-8", "prospeccao.css": "text/css; charset=utf-8",
             "vendas.js": "text/javascript; charset=utf-8", "hoje.js": "text/javascript; charset=utf-8"}
LIMITE_JSON = 1_048_576


def id_sqlite(digitos):
    digitos = digitos.lstrip("0") or "0"
    if len(digitos) > 19:
        return None
    valor = int(digitos)
    return valor if valor <= 2**63 - 1 else None


class ErroHTTP(Exception):
    def __init__(self, http: int, codigo: str, texto: str):
        super().__init__(texto)
        self.http = http
        self.codigo = codigo
        self.texto = texto


class Handler(BaseHTTPRequestHandler):
    def responder(self, codigo, corpo, tipo="application/json; charset=utf-8", extra=None):
        dados = corpo if isinstance(corpo, bytes) else json.dumps(corpo, ensure_ascii=False).encode()
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(dados)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        try:
            self.end_headers()
            self.wfile.write(dados)
        except ConnectionError:
            pass  # o navegador encerrou a conexão

    def erro(self, http: int, codigo: str, texto: str) -> None:
        self.responder(http, {"erro": texto, "codigo": codigo})

    def erro_venda(self, e: "vendas.VendaInvalida") -> None:
        if str(e) == "venda_sem_valor":
            return self.erro(400, "venda_sem_valor", "Informe o valor do site para marcar como vendido.")
        return self.erro(400, "venda_invalida", "Valor da venda inválido.")

    def ler_corpo(self, limite, erro, mensagem_limite):
        tamanhos = self.headers.get_all("Content-Length", ["0"])
        if len(tamanhos) != 1 or not re.fullmatch(r"[0-9]+", tamanhos[0]) or self.headers.get("Transfer-Encoding"):
            raise erro
        tamanho = tamanhos[0].lstrip("0") or "0"
        if len(tamanho) > len(str(limite)) or int(tamanho) > limite:
            raise ErroHTTP(413, "grande_demais", mensagem_limite)
        tamanho = int(tamanho)
        corpo = self.rfile.read(tamanho)
        if len(corpo) != tamanho:
            raise erro
        return corpo

    def ler_json(self) -> dict:
        erro = ErroHTTP(400, "json_invalido", "O corpo da requisição deve ser um objeto JSON válido.")
        corpo = self.ler_corpo(LIMITE_JSON, erro, "A requisição excede o limite de 1 MB.")
        try:
            dados = json.loads(corpo.decode("utf-8") if corpo else "{}")
        except (ValueError, RecursionError):
            raise erro from None
        if not isinstance(dados, dict):
            raise erro
        return dados

    def origem_ok(self):
        """Só aceita a própria página: barra outros sites abertos no navegador (pedido cruzado e DNS rebinding)."""
        porta = self.server.server_address[1]
        locais = {f"127.0.0.1:{porta}", f"localhost:{porta}"}
        origem = self.headers.get("Origin")
        return self.headers.get("Host") in locais and (origem is None or urllib.parse.urlparse(origem).netloc in locais)

    def do_GET(self):
        self.tratar(self.get)

    def do_POST(self):
        self.tratar(self.post)

    def tratar(self, rota):
        def com_origem():
            if not self.origem_ok():
                raise ErroHTTP(403, "acesso_bloqueado", "Acesso bloqueado.")
            rota()

        self._tratar_rota(com_origem)

    def _tratar_rota(self, rota):
        try:
            rota()
        except ErroHTTP as e:
            self.erro(e.http, e.codigo, e.texto)
        except Exception:
            self.erro(500, "interno", "Não foi possível concluir a operação.")

    def get(self):
        url = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        if url.path == "/":
            return self.responder(200, (PASTA / "index.html").read_bytes(), "text/html; charset=utf-8",
                                  {"Cache-Control": "no-store"})
        if url.path.startswith("/static/"):
            nome = url.path.removeprefix("/static/")
            tipo = ESTATICOS.get(nome)
            if tipo is None:
                return self.erro(404, "nao_encontrado", "Arquivo não encontrado.")
            try:
                arquivo = (PASTA / "static" / nome).read_bytes()
            except (FileNotFoundError, IsADirectoryError):
                return self.erro(404, "nao_encontrado", "Arquivo não encontrado.")
            return self.responder(200, arquivo, tipo, {"Cache-Control": "no-store"})
        if url.path == "/api/config":
            with closing(conectar()) as con:
                dados = prospeccao.ler_config(con)
            return self.responder(200, dados)
        if url.path == "/api/automacao":
            with closing(conectar()) as con:
                dados = automacao.estado_automacao(con, prospeccao.agora())
            return self.responder(200, dados)
        if url.path == "/api/modelos":
            try:
                dias_q = q.get("dias_retorno")
                dias_val = None
                if dias_q is not None and dias_q != "":
                    if not re.fullmatch(r"\d+", dias_q):
                        raise ValueError("Informe o dia do retorno entre 1 e 365.")
                    dias_val = int(dias_q)
                with closing(conectar()) as con:
                    modelos = prospeccao.listar_modelos(con, q.get("etapa"), q.get("arquivados") == "1", dias_val)
            except ValueError as e:
                return self.erro(400, "modelo_invalido", str(e))
            return self.responder(200, modelos)
        if url.path == "/api/audios":
            with closing(conectar()) as con:
                audios = prospeccao.listar_audios(con, q.get("arquivados") == "1")
            return self.responder(200, audios)
        m = re.fullmatch(r"/api/audios/([0-9]+)/arquivo", url.path)
        if m:
            audio_id = id_sqlite(m[1])
            if audio_id is None:
                return self.erro(404, "audio_inexistente", "Áudio não encontrado.")
            try:
                with closing(conectar()) as con:
                    encontrado = prospeccao.arquivo_audio(con, audio_id)
            except ValueError as e:
                return self.erro(409, "arquivo_audio", str(e))
            if encontrado is None:
                return self.erro(404, "audio_inexistente", "Áudio não encontrado.")
            dados, mime = encontrado
            return self.responder(200, dados, mime, {"Cache-Control": "no-store"})
        if url.path == "/api/campanhas":
            with closing(conectar()) as con:
                campanhas = prospeccao.listar_campanhas(con)
            return self.responder(200, campanhas)
        m = re.fullmatch(r"/api/campanhas/([0-9]+)/enviados", url.path)
        if m:
            campanha_id = id_sqlite(m[1])
            try:
                if campanha_id is None:
                    raise prospeccao.CampanhaInexistente
                with closing(conectar()) as con:
                    dados = prospeccao.enviados_campanha(con, campanha_id)
            except prospeccao.CampanhaInexistente:
                return self.erro(404, "campanha_inexistente", "Campanha não encontrada.")
            return self.responder(200, dados)
        m = re.fullmatch(r"/api/campanhas/([0-9]+)/revisar", url.path)
        if m:
            campanha_id = id_sqlite(m[1])
            try:
                if campanha_id is None:
                    raise prospeccao.CampanhaInexistente
                with closing(conectar()) as con:
                    dados = prospeccao.sites_para_revisar(con, campanha_id)
            except prospeccao.CampanhaInexistente:
                return self.erro(404, "campanha_inexistente", "Campanha não encontrada.")
            return self.responder(200, dados)
        m = re.fullmatch(r"/api/campanhas/([0-9]+)/proximo", url.path)
        if m:
            campanha_id = id_sqlite(m[1])
            try:
                if campanha_id is None:
                    raise prospeccao.CampanhaInexistente
                with closing(conectar()) as con:
                    dados = prospeccao.proximo_item(con, campanha_id, whatsapp)
            except prospeccao.CampanhaInexistente:
                return self.erro(404, "campanha_inexistente", "Campanha não encontrada.")
            return self.responder(200, dados)
        if url.path == "/api/cidades":
            try:
                return self.responder(200, cidades(q.get("uf", "")))
            except ValueError:
                return self.erro(400, "uf_invalida", "UF inválida.")
        if url.path == "/api/progresso":
            with closing(conectar()) as con:
                dados = progresso | {"uso_mes": uso_mes(con), "limite": LIMITE_MENSAL,
                                     "tem_chave": bool(chave("GOOGLE_MAPS_API_KEY")),
                                     "tem_ia": bool(chave("RIVER_API_KEY"))}
            return self.responder(200, dados)
        if url.path == "/api/leads":
            with closing(conectar()) as con:
                dados = filtrar_leads(con, q)
            return self.responder(200, dados)
        if url.path == "/api/vendas":
            with closing(conectar()) as con:
                return self.responder(200, vendas.resumo(con, date.today()))
        if url.path == "/api/resumo":
            with closing(conectar()) as con:
                dados = resumo(con)
            return self.responder(200, dados)
        if url.path == "/api/hoje":
            with closing(conectar()) as con:
                dados = painel_hoje(con)
            return self.responder(200, dados)
        if url.path == "/api/sites/revisar":
            with closing(conectar()) as con:
                dados = prospeccao.todos_sites_para_revisar(con, whatsapp)
            return self.responder(200, dados)
        m = re.fullmatch(r"/api/leads/([^/]+)/mensagens", url.path)
        if m:
            with closing(conectar()) as con:
                dados = mensagens_do_lead(con, urllib.parse.unquote(m.group(1)))
            return self.responder(200, dados)
        m = re.fullmatch(r"/exemplo/([^/]+)", url.path)
        if m:
            with closing(conectar()) as con:
                lead = con.execute("SELECT * FROM leads WHERE place_id=?", (urllib.parse.unquote(m.group(1)),)).fetchone()
            if not lead:
                return self.erro(404, "lead_inexistente", "Lead não encontrado.")
            return self.responder(200, pagina_exemplo(lead).encode(), "text/html; charset=utf-8")
        if url.path == "/api/export.csv":
            with closing(conectar()) as con:
                linhas = filtrar_leads(con, q)
            buf = io.StringIO()
            if linhas:
                w = csv.DictWriter(buf, fieldnames=list(linhas[0]), delimiter=";")
                w.writeheader()
                w.writerows(linhas)
            # BOM para o Excel abrir os acentos certo
            return self.responder(200, ("﻿" + buf.getvalue()).encode(), "text/csv; charset=utf-8",
                                  {"Content-Disposition": "attachment; filename=leads.csv"})
        self.erro(404, "nao_encontrado", "Página não encontrada.")

    def post(self):
        url = urllib.parse.urlparse(self.path)
        if url.path == "/api/envios/desfazer":
            d = self.ler_json()
            try:
                with closing(conectar()) as con:
                    dados = prospeccao.desfazer_envio(con, d.get("chave"))
            except prospeccao.EnvioInexistente:
                return self.erro(404, "envio_inexistente", "Esse envio não existe ou já foi desfeito.")
            except ValueError as e:
                return self.erro(400, "envio_invalido", str(e))
            return self.responder(200, dados)
        fila = re.fullmatch(r"/api/fila/([0-9]+)/(abrir|confirmar|desistir|pular|incerto)", url.path)
        if fila:
            return self.post_fila(id_sqlite(fila[1]), fila[2])
        controle = re.fullmatch(r"/api/campanhas/([0-9]+)/(iniciar|pausar)", url.path)
        if controle:
            return self.post_controle_campanha(id_sqlite(controle[1]), controle[2])
        m = re.fullmatch(r"/api/campanhas/([0-9]+)/excluir", url.path)
        if m:
            campanha_id = id_sqlite(m[1])
            try:
                with closing(conectar()) as con:
                    if campanha_id is None or not prospeccao.excluir_campanha(con, campanha_id):
                        return self.erro(404, "campanha_inexistente", "Campanha não encontrada.")
            except prospeccao.ConflitoProspeccao as e:
                return self.erro(409, e.codigo, str(e))
            return self.responder(200, {"ok": True})
        campanha = re.fullmatch(r"/api/campanhas(?:/(previa|[0-9]+)(/atualizar-fila)?)?", url.path)
        if campanha and (campanha[1], campanha[2]) != ("previa", "/atualizar-fila"):
            return self.post_campanha(campanha[1], campanha[2] is not None)
        if url.path == "/api/audios":
            try:
                if self.headers.get_content_type() == "application/octet-stream":
                    qs = urllib.parse.parse_qs(url.query)
                    arquivo = qs.get("arquivo", [None])[0]
                    nome_audio = qs.get("nome", [None])[0]
                    erro = ErroHTTP(400, "audio_invalido", "O arquivo de áudio chegou incompleto.")
                    corpo = self.ler_corpo(prospeccao.LIMITE_AUDIO, erro, "O áudio excede o limite de 10 MB.")
                    with closing(conectar()) as con:
                        audio = prospeccao.salvar_upload_audio(con, arquivo, corpo, nome=nome_audio)
                    return self.responder(200, audio)
                d = self.ler_json()
                with closing(conectar()) as con:
                    audio_id = prospeccao.cadastrar_audio(con, d.get("nome"), d.get("arquivo"))
            except OSError:
                return self.erro(500, "arquivo_audio", "Não foi possível salvar o arquivo na pasta audios.")
            except ValueError as e:
                return self.erro(400, "audio_invalido", str(e))
            return self.responder(200, {"id": audio_id})
        m = re.fullmatch(r"/api/audios/([0-9]+)", url.path)
        if m:
            audio_id = id_sqlite(m[1])
            d = self.ler_json()
            try:
                with closing(conectar()) as con:
                    if audio_id is None or not prospeccao.editar_audio(con, audio_id, d):
                        return self.erro(404, "audio_inexistente", "Áudio não encontrado.")
            except ValueError as e:
                return self.erro(400, "audio_invalido", str(e))
            return self.responder(200, {"ok": True})
        m = re.fullmatch(r"/api/modelos(?:/([0-9]+))?", url.path)
        if m:
            d = self.ler_json()
            modelo_id = id_sqlite(m[1]) if m[1] is not None else None
            try:
                with closing(conectar()) as con:
                    if m[1] is None:
                        novo = prospeccao.criar_modelo(con, d.get("nome"), d.get("etapa"), d.get("texto"),
                                                       d.get("dias_retorno"))
                        return self.responder(200, {"id": novo})
                    if modelo_id is None or not prospeccao.editar_modelo(con, modelo_id, d):
                        return self.erro(404, "modelo_inexistente", "Mensagem não encontrada.")
            except prospeccao.NomeModeloEmUso as e:
                return self.erro(409, "modelo_duplicado", str(e))
            except ValueError as e:
                return self.erro(400, "modelo_invalido", str(e))
            return self.responder(200, {"ok": True})
        if url.path == "/api/config":
            d = self.ler_json()
            try:
                with closing(conectar()) as con:
                    dados = prospeccao.salvar_config(con, d)
            except ValueError as e:
                return self.erro(400, "config_invalida", str(e))
            return self.responder(200, dados)
        if url.path == "/api/buscar":
            d = self.ler_json()
            segmentos = d.get("segmentos", [])
            if not isinstance(segmentos, list) or not all(isinstance(s, str) for s in segmentos):
                return self.erro(400, "busca_invalida", "Informe os segmentos da busca.")
            segmentos = [s.strip() for s in segmentos if s.strip()]
            uf = str(d.get("uf", "")).upper()
            if not chave("GOOGLE_MAPS_API_KEY"):
                return self.erro(400, "google_sem_chave", "Configure a variável GOOGLE_MAPS_API_KEY (veja o README).")
            try:
                todas = cidades(uf)
            except ValueError:
                return self.erro(400, "uf_invalida", "UF inválida.")
            lista = todas if d.get("cidade") == "*" else [c for c in todas if c == d.get("cidade")]
            if not segmentos or not lista:
                return self.erro(400, "busca_invalida", "Escolha ao menos um segmento e uma cidade.")
            nota_min = d.get("nota_min")
            avaliacoes_min = d.get("avaliacoes_min", 0)
            if nota_min is not None and nota_min != "":
                if type(nota_min) not in (int, float) or not 0 <= float(nota_min) <= 5:
                    return self.erro(400, "busca_invalida", "Informe uma nota mínima entre 0 e 5.")
                nota_min = float(nota_min)
            else:
                nota_min = None
            if avaliacoes_min is None or avaliacoes_min == "":
                avaliacoes_min = 0
            elif type(avaliacoes_min) is not int or not 0 <= avaliacoes_min <= 100000:
                return self.erro(400, "busca_invalida", "Informe um mínimo de avaliações entre 0 e 100000.")
            with trava:
                if progresso["rodando"]:
                    return self.erro(409, "busca_em_andamento", "Já tem uma busca rodando.")
                progresso.update(rodando=True, feitas=0, total=len(segmentos) * len(lista), novos=0, pulados=0,
                                 mensagem="Iniciando...")
            threading.Thread(target=executar_busca,
                             args=(segmentos, uf, lista, bool(d.get("refazer")), nota_min, avaliacoes_min),
                             daemon=True).start()
            return self.responder(200, {"ok": True})
        m = re.fullmatch(r"/api/leads/([^/]+)/site", url.path)
        if m:
            d = self.ler_json()
            try:
                with closing(conectar()) as con:
                    if not prospeccao.decidir_site(con, urllib.parse.unquote(m.group(1)), d.get("decisao")):
                        return self.erro(404, "lead_inexistente", "Lead não encontrado.")
            except ValueError as e:
                return self.erro(400, "decisao_invalida", str(e))
            return self.responder(200, {"ok": True})
        m = re.fullmatch(r"/api/leads/([^/]+)/enviado", url.path)
        if m:
            d = self.ler_json()
            chave_envio, texto, versao = d.get("chave"), d.get("texto"), d.get("versao", "")
            modelo_id = d.get("modelo_id")
            if not isinstance(chave_envio, str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", chave_envio):
                return self.erro(400, "chave", "A chave de confirmação é inválida.")
            if not isinstance(texto, str) or not texto.strip():
                return self.erro(400, "texto_invalido", "Informe o texto enviado.")
            if not isinstance(versao, str):
                return self.erro(400, "versao_invalida", "A versão da mensagem deve ser um texto.")
            if modelo_id is not None and (type(modelo_id) is not int or not 1 <= modelo_id < 2**63):
                return self.erro(400, "modelo_invalido", "Identificador do modelo inválido.")
            place_id = urllib.parse.unquote(m.group(1))
            try:
                with closing(conectar()) as con:
                    if modelo_id is not None and not con.execute(
                        "SELECT 1 FROM modelos WHERE id=?", (modelo_id,)
                    ).fetchone():
                        modelo_id = None
                    resultado = prospeccao.confirmar_envio(con, place_id, texto, chave_envio,
                                                           modelo_id=modelo_id, versao=versao)
            except prospeccao.EnvioInvalido as e:
                if str(e) == "lead_inexistente":
                    return self.erro(404, "lead_inexistente", "Lead não encontrado.")
                return self.erro(409, "sem_celular", "Esse lead não tem um celular válido.")
            resposta = {"ok": resultado["ok"], "proximo_contato": resultado["proximo_contato"]}
            if resultado["aviso"]:
                resposta["aviso"] = resultado["aviso"]
            return self.responder(200, resposta)
        m = re.fullmatch(r"/api/leads/([^/]+)", url.path)
        if m:
            d = self.ler_json()
            place_id = urllib.parse.unquote(m.group(1))
            try:
                with closing(conectar()) as con:
                    if not atualizar_lead(con, place_id, d):
                        return self.erro(404, "lead_inexistente", "Lead não encontrado.")
            except vendas.VendaInvalida as e:
                return self.erro_venda(e)
            return self.responder(200, {"ok": True})
        m = re.fullmatch(r"/api/vendas/([^/]+)", url.path)
        if m:
            d = self.ler_json()
            place_id = urllib.parse.unquote(m.group(1))
            try:
                with closing(conectar()) as con, con:
                    con.execute("BEGIN IMMEDIATE")
                    if con.execute("SELECT 1 FROM leads WHERE place_id=?", (place_id,)).fetchone() is None:
                        return self.erro(404, "lead_inexistente", "Lead não encontrado.")
                    vendas.gravar(con, place_id, d, date.today())
            except vendas.VendaInvalida as e:
                return self.erro_venda(e)
            return self.responder(200, {"ok": True})
        if url.path == "/api/ia":
            d = self.ler_json()
            if not chave("RIVER_API_KEY"):
                return self.erro(400, "ia_sem_chave", "Configure a variável RIVER_API_KEY (veja o README).")
            acao = d.get("acao")
            if acao not in ("mensagem", "analise", "resposta", "followup", "exemplo"):
                return self.erro(400, "acao_invalida", "Ação inválida.")
            place_id = str(d.get("place_id"))
            with closing(conectar()) as con:
                lead = con.execute("SELECT * FROM leads WHERE place_id=?", (place_id,)).fetchone()
                historico = mensagens_do_lead(con, place_id, 10) if lead else []
            if not lead:
                return self.erro(404, "lead_inexistente", "Lead não encontrado.")
            if acao == "analise":
                if not lead["site_atual"]:
                    return self.erro(400, "sem_site", "Essa empresa não tem site para analisar.")
                extra = texto_do_site(lead["site_atual"])
            else:
                extra = str(d.get("texto", ""))[:2000].strip()
                if acao == "resposta" and not extra:
                    return self.erro(400, "sem_resposta", "Cole a mensagem que o cliente mandou.")
            site = d.get("site_exemplo")
            site = site.strip()[:300] if isinstance(site, str) else None
            prompt = montar_prompt(lead, acao, extra, str(d.get("vendedor", ""))[:600], historico, site)
            try:
                texto = perguntar_ia(prompt)
            except urllib.error.HTTPError as e:
                e.close()
                return self.erro(502, "ia_recusou",
                                 f"A IA recusou o pedido (erro {e.code}). Confira a chave RIVER_API_KEY e o saldo.")
            except (urllib.error.URLError, TimeoutError):
                return self.erro(502, "ia_sem_resposta", "A IA não respondeu. Tente de novo.")
            if acao == "exemplo":  # guarda por lead: cada print do exemplo não gasta chamada nova
                try:
                    dados = textos_exemplo(texto)
                except ValueError as e:
                    return self.erro(502, "ia_formato", str(e))
                with closing(conectar()) as con, con:
                    con.execute("UPDATE leads SET exemplo=? WHERE place_id=?",
                                (json.dumps(dados, ensure_ascii=False), lead["place_id"]))
                return self.responder(200, {"exemplo": dados})
            if acao == "analise":
                return self.responder(200, {"texto": texto})
            versoes = separar_versoes(texto)
            return self.responder(200, {"texto": versoes[0], "versoes": versoes})
        self.erro(404, "nao_encontrado", "Página não encontrada.")

    def post_campanha(self, alvo, atualizar):
        d = self.ler_json()
        filtrar = partial(filtrar_leads, limite=None)
        try:
            with closing(conectar()) as con:
                if alvo is None:
                    dados = prospeccao.criar_campanha(con, d.get("nome"), d.get("modelo_id"), d.get("audio_id"),
                                                     d.get("filtros", {}), d.get("limite_diario"), filtrar,
                                                     modo=d.get("modo", "manual"))
                elif alvo == "previa":
                    dados = prospeccao.previa_campanha(con, d.get("filtros", {}), filtrar)
                else:
                    campanha_id = id_sqlite(alvo)
                    if campanha_id is None:
                        raise prospeccao.CampanhaInexistente
                    if atualizar:
                        dados = {"adicionados": prospeccao.atualizar_fila(con, campanha_id, filtrar)}
                    elif prospeccao.editar_campanha(con, campanha_id, d):
                        dados = {"ok": True}
                    else:
                        raise prospeccao.CampanhaInexistente
        except prospeccao.CampanhaInexistente:
            return self.erro(404, "campanha_inexistente", "Campanha não encontrada.")
        except prospeccao.ConflitoProspeccao as e:
            return self.erro(409, e.codigo, str(e))
        except ValueError as e:
            return self.erro(400, "campanha_invalida", str(e))
        return self.responder(200, dados)

    def post_controle_campanha(self, campanha_id, acao):
        self.ler_json()
        try:
            if campanha_id is None:
                raise prospeccao.CampanhaInexistente
            with closing(conectar()) as con:
                controlar = automacao.iniciar_campanha if acao == "iniciar" else automacao.pausar_campanha
                controlar(con, campanha_id)
        except prospeccao.CampanhaInexistente:
            return self.erro(404, "campanha_inexistente", "Campanha não encontrada.")
        except prospeccao.ConflitoProspeccao as e:
            return self.erro(409, e.codigo, str(e))
        return self.responder(200, {"ok": True})

    def post_fila(self, item_id, acao):
        d = self.ler_json()
        try:
            if item_id is None:
                raise prospeccao.ItemInexistente
            with closing(conectar()) as con:
                dados = {"ok": True}
                if acao == "abrir":
                    dados = prospeccao.abrir_item(con, item_id, d.get("texto"))
                elif acao == "confirmar":
                    dados = prospeccao.confirmar_item(con, item_id, d.get("chave"), d.get("texto"))
                elif acao == "desistir":
                    prospeccao.desistir_item(con, item_id)
                elif acao == "incerto":
                    dados = automacao.resolver_incerto(con, item_id, d.get("saiu"))
                else:
                    prospeccao.pular_item(con, item_id, d.get("motivo"))
        except prospeccao.ItemInexistente:
            return self.erro(404, "item_inexistente", "Item da fila não encontrado.")
        except prospeccao.ConflitoProspeccao as e:
            return self.erro(409, e.codigo, str(e))
        except prospeccao.EnvioInvalido as e:
            if str(e) == "lead_inexistente":
                return self.erro(404, "lead_inexistente", "Lead não encontrado.")
            return self.erro(409, "sem_celular", "Esse lead não tem um celular válido.")
        except ValueError as e:
            return self.erro(400, "fila_invalida", str(e))
        return self.responder(200, dados)

    def log_message(self, *a):
        pass


class HandlerAuto(Handler):
    ROTAS = {"/api/auto/reservar", "/api/auto/confirmar", "/api/auto/falhou", "/api/auto/conexao",
             "/api/auto/resposta", "/api/auto/preparar-audio"}

    def tratar(self, _rota):
        self._tratar_rota(self.post_auto)

    def send_error(self, code, message=None, explain=None):
        if code == 501:
            return self.erro(404, "nao_encontrado", "Página não encontrada.")
        return super().send_error(code, message, explain)

    def post_auto(self):
        caminho = urllib.parse.urlparse(self.path).path
        if self.command != "POST" or caminho not in self.ROTAS:
            return self.erro(404, "nao_encontrado", "Página não encontrada.")
        tokens = self.headers.get_all("X-LeadFlow-Token", [])
        if len(tokens) != 1 or not hmac.compare_digest(tokens[0].encode("utf-8"), self.server.token_auto):
            return self.erro(401, "token", "Token de automação inválido.")
        d = self.ler_json()
        try:
            with closing(conectar()) as con:
                dados = self._executar_disparo(con, caminho, d)
        except prospeccao.ItemInexistente:
            return self.erro(404, "item_inexistente", "Item da fila não encontrado.")
        except prospeccao.ConflitoProspeccao as e:
            return self.erro(409, e.codigo, str(e))
        except prospeccao.EnvioInvalido as e:
            if str(e) == "lead_inexistente":
                return self.erro(404, "lead_inexistente", "Lead não encontrado.")
            return self.erro(409, "sem_celular", "Esse lead não tem um celular válido.")
        except ValueError as e:
            return self.erro(400, "auto_invalido", str(e))
        return self.responder(200, dados)

    @staticmethod
    def _executar_disparo(con, caminho, dados):
        if caminho == "/api/auto/reservar":
            reserva = automacao.reservar(con, prospeccao.agora(), random.Random())
            if reserva.get("motivo") == "conectando":
                reserva["motivo"] = "desconectado"
            return reserva
        if caminho == "/api/auto/conexao":
            conexao = automacao.registrar_conexao(con, dados.get("estado"), prospeccao.agora())
            return conexao | {"avisar": bool(conexao["pausou"])}
        if caminho == "/api/auto/resposta":
            return automacao.registrar_resposta(
                con, dados.get("telefone"), dados.get("texto"), dados.get("id_externo"),
                normalizar=whatsapp, instante=prospeccao.agora(),
            )
        item_id, chave_envio = dados.get("item_id"), dados.get("chave")
        if type(item_id) is not int or not 1 <= item_id < 2**63:
            raise ValueError("Informe um identificador válido do item.")
        if not isinstance(chave_envio, str) or not chave_envio.strip():
            raise ValueError("Informe a chave do item reservado.")
        if caminho == "/api/auto/preparar-audio":
            return automacao.preparar_audio(con, item_id, chave_envio)
        if caminho == "/api/auto/confirmar":
            return automacao.confirmar(con, item_id, chave_envio, dados.get("texto"), dados.get("id_externo"))
        automacao.falhou(con, item_id, chave_envio, dados.get("motivo"), dados.get("detalhe", ""))
        return {"ok": True}


def iniciar_servidor_auto() -> ThreadingHTTPServer | None:
    token = os.environ.get("LEADFLOW_TOKEN")
    if not token:
        return None
    if len(token) < 32:
        print("O disparo automático exige LEADFLOW_TOKEN com pelo menos 32 caracteres.")
        return None
    host = os.environ.get("LEADFLOW_AUTO_HOST") or "127.0.0.1"
    try:
        porta = int(os.environ.get("LEADFLOW_AUTO_PORTA") or 8001)
        servidor = ThreadingHTTPServer((host, porta), HandlerAuto)
    except (OSError, OverflowError, ValueError):
        print("Não foi possível abrir a porta do disparo automático. Confira LEADFLOW_AUTO_HOST e LEADFLOW_AUTO_PORTA.")
        return None
    servidor.token_auto = token.encode("utf-8")
    threading.Thread(target=servidor.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
    return servidor


if __name__ == "__main__":
    conectar().close()
    fazer_backup()
    servidor_auto = iniciar_servidor_auto()
    if servidor_auto is None:
        print("Disparo automático desligado.")
    else:
        host, porta = servidor_auto.server_address
        print(f"Disparo automático ligado em http://{host}:{porta}")
    print(f"LeadFlow rodando em http://127.0.0.1:{PORTA}  (Ctrl+C para sair)")
    try:
        with ThreadingHTTPServer(("127.0.0.1", PORTA), Handler) as servidor:
            servidor.serve_forever()
    except KeyboardInterrupt:
        print("LeadFlow parado.")
    finally:
        if servidor_auto is not None:
            servidor_auto.shutdown()
            servidor_auto.server_close()
