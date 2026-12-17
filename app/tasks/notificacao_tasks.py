import logging
from datetime import datetime, timedelta
from typing import Any

from app.extensions import scheduler
from app.models.base import db
from app.models.enum import StatusViagem
from app.models.rota import RotaAluno
from app.models.user import Aluno, User
from app.models.viagem import AlunosConfirmados, Viagem
from app.services import localizacao_colaborativa_service
from app.services.notificacao_service import NotificacaoService

logger = logging.getLogger(__name__)

# Antecedência dos lembretes. O aluno recebe o primeiro 10 horas antes da saída (uma viagem das 5h
# avisa às 19h do dia anterior) e o segundo 10 minutos antes.
ANTECEDENCIA_LEMBRETE = timedelta(hours=10)
ANTECEDENCIA_AVISO_FINAL = timedelta(minutes=10)
# O lembrete não sai de madrugada: a viagem das 12h avisaria às 2h. Fora dessa faixa ele espera
# as 7h (a janela de 10 horas continua aberta até a saída).
HORA_SEM_LEMBRETE_DESDE = 22
HORA_SEM_LEMBRETE_ATE = 7


def _inicio_da_viagem(viagem: Any) -> datetime:
    """Data e hora de saída da viagem, no fuso do servidor (o mesmo de datetime.now())."""
    return datetime.combine(viagem.data, viagem.horario_rota.horario_saida)


def _falta_em_texto(falta: timedelta) -> str:
    """Quanto falta para a saída, em palavras: "12 minutos" ou "cerca de 10 horas"."""
    minutos = max(1, round(falta.total_seconds() / 60))
    if minutos < 60:
        return f"{minutos} minutos" if minutos > 1 else "1 minuto"
    horas = round(minutos / 60)
    return f"cerca de {horas} horas" if horas > 1 else "cerca de 1 hora"


def verificar_viagens_24h(agora: datetime | None = None):
    """Job: lembra os alunos da rota 10 horas antes da saída.

    O nome é histórico (era 24 horas): o job e a coluna `aviso_24h_enviado` mantêm o nome para o
    jobstore persistido continuar achando a função.
    """
    app = scheduler.app
    if not app:
        logger.error("Erro fatal: Instância do Flask (app) não encontrada no Scheduler.")
        return

    with app.app_context():
        agora = agora or datetime.now()
        if agora.hour >= HORA_SEM_LEMBRETE_DESDE or agora.hour < HORA_SEM_LEMBRETE_ATE:
            return
        limite = agora + ANTECEDENCIA_LEMBRETE

        viagens = Viagem.query.filter(
            Viagem.status == StatusViagem.AGENDADA,
            Viagem.aviso_24h_enviado.is_(False),
            Viagem.data >= agora.date(),
            Viagem.data <= limite.date(),
        ).all()

        for viagem in viagens:
            if not viagem.horario_rota:
                continue
            inicio = _inicio_da_viagem(viagem)
            # Só avisa dentro das 10 horas que antecedem a saída. Viagem que já saiu não avisa.
            if inicio <= agora or inicio > limite:
                continue
            hora = inicio.strftime("%H:%M")
            # Viagem criada perto da saída entra na janela de 10 horas já com pouco tempo faltando.
            falta_texto = _falta_em_texto(inicio - agora)
            inscricoes = RotaAluno.query.filter_by(rota_id=viagem.horario_rota.rota_id).all()
            demo = localizacao_colaborativa_service.ativa(viagem.id)
            # Na demo, "Vai?" só para quem ainda não respondeu (nem confirmou nem cancelou).
            responderam = set()
            if demo:
                for resposta in AlunosConfirmados.query.filter_by(viagem_id=viagem.id).all():
                    responderam.add(resposta.aluno_id)
                titulo = "🚌 Vai?"
                mensagem = _convite_da_vespera(viagem, inicio, agora, hora)
            else:
                titulo = "⏰ Lembrete de Viagem"
                mensagem = (
                    f"A sua viagem sai às {hora}, daqui a {falta_texto}. "
                    "Não se esqueça de confirmar a sua presença!"
                )

            # Marca antes de avisar e grava na hora: se algo falhar depois, a viagem não volta a
            # mandar o mesmo push no próximo ciclo.
            viagem.aviso_24h_enviado = True
            try:
                db.session.commit()
            except Exception as e:
                db.session.rollback()
                logger.error(f"Erro no Job de 24h: {e}")
                continue

            for insc in inscricoes:
                if insc.aluno_id in responderam:
                    continue
                aluno = db.session.get(User, insc.aluno_id)
                if aluno and getattr(aluno, "receber_notificacoes", True):
                    NotificacaoService._criar_notificacao_interna(
                        usuario_id=aluno.id, titulo=titulo, mensagem=mensagem
                    )
            db.session.commit()


