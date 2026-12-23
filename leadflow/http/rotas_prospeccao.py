"""Rotas HTTP (porta 8000) do domínio Prospecção: config, automação, modelos, áudios, campanhas e fila."""
import re
import urllib.parse
from contextlib import closing
from functools import partial

from leadflow import automacao, db, relogio
from leadflow.http.base import ErroHTTP, id_sqlite
from leadflow.leads import classificacao, repositorio
from leadflow.prospeccao import audios, campanhas
from leadflow.prospeccao import config as cfg_prosp
from leadflow.prospeccao import erros, fila, modelos


def get_prospeccao(handler, url, q: dict) -> bool:
    if url.path == "/api/config":
        with closing(db.conectar()) as con:
            dados = cfg_prosp.ler_config(con)
        handler.responder(200, dados)
        return True
    if url.path == "/api/automacao":
        with closing(db.conectar()) as con:
            dados = automacao.estado_automacao(con, relogio.agora())
        handler.responder(200, dados)
        return True
    if url.path == "/api/modelos":
        try:
            dias_q = q.get("dias_retorno")
            dias_val = None
            if dias_q is not None and dias_q != "":
                if not re.fullmatch(r"\d+", dias_q):
                    raise ValueError("Informe o dia do retorno entre 1 e 365.")
                dias_val = int(dias_q)
            with closing(db.conectar()) as con:
                lista = modelos.listar_modelos(con, q.get("etapa"), q.get("arquivados") == "1", dias_val)
        except ValueError as e:
            handler.erro(400, "modelo_invalido", str(e))
            return True
        handler.responder(200, lista)
        return True
    if url.path == "/api/audios":
        with closing(db.conectar()) as con:
            lista = audios.listar_audios(con, q.get("arquivados") == "1")
        handler.responder(200, lista)
        return True
    m = re.fullmatch(r"/api/audios/([0-9]+)/arquivo", url.path)
    if m:
        audio_id = id_sqlite(m[1])
        if audio_id is None:
            handler.erro(404, "audio_inexistente", "Áudio não encontrado.")
            return True
        try:
            with closing(db.conectar()) as con:
                encontrado = audios.arquivo_audio(con, audio_id)
        except ValueError as e:
            handler.erro(409, "arquivo_audio", str(e))
            return True
        if encontrado is None:
            handler.erro(404, "audio_inexistente", "Áudio não encontrado.")
            return True
        dados, mime = encontrado
        handler.responder(200, dados, mime, {"Cache-Control": "no-store"})
        return True
    if url.path == "/api/campanhas":
        with closing(db.conectar()) as con:
            lista = campanhas.listar_campanhas(con)
        handler.responder(200, lista)
        return True
    m = re.fullmatch(r"/api/campanhas/([0-9]+)/enviados", url.path)
    if m:
        campanha_id = id_sqlite(m[1])
        try:
            if campanha_id is None:
                raise erros.CampanhaInexistente
            with closing(db.conectar()) as con:
                dados = fila.enviados_campanha(con, campanha_id)
        except erros.CampanhaInexistente:
            handler.erro(404, "campanha_inexistente", "Campanha não encontrada.")
            return True
        handler.responder(200, dados)
        return True
    m = re.fullmatch(r"/api/campanhas/([0-9]+)/revisar", url.path)
    if m:
        campanha_id = id_sqlite(m[1])
        try:
            if campanha_id is None:
                raise erros.CampanhaInexistente
            with closing(db.conectar()) as con:
                dados = campanhas.sites_para_revisar(con, campanha_id)
        except erros.CampanhaInexistente:
            handler.erro(404, "campanha_inexistente", "Campanha não encontrada.")
            return True
        handler.responder(200, dados)
        return True
    m = re.fullmatch(r"/api/campanhas/([0-9]+)/proximo", url.path)
    if m:
        campanha_id = id_sqlite(m[1])
        try:
            if campanha_id is None:
                raise erros.CampanhaInexistente
            with closing(db.conectar()) as con:
                dados = fila.proximo_item(con, campanha_id, classificacao.whatsapp)
        except erros.CampanhaInexistente:
            handler.erro(404, "campanha_inexistente", "Campanha não encontrada.")
            return True
        handler.responder(200, dados)
        return True
    if url.path == "/api/sites/revisar":
        with closing(db.conectar()) as con:
            dados = campanhas.todos_sites_para_revisar(con, classificacao.whatsapp)
        handler.responder(200, dados)
        return True
    return False


