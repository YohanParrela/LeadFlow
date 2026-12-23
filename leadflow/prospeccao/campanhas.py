"""Gestão de campanhas (prévia, criação, edição, atualização de fila, exclusão) e revisão de sites."""
import json
import re
import sqlite3
from datetime import datetime, timedelta
from typing import Callable

from leadflow import config, relogio
from leadflow.prospeccao import config as cfg_prosp
from leadflow.prospeccao import fila, modelos
from leadflow.prospeccao.erros import CampanhaInexistente, ConflitoProspeccao

FILTROS_CAMPANHA = ("segmento", "cidade", "uf", "tipo", "nota_alta", "min_avaliacoes")
ESTADOS_CAMPANHA = ("ativa", "pausada", "encerrada")
MODOS_CAMPANHA = ("manual", "automatico")
MOTIVOS_PREVIA = ("descadastrado", "ja_abordado", "sem_celular", "repetido", "em_outra_campanha", "status")
DECISOES_SITE = ("mandar", "nao_mandar", "")
# Só o que o cliente consegue conferir, do problema mais grave ao mais leve; o último vale para o resto.
MENSAGENS_SITE = (
    ("fora do ar", "Tentei abrir o site de vocês e não carregou."),
    ("não funciona bem no celular", "Abri o site de vocês no celular e ficou difícil de usar."),
    ("sem HTTPS", "Abri o site de vocês e o navegador avisou que ele não é seguro."),
    ("", "Vi o site de vocês e tive uma ideia para deixar ele mais atual."),
)


def mensagem_do_site(con: sqlite3.Connection, problemas: str) -> str:
    """Sugestão de primeira mensagem que fala do problema encontrado no site do lead."""
    perfil = cfg_prosp.ler_config(con)["vendedor"].strip().rstrip(".")
    if not perfil or len(perfil) > 80 or re.search(r"[{}\n]", perfil):  # perfil longo é instrução para a IA, não apresentação
        perfil = "Eu faço sites"
    frase = next(f for problema, f in MENSAGENS_SITE if problema in (problemas or ""))
    return f"Oi, tudo bem? {perfil}. {frase} Falo com o responsável?"


def sites_para_revisar(con: sqlite3.Connection, campanha_id: int) -> list[dict]:
    """Leads com site próprio na fila da campanha aguardando revisão (o disparo automático pula)."""
    if con.execute("SELECT 1 FROM campanhas WHERE id=?", (campanha_id,)).fetchone() is None:
        raise CampanhaInexistente
    return [dict(r) | {"mensagem_site": mensagem_do_site(con, r["problemas"])} for r in con.execute(f"""
        SELECT l.place_id, l.nome, l.cidade, l.nota, l.avaliacoes, l.site_atual, l.problemas
        FROM fila f JOIN leads l ON l.place_id=f.place_id
        WHERE f.campanha_id=? AND f.estado='pendente' AND {cfg_prosp.AGUARDA_REVISAO}
        ORDER BY f.ordem DESC, f.id
    """, (campanha_id,))]


def todos_sites_para_revisar(con: sqlite3.Connection, normalizar: Callable) -> list[dict]:
    """Todos os leads com site próprio ainda sem decisão (em campanha ou fora), ordenados por prioridade."""
    em_campanha = {r[0] for r in con.execute("""
        SELECT f.place_id FROM fila f JOIN campanhas c ON c.id=f.campanha_id
        WHERE c.estado IN ('ativa', 'pausada') AND f.estado='pendente'
    """)}
    linhas = [dict(r) for r in con.execute(f"""
        SELECT place_id, nome, cidade, segmento, telefone, tipo, nota, avaliacoes, site_atual, problemas
        FROM leads WHERE tipo='site_ruim' AND site_decisao='' AND status NOT IN {('vendido', *config.FORA_DA_LISTA)}
    """)]
    for r in linhas:
        r["prioridade"] = fila.prioridade(r, normalizar(r["telefone"]))
        r["em_campanha"] = r["place_id"] in em_campanha
        r["mensagem_site"] = mensagem_do_site(con, r["problemas"])
    linhas.sort(key=lambda r: (0 if r["em_campanha"] else 1, -r["prioridade"], r["nome"] or ""))
    return linhas


