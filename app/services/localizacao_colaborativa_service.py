"""Demo: o ônibus é localizado pelos celulares dos alunos a bordo, sem o app do motorista.

Só funciona com a chave localizacao_colaborativa ligada (tabela recurso). O envio do motorista
não passa por aqui. A posição fundida vai para os mesmos campos que o motorista usa, então o mapa e os
avisos de chegada dos outros alunos seguem como estão. As leituras individuais ficam na tabela
viagem_relato e são apagadas quando a viagem acaba (ou em até 1 hora depois do último envio).
"""

import logging
import math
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
from app.services import recursos_service, viagens_service
from app.services.notificacao_service import NotificacaoService
from app.utils.fusao_posicao import fundir_leituras, suavizar
from app.utils.geo_utils import calcular_distancia_metros, distancia_ate_trajeto_metros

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
# Previsão de passagem em cada ponto, sem histórico de viagens. Na Galante o carro (OSRM) leva
# 24 min até a Facisa e 59 até a Unifip; a 35 km/h a previsão dá 36 e 69, folga para as paradas.
# shortcut: velocidade única para a rota toda; calibrar com os tempos das viagens compartilhadas.
VELOCIDADE_MEDIA_M_POR_S = 35 / 3.6
FATOR_RUAS = 1.3  # a rua é mais comprida que a linha reta entre dois pontos
# Depois disso a previsão do ponto fica velha demais para avisar.
TOLERANCIA_PREVISAO = timedelta(minutes=10)
# Na estrada, com uma leitura a cada 10 s, o ônibus anda até uns 220 m entre leituras: com 100 m
# quase sempre alguma cai perto da parada. Parada perdida se acerta na seguinte (marca as de trás).
RAIO_CHEGADA_M = 100
# Mais perto que isso do ponto, o aviso "o ônibus está chegando" (a 1 km) vem em seguida.
PERTO_DO_PONTO_M = 2000
PONTOS_A_FRENTE = 3
ONIBUS_AINDA_NO_MAPA = timedelta(minutes=3)
# Leitura mais longe que isso do trajeto da viagem é de quem não está no ônibus (em casa, em outra
# cidade). Grande de propósito: a rua se afasta da linha reta entre dois pontos e um desvio não pode
# tirar do mapa quem está no ônibus.
LONGE_DA_ROTA_M = 2000
PRECISAO_PADRAO_M = 30


def ativa(viagem_id: Any) -> bool:
    return recursos_service.ligado_na_viagem(recursos_service.LOCALIZACAO_COLABORATIVA, viagem_id)


def _exigir_ativa(viagem_id: Any) -> None:
    if not ativa(viagem_id):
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


def _trajeto_da_viagem(viagem: Viagem) -> list[tuple[float, float]]:
    trajeto = []
    for parada in (
        ViagemPonto.query.filter_by(viagem_id=viagem.id).order_by(ViagemPonto.ordem).all()
    ):
        trajeto.append((float(parada.ponto.latitude), float(parada.ponto.longitude)))
    return trajeto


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


def _avisar_quem_esperava(viagem: Viagem, posicao: tuple[float, float]) -> None:
    """O ônibus apareceu no mapa: avisa quem confirmou presença e ainda espera, uma vez por viagem.

    Fica de fora quem já passou do ponto, quem está no ônibus (compartilha ou já compartilhou) e quem
    está perto: esse recebe o "o ônibus está chegando" do próprio ponto, e dois avisos seria spam.
    """
    try:
        visitados = _pontos_visitados(viagem)
        a_bordo = set()
        for evento in ViagemEventoAluno.query.filter_by(
            viagem_id=viagem.id, tipo="compartilhou"
        ).all():
            a_bordo.add(evento.aluno_id)
        confirmados = AlunosConfirmados.query.filter_by(viagem_id=viagem.id, confirmacao=True).all()
        for confirmacao in confirmados:
            aluno_id = confirmacao.aluno_id
            if aluno_id in a_bordo or confirmacao.ponto_embarque_id in visitados:
                continue
            ponto = confirmacao.ponto_embarque
            if ponto is not None:
                metros = calcular_distancia_metros(
                    posicao[0], posicao[1], float(ponto.latitude), float(ponto.longitude)
                )
                if metros < PERTO_DO_PONTO_M:
                    continue
            if not _quer_notificacao(aluno_id):
                continue
            if not viagens_service.registrar_evento_aluno(viagem.id, aluno_id, "viu_aparecer"):
                continue
            NotificacaoService._criar_notificacao_interna(
                usuario_id=aluno_id,
                titulo="📍 O ônibus apareceu no mapa",
                mensagem="Um colega começou a compartilhar. Toque para ver onde ele está.",
                # O app já abre a viagem ao tocar num aviso deste tipo.
                dados={"tipo": "pedido_localizacao", "viagem_id": str(viagem.id)},
            )
    except Exception as erro:
        # Falha de aviso não pode impedir o envio da posição.
        logger.error("Falha ao avisar quem esperava na viagem %s: %s", viagem.id, erro)