def _post_campanha(handler, alvo, atualizar: bool) -> None:
    d = handler.ler_json()
    filtrar = partial(repositorio.filtrar_leads, limite=None)
    try:
        with closing(db.conectar()) as con:
            if alvo is None:
                dados = campanhas.criar_campanha(
                    con, d.get("nome"), d.get("modelo_id"), d.get("audio_id"),
                    d.get("filtros", {}), d.get("limite_diario"), filtrar,
                    modo=d.get("modo", "manual"),
                )
            elif alvo == "previa":
                dados = campanhas.previa_campanha(con, d.get("filtros", {}), filtrar)
            else:
                campanha_id = id_sqlite(alvo)
                if campanha_id is None:
                    raise erros.CampanhaInexistente
                if atualizar:
                    dados = {"adicionados": campanhas.atualizar_fila(con, campanha_id, filtrar)}
                elif campanhas.editar_campanha(con, campanha_id, d):
                    dados = {"ok": True}
                else:
                    raise erros.CampanhaInexistente
    except erros.CampanhaInexistente:
        return handler.erro(404, "campanha_inexistente", "Campanha não encontrada.")
    except erros.ConflitoProspeccao as e:
        return handler.erro(409, e.codigo, str(e))
    except ValueError as e:
        return handler.erro(400, "campanha_invalida", str(e))
    handler.responder(200, dados)


def _post_controle_campanha(handler, campanha_id: int | None, acao: str) -> None:
    handler.ler_json()
    try:
        if campanha_id is None:
            raise erros.CampanhaInexistente
        with closing(db.conectar()) as con:
            controlar = automacao.iniciar_campanha if acao == "iniciar" else automacao.pausar_campanha
            controlar(con, campanha_id)
    except erros.CampanhaInexistente:
        return handler.erro(404, "campanha_inexistente", "Campanha não encontrada.")
    except erros.ConflitoProspeccao as e:
        return handler.erro(409, e.codigo, str(e))
    handler.responder(200, {"ok": True})


def _post_fila(handler, item_id: int | None, acao: str) -> None:
    d = handler.ler_json()
    try:
        if item_id is None:
            raise erros.ItemInexistente
        with closing(db.conectar()) as con:
            dados = {"ok": True}
            if acao == "abrir":
                dados = fila.abrir_item(con, item_id, d.get("texto"))
            elif acao == "confirmar":
                dados = fila.confirmar_item(con, item_id, d.get("chave"), d.get("texto"))
            elif acao == "desistir":
                fila.desistir_item(con, item_id)
            elif acao == "incerto":
                dados = automacao.resolver_incerto(con, item_id, d.get("saiu"))
            else:
                fila.pular_item(con, item_id, d.get("motivo"))
    except erros.ItemInexistente:
        return handler.erro(404, "item_inexistente", "Item da fila não encontrado.")
    except erros.ConflitoProspeccao as e:
        return handler.erro(409, e.codigo, str(e))
    except erros.EnvioInvalido as e:
        if str(e) == "lead_inexistente":
            return handler.erro(404, "lead_inexistente", "Lead não encontrado.")
        return handler.erro(409, "sem_celular", "Esse lead não tem um telefone válido.")
    except ValueError as e:
        return handler.erro(400, "fila_invalida", str(e))
    handler.responder(200, dados)


