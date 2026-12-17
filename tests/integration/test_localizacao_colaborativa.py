from datetime import UTC, date, datetime, time as hora, timedelta

import pytest

from app.core.exceptions import NotFoundError, ValidationError
from app.models.base import db
from app.models.enum import StatusViagem, TipoInstituicao
from app.models.geo import Instituicao, Ponto
from app.models.notificacao import Notificacao
from app.models.rota import HorarioRota, RotaAluno, RotaPonto
from app.models.viagem import AlunosConfirmados, Viagem, ViagemPonto, ViagemRelato
from app.services import (
    localizacao_colaborativa_service as colaborativa,
    recursos_service,
    viagens_service,
)
from app.tasks.notificacao_tasks import verificar_viagens_10min
from tests.factories.user_factory import AlunoFactory
from tests.integration.test_lembretes_viagem import _rodar

# 0.001 grau de latitude tem cerca de 111 metros.
LON = -35.88
PONTOS = [(-7.230, "A"), (-7.235, "B"), (-7.240, "C"), (-7.245, "D")]


@pytest.fixture()
def ligada(prefeitura):
    recursos_service.definir(recursos_service.LOCALIZACAO_COLABORATIVA, prefeitura.id, True)


def _viagem_com_pontos(prefeitura, rota):
    """Viagem de hoje, que sai agora e não tem motorista, com 4 pontos em linha."""
    saida = datetime.now().replace(second=0, microsecond=0).time()
    horario = HorarioRota(rota_id=rota.id, horario_saida=saida, sentido="IDA")
    db.session.add(horario)
    db.session.flush()
    viagem = Viagem(data=date.today(), horario_rota_id=horario.id, status=StatusViagem.AGENDADA)
    db.session.add(viagem)
    db.session.flush()
    for ordem, (lat, apelido) in enumerate(PONTOS, start=1):
        ponto = Ponto(prefeitura_id=prefeitura.id, latitude=lat, longitude=LON, apelido=apelido)
        db.session.add(ponto)
        db.session.flush()
        db.session.add(RotaPonto(rota_id=rota.id, ponto_id=ponto.id, ordem=ordem))
        db.session.add(ViagemPonto(viagem_id=viagem.id, ponto_id=ponto.id, ordem=ordem))
    db.session.commit()
    return viagem


def _aluno_confirmado(prefeitura, rota, viagem, embarque=None, destino=None, nome=None):
    """Aluno confirmado; `embarque` e `destino` são a ordem do ponto (1 a 4)."""
    aluno = AlunoFactory(prefeitura_id=prefeitura.id)
    if nome:
        aluno.nome = nome
    db.session.add(aluno)
    db.session.flush()
    db.session.add(RotaAluno(rota_id=rota.id, aluno_id=aluno.id))
    confirmacao = AlunosConfirmados(viagem_id=viagem.id, aluno_id=aluno.id, confirmacao=True)
    if embarque:
        confirmacao.ponto_embarque_id = _ponto(viagem, embarque).ponto_id
    if destino:
        confirmacao.ponto_destino_id = _ponto(viagem, destino).ponto_id
    db.session.add(confirmacao)
    db.session.commit()
    return aluno


def _ponto(viagem, ordem):
    return ViagemPonto.query.filter_by(viagem_id=viagem.id, ordem=ordem).one()


def _saiu_ha(viagem, minutos):
    """Põe a saída da viagem `minutos` atrás. A previsão anda uns 1,2 minuto entre pontos."""
    horario = db.session.get(HorarioRota, viagem.horario_rota_id)
    horario.horario_saida = (datetime.now() - timedelta(minutes=minutos)).time()
    db.session.commit()


def _visitados(viagem):
    paradas = ViagemPonto.query.filter_by(viagem_id=viagem.id).order_by(ViagemPonto.ordem).all()
    return [p.visitado for p in paradas]


def _enviar(aluno, viagem, lat, precisao=10):
    return colaborativa.enviar_relato(
        str(aluno.id), str(viagem.id), {"latitude": lat, "longitude": LON, "precisao": precisao}
    )


