"""Gerador da página de demonstração ('Exemplo grátis') com os dados reais do lead."""
import html
import json
import re
import urllib.parse
from datetime import date

from leadflow.leads import classificacao

CORES_EXEMPLO = ("#2557E6", "#0F766E", "#B42318", "#7C3AED", "#C2410C", "#1E293B")
CARTOES_EXEMPLO = [
    {"titulo": "Agende pelo WhatsApp", "texto": "Um toque e o cliente já cai na conversa com vocês."},
    {"titulo": "Fácil de encontrar", "texto": "Endereço, mapa e telefone sempre à mão, no celular ou no computador."},
    {"titulo": "Mais confiança", "texto": "Uma página com a cara do negócio passa credibilidade para quem ainda não conhece."},
]


def pagina_exemplo(lead) -> str:
    """Site de demonstração com os dados reais do lead, para tirar print e mandar como 'exemplo grátis'."""
    e = lambda v: html.escape(str(v or ""))
    zap = classificacao.whatsapp(lead["telefone"])
    contato = f"https://wa.me/{zap}" if zap else "tel:" + re.sub(r"\D", "", lead["telefone"] or "")
    cor = CORES_EXEMPLO[sum(map(ord, lead["segmento"] or "")) % len(CORES_EXEMPLO)]
    nota = ""
    if lead["nota"] and lead["nota"] >= 4:
        nota = f'<p class="nota">★ {str(lead["nota"]).replace(".", ",")} no Google · {lead["avaliacoes"] or 0} avaliações</p>'
    mapa = ""
    if lead["endereco"]:
        q = urllib.parse.quote(lead["endereco"])
        mapa = f'<iframe title="Mapa" loading="lazy" src="https://maps.google.com/maps?q={q}&output=embed"></iframe>'
    como_chegar = f'<a class="btn claro" href="{e(lead["maps_url"])}">Como chegar</a>' if lead["maps_url"] else ""
    ia = json.loads(lead["exemplo"]) if lead["exemplo"] else {}  # textos da IA, já validados por textos_exemplo()
    chamada = f'<p class="chamada">{e(ia["chamada"])}</p>' if ia else ""
    cartoes = "\n".join(
        f'<div class="card"><b>{e(c["titulo"])}</b>{e(c["texto"])}</div>'
        for c in ia.get("cartoes") or CARTOES_EXEMPLO
    )
    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{e(lead["nome"])}</title>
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
<header>{e(lead["nome"])}<a href="#contato">Contato</a></header>
<section class="hero"><small>{e(lead["segmento"])} em {e(lead["cidade"])}</small><h1>{e(lead["nome"])}</h1>
{chamada}<p>{e(lead["cidade"])} - {e(lead["uf"])}</p>{nota}
<div class="btns"><a class="btn" href="{e(contato)}">Chamar no WhatsApp</a>{como_chegar}</div></section>
<section class="cards">
{cartoes}
</section>
<section class="contato" id="contato"><div><h2>Fale com a gente</h2>
<p>{e(lead["telefone"]) or "Telefone a combinar"}</p><p>{e(lead["endereco"])}</p>
<a class="btn" href="{e(contato)}">Chamar no WhatsApp</a></div>{mapa}</section>
<footer>© {date.today().year} {e(lead["nome"])}</footer>
</body></html>"""
