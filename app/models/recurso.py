from datetime import UTC, datetime

from .base import db


class Recurso(db.Model):
    """Chave que liga e desliga um recurso sem reiniciar a API. Linha ausente vale desligado."""

    __tablename__ = "recurso"

    nome = db.Column(db.String(60), primary_key=True)
    ligado = db.Column(db.Boolean, nullable=False, default=False)
    atualizado_em = db.Column(
        db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
