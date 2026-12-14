"""GET /v1/viagens/<id>/localizacao com sem_erro: viagem sem andamento não é falha."""

from datetime import UTC, datetime

from app.models.viagem import AlunosConfirmados, ViagemEventoAluno

SEM_POSICAO = {
    "latitude": None,
    "longitude": None,
    "atualizado_em": None,
    "pontos_visitados": [],
    "pontos_sem_aluno": [],
}


def test_sem_sem_erro_viagem_agendada_continua_400(motorista, viagem_futura_agendada_com_motorista):
    r = motorista.client.get(f"/v1/viagens/{viagem_futura_agendada_com_motorista.id}/localizacao")

    assert r.status_code == 400


def test_com_sem_erro_viagem_agendada_responde_200_sem_posicao(
    motorista, viagem_futura_agendada_com_motorista
):
    r = motorista.client.get(
        f"/v1/viagens/{viagem_futura_agendada_com_motorista.id}/localizacao?sem_erro=1"
    )

    assert r.status_code == 200
    assert r.get_json() == SEM_POSICAO


def test_sem_erro_nao_abre_o_acesso_de_quem_nao_pode(
    _db, aluno, viagem_futura_agendada_com_motorista
):
    # Aluno sem confirmação continua recebendo 403, com ou sem sem_erro.
    r = aluno.client.get(
        f"/v1/viagens/{viagem_futura_agendada_com_motorista.id}/localizacao?sem_erro=1"
    )

    assert r.status_code == 403


def test_aluno_confirmado_com_sem_erro_nao_conta_como_quem_viu_o_mapa(
    _db, aluno, viagem_futura_agendada_com_motorista
):
    viagem = viagem_futura_agendada_com_motorista
    _db.session.add(
        AlunosConfirmados(viagem_id=viagem.id, aluno_id=aluno.user.id, confirmacao=True)
    )
    _db.session.commit()

    r = aluno.client.get(f"/v1/viagens/{viagem.id}/localizacao?sem_erro=1")

    assert r.status_code == 200
    assert r.get_json() == SEM_POSICAO
    assert ViagemEventoAluno.query.filter_by(viagem_id=viagem.id).count() == 0
    assert viagem.localizacao_solicitada_em is None


def test_com_sem_erro_viagem_em_andamento_responde_como_sempre(
    _db, motorista, viagem_futura_iniciada_com_motorista
):
    viagem = viagem_futura_iniciada_com_motorista
    viagem.motorista_lat = -23.5
    viagem.motorista_lon = -46.6
    viagem.motorista_gps_hora = datetime.now(UTC)
    _db.session.commit()

    r = motorista.client.get(f"/v1/viagens/{viagem.id}/localizacao?sem_erro=1")

    assert r.status_code == 200
    assert r.get_json()["latitude"] == -23.5
