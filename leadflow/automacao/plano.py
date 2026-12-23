"""O que o disparo vai fazer em seguida, em números, para a tela Início. Só lê: não reserva nem muda nada."""
from datetime import datetime, time, timedelta

from leadflow.automacao import estado as est
from leadflow.prospeccao import config as cfg_prosp
from leadflow.prospeccao import fila

DIAS_A_FRENTE = 15


def _proximo_periodo(config: dict, instante: datetime, *, pular_hoje: bool) -> tuple[datetime, datetime, float] | None:
    """(começo, fim, minutos de envio) do próximo dia em que o chip trabalha, contando só o que ainda falta."""
    for dia in range(1 if pular_hoje else 0, DIAS_A_FRENTE):
        data = instante.date() + timedelta(days=dia)
        periodos = []
        for inicio, fim in cfg_prosp.janelas_config(config["auto_janelas"]):
            comeco = max(datetime.combine(data, time.fromisoformat(inicio)), instante)
            termino = datetime.combine(data, time.fromisoformat(fim))
            if comeco < termino and est.dentro_da_janela(config, comeco):
                periodos.append((comeco, termino))
        if periodos:
            minutos = sum((fim - comeco).total_seconds() / 60 for comeco, fim in periodos)
            return min(p[0] for p in periodos), max(p[1] for p in periodos), minutos
    return None


def plano_disparo(con, instante: datetime) -> dict:
    """Primeiras mensagens do próximo dia de envio. Com tudo pausado, conta como se você clicasse em Iniciar."""
    config = cfg_prosp.ler_config(con)
    campanhas = con.execute("""
        SELECT id, estado, pausa_motivo, limite_diario FROM campanhas
        WHERE modo='automatico' AND estado IN ('ativa', 'pausada') ORDER BY id
    """).fetchall()
    ativas = [c for c in campanhas if c["estado"] == "ativa"]
    consideradas = ativas or campanhas
    leads = {r["place_id"]: r for r in con.execute("""
        SELECT place_id, nome, nota, avaliacoes FROM leads WHERE tipo<>'site_ruim' OR site_decisao='mandar'
    """)}
    prontos = [leads[item["place_id"]]["nome"] for c in consideradas for item in fila._itens_pendentes(con, c["id"])
               if item["place_id"] in leads and cfg_prosp.atende_minimo(leads[item["place_id"]], config)
               and fila._motivo_item(con, item) is None]

    def saldo_hoje() -> int:
        limites = [fila._limite_fila(con, c["id"], c["limite_diario"], hoje=instante.date()) for c in consideradas]
        return max(0, min(config["auto_limite_diario"] - est._envios_do_chip_hoje(con, instante),
                          config["limite_global"] - fila.abordagens_hoje(con, hoje=instante.date()),
                          sum(max(0, limite - usados) for _, usados, limite in limites)))

    saldo = saldo_hoje()
    periodo = _proximo_periodo(config, instante, pular_hoje=not saldo)
    if periodo is not None and periodo[0].date() != instante.date():
        saldo = min(config["auto_limite_diario"], config["limite_global"], sum(c["limite_diario"] for c in consideradas))
    intervalo = (config["auto_intervalo_min"] + config["auto_intervalo_max"]) / 2
    return {
        "automaticas": [{"id": c["id"], "estado": c["estado"], "motivo": c["pausa_motivo"]} for c in campanhas],
        "rodando": bool(ativas),
        "conexao": est.ler_estado(con, "conexao_estado", "close"),
        "enviadas_hoje": est._envios_do_chip_hoje(con, instante),
        "limite": config["auto_limite_diario"],
        "prontos": len(prontos),
        "proximos": prontos[:5],
        "agora": periodo is not None and periodo[0] == instante,
        "data": periodo[0].date().isoformat() if periodo else None,
        "inicio": periodo[0].strftime("%H:%M") if periodo else None,
        "fim": periodo[1].strftime("%H:%M") if periodo else None,
        "quantas": min(len(prontos), saldo, int(periodo[2] / intervalo) + 1) if periodo else 0,
        "intervalo": [config["auto_intervalo_min"], config["auto_intervalo_max"]],
        "ia": "sozinha" if config["ia_conversa"] and config["ia_sozinha"] else
              "aprovacao" if config["ia_conversa"] else "desligada",
        "ia_ate": config["ia_ate"],
        "followup": bool(config["auto_followup_ativo"]),
    }