def _convite_da_vespera(viagem: Any, inicio: datetime, agora: datetime, hora: str) -> str:
    """Demo: texto curto, como Amanhã às 05:00 tem ônibus para as universidades. Vai?"""
    if inicio.date() == agora.date():
        dia = "Hoje"
    else:
        dia = "Amanhã"
    if getattr(viagem.horario_rota.sentido, "value", viagem.horario_rota.sentido) == "VOLTA":
        destino = "de volta para casa"
    else:
        destino = "para as universidades"
    return f"{dia} às {hora} tem ônibus {destino}. Vai?"


def job_previsao_onibus():
    """Job de 1 minuto: avisa quem espera no ponto quando o ônibus já deveria estar chegando."""
    app = scheduler.app
    if not app:
        logger.error("Erro fatal: Instância do Flask (app) não encontrada no Scheduler.")
        return
    with app.app_context():
        try:
            localizacao_colaborativa_service.avisar_previsao_de_chegada()
        except Exception as erro:
            db.session.rollback()
            logger.error("Erro no job de previsão do ônibus: %s", erro)


def verificar_viagens_10min(agora: datetime | None = None):
    """Job: 10 minutos antes da saída, avisa o motorista (com a lista de universidades) e os
    alunos que confirmaram presença."""
    app = scheduler.app
    if not app:
        logger.error("Erro fatal: Instância do Flask (app) não encontrada no Scheduler.")
        return

    with app.app_context():
        agora = agora or datetime.now()

        viagens = Viagem.query.filter(
            Viagem.status == StatusViagem.AGENDADA,
            Viagem.aviso_10min_enviado.is_(False),
            Viagem.data == agora.date(),
        ).all()

        for viagem in viagens:
            if not viagem.horario_rota:
                continue
            falta = _inicio_da_viagem(viagem) - agora
            # O job roda de 10 em 10 minutos: a viagem entra na janela uma vez, e a flag evita repetir.
            if falta <= timedelta(0) or falta > ANTECEDENCIA_AVISO_FINAL:
                continue
            confirmados = AlunosConfirmados.query.filter_by(
                viagem_id=viagem.id, confirmacao=True
            ).all()

            universidades = set()
            for conf in confirmados:
                aluno = db.session.get(Aluno, conf.aluno_id)

                if aluno and getattr(aluno, "instituicao", None):
                    universidades.add(aluno.instituicao.nome)

            lista_univ = ", ".join(universidades) if universidades else "Nenhum aluno confirmado"

            # Viagem sem motorista atribuído: sem este teste a gravação falha e o job inteiro
            # desfaz o aviso dos alunos.
            if viagem.motorista_id is not None:
                NotificacaoService._criar_notificacao_interna(
                    usuario_id=viagem.motorista_id,
                    titulo="🚌 Viagem a iniciar em 10 minutos",
                    mensagem=(
                        f"Prepare-se! As paragens universitárias desta viagem serão: {lista_univ}."
                    ),
                )

            hora = _inicio_da_viagem(viagem).strftime("%H:%M")
            extra = ""
            if localizacao_colaborativa_service.ativa(viagem.id):
                extra = " Se estiver no ônibus, toque em Compartilhar localização no app."
            for conf in confirmados:
                aluno_user = db.session.get(User, conf.aluno_id)
                if aluno_user and getattr(aluno_user, "receber_notificacoes", True):
                    NotificacaoService._criar_notificacao_interna(
                        usuario_id=aluno_user.id,
                        titulo="🚌 Seu ônibus sai em 10 minutos",
                        mensagem=f"A viagem sai às {hora}. Vá para o seu ponto de embarque!{extra}",
                    )

            viagem.aviso_10min_enviado = True

        try:
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            logger.error(f"Erro no Job de 10min: {e}")
