"""Demo: dados do painel de acompanhamento (/v1/painel/dados) de acompanhamento, só leitura e de uma pessoa só.

Abre quem é gestor, tem o e-mail igual a PAINEL_EMAIL (vazio: ninguém) e com a chave painel_demo.
"""

import os
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func

from app.core.authz import get_gestor_or_403
from app.core.exceptions import ForbiddenError, NotFoundError
from app.models.base import db
from app.models.convite import Convite
from app.models.feedback import Feedback
from app.models.rota import HorarioRota, Rota
from app.models.telemetria import EventoTelemetria
from app.models.user import Aluno, User
from app.models.viagem import AlunosConfirmados, Viagem, ViagemEventoAluno
from app.services import recursos_service

MAXIMO_DE_RELATOS = 30
JANELA_DAS_FALHAS = timedelta(hours=24)


def resumo(user_id: str) -> dict[str, Any]:
    gestor = get_gestor_or_403(user_id, "Este painel é de acesso restrito")
    dono = os.getenv("PAINEL_EMAIL", "").strip().lower()
    if not dono or gestor.email.lower() != dono:
        raise ForbiddenError("Este painel é de acesso restrito")
    if not recursos_service.ligado(recursos_service.PAINEL_DEMO):
        raise NotFoundError("O painel da demo está desligado")
    prefeitura_id = gestor.prefeitura_id
    alunos = Aluno.query.filter_by(prefeitura_id=prefeitura_id).order_by(Aluno.created_at).all()
    nomes = {}
    for aluno in alunos:
        nomes[aluno.id] = aluno.nome
    return {
        "gerado_em": datetime.now(UTC).isoformat(),
        "convites": _convites(prefeitura_id),
        "alunos": _alunos(alunos),
        "viagens": _viagens_de_hoje(prefeitura_id),
        "relatos": _relatos(prefeitura_id),
        "falhas": _falhas(nomes),
    }


def _iso(momento: datetime | None) -> str | None:
    return momento.isoformat() if momento else None


def _convites(prefeitura_id: Any) -> dict[str, Any]:
    contagem: dict[str, int] = {}
    aguardando = []
    for convite in (
        Convite.query.filter_by(prefeitura_id=prefeitura_id).order_by(Convite.nome).all()
    ):
        contagem[convite.status] = contagem.get(convite.status, 0) + 1
        if convite.status == "ENVIADO":
            aguardando.append({"nome": convite.nome, "enviado_em": _iso(convite.enviado_em)})
    return {"contagem": contagem, "aguardando": aguardando}


def _alunos(alunos: list[Aluno]) -> list[dict[str, Any]]:
    ids = [aluno.id for aluno in alunos]
    ultimos: dict[Any, EventoTelemetria] = {}
    consulta = (
        EventoTelemetria.query.filter(EventoTelemetria.usuario_id.in_(ids))
        .order_by(EventoTelemetria.usuario_id, EventoTelemetria.ocorrido_em.desc())
        .distinct(EventoTelemetria.usuario_id)
    )
    for evento in consulta.all():
        ultimos[evento.usuario_id] = evento
    linhas = []
    for aluno in alunos:
        ultimo = ultimos.get(aluno.id)
        linhas.append(
            {
                "nome": aluno.nome,
                "desde": _iso(aluno.created_at),
                "situacao": aluno.status.value,
                "ultimo_uso": _iso(ultimo.ocorrido_em) if ultimo else None,
                "plataforma": ultimo.plataforma if ultimo else None,
                "versao_app": ultimo.versao_app if ultimo else None,
            }
        )
    return linhas


def _viagens_de_hoje(prefeitura_id: Any) -> list[dict[str, Any]]:
    viagens = (
        Viagem.query.join(HorarioRota, Viagem.horario_rota_id == HorarioRota.id)
        .join(Rota, HorarioRota.rota_id == Rota.id)
        .filter(Rota.prefeitura_id == prefeitura_id, Viagem.data == date.today())
        .order_by(HorarioRota.horario_saida)
        .all()
    )
    linhas = []
    for viagem in viagens:
        por_tipo: dict[str, int] = {}
        for tipo, total in (
            db.session.query(ViagemEventoAluno.tipo, func.count())
            .filter(ViagemEventoAluno.viagem_id == viagem.id)
            .group_by(ViagemEventoAluno.tipo)
            .all()
        ):
            por_tipo[tipo] = total
        confirmados = AlunosConfirmados.query.filter_by(
            viagem_id=viagem.id, confirmacao=True
        ).count()
        linhas.append(
            {
                "horario": viagem.horario_rota.horario_saida.strftime("%H:%M"),
                "rota": viagem.horario_rota.rota.nome,
                "status": viagem.status.value,
                "confirmados": confirmados,
                "compartilharam": por_tipo.get("compartilhou", 0),
                "viram_mapa": por_tipo.get("viu_mapa", 0),
                "ultima_posicao": _iso(viagem.motorista_gps_hora),
            }
        )
    return linhas


def _relatos(prefeitura_id: Any) -> list[dict[str, Any]]:
    consulta = (
        db.session.query(Feedback, User.nome)
        .outerjoin(User, User.id == Feedback.usuario_id)
        .filter(Feedback.prefeitura_id == prefeitura_id)
        .order_by(Feedback.created_at.desc())
        .limit(MAXIMO_DE_RELATOS)
    )
    linhas = []
    for relato, nome in consulta.all():
        linhas.append(
            {
                "quando": _iso(relato.created_at),
                "quem": nome or "conta apagada",
                "tipo": relato.tipo.value,
                "tela": relato.tela,
                "mensagem": relato.mensagem,
            }
        )
    return linhas


def _falhas(nomes: dict[Any, str]) -> list[dict[str, Any]]:
    """Chamadas que falharam no aparelho nas últimas 24 h, somadas por aluno e endereço."""
    consulta = EventoTelemetria.query.filter(
        EventoTelemetria.usuario_id.in_(list(nomes)),
        EventoTelemetria.tipo == "api",
        EventoTelemetria.ocorrido_em >= datetime.now(UTC) - JANELA_DAS_FALHAS,
    ).order_by(EventoTelemetria.ocorrido_em)
    somas: dict[tuple, dict[str, Any]] = {}
    for evento in consulta.all():
        erros = int((evento.props or {}).get("erros") or 0)
        if erros == 0:
            continue
        chave = (evento.usuario_id, evento.nome)
        if chave not in somas:
            somas[chave] = {"quem": nomes[evento.usuario_id], "chamada": evento.nome, "vezes": 0}
        somas[chave]["vezes"] += erros
        somas[chave]["ultima"] = _iso(evento.ocorrido_em)
    return sorted(somas.values(), key=lambda linha: linha["ultima"], reverse=True)
