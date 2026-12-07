"""Fonte única de relógio do sistema (centralizada para facilitar testes determinísticos)."""
from datetime import datetime


def agora() -> datetime:
    return datetime.now()
