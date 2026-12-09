"""Demo: o ônibus é localizado pelos celulares dos alunos a bordo, sem o app do motorista.

Só funciona com LOCALIZACAO_COLABORATIVA ligada no servidor. O envio do motorista não passa
por aqui. A posição fundida vai para os mesmos campos que o motorista usa, então o mapa e os
avisos de chegada dos outros alunos seguem como estão. As leituras individuais ficam na tabela
viagem_relato e são apagadas quando a viagem acaba (ou em até 1 hora depois do último envio).
"""

import logging
import math
import os
import random
from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.exceptions import ForbiddenError, NotFoundError, ValidationError
from app.models.base import db
from app.models.enum import StatusViagem, UserRole
from app.models.rota import RotaAluno
from app.models.user import User
from app.models.viagem import (
    AlunosConfirmados,
    Viagem,
    ViagemEventoAluno,
    ViagemPonto,
    ViagemRelato,
)
from app.services import viagens_service
from app.services.notificacao_service import NotificacaoService
from app.utils.fusao_posicao import fundir_leituras, suavizar
from app.utils.geo_utils import calcular_distancia_metros

logger = logging.getLogger(__name__)

ANTES_DA_SAIDA = timedelta(minutes=30)
DEPOIS_DA_SAIDA = timedelta(hours=3)
# Leitura mais velha que isso não entra na fusão: o aluno parou de compartilhar ou desceu.
VALIDADE_DA_LEITURA = timedelta(seconds=30)
# Quem mandou algo neste prazo conta como "compartilhando agora".
JANELA_COMPARTILHANDO = timedelta(seconds=60)
RETENCAO = timedelta(hours=1)
# Longo de propósito: aluno não gosta de spam.
INTERVALO_ENTRE_PEDIDOS = timedelta(minutes=15)
# Cada pedido chega a no máximo 3 colegas, sorteados entre os que provavelmente estão no ônibus.
MAXIMO_POR_PEDIDO = 3
# Previsão de passagem em cada ponto, sem histórico de viagens.
# shortcut: velocidade chutada de ônibus urbano; calibrar com os tempos das viagens compartilhadas.
VELOCIDADE_MEDIA_M_POR_S = 25 / 3.6
FATOR_RUAS = 1.3  # a rua é mais comprida que a linha reta entre dois pontos
# Depois disso a previsão do ponto fica velha demais para avisar.
TOLERANCIA_PREVISAO = timedelta(minutes=10)
RAIO_CHEGADA_M = 60
PONTOS_A_FRENTE = 3
PRECISAO_PADRAO_M = 30


def ativa() -> bool:
    return os.getenv("LOCALIZACAO_COLABORATIVA", "").lower() in ("1", "true")


def _exigir_ativa() -> None:
    if not ativa():
        raise NotFoundError("Recurso indisponível")


def _aluno_e_viagem(user_id: str, viagem_id: str, travar: bool = False) -> tuple[User, Viagem]:
    aluno = db.session.get(User, user_id)
    if not aluno or aluno.role != UserRole.ALUNO:
        raise ForbiddenError("Acesso restrito a alunos")
    viagem = db.session.get(Viagem, viagem_id, with_for_update=travar, populate_existing=travar)
    if viagem is None or viagem.horario_rota is None:
        raise NotFoundError("Viagem não encontrada")
    inscrito = RotaAluno.query.filter_by(
        rota_id=viagem.horario_rota.rota_id, aluno_id=aluno.id
    ).first()
    if inscrito is None:
        raise ForbiddenError("Você não está inscrito na rota desta viagem")
    return aluno, viagem


def _esta_confirmado(viagem: Viagem, aluno: User) -> bool:
    confirmacao = db.session.get(AlunosConfirmados, (viagem.id, aluno.id))
    return confirmacao is not None and bool(confirmacao.confirmacao)


def _saida(viagem: Viagem) -> datetime:
    """Hora de saída no fuso do servidor, o mesmo de datetime.now()."""
    return datetime.combine(viagem.data, viagem.horario_rota.horario_saida)


