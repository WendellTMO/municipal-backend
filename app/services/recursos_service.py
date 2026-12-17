"""Chaves de recursos (feature flags) guardadas no banco.

Cada prefeitura tem as suas. Ligar ou desligar é um UPDATE na tabela `recurso`
(deploy/demo/recurso.sh), sem reiniciar a API. Cada processo (API e scheduler) guarda a leitura
por VALIDADE_S segundos: a mudança vale em até esse tempo.
"""

import time
from datetime import UTC, datetime
from typing import Any

from app.core.authz import get_user_or_404
from app.models.base import db
from app.models.recurso import Recurso
from app.models.rota import HorarioRota, Rota
from app.models.viagem import Viagem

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


def _valores() -> dict[tuple[str, str], bool]:
    agora = time.monotonic()
    lido_em = _cache["lido_em"]
    if lido_em is None or agora - lido_em > VALIDADE_S:
        valores: dict[tuple[str, str], bool] = {}
        for recurso in Recurso.query.all():
            valores[(str(recurso.prefeitura_id), recurso.nome)] = recurso.ligado
        _cache["valores"] = valores
        _cache["lido_em"] = agora
    return _cache["valores"]


def ligado(nome: str, prefeitura_id: Any) -> bool:
    return _valores().get((str(prefeitura_id), nome), False)


def ligado_na_viagem(nome: str, viagem_id: Any) -> bool:
    """Vale a chave da prefeitura da rota: o aluno da viagem pode ser de outra."""
    prefeitura_id = (
        db.session.query(Rota.prefeitura_id)
        .join(HorarioRota, HorarioRota.rota_id == Rota.id)
        .join(Viagem, Viagem.horario_rota_id == HorarioRota.id)
        .filter(Viagem.id == viagem_id)
        .scalar()
    )
    return ligado(nome, prefeitura_id)


def para_o_app(user_id: str) -> dict[str, bool]:
    prefeitura_id = get_user_or_404(user_id).prefeitura_id
    resposta: dict[str, bool] = {}
    for nome in EXPOSTOS_AO_APP:
        resposta[nome] = ligado(nome, prefeitura_id)
    return resposta


def definir(nome: str, prefeitura_id: Any, ligar: bool) -> None:
    """Liga ou desliga. Usado por testes; em produção, deploy/demo/recurso.sh."""
    recurso = db.session.get(Recurso, (prefeitura_id, nome))
    if recurso is None:
        recurso = Recurso(prefeitura_id=prefeitura_id, nome=nome)
        db.session.add(recurso)
    recurso.ligado = ligar
    recurso.atualizado_em = datetime.now(UTC)
    db.session.commit()
    limpar_cache()
