"""Demo: os blocos do painel que olham o momento (atenção, mapa, funil e comparação com ontem)."""

from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func

from app.models.base import db
from app.models.convite import ENVIADO, PENDENTE, Convite
from app.models.enum import StatusViagem, UserStatus
from app.models.feedback import Feedback
from app.models.rota import HorarioRota, Rota
from app.models.telemetria import EventoTelemetria
from app.models.user import Aluno
from app.models.viagem import (
    AlunosConfirmados,
    Viagem,
    ViagemEventoAluno,
    ViagemPonto,
    ViagemRelato,
)
from app.services import convite_service, viagens_service

FUSO = ZoneInfo("America/Sao_Paulo")
COMPARTILHANDO_AGORA = timedelta(seconds=60)
DEPOIS_DA_SAIDA = timedelta(hours=3)
PERTO_DE_VENCER = timedelta(days=2)
# Só vale alarme com um mínimo de chamadas: 1 erro em 3 não diz nada.
CHAMADAS_MINIMAS = 20
FRACAO_DE_ERRO = 0.2


def _meia_noite() -> datetime:
    return datetime.now(FUSO).replace(hour=0, minute=0, second=0, microsecond=0)


def viagens_de_hoje(prefeitura_id: Any) -> list[Viagem]:
    return (
        Viagem.query.join(HorarioRota, Viagem.horario_rota_id == HorarioRota.id)
        .join(Rota, HorarioRota.rota_id == Rota.id)
        .filter(Rota.prefeitura_id == prefeitura_id, Viagem.data == date.today())
        .order_by(HorarioRota.horario_saida)
        .all()
    )


def _compartilhando_agora(viagem_id: Any) -> int:
    return ViagemRelato.query.filter(
        ViagemRelato.viagem_id == viagem_id,
        ViagemRelato.recebido_em >= datetime.now(UTC) - COMPARTILHANDO_AGORA,
    ).count()


def _saida(viagem: Viagem) -> datetime:
    return datetime.combine(viagem.data, viagem.horario_rota.horario_saida, tzinfo=FUSO)


def _distintos(coluna: Any, *filtros: Any) -> set[Any]:
    valores = set()
    for linha in db.session.query(coluna).filter(*filtros).distinct().all():
        valores.add(linha[0])
    return valores


def funil(prefeitura_id: Any, alunos: list[Aluno]) -> list[dict[str, Any]]:
    """Quantas pessoas chegaram a cada passo, desde o começo (os filtros do topo não mexem)."""
    ids = [aluno.id for aluno in alunos]
    convites = Convite.query.filter_by(prefeitura_id=prefeitura_id).all()
    # A chave é o e-mail: quem entrou por fora do convite também conta em todos os passos.
    contas = {aluno.email.lower() for aluno in alunos}
    convidados = {convite.email.lower() for convite in convites} | contas
    com_codigo = set(contas)
    for convite in convites:
        if convite.pin_validado_em is not None:
            com_codigo.add(convite.email.lower())
    abriram = _distintos(EventoTelemetria.usuario_id, EventoTelemetria.usuario_id.in_(ids))
    confirmaram = _distintos(
        AlunosConfirmados.aluno_id,
        AlunosConfirmados.aluno_id.in_(ids),
        AlunosConfirmados.confirmacao.is_(True),
    )
    compartilharam = _distintos(
        ViagemEventoAluno.aluno_id,
        ViagemEventoAluno.aluno_id.in_(ids),
        ViagemEventoAluno.tipo == "compartilhou",
    )
    # Quem confirmou ou compartilhou abriu o app, mesmo que a telemetria tenha se perdido.
    abriram |= confirmaram | compartilharam
    return [
        {"passo": "Convidados", "total": len(convidados)},
        {"passo": "Acertaram o código", "total": len(com_codigo)},
        {"passo": "Criaram a conta", "total": len(contas)},
        {"passo": "Abriram o app", "total": len(abriram)},
        {"passo": "Confirmaram presença", "total": len(confirmaram)},
        {"passo": "Compartilharam o ônibus", "total": len(compartilharam)},
    ]


def mapa(viagens: list[Viagem]) -> dict[str, Any] | None:
    """A viagem em andamento (ou a próxima de hoje): paradas e posição do ônibus."""
    if not viagens:
        return None
    agora = datetime.now(FUSO)
    escolhida = None
    for viagem in viagens:
        if viagem.status == StatusViagem.EM_ANDAMENTO:
            escolhida = viagem
    if escolhida is None:
        for viagem in viagens:
            if viagem.status == StatusViagem.AGENDADA and _saida(viagem) + DEPOIS_DA_SAIDA > agora:
                escolhida = viagem
                break
    if escolhida is None:
        escolhida = viagens[-1]
    sem_aluno = viagens_service.pontos_sem_aluno(escolhida.id)
    paradas = []
    for parada in ViagemPonto.query.filter_by(viagem_id=escolhida.id).order_by(ViagemPonto.ordem):
        if parada.ponto_id in sem_aluno:
            continue
        paradas.append(
            {
                "id": str(parada.ponto_id),
                "apelido": parada.ponto.apelido,
                "latitude": float(parada.ponto.latitude),
                "longitude": float(parada.ponto.longitude),
                "visitado": parada.visitado,
            }
        )
    onibus = None
    if escolhida.motorista_lat is not None and escolhida.motorista_gps_hora is not None:
        onibus = {
            "latitude": float(escolhida.motorista_lat),
            "longitude": float(escolhida.motorista_lon),
            "atualizado_em": escolhida.motorista_gps_hora.isoformat(),
        }
    return {
        "horario": escolhida.horario_rota.horario_saida.strftime("%H:%M"),
        "rota": escolhida.horario_rota.rota.nome,
        "status": escolhida.status.value,
        "compartilhando_agora": _compartilhando_agora(escolhida.id),
        "onibus": onibus,
        "paradas": paradas,
    }


