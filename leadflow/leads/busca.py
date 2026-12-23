"""Busca de empresas no Google Places API (New) e consulta de municípios no IBGE."""
import json
import math
import re
import threading
import urllib.error
import urllib.request

from leadflow import config, db, relogio
from leadflow.leads import classificacao
from leadflow.prospeccao import config as cfg_prosp

_cidades: dict[str, list[str]] = {}
progresso = {"rodando": False, "feitas": 0, "total": 0, "novos": 0, "pulados": 0, "na_fila": 0, "mensagem": ""}
trava = threading.Lock()


def chamar_google(chave_api: str, texto: str, page_token: str | None = None, *, min_rating: float | None = None) -> dict:
    corpo: dict = {"textQuery": texto, "languageCode": "pt-BR", "regionCode": "BR", "pageSize": 20}
    if page_token:
        corpo["pageToken"] = page_token
    if min_rating is not None and min_rating > 0:
        # O Google arredonda para cima. Envie o degrau inferior e aplique o mínimo exato localmente.
        corpo["minRating"] = math.floor(min(5.0, min_rating) * 2) / 2
    req = urllib.request.Request(
        config.PLACES_URL,
        data=json.dumps(corpo).encode(),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Goog-Api-Key": chave_api,
            "X-Goog-FieldMask": config.CAMPOS,
        },
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def cidades(uf: str) -> list[str]:
    uf = uf.upper()
    if not re.fullmatch(r"[A-Z]{2}", uf):
        raise ValueError("UF inválida")
    if uf not in _cidades:
        url = f"https://servicodados.ibge.gov.br/api/v1/localidades/estados/{uf}/municipios"
        with urllib.request.urlopen(url, timeout=30) as r:
            _cidades[uf] = sorted(m["nome"] for m in json.load(r))
    return _cidades[uf]


def executar_busca(segmentos: list[str], uf: str, lista_cidades: list[str], refazer: bool = False,
                   nota_min: float | None = None, avaliacoes_min: int = 0, ao_terminar=None) -> None:
    """`ao_terminar(con)` recebe os leads salvos, mesmo se a busca parou no meio, e devolve quantos entraram na fila."""
    con = None
    descartados = 0
    try:
        chave_google = config.chave("GOOGLE_MAPS_API_KEY")
        con = db.conectar()
        for seg in segmentos:
            for cidade in lista_cidades:
                progresso["mensagem"] = f"{seg} em {cidade} - {uf}"
                if not refazer and con.execute(
                    "SELECT 1 FROM buscas WHERE segmento=? AND cidade=? AND uf=?", (seg, cidade, uf)
                ).fetchone():
                    progresso["pulados"] += 1
                    progresso["feitas"] += 1
                    continue
                token, achados = None, 0
                for _ in range(3):  # Google entrega no máximo 3 páginas de 20
                    if db.uso_mes(con) >= config.LIMITE_MENSAL:
                        progresso["mensagem"] = f"Parado: limite de {config.LIMITE_MENSAL} requisições do mês atingido."
                        return
                    if nota_min is not None and nota_min > 0:
                        resp = chamar_google(chave_google, f"{seg} em {cidade} - {uf}", token, min_rating=nota_min)
                    else:
                        resp = chamar_google(chave_google, f"{seg} em {cidade} - {uf}", token)
                    with con:
                        con.execute(
                            "INSERT INTO uso VALUES (?,1) ON CONFLICT(mes) DO UPDATE SET requisicoes=requisicoes+1",
                            (db.mes_atual(),),
                        )
                    leads = classificacao.extrair_leads(resp)
                    if (nota_min is not None and nota_min > 0) or (avaliacoes_min and avaliacoes_min > 0):
                        filtro_cfg = {"min_nota": nota_min or 0, "min_avaliacoes": avaliacoes_min or 0}
                        filtrados = [l for l in leads if cfg_prosp.atende_minimo(l, filtro_cfg)]
                        descartados += len(leads) - len(filtrados)
                        leads = filtrados
                    novos = 0
                    with con:
                        for l in leads:
                            destinatario = classificacao.whatsapp(l["telefone"]) or ""
                            cur = con.execute(
                                "INSERT OR IGNORE INTO leads (place_id,nome,segmento,cidade,uf,endereco,telefone,site_atual,"
                                "tipo,nota,avaliacoes,maps_url,problemas,criado_em,destinatario) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                (l["place_id"], l["nome"], seg, cidade, uf, l["endereco"], l["telefone"], l["site_atual"],
                                 l["tipo"], l["nota"], l["avaliacoes"], l["maps_url"], l["problemas"],
                                 relogio.agora().isoformat(" ", "seconds"), destinatario),
                            )
                            if not cur.rowcount:
                                # arquivado que nunca foi abordado volta como novo
                                novos += con.execute("""
                                    UPDATE leads SET status='novo' WHERE place_id=? AND status='arquivado' AND ultimo_contato=''
                                      AND NOT EXISTS (SELECT 1 FROM destinatarios d WHERE d.telefone=leads.destinatario
                                          AND (d.primeira_abordagem_em IS NOT NULL OR d.contato='negada'))
                                      AND NOT EXISTS (SELECT 1 FROM mensagens m WHERE m.place_id=leads.place_id)
                                """, (l["place_id"],)).rowcount
                                continue
                            novos += cur.rowcount
                            if destinatario:
                                con.execute("INSERT OR IGNORE INTO destinatarios (telefone) VALUES (?)", (destinatario,))
                    progresso["novos"] += novos
                    achados += novos
                    token = resp.get("nextPageToken")
                    if not token:
                        break
                con.execute(
                    "INSERT OR REPLACE INTO buscas VALUES (?,?,?,?,?)",
                    (seg, cidade, uf, relogio.agora().isoformat(" ", "seconds"), achados),
                )
                con.commit()
                progresso["feitas"] += 1
        progresso["mensagem"] = f"Concluído. {descartados} fora do mínimo ignorado(s)." if descartados else "Concluído."
    except urllib.error.HTTPError as e:
        progresso["mensagem"] = f"Erro do Google ({e.code}): {e.read().decode(errors='replace')[:300]}"
    except Exception as e:  # mostra na página em vez de morrer calado
        progresso["mensagem"] = f"Erro: {e}"
    finally:
        if ao_terminar is not None and con is not None:
            try:
                progresso["na_fila"] = ao_terminar(con)
            except Exception as e:
                progresso["mensagem"] = f"Erro ao montar a fila: {e}"
        progresso["rodando"] = False
        if con is not None:
            con.close()