def previsao_nos_pontos(viagem: Viagem) -> dict[Any, datetime]:
    """Hora prevista de passagem do ônibus em cada ponto da viagem, no fuso do servidor."""
    paradas = ViagemPonto.query.filter_by(viagem_id=viagem.id).order_by(ViagemPonto.ordem).all()
    previsao: dict[Any, datetime] = {}
    momento = _saida(viagem)
    anterior = None
    for parada in paradas:
        if anterior is not None:
            metros = calcular_distancia_metros(
                float(anterior.ponto.latitude),
                float(anterior.ponto.longitude),
                float(parada.ponto.latitude),
                float(parada.ponto.longitude),
            )
            momento = momento + timedelta(seconds=metros * FATOR_RUAS / VELOCIDADE_MEDIA_M_POR_S)
        previsao[parada.ponto_id] = momento
        anterior = parada
    return previsao


def _pontos_visitados(viagem: Viagem) -> set[Any]:
    visitados = set()
    for parada in ViagemPonto.query.filter_by(viagem_id=viagem.id, visitado=True).all():
        visitados.add(parada.ponto_id)
    return visitados


def _quer_notificacao(aluno_id: Any) -> bool:
    usuario = db.session.get(User, aluno_id)
    return usuario is not None and bool(getattr(usuario, "receber_notificacoes", True))


def _motivo_de_nao_compartilhar(viagem: Viagem, aluno: User) -> str | None:
    if not _esta_confirmado(viagem, aluno):
        return "Confirme a sua presença na viagem para compartilhar a localização."
    if viagem.status in (StatusViagem.CANCELADA, StatusViagem.FINALIZADA):
        return "Esta viagem não está ativa."
    saida = _saida(viagem)
    agora = datetime.now()
    if agora < saida - ANTES_DA_SAIDA:
        return "Ainda é cedo: dá para compartilhar a partir de 30 minutos antes da saída."
    if agora > saida + DEPOIS_DA_SAIDA:
        return "O tempo para compartilhar esta viagem acabou."
    return None


def _ler_coordenadas(data: dict) -> tuple[float, float, float]:
    try:
        latitude = float(data["latitude"])
        longitude = float(data["longitude"])
        precisao = float(data.get("precisao") or PRECISAO_PADRAO_M)
    except (KeyError, TypeError, ValueError):
        raise ValidationError("Informe latitude, longitude e, se tiver, a precisão em metros")
    valores = (latitude, longitude, precisao)
    if not all(math.isfinite(v) for v in valores) or precisao <= 0:
        raise ValidationError("Coordenadas inválidas")
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise ValidationError("Coordenadas fora do intervalo")
    return latitude, longitude, precisao


def _leituras_recentes(viagem: Viagem, agora: datetime) -> list[dict]:
    relatos = ViagemRelato.query.filter(
        ViagemRelato.viagem_id == viagem.id, ViagemRelato.recebido_em >= agora - VALIDADE_DA_LEITURA
    ).all()
    leituras = []
    for relato in relatos:
        leituras.append(
            {"lat": relato.latitude, "lon": relato.longitude, "precisao": relato.precisao_m}
        )
    return leituras


def _posicao_anterior(viagem: Viagem, agora: datetime) -> tuple[tuple[float, float] | None, float]:
    if viagem.motorista_lat is None or viagem.motorista_gps_hora is None:
        return None, 1e9
    anterior = (float(viagem.motorista_lat), float(viagem.motorista_lon))
    return anterior, (agora - viagem.motorista_gps_hora).total_seconds()


def _iniciar_se_preciso(viagem: Viagem, agora: datetime) -> None:
    if viagem.status != StatusViagem.AGENDADA:
        return
    viagem.status = StatusViagem.EM_ANDAMENTO
    viagem.inicio_real = agora
    try:
        # Só quem recebeu a previsão (esperava sem ônibus no mapa): os outros recebem o aviso de
        # chegada no ponto, e mais um aviso aqui seria spam.
        esperando = ViagemEventoAluno.query.filter_by(viagem_id=viagem.id, tipo="previsao").all()
        for evento in esperando:
            NotificacaoService._criar_notificacao_interna(
                usuario_id=evento.aluno_id,
                titulo="🚌 O ônibus saiu",
                mensagem="Um colega começou a compartilhar a localização. Acompanhe no mapa.",
            )
    except Exception as erro:
        # Falha de aviso não pode impedir a viagem de começar.
        logger.error("Falha ao avisar o início colaborativo da viagem %s: %s", viagem.id, erro)


