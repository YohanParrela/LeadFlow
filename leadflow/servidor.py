"""Inicialização dos servidores HTTP (painel na porta 8000 e disparo automático na porta 8001)."""
from leadflow import config, db
from leadflow.http import telegram
from leadflow.http.automacao_api import iniciar_servidor_auto
from leadflow.http.base import ServidorLocal
from leadflow.http.painel import Handler


def main() -> None:
    db.mover_dados_da_raiz()
    db.conectar().close()
    db.fazer_backup()
    try:
        servidor = ServidorLocal(("127.0.0.1", config.PORTA), Handler)
    except OSError:
        print(f"A porta {config.PORTA} já está em uso. O LeadFlow provavelmente já está aberto em outro terminal.")
        raise SystemExit(1) from None
    servidor_auto = None
    try:
        with servidor:
            servidor_auto = iniciar_servidor_auto()
            if servidor_auto is None:
                print("Disparo automático desligado.")
            else:
                host, porta = servidor_auto.server_address
                print(f"Disparo automático ligado em http://{host}:{porta}")
                if telegram.iniciar():
                    print("Aprovação pelo Telegram ligada.")
            print(f"LeadFlow rodando em http://127.0.0.1:{config.PORTA}  (Ctrl+C para sair)")
            servidor.serve_forever()
    except KeyboardInterrupt:
        print("LeadFlow parado.")
    finally:
        if servidor_auto is not None:
            servidor_auto.shutdown()
            servidor_auto.server_close()
