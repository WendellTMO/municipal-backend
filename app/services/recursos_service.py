"""Chaves de recursos (feature flags) guardadas no banco.

Ligar ou desligar é um UPDATE na tabela `recurso`, sem reiniciar a API. Cada processo (API e
scheduler) guarda a leitura por VALIDADE_S segundos: a mudança vale em até esse tempo.
"""

import time
from datetime import UTC, datetime

from app.models.base import db
from app.models.recurso import Recurso

LOCALIZACAO_COLABORATIVA = "localizacao_colaborativa"
DISPENSAR_RESPONSAVEL = "dispensar_responsavel"
# Botão de feedback e aviso de beta-tester: parte da demo, desligados fora dela.
BETA_TESTER = "beta_tester"
# Painel de acompanhamento da demo. Quem abre é definido por PAINEL_EMAIL.
PAINEL_DEMO = "painel_demo"

# O app lê só estes. O resto é decisão do servidor.
EXPOSTOS_AO_APP = (LOCALIZACAO_COLABORATIVA, BETA_TESTER, PAINEL_DEMO)

VALIDADE_S = 30

_cache: dict = {"lido_em": None, "valores": {}}


def limpar_cache() -> None:
    _cache["lido_em"] = None
    _cache["valores"] = {}


def _valores() -> dict[str, bool]:
    agora = time.monotonic()
    lido_em = _cache["lido_em"]
    if lido_em is None or agora - lido_em > VALIDADE_S:
        valores: dict[str, bool] = {}
        for nome, ligado in db.session.query(Recurso.nome, Recurso.ligado).all():
            valores[nome] = ligado
        _cache["valores"] = valores
        _cache["lido_em"] = agora
    return _cache["valores"]


def ligado(nome: str) -> bool:
    return _valores().get(nome, False)


def para_o_app() -> dict[str, bool]:
    valores = _valores()
    resposta: dict[str, bool] = {}
    for nome in EXPOSTOS_AO_APP:
        resposta[nome] = valores.get(nome, False)
    return resposta


def definir(nome: str, ligar: bool) -> None:
    """Liga ou desliga. Usado por testes e scripts; em produção basta um UPDATE."""
    recurso = db.session.get(Recurso, nome)
    if recurso is None:
        recurso = Recurso(nome=nome)
        db.session.add(recurso)
    recurso.ligado = ligar
    recurso.atualizado_em = datetime.now(UTC)
    db.session.commit()
    limpar_cache()