def _marcar_pontos_alcancados(
    viagem: Viagem, posicao: tuple[float, float], agora: datetime, primeira: bool
) -> None:
    """Marca como visitados os pontos que o ônibus alcançou, para o aviso seguir adiante."""
    pendentes = (
        ViagemPonto.query.filter_by(viagem_id=viagem.id, visitado=False)
        .order_by(ViagemPonto.ordem)
        .all()
    )
    if not pendentes:
        return

    def metros_ate(parada: ViagemPonto) -> float:
        return calcular_distancia_metros(
            posicao[0], posicao[1], float(parada.ponto.latitude), float(parada.ponto.longitude)
        )

    if primeira:
        # Quem começa a compartilhar no meio do percurso: o que ficou para trás conta como feito.
        mais_perto = min(pendentes, key=metros_ate)
        restantes = []
        for parada in pendentes:
            if parada.ordem < mais_perto.ordem:
                parada.visitado = True
                parada.origem_chegada = "colaborativo"
            else:
                restantes.append(parada)
        pendentes = restantes

    alcancada = None
    for parada in pendentes[:PONTOS_A_FRENTE]:
        if metros_ate(parada) <= RAIO_CHEGADA_M:
            alcancada = parada
    if alcancada is None:
        return
    for parada in pendentes:
        if parada.ordem <= alcancada.ordem:
            parada.visitado = True
            parada.origem_chegada = "colaborativo"
    alcancada.chegada_real = agora


def _finalizar_se_chegou(viagem: Viagem, agora: datetime) -> None:
    faltam = ViagemPonto.query.filter_by(viagem_id=viagem.id, visitado=False).count()
    if faltam > 0 or viagem.status != StatusViagem.EM_ANDAMENTO:
        return
    viagem.status = StatusViagem.FINALIZADA
    viagem.fim_real = agora
    viagem.km_real = viagens_service.calcular_km_percorrido(viagem.id)
    ViagemRelato.query.filter_by(viagem_id=viagem.id).delete()
    compartilharam = ViagemEventoAluno.query.filter_by(
        viagem_id=viagem.id, tipo="compartilhou"
    ).all()
    for evento in compartilharam:
        _agradecer(viagem, evento.aluno_id)
    db.session.commit()


def _agradecer(viagem: Viagem, aluno_id: Any) -> None:
    """Uma vez por viagem, para quem compartilhou: quantos colegas viram o ônibus no mapa."""
    try:
        if not viagens_service.registrar_evento_aluno(viagem.id, aluno_id, "agradecimento"):
            return
        colegas = ViagemEventoAluno.query.filter(
            ViagemEventoAluno.viagem_id == viagem.id,
            ViagemEventoAluno.tipo == "viu_mapa",
            ViagemEventoAluno.aluno_id != aluno_id,
        ).count()
        if colegas == 0:
            mensagem = "Obrigado por compartilhar a localização do ônibus hoje!"
        elif colegas == 1:
            mensagem = "Obrigado! Hoje você mostrou o ônibus para 1 colega."
        else:
            mensagem = f"Obrigado! Hoje você mostrou o ônibus para {colegas} colegas."
        if _quer_notificacao(aluno_id):
            NotificacaoService._criar_notificacao_interna(
                usuario_id=aluno_id, titulo="💙 Valeu por compartilhar", mensagem=mensagem
            )
    except Exception as erro:
        logger.error("Falha ao agradecer o aluno %s na viagem %s: %s", aluno_id, viagem.id, erro)


def enviar_relato(user_id: str, viagem_id: str, data: dict) -> dict[str, Any]:
    """Guarda a leitura do aluno, funde com as dos outros e atualiza a posição do ônibus."""
    _exigir_ativa()
    aluno, viagem = _aluno_e_viagem(user_id, viagem_id, travar=True)
    motivo = _motivo_de_nao_compartilhar(viagem, aluno)
    if motivo:
        raise ValidationError(motivo)
    latitude, longitude, precisao = _ler_coordenadas(data)
    agora = datetime.now(UTC)

    relato = db.session.get(ViagemRelato, (viagem.id, aluno.id))
    if relato is None:
        relato = ViagemRelato(viagem_id=viagem.id, aluno_id=aluno.id)
        db.session.add(relato)
    relato.latitude = latitude
    relato.longitude = longitude
    relato.precisao_m = precisao
    relato.recebido_em = agora
    viagens_service.registrar_evento_aluno(viagem.id, aluno.id, "compartilhou")
    ViagemRelato.query.filter(ViagemRelato.recebido_em < agora - RETENCAO).delete()
    db.session.flush()

    anterior, segundos = _posicao_anterior(viagem, agora)
    fundida = fundir_leituras(_leituras_recentes(viagem, agora), anterior)
    if fundida is None:
        db.session.commit()
        return {"aceito": False, "motivo": "precisao"}
    posicao = suavizar(anterior, (fundida[0], fundida[1]), fundida[2], segundos)
    if posicao is None:
        db.session.commit()
        return {"aceito": False, "motivo": "salto"}

    primeira = viagem.motorista_gps_hora is None
    _iniciar_se_preciso(viagem, agora)
    _marcar_pontos_alcancados(viagem, posicao, agora, primeira)
    resposta = viagens_service.registrar_posicao_da_viagem(
        viagem, posicao[0], posicao[1], agora, {}
    )
    _finalizar_se_chegou(viagem, agora)
    return {"aceito": True, "precisao_m": round(fundida[2], 1), **resposta}