def atencao(prefeitura_id: Any, alunos: list[Aluno], viagens: list[Viagem]) -> list[dict[str, str]]:
    """O que pede uma atitude agora. `nivel` é "alto" ou "medio"."""
    avisos: list[dict[str, str]] = []

    def avisar(nivel: str, texto: str) -> None:
        avisos.append({"nivel": nivel, "texto": texto})

    agora = datetime.now(FUSO)
    for viagem in viagens:
        nome = f"{viagem.horario_rota.horario_saida.strftime('%H:%M')} ({viagem.horario_rota.rota.nome})"
        if viagem.status == StatusViagem.EM_ANDAMENTO and _compartilhando_agora(viagem.id) == 0:
            avisar("alto", f"A viagem das {nome} está em andamento e ninguém está compartilhando.")
        saiu = _saida(viagem)
        if viagem.status == StatusViagem.AGENDADA and saiu < agora < saiu + DEPOIS_DA_SAIDA:
            confirmados = AlunosConfirmados.query.filter_by(
                viagem_id=viagem.id, confirmacao=True
            ).count()
            if confirmados:
                avisar("alto", f"A viagem das {nome} passou do horário sem ninguém compartilhar.")

    ids = [aluno.id for aluno in alunos]
    chamadas = 0
    erros = 0
    for linha in db.session.query(EventoTelemetria.props).filter(
        EventoTelemetria.usuario_id.in_(ids),
        EventoTelemetria.tipo == "api",
        EventoTelemetria.ocorrido_em >= datetime.now(UTC) - timedelta(hours=1),
    ):
        props = linha[0] or {}
        chamadas += int(props.get("n") or 0)
        erros += int(props.get("erros") or 0)
    if chamadas >= CHAMADAS_MINIMAS and erros / chamadas >= FRACAO_DE_ERRO:
        avisar("alto", f"{round(100 * erros / chamadas)}% das chamadas falharam na última hora.")

    for aluno in alunos:
        if aluno.status == UserStatus.PENDING_SIGNUP:
            avisar("medio", f"{aluno.nome} está com o cadastro parado.")
    abriram = _distintos(EventoTelemetria.usuario_id, EventoTelemetria.usuario_id.in_(ids))
    sem_abrir = len(alunos) - len(abriram)
    if sem_abrir == 1:
        avisar("medio", "1 pessoa com conta nunca abriu o app.")
    elif sem_abrir:
        avisar("medio", f"{sem_abrir} pessoas com conta nunca abriram o app.")

    parados = Convite.query.filter(
        Convite.prefeitura_id == prefeitura_id,
        Convite.status == PENDENTE,
        Convite.envio_tentativas >= convite_service.MAX_TENTATIVAS_ENVIO,
    ).count()
    if parados:
        avisar("medio", f"Convites que não saíram e precisam de reenvio: {parados}.")
    vencendo = (
        db.session.query(func.count(), func.min(Convite.expira_em))
        .filter(
            Convite.prefeitura_id == prefeitura_id,
            Convite.status == ENVIADO,
            Convite.expira_em <= datetime.now(UTC) + PERTO_DE_VENCER,
        )
        .one()
    )
    if vencendo[0]:
        dia = vencendo[1].astimezone(FUSO).strftime("%d/%m")
        avisar(
            "medio", f"Convites sem resposta perto de vencer: {vencendo[0]}, o primeiro em {dia}."
        )
    return avisos


def comparacao(prefeitura_id: Any, alunos: list[Aluno]) -> dict[str, int]:
    """Hoje contra ontem, para os números do topo."""
    ids = [aluno.id for aluno in alunos]
    hoje = _meia_noite()
    ontem = hoje - timedelta(days=1)

    def usaram(desde: datetime, ate: datetime) -> int:
        return len(
            _distintos(
                EventoTelemetria.usuario_id,
                EventoTelemetria.usuario_id.in_(ids),
                EventoTelemetria.ocorrido_em >= desde,
                EventoTelemetria.ocorrido_em < ate,
            )
        )

    def relatos(desde: datetime, ate: datetime) -> int:
        return Feedback.query.filter(
            Feedback.prefeitura_id == prefeitura_id,
            Feedback.created_at >= desde,
            Feedback.created_at < ate,
        ).count()

    contas_hoje = 0
    for aluno in alunos:
        if aluno.created_at >= hoje:
            contas_hoje += 1
    amanha = hoje + timedelta(days=1)
    return {
        "usaram_hoje": usaram(hoje, amanha),
        "usaram_ontem": usaram(ontem, hoje),
        "contas_hoje": contas_hoje,
        "relatos_hoje": relatos(hoje, amanha),
        "relatos_ontem": relatos(ontem, hoje),
    }