def decidir_site(con: sqlite3.Connection, place_id: str, decisao: str, mensagem: str | None = None) -> bool:
    """Grava se o disparo automático pode mandar para esse lead com site ('' desfaz). False se não existe.

    `mensagem` troca, só para esse lead, a primeira mensagem da campanha por uma que fala do site dele.
    """
    if decisao not in DECISOES_SITE:
        raise ValueError("Escolha mandar ou não mandar.")
    if mensagem is not None:
        if decisao != "mandar":
            raise ValueError("A mensagem sobre o site só vale para quem vai receber.")
        modelos.validar_modelo(mensagem)
    with con:
        return con.execute("UPDATE leads SET site_decisao=?, site_mensagem=?, site_conferido_em='' WHERE place_id=?",
                           (decisao, (mensagem or "").strip(), place_id)).rowcount > 0


def sites_para_conferir(con: sqlite3.Connection, instante: datetime) -> list[dict]:
    """Sites "fora do ar" que a mensagem vai citar e que precisam de um novo teste antes do envio."""
    return [dict(r) for r in con.execute(f"""
        SELECT l.place_id, l.site_atual FROM fila f
        JOIN campanhas c ON c.id=f.campanha_id AND c.modo='automatico' AND c.estado='ativa'
        JOIN leads l ON l.place_id=f.place_id
        WHERE f.estado='pendente' AND f.tipo='abordagem' AND l.site_decisao='mandar' AND {cfg_prosp.AGUARDA_CONFERENCIA}
        GROUP BY l.place_id ORDER BY MAX(f.ordem) DESC
    """, (cfg_prosp.limite_conferencia(instante),))]


def registrar_conferencia(con: sqlite3.Connection, place_id: str, problemas: list[str], instante: datetime) -> None:
    """Continua fora do ar: libera o envio por um dia. Voltou: devolve para a revisão, com os problemas de agora."""
    texto = ", ".join(problemas)
    with con:
        if texto.startswith("fora do ar"):
            con.execute("UPDATE leads SET problemas=?, site_conferido_em=? WHERE place_id=? AND site_mensagem<>''",
                        (texto, instante.isoformat(" ", "seconds"), place_id))
        else:
            con.execute("UPDATE leads SET problemas=?, site_decisao='', site_mensagem='' WHERE place_id=? AND site_mensagem<>''",
                        (texto, place_id))


def _filtros_campanha(filtros: dict) -> dict:
    if not isinstance(filtros, dict):
        raise ValueError("Informe os filtros da campanha.")
    validos = {}
    for campo in FILTROS_CAMPANHA:
        valor = filtros.get(campo)
        if valor is None:
            continue
        if campo == "nota_alta":
            if type(valor) not in (bool, int, str) or valor not in (0, 1, "0", "1", ""):
                raise ValueError("Informe se a campanha exige nota acima de 4,5.")
            validos[campo] = valor in (1, "1")
        elif campo == "min_avaliacoes":
            if valor == "":
                continue
            if isinstance(valor, str) and re.fullmatch(r"\d+", valor.strip()):
                valor = int(valor.strip())
            if type(valor) is not int or not 0 <= valor <= 100000:
                raise ValueError("O mínimo de avaliações deve ser um número inteiro entre 0 e 100000.")
            if valor > 0:
                validos[campo] = valor
        elif campo == "segmento" and isinstance(valor, list):
            if not all(isinstance(v, str) for v in valor):
                raise ValueError("Informe os segmentos da campanha como texto.")
            itens = list(dict.fromkeys(v.strip() for v in valor if v.strip()))
            if len(itens) == 1:
                validos[campo] = itens[0]
            elif len(itens) > 1:
                validos[campo] = itens
        elif isinstance(valor, str):
            validos[campo] = valor.strip()
        else:
            raise ValueError("Informe os filtros de texto da campanha.")
    return validos


