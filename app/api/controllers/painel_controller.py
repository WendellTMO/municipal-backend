from typing import Any

from flask_jwt_extended import get_jwt_identity, jwt_required
from flask_restx import Namespace, Resource

from app.services import painel_service

api = Namespace("painel", description="Demo: painel de acompanhamento, restrito a uma conta")


@api.route("/dados")
class PainelDadosResource(Resource):
    @api.doc("dados_painel", responses={200: "Resumo", 403: "Acesso restrito", 404: "Desligado"})
    @jwt_required()
    def get(self) -> tuple[dict[str, Any], int]:
        """Convites, alunos, viagens de hoje, relatos e falhas"""
        return painel_service.resumo(get_jwt_identity()), 200