def test_desligada_o_recurso_nao_existe(_db, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)
    aluno = _aluno_confirmado(prefeitura, rota, viagem)

    with pytest.raises(NotFoundError):
        _enviar(aluno, viagem, -7.230)
    assert colaborativa.estado(str(aluno.id), str(viagem.id)) == {"ativa": False}


def test_primeiro_envio_inicia_a_viagem_sem_motorista(_db, ligada, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)
    aluno = _aluno_confirmado(prefeitura, rota, viagem)

    resposta = _enviar(aluno, viagem, -7.230)

    _db.session.refresh(viagem)
    assert resposta["aceito"] is True
    assert viagem.status == StatusViagem.EM_ANDAMENTO
    assert viagem.inicio_real is not None
    assert abs(float(viagem.motorista_lat) - (-7.230)) < 0.0001
    assert _visitados(viagem) == [True, False, False, False]


def test_quem_comeca_no_meio_do_percurso_deixa_os_anteriores_como_feitos(
    _db, ligada, prefeitura, rota
):
    viagem = _viagem_com_pontos(prefeitura, rota)
    aluno = _aluno_confirmado(prefeitura, rota, viagem)

    _enviar(aluno, viagem, -7.240)

    assert _visitados(viagem) == [True, True, True, False]


def test_chegar_ao_ultimo_ponto_finaliza_e_apaga_as_leituras(_db, ligada, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)
    aluno = _aluno_confirmado(prefeitura, rota, viagem)

    _enviar(aluno, viagem, -7.245)

    _db.session.refresh(viagem)
    assert viagem.status == StatusViagem.FINALIZADA
    assert ViagemRelato.query.filter_by(viagem_id=viagem.id).count() == 0


def test_dois_alunos_juntam_as_leituras_numa_posicao(_db, ligada, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)
    um = _aluno_confirmado(prefeitura, rota, viagem)
    dois = _aluno_confirmado(prefeitura, rota, viagem)

    _enviar(um, viagem, -7.2310, precisao=10)
    _enviar(dois, viagem, -7.2312, precisao=10)

    _db.session.refresh(viagem)
    assert -7.2312 <= float(viagem.motorista_lat) <= -7.2308


def test_aluno_sem_confirmacao_nao_compartilha(_db, ligada, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)
    aluno = _aluno_confirmado(prefeitura, rota, viagem)
    AlunosConfirmados.query.filter_by(viagem_id=viagem.id).delete()
    db.session.commit()

    with pytest.raises(ValidationError):
        _enviar(aluno, viagem, -7.230)


def test_fora_da_janela_de_horario_nao_compartilha(_db, ligada, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)
    aluno = _aluno_confirmado(prefeitura, rota, viagem)
    horario = db.session.get(HorarioRota, viagem.horario_rota_id)
    horario.horario_saida = (datetime.now() - timedelta(hours=4)).time()
    db.session.commit()

    with pytest.raises(ValidationError):
        _enviar(aluno, viagem, -7.230)


def test_leitura_imprecisa_e_recusada_sem_mexer_no_onibus(_db, ligada, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)
    aluno = _aluno_confirmado(prefeitura, rota, viagem)

    resposta = _enviar(aluno, viagem, -7.230, precisao=200)

    _db.session.refresh(viagem)
    assert resposta == {"aceito": False, "motivo": "precisao"}
    assert viagem.status == StatusViagem.AGENDADA
    assert viagem.motorista_lat is None


def test_parar_de_compartilhar_apaga_a_leitura_do_aluno(_db, ligada, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)
    aluno = _aluno_confirmado(prefeitura, rota, viagem)
    _enviar(aluno, viagem, -7.230)

    estado = colaborativa.estado(str(aluno.id), str(viagem.id))
    colaborativa.parar_relato(str(aluno.id), str(viagem.id))

    assert estado["eu_compartilhando"] is True
    assert estado["compartilhando"] == 1
    assert ViagemRelato.query.filter_by(viagem_id=viagem.id).count() == 0