def parar_relato(user_id: str, viagem_id: str) -> dict[str, str]:
    _exigir_ativa()
    aluno, viagem = _aluno_e_viagem(user_id, viagem_id)
    ViagemRelato.query.filter_by(viagem_id=viagem.id, aluno_id=aluno.id).delete()
    compartilhou = db.session.get(ViagemEventoAluno, (viagem.id, aluno.id, "compartilhou"))
    if compartilhou is not None:
        _agradecer(viagem, aluno.id)
    db.session.commit()
    return {"message": "Você parou de compartilhar a localização."}


def estado(user_id: str, viagem_id: str) -> dict[str, Any]:
    """O que a tela precisa para mostrar o botão e o aviso de que ninguém está compartilhando."""
    if not ativa():
        return {"ativa": False}
    aluno, viagem = _aluno_e_viagem(user_id, viagem_id)
    agora = datetime.now(UTC)
    recentes = ViagemRelato.query.filter(
        ViagemRelato.viagem_id == viagem.id,
        ViagemRelato.recebido_em >= agora - JANELA_COMPARTILHANDO,
    ).all()
    eu_compartilhando = False
    for relato in recentes:
        if relato.aluno_id == aluno.id:
            eu_compartilhando = True
    sinal_ha = None
    if viagem.status == StatusViagem.EM_ANDAMENTO and viagem.motorista_gps_hora is not None:
        sinal_ha = int((agora - viagem.motorista_gps_hora).total_seconds())
    motivo = _motivo_de_nao_compartilhar(viagem, aluno)
    return {
        "ativa": True,
        "destino": _destino_do_aluno(viagem, aluno),
        "pode_compartilhar": motivo is None,
        "motivo": motivo,
        "compartilhando": len(recentes),
        "eu_compartilhando": eu_compartilhando,
        "em_andamento": viagem.status == StatusViagem.EM_ANDAMENTO,
        "sinal_ha_segundos": sinal_ha,
    }


def _destino_do_aluno(viagem: Viagem, aluno: User) -> dict[str, Any] | None:
    """Ponto onde o aluno desce nesta viagem. O app usa para perguntar se ele chegou."""
    confirmacao = db.session.get(AlunosConfirmados, (viagem.id, aluno.id))
    if confirmacao is None or confirmacao.ponto_destino is None:
        return None
    ponto = confirmacao.ponto_destino
    return {
        "latitude": float(ponto.latitude),
        "longitude": float(ponto.longitude),
        "nome": ponto.apelido,
    }


def _provavelmente_a_bordo(viagem: Viagem, agora_local: datetime) -> list[AlunosConfirmados]:
    """Confirmados cujo ponto de embarque já passou pela previsão e cujo destino ainda não."""
    previsao = previsao_nos_pontos(viagem)
    visitados = _pontos_visitados(viagem)
    a_bordo = []
    confirmados = AlunosConfirmados.query.filter_by(viagem_id=viagem.id, confirmacao=True).all()
    for conf in confirmados:
        embarque = previsao.get(conf.ponto_embarque_id)
        if embarque is None or embarque > agora_local:
            continue
        if conf.ponto_destino_id in visitados:
            continue
        a_bordo.append(conf)
    return a_bordo


def _primeiro_nome(usuario: User) -> str:
    partes = (usuario.nome or "").split()
    if partes:
        return partes[0]
    return "Um colega"


