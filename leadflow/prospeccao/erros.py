"""Exceções de domínio da prospecção."""


class EnvioInvalido(ValueError):
    """O lead da confirmação não existe ou não tem celular."""


class EnvioInexistente(LookupError):
    """Não há envio confirmado com essa chave (ou ele já foi desfeito)."""


class NomeModeloEmUso(ValueError):
    """Já existe um modelo ativo com esse nome."""


class CampanhaInexistente(LookupError):
    """A campanha solicitada não existe."""


class ConflitoProspeccao(ValueError):
    """Violação de regra de estado ou concorrência na fila/campanha (HTTP 409)."""

    def __init__(self, codigo: str, texto: str):
        super().__init__(texto)
        self.codigo = codigo


class ItemInexistente(LookupError):
    """O item solicitado não existe na fila."""