def test_pedido_vai_so_para_quem_ja_deveria_estar_no_onibus(_db, ligada, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)
    _saiu_ha(viagem, 3)  # previsão: A, B e C já passaram, D ainda não
    quem_pede = _aluno_confirmado(prefeitura, rota, viagem, embarque=4, nome="Ana Souza")
    a_bordo = _aluno_confirmado(prefeitura, rota, viagem, embarque=1, destino=4)
    esperando = _aluno_confirmado(prefeitura, rota, viagem, embarque=4)
    desceu = _aluno_confirmado(prefeitura, rota, viagem, embarque=1, destino=2)
    _ponto(viagem, 2).visitado = True
    db.session.commit()

    resposta = colaborativa.pedir_localizacao(str(quem_pede.id), str(viagem.id))

    assert resposta == {"avisados": 1}
    aviso = Notificacao.query.filter_by(usuario_id=a_bordo.id).one()
    assert aviso.titulo == "📍 Ana quer ver onde está o ônibus"
    for ninguem in (quem_pede, esperando, desceu):
        assert Notificacao.query.filter_by(usuario_id=ninguem.id).count() == 0


def test_pedido_avisa_no_maximo_tres_e_cada_um_uma_vez_por_viagem(_db, ligada, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)
    _saiu_ha(viagem, 3)
    quem_pede = _aluno_confirmado(prefeitura, rota, viagem, embarque=4)
    for _ in range(5):
        _aluno_confirmado(prefeitura, rota, viagem, embarque=1)

    primeiro = colaborativa.pedir_localizacao(str(quem_pede.id), str(viagem.id))
    repetido = colaborativa.pedir_localizacao(str(quem_pede.id), str(viagem.id))
    viagem.pedido_colaborativo_em = datetime.now(UTC) - timedelta(minutes=16)
    db.session.commit()
    segundo = colaborativa.pedir_localizacao(str(quem_pede.id), str(viagem.id))
    viagem.pedido_colaborativo_em = datetime.now(UTC) - timedelta(minutes=16)
    db.session.commit()
    terceiro = colaborativa.pedir_localizacao(str(quem_pede.id), str(viagem.id))

    assert primeiro == {"avisados": 3}
    assert repetido == {"avisados": 0, "motivo": "recente"}
    assert segundo == {"avisados": 2}
    assert terceiro == {"avisados": 0, "motivo": "ninguem_no_onibus"}


def test_pedido_sem_ninguem_no_onibus_nao_gasta_os_15_minutos(_db, ligada, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)
    quem_pede = _aluno_confirmado(prefeitura, rota, viagem, embarque=4)
    _aluno_confirmado(prefeitura, rota, viagem, embarque=3)  # saída agora: ainda esperando

    resposta = colaborativa.pedir_localizacao(str(quem_pede.id), str(viagem.id))

    _db.session.refresh(viagem)
    assert resposta == {"avisados": 0, "motivo": "ninguem_no_onibus"}
    assert viagem.pedido_colaborativo_em is None


def test_pedido_respeita_quem_desligou_as_notificacoes(_db, ligada, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)
    _saiu_ha(viagem, 3)
    quem_pede = _aluno_confirmado(prefeitura, rota, viagem, embarque=4)
    silencioso = _aluno_confirmado(prefeitura, rota, viagem, embarque=1)
    silencioso.receber_notificacoes = False
    db.session.commit()

    resposta = colaborativa.pedir_localizacao(str(quem_pede.id), str(viagem.id))

    assert resposta == {"avisados": 0, "motivo": "ninguem_no_onibus"}
    assert Notificacao.query.filter_by(usuario_id=silencioso.id).count() == 0


def test_previsao_avisa_uma_vez_quem_espera_no_ponto_sem_ninguem_compartilhando(
    _db, ligada, prefeitura, rota
):
    viagem = _viagem_com_pontos(prefeitura, rota)
    _saiu_ha(viagem, 2)  # previsão do ponto B: há pouco
    _aluno_confirmado(prefeitura, rota, viagem, embarque=1)  # quem pode estar no ônibus
    no_ponto = _aluno_confirmado(prefeitura, rota, viagem, embarque=2)
    mais_a_frente = _aluno_confirmado(prefeitura, rota, viagem, embarque=4)

    enviados = colaborativa.avisar_previsao_de_chegada()
    de_novo = colaborativa.avisar_previsao_de_chegada()

    assert enviados == 1
    assert de_novo == 0
    aviso = Notificacao.query.filter_by(usuario_id=no_ponto.id).one()
    assert aviso.titulo == "🚌 O ônibus já deveria estar chegando"
    assert Notificacao.query.filter_by(usuario_id=mais_a_frente.id).count() == 0