def _candidatos_campanha(con, filtros, filtrar, campanha_id=None):
    ocupados = {r[0] for r in con.execute("""
        SELECT f.destinatario FROM fila f JOIN campanhas c ON c.id=f.campanha_id
        WHERE c.id IS NOT ? AND (
            (c.estado IN ('ativa', 'pausada') AND f.estado IN ('pendente', 'aberto'))
            OR (f.automatico=1 AND f.estado IN ('aberto', 'incerto'))
        )
    """, (campanha_id,))}
    anteriores = {r[0] for r in con.execute("SELECT destinatario FROM fila WHERE campanha_id=?", (campanha_id,))}
    candidatos = []
    vistos = set()
    excluidos = dict.fromkeys(MOTIVOS_PREVIA, 0)
    for lead in sorted(filtrar(con, filtros), key=lambda l: -l["prioridade"]):
        telefone = lead["destinatario"]
        if telefone in anteriores:
            continue
        motivo = fila.motivo_bloqueio(con, lead["place_id"])
        if motivo is None:
            if telefone in vistos:
                motivo = "repetido"
            elif telefone in ocupados:
                motivo = "em_outra_campanha"
            vistos.add(telefone)
        if motivo:
            excluidos[motivo] += 1
        else:
            candidatos.append(lead)
    return candidatos, excluidos


def previa_campanha(con, filtros: dict, filtrar: Callable) -> dict:
    filtros = _filtros_campanha(filtros)
    with con:
        con.execute("BEGIN")
        candidatos, excluidos = _candidatos_campanha(con, filtros, filtrar)
    return {
        "entram": len(candidatos),
        "ficam_fora": excluidos,
        "exemplo_lead": candidatos[0] if candidatos else None,
    }


def _validar_campos_campanha(con, dados):
    if "nome" in dados:
        nome = dados["nome"]
        if not isinstance(nome, str) or not nome.strip():
            raise ValueError("Informe o nome da campanha.")
        dados["nome"] = nome.strip()
    if "estado" in dados and dados["estado"] not in ESTADOS_CAMPANHA:
        raise ValueError("Escolha um estado válido para a campanha.")
    if "modo" in dados and dados["modo"] not in MODOS_CAMPANHA:
        raise ValueError("Escolha enviar manualmente ou automaticamente.")
    if "limite_diario" in dados:
        limite = dados["limite_diario"]
        if type(limite) is not int or not 1 <= limite <= 500:
            raise ValueError("O limite diário deve ser um número inteiro entre 1 e 500.")
    if "modelo_id" in dados:
        modelo = dados["modelo_id"]
        if type(modelo) is not int or not 1 <= modelo < 2**63 or not con.execute(
            "SELECT 1 FROM modelos WHERE id=? AND etapa IN ('abordagem', 'pedido_audio') AND arquivado=0", (modelo,)
        ).fetchone():
            raise ValueError("Escolha uma mensagem de abordagem ativa.")
    audio = dados.get("audio_id")
    if audio is not None and (type(audio) is not int or not 1 <= audio < 2**63 or not con.execute(
        "SELECT 1 FROM audios WHERE id=? AND arquivado=0", (audio,)
    ).fetchone()):
        raise ValueError("Escolha um áudio ativo ou deixe o áudio em branco.")


def _inserir_fila(con, campanha_id, candidatos):
    con.executemany(
        "INSERT INTO fila (campanha_id, place_id, destinatario, ordem) VALUES (?, ?, ?, ?)",
        ((campanha_id, l["place_id"], l["destinatario"], l["prioridade"]) for l in candidatos),
    )


def _tem_item_sem_confirmacao(con, campanha_id):
    return con.execute(
        "SELECT 1 FROM fila WHERE campanha_id=? AND estado IN ('aberto', 'incerto') LIMIT 1",
        (campanha_id,),
    ).fetchone() is not None


