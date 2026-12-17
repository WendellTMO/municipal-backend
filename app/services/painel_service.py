"""Demo: dados do painel de acompanhamento (/v1/painel/dados), só leitura e de uma pessoa só.

Abre quem é gestor, tem o e-mail igual a PAINEL_EMAIL (vazio: ninguém) e com a chave painel_demo.
Os filtros (período, plataforma e aluno) valem para a telemetria e para os relatos.
"""

import base64
import json
import os
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func

from app.core.authz import get_gestor_or_403
from app.core.exceptions import ForbiddenError, NotFoundError
from app.models.base import db
from app.models.convite import Convite
from app.models.feedback import Feedback
from app.models.telemetria import EventoTelemetria
from app.models.user import Aluno, User
from app.models.viagem import AlunosConfirmados, TelemetriaViagem, Viagem, ViagemEventoAluno
from app.services import painel_indicadores, recursos_service

FUSO = ZoneInfo("America/Sao_Paulo")
MAXIMO_DE_RELATOS = 50
MAXIMO_DE_ERROS = 50
MAXIMO_NA_LINHA_DO_TEMPO = 200


def _autorizar(user_id: str) -> Any:
    """Devolve a prefeitura de quem pode ver o painel."""
    gestor = get_gestor_or_403(user_id, "Este painel é de acesso restrito")
    dono = os.getenv("PAINEL_EMAIL", "").strip().lower()
    if not dono or gestor.email.lower() != dono:
        raise ForbiddenError("Este painel é de acesso restrito")
    if not recursos_service.ligado(recursos_service.PAINEL_DEMO, gestor.prefeitura_id):
        raise NotFoundError("O painel da demo está desligado")
    return gestor.prefeitura_id


def resumo(
    user_id: str, dias: int = 1, plataforma: str | None = None, aluno_id: str | None = None
) -> dict[str, Any]:
    """`dias`: 1 é hoje, 7 é a última semana, 0 é tudo."""
    prefeitura_id = _autorizar(user_id)
    alunos = Aluno.query.filter_by(prefeitura_id=prefeitura_id).order_by(Aluno.created_at).all()
    nomes = {}
    for aluno in alunos:
        nomes[aluno.id] = aluno.nome
    escolhidos = []
    for identificador in nomes:
        if not aluno_id or str(identificador) == aluno_id:
            escolhidos.append(identificador)
    desde = _inicio_do_periodo(dias)
    eventos = _eventos(escolhidos, desde, plataforma)
    viagens = painel_indicadores.viagens_de_hoje(prefeitura_id)
    return {
        "atencao": painel_indicadores.atencao(prefeitura_id, alunos, viagens),
        "mapa": painel_indicadores.mapa(viagens),
        "funil": painel_indicadores.funil(prefeitura_id, alunos),
        "comparacao": painel_indicadores.comparacao(prefeitura_id, alunos),
        "gerado_em": datetime.now(UTC).isoformat(),
        "convites": _convites(prefeitura_id),
        "alunos": _alunos(alunos),
        "viagens": _resumo_das_viagens(viagens),
        "relatos": _relatos(prefeitura_id, desde, plataforma, aluno_id),
        "tecnico": _tecnico(eventos, nomes, com_linha_do_tempo=bool(aluno_id)),
    }


def captura_do_relato(user_id: str, relato_id: str) -> dict[str, str]:
    """A imagem da tela que acompanhou um relato."""
    prefeitura_id = _autorizar(user_id)
    relato = Feedback.query.filter_by(id=relato_id, prefeitura_id=prefeitura_id).first()
    if relato is None or relato.captura is None:
        raise NotFoundError("Este relato não tem imagem")
    imagem = base64.b64encode(relato.captura).decode()
    return {"imagem": "data:image/jpeg;base64," + imagem}


def _inicio_do_periodo(dias: int) -> datetime | None:
    if dias <= 0:
        return None
    meia_noite = datetime.now(FUSO).replace(hour=0, minute=0, second=0, microsecond=0)
    return meia_noite - timedelta(days=dias - 1)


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
                "id": str(aluno.id),
                "nome": aluno.nome,
                "desde": _iso(aluno.created_at),
                "situacao": aluno.status.value,
                "ultimo_uso": _iso(ultimo.ocorrido_em) if ultimo else None,
                "plataforma": ultimo.plataforma if ultimo else None,
                "versao_app": ultimo.versao_app if ultimo else None,
            }
        )
    return linhas


def _resumo_das_viagens(viagens: list[Viagem]) -> list[dict[str, Any]]:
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
                "posicoes_gps": TelemetriaViagem.query.filter_by(viagem_id=viagem.id).count(),
                "inicio_real": _iso(viagem.inicio_real),
                "fim_real": _iso(viagem.fim_real),
                "ultima_posicao": _iso(viagem.motorista_gps_hora),
            }
        )
    return linhas


def _relatos(
    prefeitura_id: Any, desde: datetime | None, plataforma: str | None, aluno_id: str | None
) -> list[dict[str, Any]]:
    consulta = (
        db.session.query(Feedback, User.nome, Feedback.captura.isnot(None))
        .outerjoin(User, User.id == Feedback.usuario_id)
        .filter(Feedback.prefeitura_id == prefeitura_id)
    )
    if desde is not None:
        consulta = consulta.filter(Feedback.created_at >= desde)
    if plataforma:
        consulta = consulta.filter(Feedback.plataforma == plataforma)
    if aluno_id:
        consulta = consulta.filter(Feedback.usuario_id == aluno_id)
    linhas = []
    for relato, nome, tem_imagem in consulta.order_by(Feedback.created_at.desc()).limit(
        MAXIMO_DE_RELATOS
    ):
        linhas.append(
            {
                "id": str(relato.id),
                "quando": _iso(relato.created_at),
                "quem": nome or "conta apagada",
                "tipo": relato.tipo.value,
                "tela": relato.tela,
                "mensagem": relato.mensagem,
                "aparelho": relato.dispositivo,
                "sistema": relato.versao_so,
                "versao_app": relato.versao_app,
                "tamanho_tela": relato.tamanho_tela,
                "tem_imagem": tem_imagem,
            }
        )
    return linhas


