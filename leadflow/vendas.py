"""Vendas: valor do site, mensalidade e quanto já entrou. Valores sempre em centavos."""
import re
from datetime import date

ESQUEMA = """
CREATE TABLE vendas (
  id INTEGER PRIMARY KEY,
  place_id TEXT NOT NULL UNIQUE REFERENCES leads(place_id),
  valor_site INTEGER NOT NULL CHECK (valor_site > 0),
  mensalidade INTEGER NOT NULL DEFAULT 0 CHECK (mensalidade >= 0),
  vendido_em TEXT NOT NULL,
  mensalidade_fim TEXT NOT NULL DEFAULT ''
)
"""


class VendaInvalida(ValueError):
    """Dados da venda faltando ou fora do formato."""


def _inteiro(v, minimo):
    return type(v) is int and v >= minimo


def _data(v, vazia=False):
    if vazia and v == "":
        return True
    if not isinstance(v, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d", v):
        return False
    try:
        date.fromisoformat(v)
    except ValueError:
        return False
    return True


REGRAS = {
    "valor_site": lambda v: _inteiro(v, 1),
    "mensalidade": lambda v: _inteiro(v, 0),
    "vendido_em": _data,
    "mensalidade_fim": lambda v: _data(v, vazia=True),
}


def validar(d, *, parcial=False) -> dict:
    if not isinstance(d, dict):
        raise VendaInvalida("venda_invalida")
    limpo = {k: d[k] for k in REGRAS if k in d}
    if not parcial and "valor_site" not in limpo:
        raise VendaInvalida("venda_sem_valor")
    for k, v in limpo.items():
        if not REGRAS[k](v):
            raise VendaInvalida("venda_invalida")
    return limpo


def existe(con, place_id: str) -> bool:
    return con.execute("SELECT 1 FROM vendas WHERE place_id=?", (place_id,)).fetchone() is not None


def gravar(con, place_id: str, d: dict, hoje: date) -> None:
    """Cria ou atualiza a venda do lead, dentro da transação de quem chama."""
    ja_existe = existe(con, place_id)
    campos = validar(d, parcial=ja_existe)
    hoje_iso = hoje.isoformat()
    if campos.get("vendido_em", hoje_iso) > hoje_iso:
        raise VendaInvalida("venda_invalida")
    if ja_existe:
        if campos:
            sets = ", ".join(f"{k}=?" for k in campos)  # chaves vêm de REGRAS, não do usuário
            con.execute(f"UPDATE vendas SET {sets} WHERE place_id=?", (*campos.values(), place_id))
        return
    campos.setdefault("vendido_em", hoje_iso)
    colunas = ", ".join(campos)
    con.execute(
        f"INSERT INTO vendas (place_id, {colunas}) VALUES (?{', ?' * len(campos)})",
        (place_id, *campos.values()),
    )


def _mes(d: date) -> int:
    return d.year * 12 + d.month


def meses_de_mensalidade(vendido_em: date, fim: date | None, ate: date) -> int:
    """Meses pagos: do mês seguinte à venda até o mês de `ate` (ou do encerramento, que ainda conta)."""
    ultimo = _mes(ate) if fim is None else min(_mes(ate), _mes(fim))
    return max(0, ultimo - _mes(vendido_em))


def resumo(con, hoje: date) -> dict:
    mes_hoje = _mes(hoje)
    mes = {"total": 0, "sites": 0, "mensalidades": 0, "qtd_sites": 0}
    total, ativas, lista = 0, {"valor": 0, "clientes": 0}, []
    for r in con.execute("""
        SELECT v.place_id, l.nome, l.cidade, v.vendido_em, v.valor_site, v.mensalidade, v.mensalidade_fim
        FROM vendas v JOIN leads l USING (place_id) WHERE l.status='vendido'
        ORDER BY v.vendido_em DESC, v.id DESC
    """):
        v = dict(r)
        lista.append(v)
        vendido = date.fromisoformat(v["vendido_em"])
        if vendido > hoje:
            continue
        fim = date.fromisoformat(v["mensalidade_fim"]) if v["mensalidade_fim"] else None
        total += v["valor_site"] + v["mensalidade"] * meses_de_mensalidade(vendido, fim, hoje)
        if _mes(vendido) == mes_hoje:
            mes["sites"] += v["valor_site"]
            mes["qtd_sites"] += 1
        sem_fim_ate_hoje = fim is None or _mes(fim) >= mes_hoje
        if _mes(vendido) < mes_hoje and sem_fim_ate_hoje:
            mes["mensalidades"] += v["mensalidade"]
        if v["mensalidade"] > 0 and fim is None:  # encerrada não entra mais, mesmo pagando este mês
            ativas["valor"] += v["mensalidade"]
            ativas["clientes"] += 1
    mes["total"] = mes["sites"] + mes["mensalidades"]
    sem_valor = [dict(r) for r in con.execute("""
        SELECT place_id, nome, cidade FROM leads
        WHERE status='vendido' AND place_id NOT IN (SELECT place_id FROM vendas) ORDER BY nome
    """)]
    return {"mes": mes, "total": total, "ativas": ativas, "vendas": lista, "sem_valor": sem_valor}
