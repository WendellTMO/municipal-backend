from datetime import UTC, datetime, timedelta

from app.models.telemetria import EventoTelemetria
from app.services import recursos_service
from tests.factories.user_factory import AlunoFactory


def test_painel_so_abre_para_o_dono_e_com_a_chave_ligada(
    client, _db, gestor, prefeitura, monkeypatch
):
    assert client.get("/v1/painel/dados").status_code == 401

    # Sem PAINEL_EMAIL ninguém entra, nem o gestor.
    monkeypatch.delenv("PAINEL_EMAIL", raising=False)
    assert client.get("/v1/painel/dados", headers=gestor.headers).status_code == 403
    monkeypatch.setenv("PAINEL_EMAIL", "outra@pessoa.com")
    assert client.get("/v1/painel/dados", headers=gestor.headers).status_code == 403
    monkeypatch.setenv("PAINEL_EMAIL", gestor.user.email.upper())
    assert client.get("/v1/painel/dados", headers=gestor.headers).status_code == 404

    recursos_service.definir(recursos_service.PAINEL_DEMO, prefeitura.id, True)
    aluno = AlunoFactory(prefeitura_id=prefeitura.id)
    _db.session.add(aluno)
    _db.session.commit()

    resposta = client.get("/v1/painel/dados", headers=gestor.headers)

    assert resposta.status_code == 200
    assert [a["nome"] for a in resposta.get_json()["alunos"]] == [aluno.nome]


def test_painel_resume_a_telemetria_e_filtra(client, _db, gestor, prefeitura, monkeypatch):
    monkeypatch.setenv("PAINEL_EMAIL", gestor.user.email)
    recursos_service.definir(recursos_service.PAINEL_DEMO, prefeitura.id, True)
    aluno = AlunoFactory(prefeitura_id=prefeitura.id)
    _db.session.add(aluno)
    _db.session.commit()
    agora = datetime.now(UTC)
    for nome, tipo, props, quando in [
        ("get:/rotas/me", "api", {"n": 3, "erros": 1, "ms_medio": 100, "ms_max": 400}, agora),
        ("dashboard_aluno", "tela", {"dur_s": 40}, agora),
        ("login_ok", "acao", None, agora - timedelta(days=3)),
    ]:
        _db.session.add(
            EventoTelemetria(
                usuario_id=aluno.id,
                sessao_id="s",
                tipo=tipo,
                nome=nome,
                props=props,
                plataforma="android",
                ocorrido_em=quando,
            )
        )
    _db.session.commit()

    def tecnico(consulta):
        resposta = client.get("/v1/painel/dados" + consulta, headers=gestor.headers)
        assert resposta.status_code == 200
        return resposta.get_json()["tecnico"]

    hoje = tecnico("")
    assert hoje["api"] == [
        {"chamada": "get:/rotas/me", "vezes": 3, "erros": 1, "max_ms": 400, "medio_ms": 100}
    ]
    assert hoje["telas"] == [{"tela": "dashboard_aluno", "vezes": 1, "medio_s": 40}]
    assert hoje["acoes"] == [] and hoje["linha_do_tempo"] == []
    assert tecnico("?dias=7")["acoes"] == [{"acao": "login_ok", "vezes": 1, "pessoas": 1}]
    assert tecnico("?plataforma=web")["eventos"] == 0
    assert len(tecnico(f"?aluno={aluno.id}")["linha_do_tempo"]) == 2


def test_painel_traz_funil_atencao_e_mapa_vazio_sem_viagem(
    client, _db, gestor, prefeitura, monkeypatch
):
    monkeypatch.setenv("PAINEL_EMAIL", gestor.user.email)
    recursos_service.definir(recursos_service.PAINEL_DEMO, prefeitura.id, True)
    aluno = AlunoFactory(prefeitura_id=prefeitura.id)
    _db.session.add(aluno)
    _db.session.commit()

    dados = client.get("/v1/painel/dados", headers=gestor.headers).get_json()

    assert [passo["total"] for passo in dados["funil"]] == [1, 1, 1, 0, 0, 0]
    assert {"nivel": "medio", "texto": "1 pessoa com conta nunca abriu o app."} in dados["atencao"]
    assert dados["mapa"] is None
    assert dados["comparacao"]["contas_hoje"] == 1
    assert dados["comparacao"]["usaram_hoje"] == 0