def _eventos(ids: list[Any], desde: datetime | None, plataforma: str | None) -> list[Any]:
    # shortcut: soma em Python, serve para a demo; agregar no SQL se passar de ~100 mil eventos.
    consulta = db.session.query(
        EventoTelemetria.usuario_id,
        EventoTelemetria.tipo,
        EventoTelemetria.nome,
        EventoTelemetria.props,
        EventoTelemetria.ocorrido_em,
        EventoTelemetria.plataforma,
        EventoTelemetria.versao_app,
        EventoTelemetria.dispositivo,
        EventoTelemetria.versao_so,
    ).filter(EventoTelemetria.usuario_id.in_(ids))
    if desde is not None:
        consulta = consulta.filter(EventoTelemetria.ocorrido_em >= desde)
    if plataforma:
        consulta = consulta.filter(EventoTelemetria.plataforma == plataforma)
    return consulta.order_by(EventoTelemetria.ocorrido_em).all()


def _tecnico(eventos: list[Any], nomes: dict[Any, str], com_linha_do_tempo: bool) -> dict[str, Any]:
    api: dict[str, dict[str, Any]] = {}
    telas: dict[str, dict[str, Any]] = {}
    acoes: dict[str, dict[str, Any]] = {}
    aparelhos: dict[Any, dict[str, Any]] = {}
    toques: dict[str, dict[str, int]] = {}
    erros = []
    por_hora = [0] * 24
    for evento in eventos:
        props = evento.props or {}
        por_hora[evento.ocorrido_em.astimezone(FUSO).hour] += 1
        # Os eventos vêm em ordem: fica o aparelho do último.
        aparelhos[evento.usuario_id] = {
            "quem": nomes[evento.usuario_id],
            "aparelho": evento.dispositivo,
            "sistema": evento.versao_so,
            "versao_app": evento.versao_app,
            "plataforma": evento.plataforma,
        }
        if evento.tipo == "api":
            linha = api.setdefault(
                evento.nome,
                {"chamada": evento.nome, "vezes": 0, "erros": 0, "soma_ms": 0, "max_ms": 0},
            )
            vezes = int(props.get("n") or 1)
            linha["vezes"] += vezes
            linha["erros"] += int(props.get("erros") or 0)
            linha["soma_ms"] += int(props.get("ms_medio") or 0) * vezes
            linha["max_ms"] = max(linha["max_ms"], int(props.get("ms_max") or 0))
        elif evento.tipo == "tela":
            linha = telas.setdefault(evento.nome, {"tela": evento.nome, "vezes": 0, "soma_s": 0})
            linha["vezes"] += 1
            linha["soma_s"] += int(props.get("dur_s") or 0)
        elif evento.tipo == "toque":
            celulas = toques.setdefault(evento.nome, {})
            celula = str(props.get("celula"))
            celulas[celula] = celulas.get(celula, 0) + int(props.get("n") or 1)
        elif evento.tipo == "erro":
            erros.append(
                {
                    "quando": _iso(evento.ocorrido_em),
                    "quem": nomes[evento.usuario_id],
                    "nome": evento.nome,
                    "mensagem": props.get("msg") or "",
                    "versao_app": evento.versao_app,
                }
            )
        else:
            linha = acoes.setdefault(
                evento.nome, {"acao": evento.nome, "vezes": 0, "pessoas": set()}
            )
            linha["vezes"] += 1
            linha["pessoas"].add(evento.usuario_id)
    for linha in api.values():
        linha["medio_ms"] = round(linha.pop("soma_ms") / linha["vezes"]) if linha["vezes"] else 0
    for linha in telas.values():
        linha["medio_s"] = round(linha.pop("soma_s") / linha["vezes"])
    for linha in acoes.values():
        linha["pessoas"] = len(linha["pessoas"])
    return {
        "eventos": len(eventos),
        "api": list(api.values()),
        "telas": sorted(telas.values(), key=lambda linha: linha["vezes"], reverse=True),
        "acoes": sorted(acoes.values(), key=lambda linha: linha["vezes"], reverse=True),
        "erros": erros[::-1][:MAXIMO_DE_ERROS],
        "aparelhos": sorted(aparelhos.values(), key=lambda linha: linha["quem"]),
        "por_hora": por_hora,
        "toques": toques,
        "linha_do_tempo": _linha_do_tempo(eventos) if com_linha_do_tempo else [],
    }


def _linha_do_tempo(eventos: list[Any]) -> list[dict[str, Any]]:
    linhas = []
    for evento in eventos[::-1][:MAXIMO_NA_LINHA_DO_TEMPO]:
        detalhe = json.dumps(evento.props, ensure_ascii=False) if evento.props else ""
        linhas.append(
            {
                "quando": _iso(evento.ocorrido_em),
                "tipo": evento.tipo,
                "nome": evento.nome,
                "detalhe": detalhe[:200],
            }
        )
    return linhas