def _marcar_pontos_alcancados(
    viagem: Viagem, posicao: tuple[float, float], agora: datetime, primeira: bool
) -> None:
    """Marca como visitados os pontos que o ônibus alcançou, para o aviso seguir adiante."""
    sem_aluno = viagens_service.pontos_sem_aluno(viagem.id)
    pendentes = []
    for parada in (
        ViagemPonto.query.filter_by(viagem_id=viagem.id, visitado=False)
        .order_by(ViagemPonto.ordem)
        .all()
    ):
        if parada.ponto_id not in sem_aluno:
            pendentes.append(parada)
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
    sem_aluno = viagens_service.pontos_sem_aluno(viagem.id)
    faltam = 0
    for parada in ViagemPonto.query.filter_by(viagem_id=viagem.id, visitado=False).all():
        if parada.ponto_id not in sem_aluno:
            faltam += 1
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
    _exigir_ativa(viagem_id)
    aluno, viagem = _aluno_e_viagem(user_id, viagem_id, travar=True)
    motivo = _motivo_de_nao_compartilhar(viagem, aluno)
    if motivo:
        raise ValidationError(motivo)
    latitude, longitude, precisao = _ler_coordenadas(data)
    agora = datetime.now(UTC)

    distancia = distancia_ate_trajeto_metros(latitude, longitude, _trajeto_da_viagem(viagem))
    if distancia is not None and distancia > LONGE_DA_ROTA_M:
        # Não entra na fusão e some o que ele mandou antes, para a posição do ônibus não ficar com ele.
        ViagemRelato.query.filter_by(viagem_id=viagem.id, aluno_id=aluno.id).delete()
        db.session.commit()
        return {"aceito": False, "motivo": "longe_da_rota"}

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
    # Sem posição recente, o ônibus não estava no mapa: esta leitura o faz aparecer.
    sumido = primeira or agora - viagem.motorista_gps_hora > JANELA_COMPARTILHANDO
    _iniciar_se_preciso(viagem, agora)
    _marcar_pontos_alcancados(viagem, posicao, agora, primeira)
    if sumido:
        _avisar_quem_esperava(viagem, posicao)
    # Quem compartilha está no ônibus: não recebe "o ônibus está chegando" do próprio ponto.
    compartilhando = set()
    for leitura in ViagemRelato.query.filter(
        ViagemRelato.viagem_id == viagem.id,
        ViagemRelato.recebido_em >= agora - JANELA_COMPARTILHANDO,
    ).all():
        compartilhando.add(leitura.aluno_id)
    resposta = viagens_service.registrar_posicao_da_viagem(
        viagem,
        posicao[0],
        posicao[1],
        agora,
        {},
        pontos_a_avisar=PONTOS_A_FRENTE,
        nao_avisar=compartilhando,
    )
    _finalizar_se_chegou(viagem, agora)
    return {"aceito": True, "precisao_m": round(fundida[2], 1), **resposta}


def parar_relato(user_id: str, viagem_id: str) -> dict[str, str]:
    _exigir_ativa(viagem_id)
    aluno, viagem = _aluno_e_viagem(user_id, viagem_id)
    ViagemRelato.query.filter_by(viagem_id=viagem.id, aluno_id=aluno.id).delete()
    compartilhou = db.session.get(ViagemEventoAluno, (viagem.id, aluno.id, "compartilhou"))
    if compartilhou is not None:
        _agradecer(viagem, aluno.id)
    db.session.commit()
    return {"message": "Você parou de compartilhar a localização."}


def estado(user_id: str, viagem_id: str) -> dict[str, Any]:
    """O que a tela precisa para mostrar o botão e o aviso de que ninguém está compartilhando."""
    if not ativa(viagem_id):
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


def _ordem_dos_pontos(viagem: Viagem) -> dict[Any, int]:
    ordem: dict[Any, int] = {}
    for parada in ViagemPonto.query.filter_by(viagem_id=viagem.id).all():
        ordem[parada.ponto_id] = parada.ordem
    return ordem


