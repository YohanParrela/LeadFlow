"""Consultas e atualização de leads, histórico de mensagens, resumo e taxa de resposta por versão."""
from datetime import date, datetime, timedelta

from leadflow import config, relogio, vendas
from leadflow.leads import classificacao
from leadflow.prospeccao import config as cfg_prosp
from leadflow.prospeccao import fila
from leadflow.prospeccao.erros import ConflitoProspeccao


SEGUNDOS_RESPOSTA_AUTOMATICA = 15


class ProximoContatoInvalido(ValueError):
    """O próximo contato exige uma data no formato AAAA-MM-DD ou uma string vazia."""


def _validar_proximo_contato(valor):
    if valor == "":
        return
    try:
        data = date.fromisoformat(valor)
    except (TypeError, ValueError):
        raise ProximoContatoInvalido from None
    if data.isoformat() != valor:
        raise ProximoContatoInvalido


def prioridade(lead) -> int:
    return fila.prioridade(lead, bool(classificacao.whatsapp(lead["telefone"])))


def filtrar_leads(con, q: dict, *, limite: int | None = 2000) -> list[dict]:
    sql = """
        SELECT leads.*, EXISTS (
            SELECT 1 FROM destinatarios d WHERE d.telefone=leads.destinatario AND d.contato='negada'
        ) AS descadastrado FROM leads WHERE 1=1
    """
    args = []
    if q.get("status") not in config.FORA_DA_LISTA:
        sql += f" AND status NOT IN {config.FORA_DA_LISTA}"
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
        sql += " AND " + config.PARA_HOJE
        args.append(relogio.agora().date().isoformat())
    toques = cfg_prosp.mapa_toques(con)
    leads = [
        fila.ficha_lead(r, classificacao.whatsapp) | {"toques": toques.get(r["place_id"], 0)}
        for r in con.execute(sql, args)
    ]
    leads.sort(key=lambda l: (l["segmento"] or "", -l["prioridade"], l["nome"] or ""))
    return leads[:limite]


def _resposta_automatica(enviada: str, recebida: str) -> bool:
    espera = datetime.fromisoformat(recebida) - datetime.fromisoformat(enviada)
    return espera <= timedelta(seconds=SEGUNDOS_RESPOSTA_AUTOMATICA)


def resultado_versoes(con) -> dict:
    """Por versão da primeira mensagem enviada: quantos receberam, quantas pessoas responderam e quantas se interessaram.

    shortcut: resposta automática é a que chega em até 15 s; as mais lentas ainda contam como pessoa.
    """
    primeira, enviada_em, respondeu = {}, {}, set()
    for m in con.execute("""
        SELECT place_id, autor, versao, canal, quando FROM mensagens
        WHERE (autor='eu' AND situacao='enviada') OR (autor='cliente' AND situacao='recebida')
        ORDER BY id
    """):
        pid = m["place_id"]
        if pid not in primeira:
            # histórico que começa pelo cliente: o primeiro contato foi antes do registro, não entra na conta
            primeira[pid] = (m["versao"] or "Outra") if m["autor"] == "eu" else None
            enviada_em[pid] = m["quando"]
        elif m["autor"] == "cliente" and not (m["canal"] == "evolution" and _resposta_automatica(enviada_em[pid], m["quando"])):
            respondeu.add(pid)
    avancou = {r[0] for r in con.execute("SELECT place_id FROM leads WHERE status IN ('negociando','vendido')")}
    # o evento guarda o interesse mesmo depois de arquivar ou mudar o status
    interessou = {r[0] for r in con.execute("""
        SELECT place_id FROM leads WHERE status IN ('interessado','negociando','vendido')
        UNION SELECT place_id FROM eventos
        WHERE tipo='status' AND json_extract(detalhe, '$.para') IN ('interessado','negociando','vendido')
    """)}
    total = {}
    for pid, versao in primeira.items():
        if versao:
            t = total.setdefault(versao, {"enviadas": 0, "respostas": 0, "interessados": 0})
            t["enviadas"] += 1
            t["respostas"] += pid in respondeu or pid in avancou
            t["interessados"] += pid in interessou
    return total


def resumo(con) -> dict:
    contar = lambda campo: {
        r[0]: r[1]
        for r in con.execute(
            f"SELECT {campo}, COUNT(*) FROM leads WHERE status NOT IN {config.FORA_DA_LISTA} "
            f"GROUP BY {campo} ORDER BY COUNT(*) DESC, {campo}"
        )
    }
    porstatus = contar("status")
    fora = dict(con.execute(
        f"SELECT status, COUNT(*) FROM leads WHERE status IN {config.FORA_DA_LISTA} GROUP BY status"
    ).fetchall())
    hoje_iso = relogio.agora().date().isoformat()
    hoje = con.execute("SELECT COUNT(*) FROM leads WHERE " + config.PARA_HOJE, (hoje_iso,)).fetchone()[0]
    hoje_sem_interesse = con.execute(
        "SELECT COUNT(*) FROM leads WHERE " + config.PARA_HOJE + " AND status='sem interesse'",
        (hoje_iso,),
    ).fetchone()[0]
    ganho = vendas.resumo(con, relogio.agora().date())
    return {
        "total": sum(porstatus.values()),
        "status": porstatus | fora,
        "tipo": contar("tipo"),
        "segmento": contar("segmento"),
        "cidade": contar("cidade"),
        "hoje": hoje,
        "hoje_sem_interesse": hoje_sem_interesse,
        "versoes": resultado_versoes(con),
        "ganho": {
            "mes": ganho["mes"]["total"],
            "qtd_sites": ganho["mes"]["qtd_sites"],
            "ativas": ganho["ativas"]["valor"],
            "sem_valor": len(ganho["sem_valor"]),
        },
    }


