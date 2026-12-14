from unittest.mock import patch

from app.services import localizacao_colaborativa_service as colaborativa, recursos_service

CHAVE = recursos_service.LOCALIZACAO_COLABORATIVA


def test_sem_linha_na_tabela_o_recurso_esta_desligado(_db):
    assert recursos_service.ligado(CHAVE) is False
    assert colaborativa.ativa() is False


def test_definir_liga_e_desliga(_db):
    recursos_service.definir(CHAVE, True)
    assert colaborativa.ativa() is True

    recursos_service.definir(CHAVE, False)
    assert colaborativa.ativa() is False


def test_update_direto_no_banco_vale_depois_da_validade(_db):
    recursos_service.definir(CHAVE, True)
    assert recursos_service.ligado(CHAVE) is True

    _db.session.execute(_db.text("UPDATE recurso SET ligado = false WHERE nome = :n"), {"n": CHAVE})
    _db.session.commit()

    # Dentro dos 30 segundos a leitura guardada vale.
    assert recursos_service.ligado(CHAVE) is True

    with patch("app.services.recursos_service.time.monotonic") as relogio:
        relogio.return_value = recursos_service._cache["lido_em"] + recursos_service.VALIDADE_S + 1
        assert recursos_service.ligado(CHAVE) is False


def test_rota_devolve_so_o_que_o_app_le(aluno, _db):
    recursos_service.definir(CHAVE, True)
    recursos_service.definir(recursos_service.DISPENSAR_RESPONSAVEL, True)

    r = aluno.client.get("/v1/recursos")

    assert r.status_code == 200
    # dispensar_responsavel é decisão do servidor e não sai daqui; beta_tester sem linha vale desligado.
    assert r.get_json() == {
        "localizacao_colaborativa": True,
        "beta_tester": False,
        "painel_demo": False,
    }


def test_beta_tester_liga_e_desliga_sem_mexer_na_localizacao(aluno, _db):
    recursos_service.definir(recursos_service.BETA_TESTER, True)

    ligado = aluno.client.get("/v1/recursos").get_json()
    recursos_service.definir(recursos_service.BETA_TESTER, False)
    desligado = aluno.client.get("/v1/recursos").get_json()

    assert ligado == {"localizacao_colaborativa": False, "beta_tester": True, "painel_demo": False}
    assert desligado == {
        "localizacao_colaborativa": False,
        "beta_tester": False,
        "painel_demo": False,
    }


def test_rota_exige_login(client):
    assert client.get("/v1/recursos").status_code == 401


def test_com_a_chave_desligada_o_estado_diz_inativa_e_o_resto_responde_404(aluno, _db):
    recursos_service.definir(CHAVE, False)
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
