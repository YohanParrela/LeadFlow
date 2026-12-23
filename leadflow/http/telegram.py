"""Aprovação das respostas da IA pelo Telegram (só stdlib, por long polling: nenhuma porta aberta)."""
import json
import re
import threading
import time
import urllib.request
from contextlib import closing

from leadflow import automacao, config, db, relogio
from leadflow.prospeccao.erros import ConflitoProspeccao

API = "https://api.telegram.org/bot{}/{}"
TITULOS = {
    "dono": "É o dono ou responsável", "atendente": "É atendente", "quem_e": "Quer saber quem é", "explicar": "Não entendeu o que você faz",
    "robo": "Perguntou se é robô", "insistir": "Disse não, insistir uma vez", "recusa": "Não quer", "pediu_exemplo": "Quer ver o exemplo",
    "preco": "Perguntou preço", "fechar": "Quer fechar ou marcar",
}


def configurado() -> bool:
    return bool(config.chave("TELEGRAM_BOT_TOKEN") and re.fullmatch(r"\d+", config.chave("TELEGRAM_CHAT_ID") or ""))


def chamar(metodo: str, espera: int = 15, **dados):
    req = urllib.request.Request(API.format(config.chave("TELEGRAM_BOT_TOKEN"), metodo),
                                 data=json.dumps(dados).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=espera) as r:
        return json.load(r)["result"]


def _mandar(texto: str, **extra) -> int:
    return chamar("sendMessage", chat_id=int(config.chave("TELEGRAM_CHAT_ID")), text=texto[:4000], **extra)["message_id"]


def _texto_aviso(r: dict) -> str:
    partes = [f"{r['nome']} · {r['cidade'] or ''}".strip(" ·"), f"Cliente: {r['mensagem'][:1500]}"]
    if r["situacao"] in TITULOS:
        partes.append(f"Situação: {TITULOS[r['situacao']]}")
    if r["resumo"]:
        partes.append(r["resumo"])
    if r["estado"] == "aguardando":
        partes.append(f"Resposta sugerida:\n{r['texto']}")
    else:
        partes.append(f"Agora é com você. A IA não vai responder.\nhttps://wa.me/{r['destinatario']}")
    return "\n\n".join(partes)


def avisar_pendentes(con) -> None:
    """Só a thread do Telegram manda avisos, então nenhum sai repetido; o que falhar sai na próxima volta."""
    for r in automacao.conversa.sem_aviso(con):
        botoes = {}
        if r["estado"] == "aguardando":
            botoes = {"reply_markup": {"inline_keyboard": [[
                {"text": nome, "callback_data": f"{acao}:{r['id']}"}
                for nome, acao in (("Enviar", "enviar"), ("Corrigir", "corrigir"), ("Eu respondo", "assumir"))
            ]]}}
        automacao.conversa.guardar_telegram(con, r["id"], _mandar(_texto_aviso(r), **botoes))
    for f in automacao.conversa.nao_enviadas(con):
        motivo = {"conversa_andou": "a conversa mudou depois da aprovação", "descadastrado": "o cliente pediu para sair",
                  "sem_whatsapp": "o número não tem WhatsApp"}.get(f["motivo"], "houve um erro no envio")
        if f["estado"] == "incerto":
            motivo = "não sei se saiu. Confira no celular do chip"
        _mandar(f"Resposta para {f['nome']} não confirmada: {motivo}.\n\n{f['texto']}")
        automacao.conversa.marcar_falha_avisada(con, f["id"])


def tratar(con, atualizacao: dict) -> None:
    """Executa um toque de botão ou uma correção. Ignora qualquer conversa que não seja a do usuário."""
    dono = int(config.chave("TELEGRAM_CHAT_ID"))
    toque, msg = atualizacao.get("callback_query"), atualizacao.get("message")
    if ((toque or msg or {}).get("from") or {}).get("id") != dono:
        return
    try:
        if toque:
            acao, _, numero = str(toque.get("data") or "").partition(":")
            if acao not in ("enviar", "corrigir", "assumir") or not re.fullmatch(r"\d{1,18}", numero):
                return
            rascunho = int(numero)
            if acao == "corrigir":
                automacao.conversa._rascunho_aguardando(con, rascunho)
                pedido = _mandar("Responda esta mensagem com o texto certo. Ele vai direto para o cliente.",
                                 reply_markup={"force_reply": True})
                automacao.conversa.guardar_telegram(con, rascunho, pedido)
                aviso = "Escreva o texto certo."
            elif acao == "assumir":
                automacao.conversa.descartar(con, rascunho, relogio.agora())
                aviso = "Certo, essa conversa é sua."
            else:
                automacao.conversa.aprovar(con, rascunho, relogio.agora())
                aviso = "Aprovada. Sai no horário do chip."
        elif msg.get("reply_to_message") and msg.get("text"):
            rascunho = automacao.conversa.rascunho_do_telegram(con, msg["reply_to_message"]["message_id"])
            if rascunho is None:
                return
            automacao.conversa.aprovar(con, rascunho, relogio.agora(), msg["text"])
            aviso = "Texto corrigido e aprovado. Sai no horário do chip."
        else:
            return
    except (ConflitoProspeccao, ValueError) as e:
        aviso = str(e)
    if toque:
        # O balão do Telegram some e expira; a mensagem fica como registro do que foi decidido.
        try:
            chamar("answerCallbackQuery", callback_query_id=toque["id"], text=aviso[:200])
        except OSError:
            pass
        if acao == "corrigir":
            return
    _mandar(aviso)


def _escutar() -> None:
    proxima = 0
    while True:
        try:
            with closing(db.conectar()) as con:
                avisar_pendentes(con)
            for a in chamar("getUpdates", 25, offset=proxima, timeout=10, allowed_updates=["message", "callback_query"]):
                proxima = a["update_id"] + 1
                with closing(db.conectar()) as con:
                    tratar(con, a)
        except Exception as e:  # sem rede ou token errado: a escuta continua tentando e nunca derruba o painel
            print(f"Telegram indisponível: {type(e).__name__}")
            time.sleep(10)


def iniciar() -> bool:
    if not configurado():
        return False
    threading.Thread(target=_escutar, daemon=True).start()
    return True
