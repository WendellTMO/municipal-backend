from app.services import recursos_service
from tests.factories.user_factory import AlunoFactory


def test_painel_so_abre_para_o_dono_e_com_a_chave_ligada(
    client, _db, gestor, prefeitura, monkeypatch
):
    pagina = client.get("/v1/painel")
    assert pagina.status_code == 200
    assert b"Painel da demo" in pagina.data
    assert client.get("/v1/painel/dados").status_code == 401

    # Sem PAINEL_EMAIL ninguém entra, nem o gestor.
    monkeypatch.delenv("PAINEL_EMAIL", raising=False)
    assert client.get("/v1/painel/dados", headers=gestor.headers).status_code == 403
    monkeypatch.setenv("PAINEL_EMAIL", "outra@pessoa.com")
    assert client.get("/v1/painel/dados", headers=gestor.headers).status_code == 403
    monkeypatch.setenv("PAINEL_EMAIL", gestor.user.email.upper())
    assert client.get("/v1/painel/dados", headers=gestor.headers).status_code == 404

    recursos_service.definir(recursos_service.PAINEL_DEMO, True)
    aluno = AlunoFactory(prefeitura_id=prefeitura.id)
    _db.session.add(aluno)
    _db.session.commit()

    resposta = client.get("/v1/painel/dados", headers=gestor.headers)

    assert resposta.status_code == 200
    assert [a["nome"] for a in resposta.get_json()["alunos"]] == [aluno.nome]