def test_previsao_nao_avisa_quem_embarca_no_primeiro_ponto(_db, ligada, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)
    _saiu_ha(viagem, 1)  # A já passou; ninguém embarca antes de A
    primeiro = _aluno_confirmado(prefeitura, rota, viagem, embarque=1)

    assert colaborativa.avisar_previsao_de_chegada() == 0
    assert Notificacao.query.filter_by(usuario_id=primeiro.id).count() == 0


def test_pedido_nao_vai_para_quem_espera_no_mesmo_ponto(_db, ligada, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)
    _saiu_ha(viagem, 6)  # A, B e C já passaram pela previsão
    quem_pede = _aluno_confirmado(prefeitura, rota, viagem, embarque=3)
    ao_lado = _aluno_confirmado(prefeitura, rota, viagem, embarque=3)
    a_bordo = _aluno_confirmado(prefeitura, rota, viagem, embarque=1)

    resposta = colaborativa.pedir_localizacao(str(quem_pede.id), str(viagem.id))

    assert resposta == {"avisados": 1}
    assert Notificacao.query.filter_by(usuario_id=a_bordo.id).count() == 1
    assert Notificacao.query.filter_by(usuario_id=ao_lado.id).count() == 0


def test_pedido_conta_quem_embarcou_antes_da_previsao(_db, ligada, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)  # sai agora: pela previsão, só A passou
    quem_pede = _aluno_confirmado(prefeitura, rota, viagem, embarque=4)
    em_b = _aluno_confirmado(prefeitura, rota, viagem, embarque=2)
    _ponto(viagem, 2).visitado = True  # o ônibus adiantado já passou por B
    db.session.commit()

    assert colaborativa.pedir_localizacao(str(quem_pede.id), str(viagem.id)) == {"avisados": 1}
    assert Notificacao.query.filter_by(usuario_id=em_b.id).count() == 1


def test_previsao_nao_avisa_quando_alguem_compartilha(_db, ligada, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)
    _saiu_ha(viagem, 2)
    no_ponto = _aluno_confirmado(prefeitura, rota, viagem, embarque=2)
    compartilhando = _aluno_confirmado(prefeitura, rota, viagem, embarque=1)
    db.session.add(
        ViagemRelato(
            viagem_id=viagem.id,
            aluno_id=compartilhando.id,
            latitude=-7.232,
            longitude=LON,
            precisao_m=10,
            recebido_em=datetime.now(UTC),
        )
    )
    db.session.commit()

    assert colaborativa.avisar_previsao_de_chegada() == 0
    assert Notificacao.query.filter_by(usuario_id=no_ponto.id).count() == 0


def test_quem_para_de_compartilhar_recebe_um_obrigado_com_os_colegas_que_viram(
    _db, ligada, prefeitura, rota
):
    viagem = _viagem_com_pontos(prefeitura, rota)
    quem_compartilha = _aluno_confirmado(prefeitura, rota, viagem)
    colegas = [_aluno_confirmado(prefeitura, rota, viagem) for _ in range(2)]
    _enviar(quem_compartilha, viagem, -7.2305)
    for colega in colegas:
        viagens_service.obter_localizacao_onibus(str(colega.id), str(viagem.id))

    colaborativa.parar_relato(str(quem_compartilha.id), str(viagem.id))
    colaborativa.parar_relato(str(quem_compartilha.id), str(viagem.id))

    aviso = Notificacao.query.filter_by(usuario_id=quem_compartilha.id).one()
    assert aviso.mensagem == "Obrigado! Hoje você mostrou o ônibus para 2 colegas."


