from datetime import UTC, datetime

from sqlalchemy.dialects.postgresql import UUID

from .base import db


class Recurso(db.Model):
    """Liga e desliga um recurso de uma prefeitura, sem reiniciar a API. Linha ausente vale desligado."""

    __tablename__ = "recurso"

    prefeitura_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("prefeitura.id", ondelete="CASCADE"), primary_key=True
    )
    nome = db.Column(db.String(60), primary_key=True)
    ligado = db.Column(db.Boolean, nullable=False, default=False)
    atualizado_em = db.Column(
        db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
