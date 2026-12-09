"""Handler HTTP privado da automação n8n (porta 8001, autenticado por X-LeadFlow-Token)."""
import hmac
import os
import random
import threading
import urllib.parse
from contextlib import closing
from http.server import ThreadingHTTPServer

from leadflow import automacao, config, db, relogio
from leadflow.http.base import BaseHandler, ServidorLocal
from leadflow.ia import cliente as ia_cliente
from leadflow.ia import prompts as ia_prompts
from leadflow.leads import classificacao
from leadflow.prospeccao import config as cfg_prosp
from leadflow.prospeccao import erros


class HandlerAuto(BaseHandler):
    ROTAS = {
        "/api/auto/reservar",
        "/api/auto/confirmar",
        "/api/auto/falhou",
        "/api/auto/conexao",
        "/api/auto/resposta",
        "/api/auto/preparar-audio",
    }

    def do_GET(self):
        self._tratar_rota(self.post_auto)

    def do_POST(self):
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
            with closing(db.conectar()) as con:
                dados = self._executar_disparo(con, caminho, d)
        except erros.ItemInexistente:
            return self.erro(404, "item_inexistente", "Item da fila não encontrado.")
        except erros.ConflitoProspeccao as e:
            return self.erro(409, e.codigo, str(e))
        except erros.EnvioInvalido as e:
            if str(e) == "lead_inexistente":
                return self.erro(404, "lead_inexistente", "Lead não encontrado.")
            return self.erro(409, "sem_celular", "Esse lead não tem um celular válido.")
        except ValueError as e:
            return self.erro(400, "auto_invalido", str(e))
        return self.responder(200, dados)

    @staticmethod
    def _executar_disparo(con, caminho: str, dados: dict) -> dict:
        if caminho == "/api/auto/reservar" and "item_id" not in dados:
            reserva = automacao.reservar(
                con, relogio.agora(), random.Random(), contextual=dados.get("followup_contextual") is True,
            )
            if reserva.get("motivo") == "conectando":
                reserva["motivo"] = "desconectado"
            return reserva
        if caminho == "/api/auto/conexao":
            conexao = automacao.registrar_conexao(con, dados.get("estado"), relogio.agora())
            return conexao | {"avisar": bool(conexao["pausou"])}
        if caminho == "/api/auto/resposta":
            resposta = automacao.registrar_resposta(
                con, dados.get("telefone"), dados.get("texto"), dados.get("id_externo"),
                tipo=dados.get("tipo", "texto"), normalizar=classificacao.whatsapp, instante=relogio.agora(),
            )
            if (resposta.get("status") == "respondeu" and resposta.get("mensagem_id")
                    and cfg_prosp.ler_config(con)["ia_classificar_respostas"] and config.chave("RIVER_API_KEY")):
                iniciar_classificacao(resposta["place_id"], resposta["mensagem_id"])
            return resposta
        item_id, chave_envio = dados.get("item_id"), dados.get("chave")
        if type(item_id) is not int or not 1 <= item_id < 2**63:
            raise ValueError("Informe um identificador válido do item.")
        if not isinstance(chave_envio, str) or not chave_envio.strip():
            raise ValueError("Informe a chave do item reservado.")
        if caminho == "/api/auto/reservar":
            return automacao.revalidar_followup(con, item_id, chave_envio, relogio.agora())
        if caminho == "/api/auto/preparar-audio":
            return automacao.preparar_audio(con, item_id, chave_envio)
        if caminho == "/api/auto/confirmar":
            return automacao.confirmar(con, item_id, chave_envio, dados.get("texto"), dados.get("id_externo"))
        automacao.falhou(con, item_id, chave_envio, dados.get("motivo"), dados.get("detalhe", ""))
        return {"ok": True}


def classificar_resposta(place_id: str, mensagem_id: int) -> str | None:
    """Pede à IA a classificação da resposta e aplica fora de qualquer transação aberta durante a chamada."""
    try:
        with closing(db.conectar()) as con:
            historico = automacao.conversa_para_classificar(con, place_id, mensagem_id)
        if not historico:
            return None
        classe = ia_cliente.classe_resposta(ia_cliente.perguntar_ia(ia_prompts.prompt_classificar(historico)))
        with closing(db.conectar()) as con:
            return automacao.aplicar_classificacao(con, place_id, mensagem_id, classe, relogio.agora())
    except Exception as e:  # a classificação é um extra: uma falha da IA nunca afeta a resposta já registrada
        print(f"Não foi possível classificar a resposta com a IA: {e}")
        return None


def iniciar_classificacao(place_id: str, mensagem_id: int) -> None:
    """Roda em segundo plano para o n8n não esperar a IA."""
    threading.Thread(target=classificar_resposta, args=(place_id, mensagem_id), daemon=True).start()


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
        servidor = ServidorLocal((host, porta), HandlerAuto)
    except (OSError, OverflowError, ValueError):
        print("Não foi possível abrir a porta do disparo automático (ela pode já estar em uso). Confira LEADFLOW_AUTO_HOST e LEADFLOW_AUTO_PORTA.")
        return None
    servidor.token_auto = token.encode("utf-8")
    threading.Thread(target=servidor.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
    return servidor