def pedir_localizacao(user_id: str, viagem_id: str) -> dict[str, Any]:
    """Pede a até 3 colegas que provavelmente estão no ônibus para compartilhar.

    Cada colega recebe no máximo um pedido por viagem, e a viagem aceita um pedido a cada 15
    minutos. Sem ninguém a bordo pela previsão, nada é enviado.
    """
    _exigir_ativa()
    aluno, viagem = _aluno_e_viagem(user_id, viagem_id, travar=True)
    agora = datetime.now(UTC)
    ultimo = viagem.pedido_colaborativo_em
    if ultimo is not None and agora - ultimo < INTERVALO_ENTRE_PEDIDOS:
        db.session.commit()
        return {"avisados": 0, "motivo": "recente"}

    ja_compartilhando = set()
    recentes = ViagemRelato.query.filter(
        ViagemRelato.viagem_id == viagem.id,
        ViagemRelato.recebido_em >= agora - JANELA_COMPARTILHANDO,
    ).all()
    for relato in recentes:
        ja_compartilhando.add(relato.aluno_id)

    candidatos = []
    for conf in _provavelmente_a_bordo(viagem, datetime.now()):
        if conf.aluno_id == aluno.id or conf.aluno_id in ja_compartilhando:
            continue
        if not _quer_notificacao(conf.aluno_id):
            continue
        ja_pedido = db.session.get(ViagemEventoAluno, (viagem.id, conf.aluno_id, "pedido"))
        if ja_pedido is not None:
            continue
        candidatos.append(conf)
    if not candidatos:
        db.session.commit()
        return {"avisados": 0, "motivo": "ninguem_no_onibus"}

    viagem.pedido_colaborativo_em = agora
    escolhidos = random.sample(candidatos, min(MAXIMO_POR_PEDIDO, len(candidatos)))
    nome = _primeiro_nome(aluno)
    for conf in escolhidos:
        viagens_service.registrar_evento_aluno(viagem.id, conf.aluno_id, "pedido")
        NotificacaoService._criar_notificacao_interna(
            usuario_id=conf.aluno_id,
            titulo=f"📍 {nome} quer ver onde está o ônibus",
            mensagem="Se você estiver nele, toque para compartilhar a localização.",
            dados={"tipo": "pedido_localizacao", "viagem_id": str(viagem.id)},
        )
    db.session.commit()
    return {"avisados": len(escolhidos)}


def avisar_previsao_de_chegada(agora_local: datetime | None = None) -> int:
    """Job: na hora prevista do ônibus no ponto, sem ninguém compartilhando, avisa quem embarca ali.

    Um aviso por aluno por viagem. O toque no aviso abre o mapa e pede a localização aos colegas.
    """
    if not ativa():
        return 0
    if agora_local is None:
        agora_local = datetime.now()
    agora = datetime.now(UTC)
    viagens = Viagem.query.filter(
        Viagem.data == agora_local.date(),
        Viagem.status.in_([StatusViagem.AGENDADA, StatusViagem.EM_ANDAMENTO]),
    ).all()
    enviados = 0
    for viagem in viagens:
        if viagem.horario_rota is None:
            continue
        saida = _saida(viagem)
        if agora_local < saida or agora_local > saida + DEPOIS_DA_SAIDA:
            continue
        alguem_compartilhando = ViagemRelato.query.filter(
            ViagemRelato.viagem_id == viagem.id,
            ViagemRelato.recebido_em >= agora - JANELA_COMPARTILHANDO,
        ).first()
        if alguem_compartilhando is not None:
            continue
        previsao = previsao_nos_pontos(viagem)
        visitados = _pontos_visitados(viagem)
        confirmados = AlunosConfirmados.query.filter_by(viagem_id=viagem.id, confirmacao=True).all()
        for conf in confirmados:
            if conf.ponto_embarque_id is None or conf.ponto_embarque_id in visitados:
                continue
            momento = previsao.get(conf.ponto_embarque_id)
            if (
                momento is None
                or agora_local < momento
                or agora_local > momento + TOLERANCIA_PREVISAO
            ):
                continue
            if not _quer_notificacao(conf.aluno_id):
                continue
            if not viagens_service.registrar_evento_aluno(viagem.id, conf.aluno_id, "previsao"):
                continue
            NotificacaoService._criar_notificacao_interna(
                usuario_id=conf.aluno_id,
                titulo="🚌 O ônibus já deveria estar chegando",
                mensagem="Toque aqui para pedir a localização aos colegas que estão nele.",
                dados={"tipo": "previsao_onibus", "viagem_id": str(viagem.id)},
            )
            enviados += 1
    db.session.commit()
    return enviados