def test_onibus_no_mapa_avisa_uma_vez_quem_confirmou_e_ainda_espera(
    _db, ligada, prefeitura, rota, monkeypatch
):
    monkeypatch.setattr(colaborativa, "PERTO_DO_PONTO_M", 500)  # os pontos de teste são próximos
    viagem = _viagem_com_pontos(prefeitura, rota)
    esperava = _aluno_confirmado(prefeitura, rota, viagem, embarque=4)
    ja_embarcou = _aluno_confirmado(prefeitura, rota, viagem, embarque=1)
    outro = _aluno_confirmado(prefeitura, rota, viagem, embarque=4)
    quem_compartilha = _aluno_confirmado(prefeitura, rota, viagem, embarque=1)
    _enviar(quem_compartilha, viagem, -7.2355)  # entre B e C: A ficou para trás
    _enviar(quem_compartilha, viagem, -7.2356)  # segunda leitura: não avisa de novo

    for aluno in (esperava, outro):
        aviso = Notificacao.query.filter_by(usuario_id=aluno.id).one()
        assert aviso.titulo == "📍 O ônibus apareceu no mapa"
    assert Notificacao.query.filter_by(usuario_id=ja_embarcou.id).count() == 0
    assert Notificacao.query.filter_by(usuario_id=quem_compartilha.id).count() == 0


def test_onibus_que_aparece_perto_do_ponto_deixa_o_aviso_para_a_chegada(
    _db, ligada, prefeitura, rota
):
    viagem = _viagem_com_pontos(prefeitura, rota)
    esperava = _aluno_confirmado(prefeitura, rota, viagem, embarque=4)
    quem_compartilha = _aluno_confirmado(prefeitura, rota, viagem, embarque=1)

    _enviar(quem_compartilha, viagem, -7.2355)  # a 1 km do ponto D

    titulos = [n.titulo for n in Notificacao.query.filter_by(usuario_id=esperava.id).all()]
    assert "📍 O ônibus apareceu no mapa" not in titulos


def test_aviso_de_chegada_respeita_quem_desligou_as_notificacoes(_db, ligada, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)
    avisado = _aluno_confirmado(prefeitura, rota, viagem, embarque=3)
    silencioso = _aluno_confirmado(prefeitura, rota, viagem, embarque=3)
    silencioso.receber_notificacoes = False
    quem_compartilha = _aluno_confirmado(prefeitura, rota, viagem, embarque=1)
    db.session.commit()

    _enviar(quem_compartilha, viagem, -7.2355)  # B alcançado, C a 555 m

    assert Notificacao.query.filter_by(usuario_id=avisado.id).one().titulo == (
        "🚌 O Ônibus está chegando!"
    )
    assert Notificacao.query.filter_by(usuario_id=silencioso.id).count() == 0


def test_pedido_de_viagem_encerrada_nao_avisa_ninguem(_db, ligada, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)
    _saiu_ha(viagem, 6)
    quem_pede = _aluno_confirmado(prefeitura, rota, viagem, embarque=4)
    a_bordo = _aluno_confirmado(prefeitura, rota, viagem, embarque=1)
    viagem.status = StatusViagem.FINALIZADA
    db.session.commit()

    resposta = colaborativa.pedir_localizacao(str(quem_pede.id), str(viagem.id))

    assert resposta == {"avisados": 0, "motivo": "encerrada"}
    assert Notificacao.query.filter_by(usuario_id=a_bordo.id).count() == 0


def test_pedido_com_alguem_compartilhando_nao_avisa_ninguem(_db, ligada, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)
    _saiu_ha(viagem, 6)
    quem_pede = _aluno_confirmado(prefeitura, rota, viagem, embarque=4)
    a_bordo = _aluno_confirmado(prefeitura, rota, viagem, embarque=1)
    compartilhando = _aluno_confirmado(prefeitura, rota, viagem, embarque=1)
    _enviar(compartilhando, viagem, -7.2405)

    resposta = colaborativa.pedir_localizacao(str(quem_pede.id), str(viagem.id))

    assert resposta == {"avisados": 0, "motivo": "compartilhando"}
    assert Notificacao.query.filter_by(usuario_id=a_bordo.id).count() == 0


