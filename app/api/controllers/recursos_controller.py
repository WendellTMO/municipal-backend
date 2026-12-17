from typing import Any

from flask_jwt_extended import get_jwt_identity, jwt_required
from flask_restx import Namespace, Resource

from app.services import recursos_service

api = Namespace("recursos", description="Chaves que ligam e desligam recursos do app")


@api.route("")
class RecursosResource(Resource):
    @api.doc("listar_recursos", responses={200: "Chaves lidas pelo app", 401: "Unauthorized"})
    @jwt_required()
    def get(self) -> tuple[dict[str, Any], int]:
        """Estado, na prefeitura de quem pede, das chaves que o app consulta para mostrar ou esconder telas"""
        return recursos_service.para_o_app(get_jwt_identity()), 200
