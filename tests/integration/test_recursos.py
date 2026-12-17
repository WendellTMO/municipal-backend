from datetime import date, timedelta
from unittest.mock import patch

import pytest

from app.models.viagem import Viagem
from app.services import (
    convite_service,
    localizacao_colaborativa_service as colaborativa,
    recursos_service,
)

CHAVE = recursos_service.LOCALIZACAO_COLABORATIVA


@pytest.fixture()
def viagem(_db, horario_rota):
    viagem = Viagem(horario_rota_id=horario_rota.id, data=date(2099, 1, 5))
    _db.session.add(viagem)
    _db.session.commit()
    return viagem


def test_sem_linha_na_tabela_o_recurso_esta_desligado(prefeitura, viagem):
    assert recursos_service.ligado(CHAVE, prefeitura.id) is False
    assert colaborativa.ativa(viagem.id) is False


def test_ligar_em_uma_prefeitura_nao_liga_na_outra(
    prefeitura, other_prefeitura, aluno, other_aluno, viagem
):
    recursos_service.definir(CHAVE, other_prefeitura.id, True)

    assert recursos_service.ligado(CHAVE, prefeitura.id) is False
    assert colaborativa.ativa(viagem.id) is False
    assert aluno.client.get("/v1/recursos").get_json()["localizacao_colaborativa"] is False
    assert other_aluno.client.get("/v1/recursos").get_json()["localizacao_colaborativa"] is True


def test_dispensa_do_responsavel_vale_so_na_prefeitura_que_ligou(
    _db, prefeitura, other_prefeitura, aluno, other_aluno
):
    """Menor de outra prefeitura continua precisando do consentimento."""
    recursos_service.definir(recursos_service.DISPENSAR_RESPONSAVEL, prefeitura.id, True)
    for ator in (aluno, other_aluno):
        ator.user.data_nascimento = date.today() - timedelta(days=365 * 15)
    _db.session.commit()

    assert convite_service.exige_responsavel(aluno.user) is False
    assert convite_service.exige_responsavel(other_aluno.user) is True


def test_definir_liga_e_desliga(prefeitura, viagem):
    recursos_service.definir(CHAVE, prefeitura.id, True)
    assert colaborativa.ativa(viagem.id) is True

    recursos_service.definir(CHAVE, prefeitura.id, False)
    assert colaborativa.ativa(viagem.id) is False


def test_update_direto_no_banco_vale_depois_da_validade(_db, prefeitura):
    recursos_service.definir(CHAVE, prefeitura.id, True)
    assert recursos_service.ligado(CHAVE, prefeitura.id) is True

    _db.session.execute(_db.text("UPDATE recurso SET ligado = false WHERE nome = :n"), {"n": CHAVE})
    _db.session.commit()

    # Dentro dos 30 segundos a leitura guardada vale.
    assert recursos_service.ligado(CHAVE, prefeitura.id) is True

    with patch("app.services.recursos_service.time.monotonic") as relogio:
        relogio.return_value = recursos_service._cache["lido_em"] + recursos_service.VALIDADE_S + 1
        assert recursos_service.ligado(CHAVE, prefeitura.id) is False


def test_rota_devolve_so_o_que_o_app_le(aluno, prefeitura):
    recursos_service.definir(CHAVE, prefeitura.id, True)
    recursos_service.definir(recursos_service.DISPENSAR_RESPONSAVEL, prefeitura.id, True)

    r = aluno.client.get("/v1/recursos")

    assert r.status_code == 200
    # dispensar_responsavel é decisão do servidor e não sai daqui; beta_tester sem linha vale desligado.
    assert r.get_json() == {
        "localizacao_colaborativa": True,
        "beta_tester": False,
        "painel_demo": False,
    }


def test_beta_tester_liga_e_desliga_sem_mexer_na_localizacao(aluno, prefeitura):
    recursos_service.definir(recursos_service.BETA_TESTER, prefeitura.id, True)

    ligado = aluno.client.get("/v1/recursos").get_json()
    recursos_service.definir(recursos_service.BETA_TESTER, prefeitura.id, False)
    desligado = aluno.client.get("/v1/recursos").get_json()

    assert ligado == {"localizacao_colaborativa": False, "beta_tester": True, "painel_demo": False}
    assert desligado == {
        "localizacao_colaborativa": False,
        "beta_tester": False,
        "painel_demo": False,
    }


def test_rota_exige_login(client):
    assert client.get("/v1/recursos").status_code == 401


def test_com_a_chave_desligada_o_estado_diz_inativa_e_o_resto_responde_404(aluno, prefeitura):
    recursos_service.definir(CHAVE, prefeitura.id, False)
    viagem = "/v1/viagens/00000000-0000-0000-0000-000000000001/colaborativa"

    estado = aluno.client.get(viagem)
    relato = aluno.client.post(f"{viagem}/relato", json={"latitude": -7.2, "longitude": -35.9})
    parar = aluno.client.delete(f"{viagem}/relato")
    pedir = aluno.client.post(f"{viagem}/pedido")

    assert estado.status_code == 200
    assert estado.get_json()["ativa"] is False
    for resposta in (relato, parar, pedir):
        assert resposta.status_code == 404
        assert resposta.get_json()["error"]["message"] == "Recurso indisponível"