def _provavelmente_a_bordo(
    viagem: Viagem, agora_local: datetime, antes_da_ordem: int | None
) -> list[AlunosConfirmados]:
    """Confirmados que já embarcaram e ainda não desceram.

    Embarcou: o ônibus chegou ao ponto dele ou a hora prevista do ponto já passou. Com
    `antes_da_ordem`, só quem embarca num ponto anterior a ele (quem espera no mesmo ponto de
    quem pede não sabe onde o ônibus está).
    """
    previsao = previsao_nos_pontos(viagem)
    visitados = _pontos_visitados(viagem)
    ordem = _ordem_dos_pontos(viagem)
    a_bordo = []
    confirmados = AlunosConfirmados.query.filter_by(viagem_id=viagem.id, confirmacao=True).all()
    for conf in confirmados:
        ordem_embarque = ordem.get(conf.ponto_embarque_id)
        if ordem_embarque is None:
            continue
        if antes_da_ordem is not None and ordem_embarque >= antes_da_ordem:
            continue
        ja_passou = previsao[conf.ponto_embarque_id] <= agora_local
        if conf.ponto_embarque_id not in visitados and not ja_passou:
            continue
        if conf.ponto_destino_id in visitados:
            continue
        a_bordo.append(conf)
    return a_bordo


def _ordem_do_embarque(viagem: Viagem, aluno_id: Any) -> int | None:
    confirmacao = db.session.get(AlunosConfirmados, (viagem.id, aluno_id))
    if confirmacao is None or confirmacao.ponto_embarque_id is None:
        return None
    return _ordem_dos_pontos(viagem).get(confirmacao.ponto_embarque_id)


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
    _exigir_ativa(viagem_id)
    aluno, viagem = _aluno_e_viagem(user_id, viagem_id, travar=True)
    agora = datetime.now(UTC)
    # Toque atrasado num aviso: a viagem já acabou e ninguém mais está nela.
    encerrada = viagem.status in (StatusViagem.CANCELADA, StatusViagem.FINALIZADA)
    if encerrada or datetime.now() > _saida(viagem) + DEPOIS_DA_SAIDA:
        db.session.commit()
        return {"avisados": 0, "motivo": "encerrada"}
    ultimo = viagem.pedido_colaborativo_em
    if ultimo is not None and agora - ultimo < INTERVALO_ENTRE_PEDIDOS:
        db.session.commit()
        return {"avisados": 0, "motivo": "recente"}

    recentes = ViagemRelato.query.filter(
        ViagemRelato.viagem_id == viagem.id,
        ViagemRelato.recebido_em >= agora - JANELA_COMPARTILHANDO,
    ).all()
    if recentes:
        # O ônibus já está no mapa: pedir a mais gente só incomodaria.
        db.session.commit()
        return {"avisados": 0, "motivo": "compartilhando"}

    candidatos = []
    minha_ordem = _ordem_do_embarque(viagem, aluno.id)
    for conf in _provavelmente_a_bordo(viagem, datetime.now(), minha_ordem):
        if conf.aluno_id == aluno.id:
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
        if not ativa(viagem.id):
            continue
        alguem_compartilhando = ViagemRelato.query.filter(
            ViagemRelato.viagem_id == viagem.id,
            ViagemRelato.recebido_em >= agora - JANELA_COMPARTILHANDO,
        ).first()
        if alguem_compartilhando is not None:
            continue
        ultima_posicao = viagem.motorista_gps_hora
        if ultima_posicao is not None and agora - ultima_posicao <= ONIBUS_AINDA_NO_MAPA:
            continue  # quem acabou de parar de compartilhar: o mapa ainda mostra o ônibus
        previsao = previsao_nos_pontos(viagem)
        visitados = _pontos_visitados(viagem)
        ordem = _ordem_dos_pontos(viagem)
        confirmados = AlunosConfirmados.query.filter_by(viagem_id=viagem.id, confirmacao=True).all()
        # Só avisa quem tem colega confirmado embarcando antes: sem ninguém que possa estar no
        # ônibus, o pedido do toque não teria a quem chegar.
        primeira_ordem = None
        for conf in confirmados:
            ordem_embarque = ordem.get(conf.ponto_embarque_id)
            if ordem_embarque is not None and (
                primeira_ordem is None or ordem_embarque < primeira_ordem
            ):
                primeira_ordem = ordem_embarque
        for conf in confirmados:
            if conf.ponto_embarque_id is None or conf.ponto_embarque_id in visitados:
                continue
            if ordem.get(conf.ponto_embarque_id) == primeira_ordem:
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
            # Grava a cada envio: uma falha adiante não pode desfazer o registro e repetir o push.
            db.session.commit()
            enviados += 1
    db.session.commit()
    return enviados