def test_parada_a_menos_de_100_m_conta_como_alcancada(_db, ligada, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)

    # 89 m antes de B: a leitura seguinte, na estrada, já poderia estar 200 m depois.
    colaborativa._marcar_pontos_alcancados(viagem, (-7.2342, LON), datetime.now(UTC), False)

    assert _visitados(viagem) == [True, True, False, False]


def test_aviso_de_chegada_olha_alem_da_parada_que_ficou_sem_marcar(_db, ligada, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)
    em_c = _aluno_confirmado(prefeitura, rota, viagem, embarque=3)

    # A e B ficaram sem marcar (nenhuma leitura perto); o ônibus já está a 400 m de C.
    viagem_obj = db.session.get(Viagem, viagem.id)
    viagens_service.registrar_posicao_da_viagem(
        viagem_obj, -7.2364, LON, datetime.now(UTC), {}, pontos_a_avisar=3, nao_avisar=set()
    )

    assert Notificacao.query.filter_by(usuario_id=em_c.id).one().titulo == (
        "🚌 O Ônibus está chegando!"
    )


def test_quem_compartilha_nao_recebe_o_aviso_de_chegada_do_proprio_ponto(
    _db, ligada, prefeitura, rota
):
    viagem = _viagem_com_pontos(prefeitura, rota)
    quem_compartilha = _aluno_confirmado(prefeitura, rota, viagem, embarque=3)

    _enviar(quem_compartilha, viagem, -7.2355)  # já no ônibus, a 555 m de C

    assert Notificacao.query.filter_by(usuario_id=quem_compartilha.id).count() == 0


def test_previsao_espera_quando_o_onibus_sumiu_do_mapa_ha_pouco(_db, ligada, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)
    _saiu_ha(viagem, 2)
    _aluno_confirmado(prefeitura, rota, viagem, embarque=1)
    no_ponto = _aluno_confirmado(prefeitura, rota, viagem, embarque=2)
    viagem.motorista_gps_hora = datetime.now(UTC) - timedelta(minutes=1)
    db.session.commit()

    assert colaborativa.avisar_previsao_de_chegada() == 0
    assert Notificacao.query.filter_by(usuario_id=no_ponto.id).count() == 0


def test_estado_traz_o_destino_do_aluno_para_o_app_perguntar_se_chegou(
    _db, ligada, prefeitura, rota
):
    viagem = _viagem_com_pontos(prefeitura, rota)
    aluno = _aluno_confirmado(prefeitura, rota, viagem)
    destino = ViagemPonto.query.filter_by(viagem_id=viagem.id, ordem=4).one()
    confirmacao = db.session.get(AlunosConfirmados, (viagem.id, aluno.id))
    confirmacao.ponto_destino_id = destino.ponto_id
    db.session.commit()

    estado = colaborativa.estado(str(aluno.id), str(viagem.id))

    assert estado["destino"]["nome"] == "D"
    assert abs(estado["destino"]["latitude"] - (-7.245)) < 0.0001


def test_lembrete_de_10_minutos_chega_aos_alunos_mesmo_sem_motorista(
    app, _db, ligada, prefeitura, rota
):
    viagem = _viagem_com_pontos(prefeitura, rota)
    aluno = _aluno_confirmado(prefeitura, rota, viagem)
    horario = db.session.get(HorarioRota, viagem.horario_rota_id)
    saida = datetime.combine(viagem.data, hora(12, 0))
    horario.horario_saida = hora(12, 0)
    db.session.commit()

    _rodar(app, verificar_viagens_10min, saida - timedelta(minutes=5))

    aviso = Notificacao.query.filter_by(usuario_id=aluno.id).one()
    assert "Compartilhar localização" in aviso.mensagem
    assert db.session.get(Viagem, viagem.id).aviso_10min_enviado is True


def _enviar_em(aluno, viagem, lat, lon, precisao=10):
    return colaborativa.enviar_relato(
        str(aluno.id), str(viagem.id), {"latitude": lat, "longitude": lon, "precisao": precisao}
    )