def post_prospeccao(handler, url) -> bool:
    if url.path == "/api/envios/desfazer":
        d = handler.ler_json()
        try:
            with closing(db.conectar()) as con:
                dados = fila.desfazer_envio(con, d.get("chave"))
        except erros.EnvioInexistente:
            handler.erro(404, "envio_inexistente", "Esse envio não existe ou já foi desfeito.")
            return True
        except ValueError as e:
            handler.erro(400, "envio_invalido", str(e))
            return True
        handler.responder(200, dados)
        return True
    m_fila = re.fullmatch(r"/api/fila/([0-9]+)/(abrir|confirmar|desistir|pular|incerto)", url.path)
    if m_fila:
        _post_fila(handler, id_sqlite(m_fila[1]), m_fila[2])
        return True
    controle = re.fullmatch(r"/api/campanhas/([0-9]+)/(iniciar|pausar)", url.path)
    if controle:
        _post_controle_campanha(handler, id_sqlite(controle[1]), controle[2])
        return True
    m = re.fullmatch(r"/api/campanhas/([0-9]+)/excluir", url.path)
    if m:
        campanha_id = id_sqlite(m[1])
        try:
            with closing(db.conectar()) as con:
                if campanha_id is None or not campanhas.excluir_campanha(con, campanha_id):
                    handler.erro(404, "campanha_inexistente", "Campanha não encontrada.")
                    return True
        except erros.ConflitoProspeccao as e:
            handler.erro(409, e.codigo, str(e))
            return True
        handler.responder(200, {"ok": True})
        return True
    campanha = re.fullmatch(r"/api/campanhas(?:/(previa|[0-9]+)(/atualizar-fila)?)?", url.path)
    if campanha and (campanha[1], campanha[2]) != ("previa", "/atualizar-fila"):
        _post_campanha(handler, campanha[1], campanha[2] is not None)
        return True
    if url.path == "/api/audios":
        try:
            if handler.headers.get_content_type() == "application/octet-stream":
                qs = urllib.parse.parse_qs(url.query)
                arquivo = qs.get("arquivo", [None])[0]
                nome_audio = qs.get("nome", [None])[0]
                erro = ErroHTTP(400, "audio_invalido", "O arquivo de áudio chegou incompleto.")
                corpo = handler.ler_corpo(audios.LIMITE_AUDIO, erro, "O áudio excede o limite de 10 MB.")
                with closing(db.conectar()) as con:
                    audio = audios.salvar_upload_audio(con, arquivo, corpo, nome=nome_audio)
                handler.responder(200, audio)
                return True
            d = handler.ler_json()
            with closing(db.conectar()) as con:
                audio_id = audios.cadastrar_audio(con, d.get("nome"), d.get("arquivo"))
        except OSError:
            handler.erro(500, "arquivo_audio", "Não foi possível salvar o arquivo na pasta audios.")
            return True
        except ValueError as e:
            handler.erro(400, "audio_invalido", str(e))
            return True
        handler.responder(200, {"id": audio_id})
        return True
    m = re.fullmatch(r"/api/audios/([0-9]+)", url.path)
    if m:
        audio_id = id_sqlite(m[1])
        d = handler.ler_json()
        try:
            with closing(db.conectar()) as con:
                if audio_id is None or not audios.editar_audio(con, audio_id, d):
                    handler.erro(404, "audio_inexistente", "Áudio não encontrado.")
                    return True
        except ValueError as e:
            handler.erro(400, "audio_invalido", str(e))
            return True
        handler.responder(200, {"ok": True})
        return True
    m = re.fullmatch(r"/api/modelos(?:/([0-9]+))?", url.path)
    if m:
        d = handler.ler_json()
        modelo_id = id_sqlite(m[1]) if m[1] is not None else None
        try:
            with closing(db.conectar()) as con:
                if m[1] is None:
                    novo = modelos.criar_modelo(
                        con, d.get("nome"), d.get("etapa"), d.get("texto"), d.get("dias_retorno"),
                        contexto_retorno=d.get("contexto_retorno"), dias_situacao=d.get("dias_situacao"),
                    )
                    handler.responder(200, {"id": novo})
                    return True
                if modelo_id is None or not modelos.editar_modelo(con, modelo_id, d):
                    handler.erro(404, "modelo_inexistente", "Mensagem não encontrada.")
                    return True
        except erros.NomeModeloEmUso as e:
            handler.erro(409, "modelo_duplicado", str(e))
            return True
        except ValueError as e:
            handler.erro(400, "modelo_invalido", str(e))
            return True
        handler.responder(200, {"ok": True})
        return True
    if url.path == "/api/config":
        d = handler.ler_json()
        try:
            with closing(db.conectar()) as con:
                dados = cfg_prosp.salvar_config(con, d)
        except ValueError as e:
            handler.erro(400, "config_invalida", str(e))
            return True
        handler.responder(200, dados)
        return True
    return False