def criar_campanha(con, nome, modelo_id, audio_id, filtros, limite_diario, filtrar: Callable,
                   modo: str = "manual", pausada: bool = False) -> dict:
    """`pausada`: a fila é montada, mas nada sai até o Iniciar."""
    filtros = _filtros_campanha(filtros)
    dados = {"nome": nome, "modelo_id": modelo_id, "audio_id": audio_id, "limite_diario": limite_diario, "modo": modo}
    with con:
        con.execute("BEGIN IMMEDIATE")
        _validar_campos_campanha(con, dados)
        candidatos, _ = _candidatos_campanha(con, filtros, filtrar)
        agora_str = relogio.agora().isoformat(" ", "seconds")
        campanha_id = con.execute("""
            INSERT INTO campanhas (nome, modelo_id, audio_id, filtros, limite_diario, criada_em, atualizada_em, modo,
                                   estado, pausa_motivo)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (dados["nome"], modelo_id, audio_id, json.dumps(filtros, ensure_ascii=False), limite_diario,
              agora_str, agora_str, modo, *(("pausada", "manual") if pausada else ("ativa", "")))).lastrowid
        _inserir_fila(con, campanha_id, candidatos)
    return {"id": campanha_id, "entram": len(candidatos)}


def editar_campanha(con, id: int, dados: dict) -> bool:
    alteracoes = {
        campo: dados[campo]
        for campo in ("nome", "modelo_id", "audio_id", "limite_diario", "estado", "modo")
        if campo in dados
    }
    with con:
        con.execute("BEGIN IMMEDIATE")
        atual = con.execute(
            "SELECT nome, modelo_id, audio_id, limite_diario, estado, modo, pausa_motivo FROM campanhas WHERE id=?",
            (id,),
        ).fetchone()
        if atual is None:
            return False
        _validar_campos_campanha(con, alteracoes)
        novos = dict(atual) | alteracoes
        if novos["modo"] != atual["modo"] and _tem_item_sem_confirmacao(con, id):
            raise ConflitoProspeccao("item_aberto", "Resolva o envio sem confirmação antes de alterar o modo.")
        if novos["estado"] != atual["estado"]:
            if "automatico" in (atual["modo"], novos["modo"]) and atual["estado"] == "encerrada":
                raise ConflitoProspeccao("encerrada", "Essa campanha foi encerrada.")
            if novos["modo"] == "automatico" and novos["estado"] == "ativa":
                raise ConflitoProspeccao("iniciar_campanha", "Use Iniciar para retomar a campanha automática.")
            novos["pausa_motivo"] = "manual" if novos["estado"] == "pausada" else ""
        quando = relogio.agora().isoformat(" ", "seconds")
        con.execute("""
            UPDATE campanhas SET nome=:nome, modelo_id=:modelo_id, audio_id=:audio_id, limite_diario=:limite_diario,
                                 estado=:estado, modo=:modo, pausa_motivo=:pausa_motivo, atualizada_em=:quando WHERE id=:id
        """, novos | {"quando": quando, "id": id})
        if novos["audio_id"] != atual["audio_id"]:
            con.execute("""
                UPDATE fila SET estado='bloqueado', motivo='audio_alterado', finalizado_em=?
                WHERE campanha_id=? AND tipo='audio' AND audio_preparado=0 AND estado IN ('pendente', 'aberto')
            """, (quando, id))
        if novos["estado"] == "encerrada":
            con.execute("""
                UPDATE fila SET estado='bloqueado', motivo='encerrada', finalizado_em=?
                WHERE campanha_id=? AND estado='pendente'
            """, (quando, id))
        return True


def atualizar_fila(con, id: int, filtrar: Callable) -> int:
    with con:
        con.execute("BEGIN IMMEDIATE")
        campanha = con.execute("SELECT estado, filtros FROM campanhas WHERE id=?", (id,)).fetchone()
        if campanha is None:
            raise CampanhaInexistente
        if campanha["estado"] == "encerrada":
            raise ConflitoProspeccao("encerrada", "Essa campanha foi encerrada.")
        candidatos, _ = _candidatos_campanha(con, json.loads(campanha["filtros"]), filtrar, id)
        _inserir_fila(con, id, candidatos)
        return len(candidatos)


def enfileirar_novos(con, filtrar: Callable) -> int:
    """Põe os leads novos na fila do disparo automático, sem você montar campanha.

    Quem não cabe nos filtros das campanhas que já existem vai para a "Novos leads", sem filtro. Ela só nasce
    ligada se o disparo já estava ligado: uma busca nunca começa os envios.
    """
    automaticas = con.execute("""
        SELECT id, estado, filtros, modelo_id FROM campanhas
        WHERE modo='automatico' AND estado IN ('ativa', 'pausada') ORDER BY id
    """).fetchall()
    entraram = sum(atualizar_fila(con, c["id"], filtrar) for c in automaticas)
    if any(json.loads(c["filtros"]) == {} for c in automaticas):
        return entraram
    if not previa_campanha(con, {}, filtrar)["entram"]:
        return entraram
    ativos = [r[0] for r in con.execute("SELECT id FROM modelos WHERE etapa='abordagem' AND arquivado=0 ORDER BY id")]
    if not ativos:
        raise ValueError("Crie a primeira mensagem em Ajustes para os leads entrarem na fila.")
    usado = automaticas[-1]["modelo_id"] if automaticas else None
    return entraram + criar_campanha(
        con, "Novos leads", usado if usado in ativos else ativos[0], None, {},
        cfg_prosp.ler_config(con)["auto_limite_diario"], filtrar, modo="automatico",
        pausada=not any(c["estado"] == "ativa" for c in automaticas))["entram"]


def excluir_campanha(con, id: int) -> bool:
    """Apaga a campanha e a fila dela, preservando envios confirmados no histórico dos leads."""
    with con:
        con.execute("BEGIN IMMEDIATE")
        if con.execute("SELECT 1 FROM campanhas WHERE id=?", (id,)).fetchone() is None:
            return False
        if _tem_item_sem_confirmacao(con, id):
            raise ConflitoProspeccao(
                "item_aberto",
                "Há um lead aberto no WhatsApp sem confirmação nesta campanha. Responda se enviou ou não antes de excluir.",
            )
        con.execute("DELETE FROM fila WHERE campanha_id=?", (id,))
        con.execute("UPDATE mensagens SET campanha_id=NULL WHERE campanha_id=?", (id,))
        con.execute("UPDATE eventos SET campanha_id=NULL WHERE campanha_id=?", (id,))
        con.execute("DELETE FROM campanhas WHERE id=?", (id,))
        return True


def listar_campanhas(con) -> list[dict]:
    hoje = relogio.agora().date()
    campanhas = con.execute(f"""
        WITH funis AS (
            SELECT campanha_id,
                   COUNT(DISTINCT CASE WHEN tipo='abordado' THEN destinatario END) AS abordados,
                   COUNT(DISTINCT CASE WHEN tipo='respondeu' THEN destinatario END) AS responderam,
                   COUNT(DISTINCT CASE WHEN tipo='audio_aceito' THEN destinatario END) AS audio_aceito,
                   COUNT(DISTINCT CASE WHEN tipo='abordado' AND place_id IN ({cfg_prosp.INTERESSADOS})
                                       THEN destinatario END) AS interessados,
                   COUNT(DISTINCT CASE WHEN tipo='abordado' AND place_id IN (SELECT place_id FROM leads WHERE status='vendido')
                                       THEN destinatario END) AS vendas,
                   COUNT(CASE WHEN tipo='abordado' AND quando>=? AND quando<? THEN 1 END) AS hoje
            FROM eventos WHERE campanha_id IS NOT NULL GROUP BY campanha_id
        )
        SELECT c.id, c.nome, c.estado, c.modo, c.pausa_motivo,
               m.nome AS modelo, a.nome AS audio, c.audio_id, c.filtros, c.limite_diario,
               COALESCE(f.hoje, 0) AS hoje, COALESCE(f.abordados, 0) AS abordados,
               COALESCE(f.responderam, 0) AS responderam, COALESCE(f.audio_aceito, 0) AS audio_aceito,
               COALESCE(f.interessados, 0) AS interessados, COALESCE(f.vendas, 0) AS vendas,
               (SELECT COUNT(*) FROM fila WHERE campanha_id=c.id AND estado IN ('pendente', 'aberto')) AS pendentes,
               CASE c.modo WHEN 'automatico' THEN (
                   SELECT COUNT(*) FROM fila f JOIN leads l ON l.place_id=f.place_id
                   WHERE f.campanha_id=c.id AND f.estado='pendente' AND {cfg_prosp.AGUARDA_REVISAO}
               ) ELSE 0 END AS para_revisar
        FROM campanhas c JOIN modelos m ON m.id=c.modelo_id LEFT JOIN audios a ON a.id=c.audio_id
                         LEFT JOIN funis f ON f.campanha_id=c.id
        ORDER BY c.id DESC
    """, (hoje.isoformat(), (hoje + timedelta(days=1)).isoformat()))
    lista = []
    for campanha in campanhas:
        dados = dict(campanha)
        dados["funil"] = {
            campo: dados.pop(campo)
            for campo in ("abordados", "responderam", "audio_aceito", "interessados", "vendas")
        }
        dados["filtros"] = json.loads(dados["filtros"])
        lista.append(dados)
    return lista