def test_quem_esta_longe_da_rota_nao_entra_e_o_onibus_nao_aparece(_db, ligada, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)
    aluno = _aluno_confirmado(prefeitura, rota, viagem)

    # 0,05 grau de longitude são uns 5,5 km a leste dos pontos.
    resposta = _enviar_em(aluno, viagem, -7.235, LON + 0.05)

    _db.session.refresh(viagem)
    assert resposta == {"aceito": False, "motivo": "longe_da_rota"}
    assert viagem.motorista_lat is None
    assert viagem.status == StatusViagem.AGENDADA
    assert ViagemRelato.query.filter_by(viagem_id=viagem.id).count() == 0


def test_desvio_de_um_quilometro_ainda_vale(_db, ligada, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)
    aluno = _aluno_confirmado(prefeitura, rota, viagem)

    # 0,009 grau de longitude são uns 1 km do trajeto: dentro do limite de 2 km.
    resposta = _enviar_em(aluno, viagem, -7.235, LON + 0.009)

    assert resposta["aceito"] is True


def test_quem_passa_a_ficar_longe_perde_a_leitura_que_tinha_mandado(_db, ligada, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)
    aluno = _aluno_confirmado(prefeitura, rota, viagem)
    assert _enviar(aluno, viagem, -7.235)["aceito"] is True
    assert ViagemRelato.query.filter_by(viagem_id=viagem.id).count() == 1

    _enviar_em(aluno, viagem, -7.235, LON + 0.05)

    assert ViagemRelato.query.filter_by(viagem_id=viagem.id).count() == 0


def test_o_aluno_longe_nao_atrapalha_quem_esta_no_onibus(_db, ligada, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)
    no_onibus = _aluno_confirmado(prefeitura, rota, viagem)
    em_casa = _aluno_confirmado(prefeitura, rota, viagem)

    _enviar(no_onibus, viagem, -7.235)
    _enviar_em(em_casa, viagem, -7.235, LON + 0.05)

    _db.session.refresh(viagem)
    assert abs(float(viagem.motorista_lat) - (-7.235)) < 0.0005
    assert abs(float(viagem.motorista_lon) - LON) < 0.0005


def test_instituicao_sem_aluno_confirmado_nao_segura_o_fim_da_viagem(_db, ligada, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)
    aluno = _aluno_confirmado(prefeitura, rota, viagem, embarque=1, destino=3)
    # O ponto D é de uma instituição em que ninguém confirmado desce.
    sem_ninguem = _ponto(viagem, 4).ponto_id
    _db.session.add(
        Instituicao(
            nome="Sem ninguém",
            fonte="MANUAL",
            codigo_externo="sem-ninguem",
            tipo=TipoInstituicao.UNIVERSIDADE_PUBLICA,
            uf="PB",
            prefeitura_id=prefeitura.id,
            ponto_id=sem_ninguem,
        )
    )
    _db.session.commit()

    # O B (parada comum) e o D (instituição) não têm quem suba nem desça.
    assert viagens_service.pontos_sem_aluno(viagem.id) == {_ponto(viagem, 2).ponto_id, sem_ninguem}
    for ordem in (1, 3):
        _ponto(viagem, ordem).visitado = True
    _db.session.commit()
    _enviar(aluno, viagem, -7.240)

    _db.session.refresh(viagem)
    assert viagem.status == StatusViagem.FINALIZADA


def test_parada_sem_ninguem_nao_prende_o_aviso_de_quem_embarca_depois(
    _db, ligada, prefeitura, rota
):
    viagem = _viagem_com_pontos(prefeitura, rota)
    espera = _aluno_confirmado(prefeitura, rota, viagem, embarque=4, destino=4)
    quem_compartilha = _aluno_confirmado(prefeitura, rota, viagem, embarque=1, destino=4)

    _enviar(quem_compartilha, viagem, -7.2430)  # a 220 m do ponto D

    titulos = [n.titulo for n in Notificacao.query.filter_by(usuario_id=espera.id).all()]
    assert "🚌 O Ônibus está chegando!" in titulos


def test_sem_a_chave_da_demo_nenhuma_parada_e_pulada(_db, prefeitura, rota):
    viagem = _viagem_com_pontos(prefeitura, rota)
    _aluno_confirmado(prefeitura, rota, viagem, embarque=1, destino=4)

    assert viagens_service.pontos_sem_aluno(viagem.id) == set()
