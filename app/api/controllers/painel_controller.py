from typing import Any

from flask import request
from flask_jwt_extended import get_jwt_identity, jwt_required
from flask_restx import Namespace, Resource

from app.services import painel_service
from app.utils import validate_uuid

api = Namespace("painel", description="Demo: painel de acompanhamento, restrito a uma conta")

RESPOSTAS = {200: "Resumo", 403: "Acesso restrito", 404: "Desligado"}


@api.route("/dados")
class PainelDadosResource(Resource):
    @api.doc(
        "dados_painel",
        responses=RESPOSTAS,
        params={"dias": "1, 7 ou 0 (tudo)", "plataforma": "android ou web", "aluno": "UUID"},
    )
    @jwt_required()
    def get(self) -> tuple[dict[str, Any], int]:
        """Convites, alunos, viagens de hoje, relatos e telemetria"""
        aluno = request.args.get("aluno") or None
        if aluno:
            aluno = str(validate_uuid(aluno))
        dados = painel_service.resumo(
            get_jwt_identity(),
            dias=request.args.get("dias", default=1, type=int),
            plataforma=request.args.get("plataforma") or None,
            aluno_id=aluno,
        )
        return dados, 200


@api.route("/relatos/<string:id>/captura")
class PainelCapturaResource(Resource):
    @api.doc("captura_painel", responses=RESPOSTAS)
    @jwt_required()
    def get(self, id: str) -> tuple[dict[str, str], int]:
        """Imagem da tela enviada junto com o relato"""
        return painel_service.captura_do_relato(get_jwt_identity(), validate_uuid(id)), 200
