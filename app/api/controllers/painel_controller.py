from pathlib import Path
from typing import Any

from flask import Response, send_file
from flask_jwt_extended import get_jwt_identity, jwt_required
from flask_restx import Namespace, Resource

from app.services import painel_service

api = Namespace("painel", description="Demo: painel web de acompanhamento, restrito a uma conta")

PAGINA = Path(__file__).resolve().parents[2] / "static" / "painel.html"


@api.route("")
class PainelResource(Resource):
    @api.doc("pagina_painel", security=[])
    def get(self) -> Response:
        """A página. Não traz dado nenhum: ela pede o login e busca em /dados."""
        return send_file(PAGINA, mimetype="text/html", max_age=0)


@api.route("/dados")
class PainelDadosResource(Resource):
    @api.doc("dados_painel", responses={200: "Resumo", 403: "Acesso restrito", 404: "Desligado"})
    @jwt_required()
    def get(self) -> tuple[dict[str, Any], int]:
        """Convites, alunos, viagens de hoje, relatos e falhas"""
        return painel_service.resumo(get_jwt_identity()), 200