def mensagens_do_lead(con, place_id: str, limite: int = 50) -> list[dict]:
    # envio desfeito (confirmado por engano) não aparece na conversa nem vai para a IA
    rs = con.execute(
        "SELECT * FROM (SELECT * FROM mensagens WHERE place_id=? AND situacao IS NOT 'desfeita' "
        "ORDER BY id DESC LIMIT ?) ORDER BY id",
        (place_id, limite),
    )
    return [dict(r) for r in rs]


def arquivar_todos(con) -> int:
    """Recomeça do zero sem apagar nada: tira da lista todos os leads, menos os vendidos e os descartados."""
    fora = ("vendido", *config.FORA_DA_LISTA)
    with con:
        con.execute("BEGIN IMMEDIATE")
        if con.execute("SELECT 1 FROM fila WHERE estado='aberto' LIMIT 1").fetchone():
            raise ConflitoProspeccao("item_aberto", "Há um envio em andamento. Espere terminar ou resolva em Campanhas.")
        quando = relogio.agora().isoformat(" ", "seconds")
        for lead in con.execute(f"SELECT place_id, status, destinatario FROM leads WHERE status NOT IN {fora}").fetchall():
            cfg_prosp.registrar_evento(con, "status", lead["place_id"], lead["destinatario"] or None,
                                       detalhe={"de": lead["status"], "para": "arquivado", "origem": "arquivar_todos"})
        total = con.execute(
            f"UPDATE leads SET status='arquivado', proximo_contato='' WHERE status NOT IN {fora}").rowcount
        con.execute("UPDATE campanhas SET estado='encerrada', pausa_motivo='', atualizada_em=? WHERE estado<>'encerrada'",
                    (quando,))
        con.execute("UPDATE fila SET estado='bloqueado', motivo='encerrada', finalizado_em=? WHERE estado='pendente'",
                    (quando,))
        con.execute("DELETE FROM buscas")  # senão as mesmas cidades seriam puladas como "já feitas"
    return total


def atualizar_lead(con, place_id: str, d: dict) -> bool:
    with con:
        if not con.in_transaction:
            con.execute("BEGIN IMMEDIATE")
        lead = con.execute(
            "SELECT status, destinatario, proximo_contato FROM leads WHERE place_id=?",
            (place_id,),
        ).fetchone()
        if lead is None:
            return False
        if "proximo_contato" in d:
            _validar_proximo_contato(d["proximo_contato"])
        status = d.get("status")
        if status in config.STATUS and status != lead["status"]:
            if status == "vendido":
                if "venda" in d:
                    vendas.gravar(con, place_id, d["venda"], relogio.agora().date())
                elif not vendas.existe(con, place_id):
                    raise vendas.VendaInvalida("venda_sem_valor")
            con.execute("UPDATE leads SET status=? WHERE place_id=?", (status, place_id))
            cfg_prosp.registrar_evento(
                con, "status", place_id, lead["destinatario"] or None,
                detalhe={"de": lead["status"], "para": status},
            )
            if status == "sem interesse" and "proximo_contato" not in d:
                hoje = relogio.agora().date().isoformat()
                if not lead["proximo_contato"] or lead["proximo_contato"] <= hoje:
                    dias = cfg_prosp.dias_proximo_followup(con, max(1, cfg_prosp.contar_toques(con, place_id)))
                    retorno = (relogio.agora().date() + timedelta(days=dias)).isoformat()
                    con.execute("UPDATE leads SET proximo_contato=? WHERE place_id=?", (retorno, place_id))
        if status in config.FORA_DA_LISTA and lead["status"] != status:
            con.execute("UPDATE leads SET proximo_contato='' WHERE place_id=?", (place_id,))
            d = {k: v for k, v in d.items() if k != "proximo_contato"}  # sair da lista encerra qualquer retorno
        if "observacao" in d:
            con.execute("UPDATE leads SET observacao=? WHERE place_id=?", (str(d["observacao"])[:2000], place_id))
        if "proximo_contato" in d:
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
                if con.execute(
                    "SELECT 1 FROM mensagens WHERE place_id=? AND autor=? AND texto=? AND situacao=? "
                    "AND (autor='eu' OR id>(SELECT COALESCE(MAX(id), 0) FROM mensagens "
                    "WHERE place_id=? AND autor='eu' AND situacao='enviada'))",
                    (place_id, autor, texto, situacao, place_id),
                ).fetchone():
                    continue
                con.execute(
                    "INSERT INTO mensagens (place_id, quando, autor, texto, versao, origem, situacao, destinatario) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (place_id, relogio.agora().isoformat(" ", "seconds"), autor, texto,
                     str(m.get("versao", ""))[:40], origem, situacao, lead["destinatario"] or None),
                )
    return True
